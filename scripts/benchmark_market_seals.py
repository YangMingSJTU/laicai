"""Finite detached CPU benchmark, not an API/browser or live-market benchmark."""

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend" / "src"), str(ROOT / "backend" / "tests")]

from laicai.market import etf_seals  # noqa: E402
from laicai.market.summary_contract import utc  # noqa: E402
from laicai.research.predictions import input_contract  # noqa: E402
from market_seal_performance_support import detached_case  # noqa: E402


def summary(values):
    """Nearest-rank P95; retain every measured value in acquisition order."""
    if not values or any(type(value) is not int or value <= 0 for value in values):
        raise ValueError("INVALID_BENCHMARK_SAMPLES")
    return {
        "elapsed_ns": values,
        "median_ms": statistics.median(values) / 1_000_000,
        "p95_ms": sorted(values)[math.ceil(0.95 * len(values)) - 1] / 1_000_000,
        "p95_method": "nearest_rank",
        "sample_count": len(values),
    }


def measure(case, samples, warmup):
    values = []
    for index in range(samples + warmup):
        started = perf_counter_ns()
        snapshot, calendar, bars = etf_seals.seal_etf(
            case.session, case.identities[0], case.observation, case.now
        )
        elapsed = perf_counter_ns() - started
        if (
            snapshot is not case.snapshot
            or len(calendar.sessions) != len(case.members)
            or [bar.id for bar in bars] != [bar.id for _, bar in case.members]
        ):
            raise ValueError("BENCHMARK_RESULT_MISMATCH")
        if index >= warmup:
            values.append(elapsed)
    return summary(values)


def benchmark(*, counts, samples, warmup, reference):
    result = {
        "contract": "market-seal-cpu-benchmark/v1",
        "started_at": datetime.now(UTC).isoformat(),
        "scope": "detached synthetic CPU only; no database, HTTP, Worker or source",
        "environment": {
            "python": platform.python_version(),
            "platform": sys.platform,
            "logical_cpus": os.cpu_count(),
            "resource_limits_applied": False,
        },
        "warmup_per_variant": warmup,
        "order": "full-calendar-reference then current, sequential single process",
        "reference_note": (
            "Original bar validator with the full sealed calendar; "
            "current wrapper overhead retained"
        ),
        "sources": {
            str(path.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in (
                Path(etf_seals.__file__),
                Path(input_contract.__file__),
                ROOT / "backend/tests/market_seal_performance_support.py",
                Path(__file__),
            )
        },
        "cases": [],
    }
    for count in counts:
        case = detached_case(count=count)
        full_calendar = input_contract.validate_calendar_seal(
            case.calendar,
            identity=case.identities[0],
            mode="fixture",
            evidence_cutoff=utc(case.snapshot.cutoff),
        )
        row = {
            "bars": count,
            "calendar_sessions": len(full_calendar.sessions),
            "snapshot_id": case.snapshot.id,
            "calendar_seal": case.calendar.id,
        }
        if reference:

            def full_calendar_reference(bar, *, calendar, _full=full_calendar, **kwargs):
                return input_contract.validate_bar_seal(bar, calendar=_full, **kwargs)

            with patch.object(etf_seals, "validate_bar_seal", full_calendar_reference):
                row["full_calendar_reference"] = measure(case, samples, warmup)
        row["current"] = measure(case, samples, warmup)
        result["cases"].append(row)
    result["finished_at"] = datetime.now(UTC).isoformat()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bars", type=int, nargs="+", default=[190, 1250])
    parser.add_argument("--samples", type=int, default=7)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if (
        not 1 <= len(args.bars) <= 3
        or len(set(args.bars)) != len(args.bars)
        or any(not 1 <= count <= 5000 for count in args.bars)
        or not 1 <= args.samples <= 20
        or not 0 <= args.warmup <= 3
    ):
        parser.error("Use 1-3 distinct bar counts (1-5000), 1-20 samples and 0-3 warmups")
    if args.output is not None:
        output = args.output.absolute()
        if (
            output.exists()
            or output.parent.resolve() != (ROOT / "artifacts").resolve()
            or output.parent.is_symlink()
            or bool(getattr(output.parent.lstat(), "st_file_attributes", 0) & 0x400)
        ):
            parser.error("Output must be a fresh direct file under repository artifacts")
    result = benchmark(
        counts=args.bars,
        samples=args.samples,
        warmup=args.warmup,
        reference=args.reference,
    )
    raw = (json.dumps(result, indent=2, allow_nan=False) + "\n").encode()
    if args.output is not None:
        with output.open("xb") as stream:
            if stream.write(raw) != len(raw):
                raise RuntimeError("BENCHMARK_OUTPUT_INCOMPLETE")
    print(raw.decode(), end="")


if __name__ == "__main__":
    main()
