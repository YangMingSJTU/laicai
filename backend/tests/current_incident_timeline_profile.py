"""Opt-in, in-memory CPU evidence for complete incident timeline reads.

Inputs are created once through the normal incident writer using the existing
TEST Session. These are synthetic scan observations, not Worker or PG evidence.
Preparation, ordinary timing, cProfile and tracemalloc are separate phases.
"""

import argparse
import cProfile
import gc
import hashlib
import json
import math
import os
import platform
import pstats
import sys
import time
import tracemalloc
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from test_incident_store import NOW, append, scan_finding
from test_incident_timeline_store import TimelineSession

from laicai.platform import incident_store as store
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_timeline_pages import build_page

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "incident-timeline-cpu-profile/v1"
DATABASE = "laicai_test_incident_timeline_profile"
DATABASE_FINGERPRINT = hashlib.sha256(DATABASE.encode()).hexdigest()
MAX_EVENTS = 1001
_CLOCKS = {"first_detected_at", "source_occurred_at", "detected_at", "recorded_at"}


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _encode(value):
    if isinstance(value, datetime):
        if value.utcoffset() != timedelta(0):
            raise ValueError("PROFILE_NON_UTC_CLOCK")
        return value.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return value


def _clock(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if _encode(parsed) != value:
        raise ValueError("PROFILE_CLOCK_INVALID")
    return parsed


def _positive(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("PROFILE_BOUND_INVALID")
    return value


@dataclass
class Corpus:
    session: TimelineSession
    checked_at: datetime

    @property
    def head(self):
        return self.session.events[-1]


def _row(row):
    return json.loads(
        canonical(
            {column.name: _encode(getattr(row, column.name)) for column in row.__table__.columns}
        )
    )


def input_payload(corpus):
    """Exact detached binding/event columns; never save an inferred history."""
    return {
        "contract": CONTRACT,
        "kind": "synthetic-operational-scan-only",
        "database": corpus.session.database,
        "checked_at": _encode(corpus.checked_at),
        "bindings": [_row(row) for row in corpus.session.bindings.values()],
        "events": [_row(row) for row in corpus.session.events],
    }


def prepare_corpus(total):
    """Normal append-only writer, never hand-built hashes or financial facts."""
    _positive(total, MAX_EVENTS)
    session = TimelineSession(DATABASE)
    for index in range(total):
        at = NOW + timedelta(seconds=index)
        event = append(
            session, scan_finding(state="failed" if index % 2 == 0 else "fresh", now=at), at=at
        )
        if event is None or len(session.events) != index + 1:
            raise ValueError("PROFILE_APPEND_NOT_CONFIRMED")
    session.calls.clear()
    return Corpus(session, NOW + timedelta(seconds=total))


def load_input(value, *, expected_sha256):
    """Rehydrate original saved input only; no writer is run on comparison."""
    if digest(value) != expected_sha256 or set(value) != {
        "contract",
        "kind",
        "database",
        "checked_at",
        "bindings",
        "events",
    }:
        raise ValueError("PROFILE_INPUT_HASH_OR_SHAPE")
    if (
        value["contract"] != CONTRACT
        or value["kind"] != "synthetic-operational-scan-only"
        or value["database"] != DATABASE
        or len(value["bindings"]) != 1
    ):
        raise ValueError("PROFILE_INPUT_IDENTITY")
    _positive(len(value["events"]), MAX_EVENTS)
    session = TimelineSession(DATABASE)
    for model, key in ((PlatformIncident, "bindings"), (PlatformIncidentEvent, "events")):
        columns = {column.name for column in model.__table__.columns}
        for row in value[key]:
            if set(row) != columns:
                raise ValueError("PROFILE_INPUT_COLUMNS")
            copied = json.loads(canonical(row))
            obj = model(
                **{
                    key: _clock(item) if key in _CLOCKS and item is not None else item
                    for key, item in copied.items()
                }
            )
            if model is PlatformIncident:
                session.bindings[obj.id] = obj
            else:
                session.events.append(obj)
    session.counter = len(session.events)
    corpus = Corpus(session, _clock(value["checked_at"]))
    # The real reader validates the complete old prefix, IDs and exact clocks.
    read_page(corpus)
    session.calls.clear()
    return corpus


def _pipeline(value):
    if type(value) is not str or value not in {"complete", "window"}:
        raise ValueError("PROFILE_PIPELINE_INVALID")
    return value


def read_page(corpus, *, pipeline="complete"):
    """Explicit complete legacy composition or production page-window entry."""
    _pipeline(pipeline)
    head = corpus.head
    if pipeline == "window":
        return store.read_timeline_page(
            corpus.session,
            scope="fixture",
            incident_id=head.incident_id,
            watermark=corpus.session.counter,
            expected_event_id=head.id,
            limit=20,
            now=corpus.checked_at,
            database=DATABASE_FINGERPRINT,
            cursor=None,
        )
    entries = store.read_timeline(
        corpus.session,
        scope="fixture",
        incident_id=head.incident_id,
        watermark=corpus.session.counter,
        expected_event_id=head.id,
        checked_at=corpus.checked_at,
    )
    return build_page(
        entries,
        scope="fixture",
        incident_id=head.incident_id,
        head_event_id=head.id,
        watermark=corpus.session.counter,
        limit=20,
        now=corpus.checked_at,
        database=DATABASE_FINGERPRINT,
        cursor=None,
    )


def source_hashes():
    """Hash current on-disk Python for all loaded project/fixture modules."""
    paths = {Path(__file__).resolve()}
    for module in tuple(sys.modules.values()):
        filename = getattr(module, "__file__", None)
        if filename and str(filename).endswith(".py"):
            path = Path(filename).resolve()
            if path.is_relative_to(ROOT / "backend" / "src") or path.is_relative_to(
                ROOT / "backend" / "tests"
            ):
                paths.add(path)
    return {
        path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(paths)
    }


def _page_payload(page):
    return page.model_dump(mode="json")


def _assert_page(page, expected):
    if digest(_page_payload(page)) != expected:
        raise ValueError("PROFILE_OUTPUT_CHANGED")


def _path(filename):
    path = Path(filename)
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else filename


def profile_once(corpus, expected, *, pipeline="complete"):
    """Complete cProfile stats in a separate run, not ordinary timing samples."""
    profiler = cProfile.Profile()
    corpus.session.calls.clear()
    _pipeline(pipeline)
    page = profiler.runcall(read_page, corpus, pipeline=pipeline)
    _assert_page(page, expected)
    stats = pstats.Stats(profiler)
    rows = []
    for (filename, line, name), (
        primitive,
        calls,
        own,
        cumulative,
        _callers,
    ) in stats.stats.items():
        rows.append(
            {
                "file": _path(filename),
                "line": line,
                "function": name,
                "primitive_calls": primitive,
                "calls": calls,
                "own_seconds": own,
                "cumulative_seconds": cumulative,
            }
        )
    rows.sort(
        key=lambda row: (-row["cumulative_seconds"], row["file"], row["line"], row["function"])
    )
    corpus.session.calls.clear()
    return {"total_calls": stats.total_calls, "total_seconds": stats.total_tt, "functions": rows}


def memory_once(corpus, expected, *, pipeline="complete"):
    """Separate traced allocation run; peak is not a process RSS measurement."""
    _pipeline(pipeline)
    if tracemalloc.is_tracing():
        raise ValueError("PROFILE_TRACING_ALREADY_ACTIVE")
    corpus.session.calls.clear()
    gc.collect()
    tracemalloc.start()
    try:
        page = read_page(corpus, pipeline=pipeline)
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    _assert_page(page, expected)
    corpus.session.calls.clear()
    return {"current_bytes": current, "peak_bytes": peak, "kind": "tracemalloc-python-allocations"}


def measure(corpus, *, samples=7, warmups=2, pipeline="complete"):
    _pipeline(pipeline)
    _positive(samples, 101)
    if type(warmups) is not int or not 0 <= warmups <= 20:
        raise ValueError("PROFILE_BOUND_INVALID")
    before = digest(input_payload(corpus))
    page = read_page(corpus, pipeline=pipeline)
    public = _page_payload(page)
    expected = digest(public)
    for _ in range(warmups):
        corpus.session.calls.clear()
        _assert_page(read_page(corpus, pipeline=pipeline), expected)
    observations = []
    for index in range(samples):
        corpus.session.calls.clear()
        wall_start = time.perf_counter_ns()
        cpu_start = time.process_time_ns()
        page = read_page(corpus, pipeline=pipeline)
        cpu_ns = time.process_time_ns() - cpu_start
        wall_ns = time.perf_counter_ns() - wall_start
        # Serialization/hash/assertion and clearing fake SQL logs are outside timers.
        _assert_page(page, expected)
        observations.append({"sample": index + 1, "wall_ns": wall_ns, "cpu_ns": cpu_ns})
    corpus.session.calls.clear()
    profile = profile_once(corpus, expected, pipeline=pipeline)
    memory = memory_once(corpus, expected, pipeline=pipeline)
    if digest(input_payload(corpus)) != before:
        raise ValueError("PROFILE_INPUT_CHANGED")
    ordered = sorted(row["wall_ns"] for row in observations)
    return {
        "pipeline": pipeline,
        "input_sha256": before,
        "output_sha256": expected,
        "output": public,
        "events": len(corpus.session.events),
        "returned_items": len(page.items),
        "warmups": warmups,
        "samples": observations,
        "wall_median_ns": ordered[len(ordered) // 2],
        "wall_p95_nearest_rank_ns": ordered[math.ceil(len(ordered) * 0.95) - 1],
        "profile": profile,
        "memory": memory,
    }


def _save(path, value):
    raw = (canonical(value) + "\n").encode("utf-8")
    with path.open("xb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    return {"file": path.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def run(output, *, counts=(33, 101, 201), samples=7, warmups=2, inputs=None, pipeline="complete"):
    """New exclusive artifacts; ``inputs`` reuses sealed original corpus payloads."""
    _pipeline(pipeline)
    counts = tuple(counts)
    if not counts or len(set(counts)) != len(counts):
        raise ValueError("PROFILE_COUNTS_INVALID")
    for count in counts:
        _positive(count, MAX_EVENTS)
    _positive(samples, 101)
    if type(warmups) is not int or not 0 <= warmups <= 20:
        raise ValueError("PROFILE_BOUND_INVALID")
    output = Path(output)
    output.mkdir(parents=False, exist_ok=False)
    started = datetime.now(UTC)
    sources = source_hashes()
    artifacts = [_save(output / "sources-before.json", sources)]
    results = []
    for count in counts:
        start = time.perf_counter_ns()
        corpus = (
            prepare_corpus(count)
            if inputs is None
            else load_input(inputs[count]["payload"], expected_sha256=inputs[count]["sha256"])
        )
        if len(corpus.session.events) != count:
            raise ValueError("PROFILE_INPUT_COUNT_MISMATCH")
        preparation_ns = time.perf_counter_ns() - start
        payload = input_payload(corpus)
        artifacts.append(_save(output / f"input-{count}.json", payload))
        result = measure(corpus, samples=samples, warmups=warmups, pipeline=pipeline)
        result["preparation_wall_ns"] = preparation_ns
        result["preparation"] = "normal-writer-once" if inputs is None else "sealed-input-reload"
        artifacts.append(_save(output / f"result-{count}.json", result))
        results.append(
            {
                key: result[key]
                for key in (
                    "events",
                    "returned_items",
                    "input_sha256",
                    "output_sha256",
                    "wall_median_ns",
                    "wall_p95_nearest_rank_ns",
                    "preparation_wall_ns",
                    "memory",
                )
            }
        )
    after = source_hashes()
    artifacts.append(_save(output / "sources-after.json", after))
    identity = {
        "contract": CONTRACT,
        "pipeline": pipeline,
        "sources": sources,
        "inputs": [
            {
                "events": row["events"],
                "input_sha256": row["input_sha256"],
                "output_sha256": row["output_sha256"],
            }
            for row in results
        ],
    }
    receipt = {
        "contract": CONTRACT,
        "status": "passed" if sources == after else "source_changed",
        "started_at": _encode(started),
        "finished_at": _encode(datetime.now(UTC)),
        "python": {
            "executable": sys.executable,
            "version": sys.version,
            "platform": platform.platform(),
        },
        "pipeline": pipeline,
        "pipeline_description": (
            "complete read_timeline + build_page(first page, limit20)"
            if pipeline == "complete"
            else "read_timeline_page(first page, limit20; complete prefix admission)"
        ),
        "scope": "in-memory TEST scan CPU only; no PG/TCP/UI/Worker or PRD-scale/SLA claim",
        "gc_enabled": gc.isenabled(),
        "source_endpoints_match": sources == after,
        "baseline_sha256": digest(identity),
        "baseline_identity": identity,
        "results": results,
        "artifacts": artifacts,
    }
    _save(output / "receipt.json", receipt)
    if sources != after:
        raise ValueError("PROFILE_SOURCE_CHANGED")
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="create this new exclusive evidence directory")
    parser.add_argument("--counts", type=int, nargs="+", default=[33, 101, 201])
    parser.add_argument("--samples", type=int, default=7)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--pipeline", choices=("complete", "window"), default="complete")
    arguments = parser.parse_args(argv)
    if arguments.run is None:
        parser.error("explicit --run NEW_DIRECTORY is required; no default execution")
    receipt = run(
        arguments.run,
        counts=arguments.counts,
        samples=arguments.samples,
        warmups=arguments.warmups,
        pipeline=arguments.pipeline,
    )
    print(
        canonical(
            {
                key: receipt[key]
                for key in ("status", "baseline_sha256", "source_endpoints_match", "results")
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
