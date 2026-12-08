"""Finite normal scanner/monitor drain; imports allocate no service or database."""

import hashlib
import json
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import current_api_monitor_checks as monitor_checks
import current_api_monitor_fixture as source_fixture
import local_api_control_live_pg as files
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_release_results_pg import GATES, fingerprint

from laicai.platform import local_control as control
from laicai.platform.incident_contract import binding_id
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_source_delivery import _binding

ROOT, PYTHON = files.ROOT, files.PYTHON
CONTRACT = "local-active-drain-normal-process/v1"
FLAG = "LAICAI_LOCAL_ACTIVE_DRAIN_ACCEPTANCE"
PORT = 8052
CLAIMS = (
    "normal_worker_scanner_drained",
    "normal_active_monitor_drained",
    "original_client_timeouts_preserved",
    "original_business_facts_unchanged",
)
TABLE = "platform_task_source_deliveries"
MONITOR_TABLES = {TABLE, "platform_incidents", "platform_incident_events"}
CONTROL_FILES = ("launch.json", "ready.json", "STOP", "result.json", "completed.json")
EXPECTED_CLOCKS = {
    "monotonic": {"implementation": "GetTickCount64()", "resolution_nanoseconds": 15_625_000},
    "time": {"implementation": "GetSystemTimeAsFileTime()", "resolution_nanoseconds": 15_625_000},
    "perf_counter": {"implementation": "QueryPerformanceCounter()", "resolution_nanoseconds": 100},
}
QUANTIZATION = monitor_checks.CYCLE_QUANTIZATION_MICROSECONDS
now, read, raw, save, sha = files.now, files.read, files.raw, files.save, files.sha


def clock_observation():
    values = {
        name: {
            "implementation": time.get_clock_info(name).implementation,
            "resolution_nanoseconds": round(time.get_clock_info(name).resolution * 1_000_000_000),
        }
        for name in EXPECTED_CLOCKS
    }
    assert values == EXPECTED_CLOCKS
    return values


def cross_clock_after(before, after):
    # The original Windows/Python observer allowance; never a scheduling,
    # statement-timeout or freshness change. Root records the actual clocks.
    delta = datetime.fromisoformat(after) - datetime.fromisoformat(before)
    assert delta >= timedelta(microseconds=-QUANTIZATION)


def capture(engine):
    with engine.connect() as connection:
        assert connection.scalar(text("SHOW TimeZone")) == "UTC"
    state = {"fingerprint": fingerprint(engine), "tables": {}}
    tables = set(state["fingerprint"]) - {"triggers", "sequence_definition", "sequence_state"}
    assert len(tables) == 69
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            for table in sorted(tables):
                assert re.fullmatch(r"[a-z_][a-z0-9_]*", table)
                rows = sorted(
                    connection.scalars(text(f'SELECT to_jsonb(t)::text FROM public."{table}" t'))
                )
                state["tables"][table] = rows
    state = json.loads(json.dumps(state, ensure_ascii=True, allow_nan=False))
    bind_tables(state)
    return state


def bind_tables(snapshot):
    fp, tables = snapshot["fingerprint"], snapshot["tables"]
    assert set(fp) == set(tables) | {"triggers", "sequence_definition", "sequence_state"}
    assert len(fp) == 72 and len(tables) == 69
    for table, rows in tables.items():
        assert type(rows) is list and all(type(row) is str for row in rows)
        assert rows == sorted(rows)
        assert (
            hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest() == fp[table]
        )


def monitor_boundaries(before, after):
    bind_tables(before)
    bind_tables(after)
    a, b = before["fingerprint"], after["fingerprint"]
    for key in set(before["tables"]) - MONITOR_TABLES:
        assert a[key] == b[key]
    assert a["triggers"] == b["triggers"]
    assert [row[:-1] for row in a["sequence_definition"]] == [
        row[:-1] for row in b["sequence_definition"]
    ]
    sa, sb = dict(a["sequence_state"]), dict(b["sequence_state"])
    assert len(sa) == len(sb) == 13 and set(sa) == set(sb)
    for key in sa:
        if key != "platform_incident_events_sequence_seq":
            assert sa[key] == sb[key]
    for table in MONITOR_TABLES:
        assert set(before["tables"][table]) <= set(after["tables"][table])
    old = [json.loads(row) for row in before["tables"]["platform_incident_events"]]
    new = [json.loads(row) for row in after["tables"]["platform_incident_events"]]
    added = len(new) - len(old)
    sequence = "platform_incident_events_sequence_seq"
    original, current = sa[sequence], sb[sequence]
    if not new:
        assert old == [] and current == original
        return
    assert current[0] == original[0] + added if original[1] else current[0] == added
    assert current[1] is True
    assert max(row["sequence"] for row in new) == current[0]


def source_creation_boundaries(before, after):
    bind_tables(before)
    bind_tables(after)
    a, b = before["fingerprint"], after["fingerprint"]
    for table in set(before["tables"]) - {"research_runs", "platform_task_source_events"}:
        assert a[table] == b[table]
    assert (
        before["tables"]["research_runs"] == before["tables"]["platform_task_source_events"] == []
    )
    assert (
        len(after["tables"]["research_runs"])
        == len(after["tables"]["platform_task_source_events"])
        == 1
    )
    assert a["triggers"] == b["triggers"]
    assert [row[:-1] for row in a["sequence_definition"]] == [
        row[:-1] for row in b["sequence_definition"]
    ]
    sa, sb = dict(a["sequence_state"]), dict(b["sequence_state"])
    for name in sa:
        if name == "platform_task_source_events_id_seq":
            assert tuple(sa[name]) == (1, False) and tuple(sb[name]) == (1, True)
        else:
            assert sa[name] == sb[name]


def pending(engine, incident_id, source_id):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            return {
                "checked_at": now(),
                "receipt_count": connection.scalar(
                    text(
                        "SELECT count(*) FROM platform_task_source_deliveries "
                        "WHERE source_event_id=:id"
                    ),
                    {"id": source_id},
                ),
                "incident_count": connection.scalar(
                    text("SELECT count(*) FROM platform_incidents WHERE id=:id"),
                    {"id": incident_id},
                ),
                "event_count": connection.scalar(
                    text("SELECT count(*) FROM platform_incident_events WHERE incident_id=:id"),
                    {"id": incident_id},
                ),
            }


def blocked(owned, server_pid, blocker_pid, deadline):
    with owned.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        relation = connection.scalar(
            text("SELECT 'public.platform_task_source_deliveries'::regclass::oid")
        )
        while time.monotonic() < deadline:
            candidates = list(
                connection.execute(
                    text(
                        "SELECT a.pid,a.client_port,a.query,a.query_start,pg_blocking_pids(a.pid) "
                        "FROM pg_stat_activity a WHERE a.datname=current_database() "
                        "AND a.state='active' "
                        "AND a.wait_event_type='Lock' AND :blocker=ANY(pg_blocking_pids(a.pid))"
                    ),
                    {"blocker": blocker_pid},
                )
            )
            ports = files._api_pg_ports(server_pid)
            matches = [
                row
                for row in candidates
                if row[1] in ports
                and row[2].startswith("INSERT INTO platform_task_source_deliveries")
            ]
            if len(matches) == 1:
                row = matches[0]
                locks = list(
                    connection.execute(
                        text(
                            "SELECT pid,mode,granted FROM pg_locks WHERE database=:db "
                            "AND relation=:relation AND pid=ANY(:pids) ORDER BY pid,mode"
                        ),
                        {
                            "db": owned.identity["oid"],
                            "relation": relation,
                            "pids": [row[0], blocker_pid],
                        },
                    )
                )
                assert (row[0], "RowExclusiveLock", False) in locks
                assert (blocker_pid, "ShareLock", True) in locks
                return {
                    "checked_at": now(),
                    "backend_pid": row[0],
                    "client_port": row[1],
                    "query": row[2],
                    "query_start": row[3].isoformat(),
                    "blocker_pid": blocker_pid,
                    "blocking_pids": row[4],
                    "database_oid": owned.identity["oid"],
                    "relation_oid": relation,
                    "relation_locks": [list(value) for value in locks],
                }
            time.sleep(0.05)
    raise AssertionError("MONITOR_RECEIPT_INSERT_NOT_BLOCKED")


def acquire_native(ready):
    server = control.NativeProcess(ready["server"]["pid"])
    try:
        launcher = control.NativeProcess(ready["launcher"]["pid"])
    except BaseException:
        server.close()
        raise
    try:
        assert server.identity == ready["server"] and launcher.identity == ready["launcher"]
        assert server.exit_code() == launcher.exit_code() == 259
        return server, launcher
    except BaseException:
        server.close()
        launcher.close()
        raise


def finish_controls(output, phase, server, launcher, deadline):
    assert server.wait(min(deadline, time.monotonic() + 10)) == 0
    assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
    phase["native_exit"] = {
        "server": server.identity,
        "launcher": launcher.identity,
        "server_exit_code": 0,
        "launcher_exit_code": 0,
        "checked_at": now(),
        "witness": "independent_original_native_handles",
    }
    assert not control._listeners(PORT)
    folder, launch, digest = control._launch(phase["ready"]["control_directory"], indexed=False)
    ready, ready_hash = control._ready(folder, launch, digest)
    result, result_hash = control._result(folder, launch, digest, ready, ready_hash)
    completed, _ = control._read(folder / "completed.json")
    assert completed == control._completed(folder, launch, result_hash, 0, 0)
    assert not control._index(PORT).exists()
    phase["result"] = result
    phase["controls"] = {}
    for name in CONTROL_FILES:
        body = raw(folder / name)
        phase["controls"][name] = {
            "file": str(folder / name),
            "bytes": len(body),
            "sha256": sha(body),
        }
    phase["logs"] = {
        key: files.blob(
            output, f"monitor-api-{key}.log", raw(ROOT / "artifacts" / f"backend-{PORT}.{key}.log")
        )
        for key in ("stdout", "stderr")
    }


def exercise_monitor(owned, output, deadline):
    token = uuid4().hex
    with Session(owned.engine) as session, session.begin():
        descriptor = source_fixture.prepare(session, token=token, now=datetime.now(UTC))
    env = files.environment(owned.settings)
    env["LAICAI_INCIDENT_MONITOR_ENABLED"] = "true"
    before_start = capture(owned.engine)
    phase, server, launcher = files._normal_start(
        owned, output, "monitor", env, deadline, port=PORT
    )
    lock = None
    try:
        phase["descriptor"] = descriptor
        phase["before_start"] = before_start
        phase["monitor_reads"] = []
        bound = min(deadline, time.monotonic() + 10)
        while time.monotonic() < bound:
            body, original_http = files.http(
                output,
                f"monitor-first-{len(phase['monitor_reads'])}",
                "/api/v1/system/incident-monitor?scope=fixture",
                port=PORT,
            )
            phase["monitor_reads"].append(original_http)
            value = IncidentMonitorStatus.model_validate(body)
            if value.last_commit is not None and value.attempt is not None:
                phase["first_status"] = monitor_checks.first_cycle(
                    body, api_started_at=phase["started_at"]
                )
                phase["first_http_index"] = len(phase["monitor_reads"]) - 1
                break
            time.sleep(0.05)
        assert "first_status" in phase
        phase["first_snapshot"] = capture(owned.engine)
        monitor_boundaries(before_start, phase["first_snapshot"])
        phase["creation"] = source_fixture.create_blocked(
            owned.engine, descriptor, first_confirmed_at=original_http["finished_at"]
        )
        phase["before"] = capture(owned.engine)
        source_creation_boundaries(phase["first_snapshot"], phase["before"])
        source = validate_source_event(phase["creation"]["source"])
        incident_id = binding_id(_binding(source))
        phase["absent_before_lock"] = pending(owned.engine, incident_id, source.id)
        lock = owned.engine.connect()
        lock.execute(text("LOCK TABLE platform_task_source_deliveries IN SHARE MODE"))
        blocker_pid = lock.scalar(text("SELECT pg_backend_pid()"))
        save(
            output,
            "monitor-progress-waiting-cycle2.json",
            {
                "first_status": phase["first_status"],
                "creation": phase["creation"],
                "blocker_pid": blocker_pid,
                "checked_at": now(),
            },
        )
        phase["blocked"] = blocked(
            owned, server.identity["pid"], blocker_pid, min(deadline, time.monotonic() + 70)
        )
        body, actual_http = files.http(
            output, "monitor-running", "/api/v1/system/incident-monitor?scope=fixture", port=PORT
        )
        phase["monitor_reads"].append(actual_http)
        phase["running_status"] = body
        value = IncidentMonitorStatus.model_validate(body)
        assert (
            value.state == "running" and value.attempt.cycle == 2 and value.last_commit.cycle == 1
        )
        phase["absent_while_blocked"] = pending(owned.engine, incident_id, source.id)
        first = files.command(
            output,
            "monitor-short-stop",
            files.cli(0.25, port=PORT),
            env,
            deadline=deadline,
            seconds=5,
        )
        phase["children"].append(first)
        assert first["exit_code"] == 1 and first["stdout"]["bytes"] == 0
        files.timeout_diagnostic(files.reopen(output, first["stderr"]))
        folder = Path(phase["ready"]["control_directory"])
        original_stop = raw(folder / "STOP")
        assert server.exit_code() == launcher.exit_code() == 259
        assert not (folder / "result.json").exists() and not (folder / "completed.json").exists()
        phase["timeout_observation"] = {
            "checked_at": now(),
            "both_original_alive": True,
            "result_and_completion_absent": True,
            "stop_sha256": sha(original_stop),
            "first_child_sha256": sha(raw(output / "monitor-short-stop.json")),
            "pending": pending(owned.engine, incident_id, source.id),
        }
        process, proof = files.spawn(
            output, "monitor-wait-stop", files.cli(10, port=PORT), env, deadline=deadline
        )
        time.sleep(0.3)
        assert process.poll() is None
        phase["release_requested_at"] = lock.scalar(text("SELECT clock_timestamp()")).isoformat()
        assert (
            0
            <= (
                datetime.fromisoformat(phase["release_requested_at"])
                - datetime.fromisoformat(phase["blocked"]["query_start"])
            ).total_seconds()
            < 10
        )
        lock.rollback()
        phase["released_at"] = lock.scalar(text("SELECT clock_timestamp()")).isoformat()
        assert (
            datetime.fromisoformat(phase["released_at"])
            - datetime.fromisoformat(phase["blocked"]["query_start"])
        ).total_seconds() < 10
        lock.close()
        lock = None
        second = files.finish_child(output, process, proof, deadline=deadline, seconds=11)
        phase["children"].append(second)
        assert second["exit_code"] == 0
        assert raw(folder / "STOP") == original_stop
        finish_controls(output, phase, server, launcher, deadline)
        phase["after"] = capture(owned.engine)
        phase["finished_at"] = now()
        monitor_boundaries(phase["before"], phase["after"])
        phase["delivery_proof"] = validate_monitor(phase)
        save(output, "monitor.json", phase)
        return phase
    finally:
        primary = sys.exception()
        failures = []
        if lock is not None:
            for close in (lock.rollback, lock.close):
                try:
                    close()
                except BaseException as error:
                    failures.append(error)
        server.close()
        launcher.close()
        if failures:
            raise BaseExceptionGroup(
                "Monitor and owned lock cleanup", ([primary] if primary else []) + failures
            )


def validate_monitor(phase):
    from local_monitor_drain_oracle import validate_delivery

    assert [(item["name"], item["exit_code"]) for item in phase["children"]] == [
        ("monitor-start", 0),
        ("monitor-short-stop", 1),
        ("monitor-wait-stop", 0),
    ]
    assert phase["children"][0]["arguments"] == files.ps("start-backend.ps1", port=PORT)
    assert phase["children"][1]["arguments"] == files.cli(0.25, port=PORT)
    assert phase["children"][2]["arguments"] == files.cli(10, port=PORT)
    assert all(item["exit_confirmed"] is True for item in phase["children"])
    original, short, subsequent = phase["children"]
    assert phase["ready"]["launcher"]["parent_pid"] == original["pid"]
    assert (
        int(original["process_identity"]["created_at_ticks"])
        <= phase["ready"]["launcher"]["created_at_ticks"]
        <= phase["ready"]["server"]["created_at_ticks"]
    )
    assert (
        datetime.fromisoformat(original["started_at"])
        <= datetime.fromisoformat(phase["ready"]["runtime"]["started_at"])
        <= datetime.fromisoformat(original["finished_at"])
    )
    clocks = [
        phase["started_at"],
        original["finished_at"],
        phase["creation"]["commit_confirmed_at"],
        phase["blocked"]["checked_at"],
        short["started_at"],
        short["finished_at"],
        phase["timeout_observation"]["checked_at"],
        subsequent["started_at"],
        phase["result"]["serve_returned_at"],
        subsequent["finished_at"],
        phase["finished_at"],
    ]
    moments = [datetime.fromisoformat(value) for value in clocks]
    assert moments == sorted(moments)
    pg_clocks = [
        phase["blocked"]["query_start"],
        phase["release_requested_at"],
        phase["released_at"],
    ]
    pg_moments = [datetime.fromisoformat(value) for value in pg_clocks]
    assert pg_moments == sorted(pg_moments)
    for before, after in (
        (phase["creation"]["commit_confirmed_at"], phase["blocked"]["query_start"]),
        (phase["blocked"]["query_start"], phase["blocked"]["checked_at"]),
        (subsequent["started_at"], phase["release_requested_at"]),
        (phase["release_requested_at"], phase["result"]["serve_returned_at"]),
        (phase["released_at"], subsequent["finished_at"]),
    ):
        cross_clock_after(before, after)
    native = phase["native_exit"]
    assert native["server"] == phase["ready"]["server"]
    assert native["launcher"] == phase["ready"]["launcher"]
    assert native["server_exit_code"] == native["launcher_exit_code"] == 0
    for key in ("absent_before_lock", "absent_while_blocked"):
        assert all(
            phase[key][field] == 0 for field in ("receipt_count", "incident_count", "event_count")
        )
    observed = phase["timeout_observation"]
    assert (
        observed["both_original_alive"] is True and observed["result_and_completion_absent"] is True
    )
    assert all(
        observed["pending"][field] == 0
        for field in ("receipt_count", "incident_count", "event_count")
    )
    block = phase["blocked"]
    assert block["query"].startswith("INSERT INTO platform_task_source_deliveries")
    assert block["blocking_pids"] == [block["blocker_pid"]]
    assert [block["backend_pid"], "RowExclusiveLock", False] in block["relation_locks"]
    assert [block["blocker_pid"], "ShareLock", True] in block["relation_locks"]
    assert (
        0
        <= (
            datetime.fromisoformat(phase["released_at"])
            - datetime.fromisoformat(block["query_start"])
        ).total_seconds()
        < 10
    )
    monitor_boundaries(phase["before"], phase["after"])
    monitor_boundaries(phase["before_start"], phase["first_snapshot"])
    source_creation_boundaries(phase["first_snapshot"], phase["before"])
    return validate_delivery(
        phase["after"],
        phase["creation"],
        phase["first_status"],
        phase["running_status"],
        phase["released_at"],
        phase["finished_at"],
    )


def exercise(owned, output, receipt, deadline):
    from local_scanner_drain_pg import exercise as scanner_exercise

    assert all(getattr(owned.settings, key) is False for key in GATES)
    assert files.identity(owned.engine) == owned.identity
    assert not control._listeners(PORT)
    receipt.update(
        identity=owned.identity,
        schema_revision="0046_forward_simulation",
        api_port=PORT,
        clock_observation=clock_observation(),
        scope={
            "normal_worker": True,
            "normal_api": True,
            "browser": False,
            "source_gates": False,
            "financial_tasks": False,
        },
    )
    receipt["scanner"] = scanner_exercise(owned, output, deadline)
    receipt["monitor"] = exercise_monitor(owned, output, deadline)
    assert files.identity(owned.engine) == owned.identity


def validate_http(original, body, ready):
    assert set(original) == {
        "url",
        "method",
        "started_at",
        "finished_at",
        "headers",
        "status",
        "body",
    }
    origin = f"http://127.0.0.1:{PORT}"
    paths = {
        origin + suffix
        for suffix in (
            "/api/v1/runtime",
            "/api/v1/ready",
            "/api/v1/watchlist",
            "/api/v1/system/incident-monitor?scope=fixture",
        )
    }
    assert original["url"] in paths and original["method"] == "GET" and original["status"] == 200
    assert type(original["headers"]) is list and all(
        type(pair) is list and len(pair) == 2 and all(type(value) is str for value in pair)
        for pair in original["headers"]
    )
    headers = {key.lower(): value for key, value in original["headers"]}
    assert len(headers) == len(original["headers"])
    assert headers["content-type"].split(";")[0] == "application/json"
    if not original["url"].endswith("/ready"):
        assert headers["cache-control"] == "no-store"
    value = control.decode(body)
    if original["url"].endswith("/runtime"):
        assert value == ready["runtime"]
    elif original["url"].endswith("/watchlist"):
        assert value == {"items": [], "total": 0}
    elif original["url"].endswith("/ready"):
        assert value["database"]["status"] == "ready"
    else:
        IncidentMonitorStatus.model_validate(value)
    assert control.clock(original["started_at"]) <= control.clock(original["finished_at"])
    return value


def revalidate(output, *, receipt_name="receipt.json"):
    from local_scanner_drain_pg import revalidate as scanner_revalidate

    output = Path(output)
    value = read(output / receipt_name)
    assert value["contract"] == CONTRACT and value["status"] == "passed"
    assert type(value["api_port"]) is int and value["api_port"] == PORT
    assert value["clock_observation"] == EXPECTED_CLOCKS
    scanner_revalidate(output, value["scanner"])
    phase = value["monitor"]
    assert read(output / "monitor.json") == phase
    assert validate_monitor(phase) == phase["delivery_proof"]
    for child in phase["children"]:
        assert child["exit_confirmed"] is True
        assert read(output / (child["name"] + ".json")) == child
        files.reopen(output, child["stdout"])
        files.reopen(output, child["stderr"])
    first, second = phase["children"][1:]
    files.timeout_diagnostic(files.reopen(output, first["stderr"]))
    assert first["stdout"]["bytes"] == second["stderr"]["bytes"] == 0
    assert (
        sha(raw(output / "monitor-short-stop.json"))
        == phase["timeout_observation"]["first_child_sha256"]
    )
    folder, launch, digest = control._launch(phase["ready"]["control_directory"], indexed=False)
    ready, ready_hash = control._ready(folder, launch, digest)
    result, result_hash = control._result(folder, launch, digest, ready, ready_hash)
    assert ready == phase["ready"] and result == phase["result"]
    assert json.loads(files.reopen(output, second["stdout"])) == control._completed(
        folder, launch, result_hash, 0, 0
    )
    assert set(phase["controls"]) == set(CONTROL_FILES)
    for name, entry in phase["controls"].items():
        body = raw(folder / name)
        assert entry == {"file": str(folder / name), "bytes": len(body), "sha256": sha(body)}
    assert phase["controls"]["STOP"]["sha256"] == phase["timeout_observation"]["stop_sha256"]
    first_index = phase["first_http_index"]
    assert type(first_index) is int and 0 <= first_index < len(phase["monitor_reads"]) - 1
    first_body = files.reopen(output, phase["monitor_reads"][first_index]["body"])
    assert (
        IncidentMonitorStatus.model_validate(control.decode(first_body)).model_dump(mode="json")
        == phase["first_status"]
    )
    assert (
        control.decode(files.reopen(output, phase["monitor_reads"][-1]["body"]))
        == phase["running_status"]
    )
    assert datetime.fromisoformat(
        phase["creation"]["first_confirmed_at"]
    ) == datetime.fromisoformat(phase["monitor_reads"][first_index]["finished_at"])
    for original in phase["http"] + phase["monitor_reads"]:
        assert read(output / (Path(original["body"]["file"]).stem + ".json")) == original
        body = files.reopen(output, original["body"])
        validate_http(original, body, phase["ready"])
    assert [row["url"] for row in phase["http"]] == [
        f"http://127.0.0.1:{PORT}{path}"
        for path in ("/api/v1/runtime", "/api/v1/ready", "/api/v1/watchlist")
    ]
    for entry in phase["logs"].values():
        files.reopen(output, entry)
    assert files.reopen(output, phase["logs"]["stdout"]) == b""
    logs = [
        control.decode(line) for line in files.reopen(output, phase["logs"]["stderr"]).splitlines()
    ]
    assert sum(row["event"] == "server_started" for row in logs) == 1
    assert sum(row["event"] == "server_stopped" for row in logs) == 1
    assert not any(row["event"] == "server_failed" for row in logs)
    return value["identity"]
