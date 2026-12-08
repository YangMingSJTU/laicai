"""Finite original-60s scanner drain evidence; import allocates no resources."""

import json
import re
import sys
import time
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import local_worker_control_live_pg as w
from current_api_monitor_checks import CYCLE_LOWER_BOUND, CYCLE_QUANTIZATION_MICROSECONDS
from sqlalchemy import text
from test_release_results_pg import GATES

from laicai.platform import local_control as leaf
from laicai.platform import worker_control as control
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    metadata_key,
)
from laicai.platform.worker_presence import LOCK_KEY

CONTRACT = "local-worker-scanner-drain/v1"
CLOCK_QUANTIZATION = timedelta(microseconds=CYCLE_QUANTIZATION_MICROSECONDS)
NAME = "scanner"
DISABLED = frozenset(
    {
        "market_collection",
        "fund_distributions",
        "fund_profiles",
        "fund_cash_sources",
        "stock_profiles",
        "stock_daily",
    }
)
SKIPPED = frozenset(
    {
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
        "order_confirmation",
    }
)
RETURNED = frozenset(COVERAGE) - DISABLED - SKIPPED
RETURN_ORDER = ("backtest", "prediction", "market_research", "registered_observation")
UPSERT = (
    "INSERT INTO public.platform_metadata (key, value) VALUES (%(key)s, %(value)s) "
    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
)
STAGES = (
    "started",
    "cycle1-complete",
    "share-lock-held",
    "cycle2-blocked",
    "short-client-exited",
    "consumer-gone-presence-held",
    "second-client-started",
    "share-lock-released",
    "second-client-exited",
    "original-native-exited",
)


def _evidence_json(body):
    """Decode one already-collected evidence body; never use the control cap."""
    assert type(body) is bytes and 0 < len(body) <= w.files.CAP

    def pairs(items):
        result = {}
        for key, value in items:
            assert key not in result
            result[key] = value
        return result

    def invalid(_value):
        raise AssertionError("NONFINITE_OR_FLOAT_EVIDENCE")

    return json.loads(
        body.decode("utf-8"), object_pairs_hook=pairs, parse_float=invalid, parse_constant=invalid
    )


def _cross_clock_order(earlier, later):
    """Only fixed, causally established PG/Python observation edges use this."""
    assert earlier <= later + CLOCK_QUANTIZATION


def _rows(snapshot, name):
    values = snapshot["operational"][name]
    assert type(values) is list and all(type(value) is str for value in values)
    return [_evidence_json(value.encode()) for value in values]


def _metadata(snapshot):
    rows = _rows(snapshot, "platform_metadata")
    assert all(set(row) == {"key", "value"} for row in rows)
    result = {row["key"]: row["value"] for row in rows}
    assert len(result) == len(rows)
    return result


def generation(snapshot, ready, cycle):
    """Require every original component, not merely a returned executor Future."""
    values = _metadata(snapshot)
    assert w.SCAN_KEYS | w.PRODUCER_KEYS <= set(values)
    profile = decode_profile(values[PROFILE_KEY])
    assert profile.run_id == UUID(ready["presence"]["instance_id"]).hex
    assert ready["presence"]["instance_id"] == ready["identity"]["worker_instance_id"]
    assert type(cycle) is int and profile.cycle == cycle
    assert profile.mode == "research_only" and profile.fixture_database is True
    assert not any(
        (
            profile.market_enabled,
            profile.disclosures_enabled,
            profile.profiles_enabled,
            profile.fund_cash_sources_enabled,
            profile.stock_profiles_enabled,
            profile.stock_daily_enabled,
        )
    )
    records = {}
    for key in COVERAGE:
        record = decode_record(values[metadata_key(key)])
        assert (record.run_id, record.cycle) == (profile.run_id, cycle)
        expected = "disabled" if key in DISABLED else "skipped" if key in SKIPPED else "returned"
        assert record.phase == expected
        if key in RETURNED:
            assert profile.started_at <= record.started_at <= record.finished_at
        records[key] = record
    assert set(RETURN_ORDER) == RETURNED
    for previous, current in zip(RETURN_ORDER, RETURN_ORDER[1:], strict=False):
        assert records[previous].finished_at <= records[current].started_at
    w.empty_producer_metadata(values)
    return profile, records


def boundaries(before, after):
    w.database_boundaries(before, after)
    for snapshot in (before, after):
        fp = snapshot["fingerprint"]
        assert len(fp) == 72 and len(fp["triggers"]) == 106
        assert len(fp["sequence_definition"]) == len(fp["sequence_state"]) == 13
        for name in w.OPERATIONAL:
            assert fp[name] == w.sha(
                json.dumps(snapshot["operational"][name], ensure_ascii=False).encode()
            )
        for name in w.OPERATIONAL[1:]:
            assert _rows(snapshot, name) == []
    original = dict(before["fingerprint"]["sequence_state"])
    final = dict(after["fingerprint"]["sequence_state"])
    assert tuple(original["procrastinate_workers_id_seq"]) == (1, False)
    assert tuple(final["procrastinate_workers_id_seq"]) == (1, True)
    for name in set(original) - {"procrastinate_workers_id_seq"}:
        assert original[name] == final[name]
    for name in ("procrastinate_jobs_id_seq", "procrastinate_events_id_seq"):
        assert tuple(original[name]) == tuple(final[name]) == (1, False)
    assert not (w.SCAN_KEYS | w.PRODUCER_KEYS) & set(_metadata(before))
    assert set(_metadata(after)) - set(_metadata(before)) == w.SCAN_KEYS | w.PRODUCER_KEYS


def stop_environment(env):
    # Explicit original directory is the only stop selector. This unusable current
    # target must not become a new DB connection or override the frozen ticket.
    changed = env.copy()
    changed["LAICAI_DATABASE_URL"] = "postgresql+psycopg://unused@127.0.0.1:1/unused"
    changed["PGHOST"] = "127.0.0.1"
    return changed


def _timeout_diagnostic(body):
    assert body in (b"LOCAL_WORKER_CONTROL_UNCONFIRMED\n", b"LOCAL_WORKER_CONTROL_UNCONFIRMED\r\n")


def _progress(output, phase, stage):
    index = len(phase["progress"])
    assert STAGES[index] == stage
    name = f"scanner-progress-{index + 1:02d}.json"
    w.save(
        output,
        name,
        {"contract": CONTRACT, "stage": stage, "checked_at": w.now(), "phase": phase},
    )
    body = w.raw(output / name)
    phase["progress"].append(
        {"stage": stage, "file": name, "bytes": len(body), "sha256": w.sha(body)}
    )


def _complete_cycle1(owned, ready, worker, launcher, deadline):
    bound = min(deadline, time.monotonic() + 20)
    while time.monotonic() < bound:
        assert worker.exit_code() == launcher.exit_code() == 259
        snapshot = w.capture(owned.engine)
        try:
            generation(snapshot, ready, 1)
        except (AssertionError, KeyError):
            time.sleep(0.02)
        else:
            return {"checked_at": w.now(), "snapshot": snapshot}
    raise AssertionError("SCANNER_CYCLE1_NOT_COMPLETE")


def _query(value):
    # psycopg sends parameter placeholders as $1/$2; SQLAlchemy's source string
    # may instead be exposed with named placeholders. No prefix or broad match.
    assert value in (UPSERT, UPSERT.replace("%(key)s", "$1").replace("%(value)s", "$2"))


def _blocked(owned, ready, locker, worker, launcher, deadline):
    with owned.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while time.monotonic() < deadline:
            assert worker.exit_code() == launcher.exit_code() == 259
            candidates = list(
                connection.execute(
                    text(
                        "SELECT pid,client_port,query,query_start,clock_timestamp(),"
                        "pg_blocking_pids(pid),state,wait_event_type "
                        "FROM pg_stat_activity WHERE datname=current_database() "
                        "AND pid<>pg_backend_pid() AND :locker=ANY(pg_blocking_pids(pid))"
                    ),
                    {"locker": locker},
                )
            )
            ports = w.files._api_pg_ports(ready["worker"]["pid"])
            matches = [row for row in candidates if row[1] in ports]
            if matches:
                assert len(matches) == 1
                row = matches[0]
                _query(row[2])
                assert row[0] != ready["presence"]["backend_pid"]
                assert row[5:] == ([locker], "active", "Lock")
                assert timedelta(0) <= row[4] - row[3] < timedelta(seconds=1)
                return {
                    "checked_at": w.now(),
                    "backend_pid": row[0],
                    "client_port": row[1],
                    "worker_tcp_ports": sorted(ports),
                    "query": row[2],
                    "query_start": row[3].isoformat(),
                    "server_observed_at": row[4].isoformat(),
                    "blocker_pid": locker,
                    "blocking_pids": row[5],
                    "state": row[6],
                    "wait_event_type": row[7],
                }
            time.sleep(0.02)
    raise AssertionError("SCANNER_ORIGINAL_CYCLE2_NOT_BLOCKED")


def _retained(owned, ready, worker, launcher, deadline):
    while time.monotonic() < deadline:
        assert worker.exit_code() == launcher.exit_code() == 259
        with owned.engine.connect() as connection:
            workers = list(connection.scalars(text("SELECT id FROM procrastinate_workers")))
            pids = list(
                connection.scalars(
                    text(
                        "SELECT pid FROM pg_locks WHERE database=(SELECT oid FROM pg_database "
                        "WHERE datname=current_database()) AND locktype='advisory' "
                        "AND classid=:a AND objid=:b AND objsubid=2 "
                        "AND mode='ExclusiveLock' AND granted"
                    ),
                    {"a": LOCK_KEY[0], "b": LOCK_KEY[1]},
                )
            )
            live = list(
                connection.scalars(
                    text(
                        "SELECT pid FROM pg_stat_activity "
                        "WHERE datname=current_database() AND pid=:pid"
                    ),
                    {"pid": ready["presence"]["backend_pid"]},
                )
            )
        assert pids == live == [ready["presence"]["backend_pid"]]
        if workers == []:
            return {
                "checked_at": w.now(),
                "consumer_ids": workers,
                "presence_pids": pids,
                "backend_pids": live,
            }
        assert workers == [ready["consumer"]["worker_id"]]
        time.sleep(0.01)
    raise AssertionError("SCANNER_CONSUMER_NOT_UNREGISTERED")


def _release(lock, blocked):
    # The post-rollback PG clock is an upper bound on the actual release, in the
    # same clock domain as query_start. Never widen the production 3000ms limit.
    before = lock.scalar(text("SELECT clock_timestamp()"))
    lock.rollback()
    moment = lock.scalar(text("SELECT clock_timestamp()"))
    assert leaf.clock(blocked["query_start"]) < before <= moment
    assert moment - leaf.clock(blocked["query_start"]) < timedelta(seconds=3)
    return before.isoformat(), moment.isoformat()


def _sql_deadline(lock, blocked, deadline):
    moment = lock.scalar(text("SELECT clock_timestamp()"))
    remaining = (
        leaf.clock(blocked["query_start"]) + timedelta(seconds=2.5) - moment
    ).total_seconds()
    assert remaining > 0
    return min(deadline, time.monotonic() + remaining)


def _end(owned, output, phase, worker, launcher, deadline):
    assert worker.wait(min(deadline, time.monotonic() + 10)) == 0
    assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
    phase["native_exit"] = {
        "worker": worker.identity,
        "launcher": launcher.identity,
        "worker_exit_code": 0,
        "launcher_exit_code": 0,
        "witness": "independently_held_windows_native_handles",
        "checked_at": w.now(),
    }
    assert w.files.identity(owned.engine) == owned.identity
    w.presence(owned.engine, phase["ready"], present=False)
    folder, launch, digest = control._launch(phase["ready"]["control_directory"], indexed=False)
    original, ready_hash = control._ready(folder, launch, digest)
    assert original == phase["ready"]
    result, _ = control._result(folder, launch, digest, original, ready_hash)
    assert result["cleanup"] == control.CLEANUP
    copies = leaf._private(output / "scanner-controls", create=True)
    phase["controls"] = {}
    for name in w.CONTROL_FILES:
        body = w.raw(folder / name)
        phase["controls"][name] = {
            "original": str(folder / name),
            "copy": w.blob(copies, name, body),
        }
    phase["logs"] = {}
    for stream in ("stdout", "stderr"):
        path = w.ROOT / "artifacts" / f"worker-{original['launch_id']}.{stream}.log"
        phase["logs"][stream] = w.blob(output, f"scanner-worker.{stream}.log", w.raw(path))
    assert not Path(phase["index"]).exists()
    phase["database_after"] = w.capture(owned.engine)


def exercise(owned, output, deadline):
    """Only the root coordinator calls this with a fresh, guarded TEST lease."""
    assert owned.outcome_unconfirmed is True
    assert all(getattr(owned.settings, key) is False for key in GATES)
    assert w.files.identity(owned.engine) == owned.identity
    output = Path(output)
    leaf._private(output)
    before = w.capture(owned.engine)
    for name in w.OPERATIONAL[1:]:
        assert _rows(before, name) == []
    env = w.files.environment(owned.settings)
    phase, worker, launcher = w.start(owned, output, NAME, env, deadline)
    phase.update(contract=CONTRACT, identity=owned.identity, database_before=before, progress=[])
    lock = None
    try:
        _progress(output, phase, "started")
        phase["cycle1"] = _complete_cycle1(owned, phase["ready"], worker, launcher, deadline)
        _progress(output, phase, "cycle1-complete")
        lock = owned.engine.connect()
        lock.execute(text("LOCK TABLE public.platform_metadata IN SHARE MODE"))
        phase["lock"] = {
            "mode": "SHARE",
            "table": "public.platform_metadata",
            "backend_pid": lock.scalar(text("SELECT pg_backend_pid()")),
            "acquired_at": lock.scalar(text("SELECT clock_timestamp()")).isoformat(),
        }
        _progress(output, phase, "share-lock-held")
        phase["blocked"] = _blocked(
            owned, phase["ready"], phase["lock"]["backend_pid"], worker, launcher, deadline
        )
        _progress(output, phase, "cycle2-blocked")
        directory = Path(phase["ready"]["control_directory"])
        stop_env = stop_environment(env)
        sql_deadline = _sql_deadline(lock, phase["blocked"], deadline)
        first = w.child(
            output,
            "scanner-short-stop",
            w.stop_cli(directory, 0.25),
            stop_env,
            deadline=sql_deadline,
            seconds=5,
        )
        phase["children"].append(first)
        assert first["exit_code"] == 1 and first["stdout"]["bytes"] == 0
        _timeout_diagnostic(w.reopen(output, first["stderr"]))
        _progress(output, phase, "short-client-exited")
        # All work inside the blocked statement shares its unmodified 3s budget.
        observation = _retained(owned, phase["ready"], worker, launcher, sql_deadline)
        assert not (directory / "result.json").exists()
        assert not (directory / "completed.json").exists()
        original_stop = w.raw(directory / "STOP")
        observation.update(
            both_original_processes_alive=True,
            result_absent=True,
            completed_absent=True,
            stop_sha256=w.sha(original_stop),
            first_child_receipt_sha256=w.sha(w.raw(output / "scanner-short-stop.json")),
        )
        phase["timeout_observation"] = observation
        _progress(output, phase, "consumer-gone-presence-held")
        assert time.monotonic() + 0.3 < sql_deadline
        process, proof = w.child(
            output, "scanner-wait-stop", w.stop_cli(directory, 10), stop_env, deadline=sql_deadline
        )
        phase["second_started_at"] = proof["started_at"]
        _progress(output, phase, "second-client-started")
        time.sleep(0.3)
        assert process.poll() is None
        phase["release_requested_at"], phase["released_at"] = _release(lock, phase["blocked"])
        lock.close()
        lock = None
        _progress(output, phase, "share-lock-released")
        second = w.files.finish_child(output, process, proof, deadline=deadline, seconds=11)
        phase["children"].append(second)
        assert second["exit_code"] == 0 and second["stderr"]["bytes"] == 0
        assert w.raw(directory / "STOP") == original_stop
        assert (
            w.sha(w.raw(output / "scanner-short-stop.json"))
            == observation["first_child_receipt_sha256"]
        )
        _progress(output, phase, "second-client-exited")
        _end(owned, output, phase, worker, launcher, deadline)
        _progress(output, phase, "original-native-exited")
        phase["finished_at"] = w.now()
        validate(phase)
        w.save(output, "scanner.json", phase)
        revalidate(output, phase)
        return phase
    finally:
        failures = []
        if lock is not None:
            for close in (lock.rollback, lock.close):
                try:
                    close()
                except BaseException as error:
                    failures.append(error)
        worker.close()
        launcher.close()
        if failures:
            primary = sys.exception()
            raise BaseExceptionGroup(
                "Scanner owned lock cleanup unconfirmed", ([primary] if primary else []) + failures
            )


def validate(phase):
    assert set(phase) == {
        "contract",
        "name",
        "identity",
        "started_at",
        "finished_at",
        "ready",
        "children",
        "index",
        "database_before",
        "database_after",
        "cycle1",
        "lock",
        "blocked",
        "timeout_observation",
        "second_started_at",
        "release_requested_at",
        "released_at",
        "native_exit",
        "controls",
        "logs",
        "progress",
    }
    assert phase["contract"] == CONTRACT and phase["name"] == NAME
    ready = phase["ready"]
    assert ready["identity"]["research_only"] is True
    assert ready["identity"]["schema_revision"] == "0046_forward_simulation"
    assert ready["presence"]["database"] == phase["identity"]["database"]
    assert type(ready["consumer"]["worker_id"]) is int and ready["consumer"]["worker_id"] == 1
    assert ready["consumer"]["queues"] == ["platform", "research"]
    assert type(ready["consumer"]["concurrency"]) is int
    assert ready["consumer"]["concurrency"] == 1 and ready["consumer"]["wait"] is True
    before, after = phase["database_before"], phase["database_after"]
    boundaries(before, after)
    first, records1 = generation(phase["cycle1"]["snapshot"], ready, 1)
    final, records2 = generation(after, ready, 2)
    last1 = max(records1[key].finished_at for key in RETURNED)
    assert first.started_at <= last1 <= leaf.clock(phase["cycle1"]["checked_at"])
    # The unmodified 60s asyncio timer uses GetTickCount64; these stored UTC
    # readings use a different clock. Reuse the existing fixed two-tick Windows
    # observation bound. This is neither a shorter schedule nor an SLA.
    assert final.started_at - last1 >= CYCLE_LOWER_BOUND
    blocked = phase["blocked"]
    _query(blocked["query"])
    assert blocked["state"] == "active" and blocked["wait_event_type"] == "Lock"
    assert blocked["blocking_pids"] == [phase["lock"]["backend_pid"]] == [blocked["blocker_pid"]]
    assert blocked["backend_pid"] != ready["presence"]["backend_pid"]
    assert type(blocked["backend_pid"]) is int and blocked["backend_pid"] > 0
    assert (
        type(blocked["client_port"]) is int
        and blocked["client_port"] in blocked["worker_tcp_ports"]
    )
    assert all(type(port) is int and 0 < port <= 65535 for port in blocked["worker_tcp_ports"])
    assert phase["lock"]["mode"] == "SHARE" and phase["lock"]["table"] == "public.platform_metadata"
    query_start, released = leaf.clock(blocked["query_start"]), leaf.clock(phase["released_at"])
    release_before = leaf.clock(phase["release_requested_at"])
    pg_observed = leaf.clock(blocked["server_observed_at"])
    lock_acquired = leaf.clock(phase["lock"]["acquired_at"])
    assert timedelta(0) < released - query_start < timedelta(seconds=3)
    # These five timestamps are original PostgreSQL readings: keep their order
    # and the complete <3s SQL window exact, without quantization grace.
    pg_clocks = [lock_acquired, query_start, pg_observed, release_before, released]
    assert pg_clocks == sorted(pg_clocks) and query_start < release_before
    # Cross-clock causal pairs: Worker profile -> PG blocked statement; PG
    # rollback-before -> Worker producer. Producer's own UTC order stays exact.
    _cross_clock_order(final.started_at, query_start)
    for key in RETURNED:
        _cross_clock_order(release_before, records2[key].started_at)
    observation = phase["timeout_observation"]
    assert observation["consumer_ids"] == []
    assert (
        observation["presence_pids"]
        == observation["backend_pids"]
        == [ready["presence"]["backend_pid"]]
    )
    assert all(
        observation[key] is True
        for key in ("both_original_processes_alive", "result_absent", "completed_absent")
    )
    children = phase["children"]
    assert [(item["name"], item["exit_code"]) for item in children] == [
        ("scanner-start", 0),
        ("scanner-short-stop", 1),
        ("scanner-wait-stop", 0),
    ]
    assert all(item["exit_confirmed"] is True for item in children)
    for item in children:
        assert set(item) == {
            "contract",
            "name",
            "arguments",
            "started_at",
            "finished_at",
            "exit_code",
            "exit_confirmed",
            "pid",
            "process_identity",
            "stdout",
            "stderr",
        }
        assert item["contract"] == "local-worker-control-original-child/v1"
        assert type(item["exit_code"]) is int
        identity = item["process_identity"]
        assert set(identity) == {"pid", "created_at_ticks", "witness"}
        assert type(item["pid"]) is int and item["pid"] > 0 and identity["pid"] == item["pid"]
        ticks = identity["created_at_ticks"]
        assert type(ticks) is str and re.fullmatch(r"[1-9][0-9]{0,19}", ticks)
        assert int(ticks) <= 2**64 - 1
        assert identity["witness"] == "original_windows_process_handle"
        assert leaf.clock(item["started_at"]) <= leaf.clock(item["finished_at"])
    assert (
        len({(item["pid"], item["process_identity"]["created_at_ticks"]) for item in children}) == 3
    )
    assert children[0]["arguments"][1:] == [
        "-NoProfile",
        "-File",
        str(w.ROOT / "scripts/start-worker.ps1"),
    ]
    for item, timeout in zip(children[1:], (0.25, 10), strict=True):
        assert item["arguments"] == w.stop_cli(ready["control_directory"], timeout)
    assert phase["second_started_at"] == children[2]["started_at"]
    clocks = [
        phase["started_at"],
        children[0]["finished_at"],
        phase["cycle1"]["checked_at"],
        blocked["checked_at"],
        children[1]["started_at"],
        children[1]["finished_at"],
        observation["checked_at"],
        children[2]["started_at"],
        children[2]["finished_at"],
        phase["native_exit"]["checked_at"],
        phase["finished_at"],
    ]
    moments = [leaf.clock(value) for value in clocks]
    # Every item above is a Python UTC observation; do not loosen their order.
    assert moments == sorted(moments)
    # The remaining cross-clock edges are parent cycle1 -> PG lock acquisition,
    # PG blocked observation -> parent receipt, parent second-client launch ->
    # PG rollback-before, and PG rollback-after -> parent second-client finish.
    _cross_clock_order(leaf.clock(phase["cycle1"]["checked_at"]), lock_acquired)
    _cross_clock_order(pg_observed, leaf.clock(blocked["checked_at"]))
    _cross_clock_order(leaf.clock(children[2]["started_at"]), release_before)
    _cross_clock_order(released, leaf.clock(children[2]["finished_at"]))
    assert all(
        records2[key].finished_at <= leaf.clock(children[2]["finished_at"]) for key in RETURNED
    )
    assert all(records2[key].finished_at <= moments[-2] for key in RETURNED)
    native = phase["native_exit"]
    assert native["worker"] == ready["worker"] and native["launcher"] == ready["launcher"]
    assert type(native["worker_exit_code"]) is type(native["launcher_exit_code"]) is int
    assert native["worker_exit_code"] == native["launcher_exit_code"] == 0
    assert native["witness"] == "independently_held_windows_native_handles"
    assert [item["stage"] for item in phase["progress"]] == list(STAGES)


def _logs(output, phase):
    assert set(phase["logs"]) == {"stdout", "stderr"}
    assert w.reopen(output, phase["logs"]["stdout"]) == b""
    events = []
    for line in w.reopen(output, phase["logs"]["stderr"]).splitlines():
        item = _evidence_json(line)
        assert set(item) == {"time", "level", "event"}
        leaf.clock(item["time"])
        assert item["level"] in {"DEBUG", "INFO", "WARNING"}
        assert item["event"] in {"worker_started", "worker_stopped", "process_diagnostic"}
        if item["event"] != "process_diagnostic":
            assert item["level"] == "INFO"
            events.append(item["event"])
    assert events == ["worker_started", "worker_stopped"]


def revalidate(output, phase):
    """Reopen saved originals only; never issue SQL, inspect new PIDs or stop."""
    output = Path(output)
    assert w.read(output / "scanner.json") == phase
    _reopen_phase(output, phase)


def _reopen_phase(output, phase):
    """Private raw-file audit; this does not supply a missing scanner.json seal."""
    output = Path(output)
    validate(phase)
    assert w.read(output / "scanner-ready-original.json") == phase["ready"]
    for item in phase["children"]:
        assert item["contract"] == "local-worker-control-original-child/v1"
        assert w.read(output / (item["name"] + ".json")) == item
        w.reopen(output, item["stdout"])
        w.reopen(output, item["stderr"])
    first, second = phase["children"][1:]
    assert w.reopen(output, first["stdout"]) == b""
    _timeout_diagnostic(w.reopen(output, first["stderr"]))
    assert second["stderr"]["bytes"] == 0
    observation = phase["timeout_observation"]
    assert (
        w.sha(w.raw(output / "scanner-short-stop.json"))
        == observation["first_child_receipt_sha256"]
    )
    folder, launch, digest = control._launch(phase["ready"]["control_directory"], indexed=False)
    original, ready_hash = control._ready(folder, launch, digest)
    assert original == phase["ready"]
    result, result_hash = control._result(folder, launch, digest, original, ready_hash)
    assert result["cleanup"] == control.CLEANUP
    assert result["stop_sha256"] == observation["stop_sha256"]
    # A post-rollback PG observation can occur after Worker settlement. The
    # causal lower bound is the original pre-rollback PG reading, not that upper
    # observation; apply only the same fixed PG/Python clock quantization.
    _cross_clock_order(
        leaf.clock(phase["release_requested_at"]), leaf.clock(result["consumer_returned_at"])
    )
    assert leaf.clock(result["recorded_at"]) <= leaf.clock(second["finished_at"])
    assert leaf.clock(result["recorded_at"]) <= leaf.clock(phase["native_exit"]["checked_at"])
    completion, _ = leaf._read(folder / "completed.json")
    assert completion == control._completion(folder, launch, result_hash)
    assert leaf.decode(w.reopen(output, second["stdout"])) == completion
    assert not Path(phase["index"]).exists()
    assert set(phase["controls"]) == set(w.CONTROL_FILES)
    for name, evidence in phase["controls"].items():
        assert set(evidence) == {"original", "copy"} and Path(evidence["original"]) == folder / name
        body = w.reopen(output / "scanner-controls", evidence["copy"])
        assert body == w.raw(folder / name)
    _logs(output, phase)
    for index, item in enumerate(phase["progress"], 1):
        assert set(item) == {"stage", "file", "bytes", "sha256"}
        assert item["file"] == f"scanner-progress-{index:02d}.json"
        body = w.reopen(output, {key: item[key] for key in ("file", "bytes", "sha256")})
        progress = _evidence_json(body)
        assert set(progress) == {"contract", "stage", "checked_at", "phase"}
        assert progress["contract"] == CONTRACT and progress["stage"] == item["stage"]
        assert (
            leaf.clock(phase["started_at"])
            <= leaf.clock(progress["checked_at"])
            <= leaf.clock(phase["finished_at"])
        )
        assert progress["phase"]["ready"] == phase["ready"]
        assert progress["phase"]["progress"] == phase["progress"][: index - 1]
