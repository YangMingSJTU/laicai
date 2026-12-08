"""Finite normal Windows Worker acceptance; imports start no resources."""

import json
import shutil
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

import local_api_control_live_pg as files
from sqlalchemy import text
from test_release_results_pg import GATES, fingerprint

from laicai.platform import local_control as leaf
from laicai.platform import worker_control as control
from laicai.platform.runtime_identity import database_target_fingerprint
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    metadata_key,
)
from laicai.platform.tasks import create_task_app
from laicai.platform.worker_presence import LOCK_KEY

ROOT, PYTHON = files.ROOT, files.PYTHON
CONTRACT = "local-worker-control-normal-process/v1"
FLAG = "LAICAI_LOCAL_WORKER_CONTROL_ACCEPTANCE"
CLAIMS = (
    "normal_worker_stop_and_native_exit_verified",
    "original_health_job_completed_once",
    "restart_preserves_original_job",
    "original_client_timeout_preserved",
)
SCENARIOS = ("idle", "job-drain", "restart")
OPERATIONAL = (
    "platform_metadata",
    "worker_checks",
    "procrastinate_jobs",
    "procrastinate_events",
    "procrastinate_workers",
)
SCAN_KEYS = {PROFILE_KEY, *(metadata_key(key) for key in COVERAGE)}
EMPTY_CURSOR_VALUES = {
    "registered_observation_cursor.real": "",
    "prediction:issuance_cursor": "[]",
    "prediction:maturity_cursor": "[]",
}
PRODUCER_KEYS = {*EMPTY_CURSOR_VALUES, "registered_observation_scan.real"}
CONTROL_FILES = ("launch.json", "ready.json", "STOP", "result.json", "completed.json")
now, save, read, raw, blob, reopen, sha = (
    files.now,
    files.save,
    files.read,
    files.raw,
    files.blob,
    files.reopen,
    files.sha,
)


def child(directory, name, arguments, env, *, deadline, seconds=None):
    process, proof = files.spawn(directory, name, arguments, env, deadline=deadline)
    proof["contract"] = "local-worker-control-original-child/v1"
    if seconds is None:
        return process, proof
    return files.finish_child(directory, process, proof, deadline=deadline, seconds=seconds)


def ps(script, *arguments):
    executable = shutil.which("pwsh")
    assert executable is not None
    return [executable, "-NoProfile", "-File", str(ROOT / "scripts" / script), *arguments]


def stop_cli(directory, seconds):
    return [
        str(PYTHON),
        "-m",
        "laicai.worker_control",
        "stop",
        "--control-directory",
        str(directory),
        "--timeout-seconds",
        str(seconds),
    ]


def capture(engine):
    result = {"fingerprint": fingerprint(engine), "operational": {}}
    with engine.connect() as connection:
        for table in OPERATIONAL:
            # Retain each original PG JSON string. Decode copies only for checks.
            result["operational"][table] = sorted(
                connection.scalars(text(f'SELECT to_jsonb(t)::text FROM public."{table}" t'))
            )
    # PG snapshot tuples and reopened JSON arrays represent the same original
    # values. Seal one JSON-native representation before comparing or saving.
    return json.loads(json.dumps(result, allow_nan=False, ensure_ascii=True))


def rows(snapshot, name):
    return [json.loads(value) for value in snapshot["operational"][name]]


def metadata(snapshot):
    items = rows(snapshot, "platform_metadata")
    result = {item["key"]: item["value"] for item in items}
    assert len(result) == len(items)
    return result


def scan_generation(snapshot, ready):
    values = metadata(snapshot)
    assert SCAN_KEYS <= set(values)
    profile = decode_profile(values[PROFILE_KEY])
    assert profile.run_id == UUID(ready["identity"]["worker_instance_id"]).hex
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
    assert profile.cycle == 1
    for key in COVERAGE:
        record = decode_record(values[metadata_key(key)])
        assert record.run_id == profile.run_id and record.cycle == profile.cycle
        assert record.phase not in ("pending", "running", "raised", "dispatch_errors")
        if key in (
            "market_collection",
            "fund_distributions",
            "fund_profiles",
            "fund_cash_sources",
            "stock_profiles",
            "stock_daily",
        ):
            assert record.phase == "disabled"
    empty_producer_metadata(values)
    return profile


def empty_producer_metadata(values):
    assert all(values[key] == value for key, value in EMPTY_CURSOR_VALUES.items())
    stamp = values["registered_observation_scan.real"]
    moment = leaf.clock(stamp)
    assert moment.isoformat() == stamp
    record = decode_record(values[metadata_key("registered_observation")])
    assert record.phase == "returned" and record.started_at <= moment <= record.finished_at


def original_job(snapshot, job_id, check_id, *, status):
    jobs = rows(snapshot, "procrastinate_jobs")
    assert len(jobs) == 1
    job = jobs[0]
    assert job["id"] == job_id and job["args"] == {"check_id": check_id}
    assert job["task_name"] == "platform.health_check" and job["queue_name"] == "platform"
    assert job["status"] == status and job["abort_requested"] is False
    assert job["attempts"] == (0 if status == "todo" else 1)
    events = sorted(rows(snapshot, "procrastinate_events"), key=lambda item: item["id"])
    expected = ["deferred"] if status == "todo" else ["deferred", "started", "succeeded"]
    assert [item["type"] for item in events] == expected
    assert all(item["job_id"] == job_id for item in events)
    checks = rows(snapshot, "worker_checks")
    if status == "todo":
        assert checks == []
    else:
        assert len(checks) == 1 and checks[0]["id"] == check_id
    assert rows(snapshot, "procrastinate_workers") == []
    return job, events, checks


def children_shape(phase):
    name = phase["name"]
    expected = [(name + "-start", 0)]
    if name == "job-drain":
        expected.extend([(name + "-short-stop", 1), (name + "-wait-stop", 0)])
    else:
        expected.append((name + "-stop", 0))
    assert [(item["name"], item["exit_code"]) for item in phase["children"]] == expected
    assert all(item["exit_confirmed"] is True for item in phase["children"])


def drain_shape(phase, source):
    blocked = phase["blocked"]
    assert blocked["job_id"] == source["job_id"]
    assert blocked["worker_id"] == phase["ready"]["consumer"]["worker_id"]
    assert blocked["query"].startswith("INSERT INTO worker_checks")
    assert blocked["blocker_pid"] in blocked["blocking_pids"]
    assert type(blocked["backend_pid"]) is int and blocked["backend_pid"] > 0
    assert type(blocked["client_port"]) is int and 0 < blocked["client_port"] <= 65535
    observation = phase["timeout_observation"]
    assert all(
        observation[key] is True
        for key in (
            "both_original_processes_alive",
            "completed_absent",
            "presence_and_consumer_retained",
        )
    )
    first, second = phase["children"][1:]
    clocks = [
        phase["started_at"],
        blocked["checked_at"],
        first["started_at"],
        first["finished_at"],
        observation["checked_at"],
        second["started_at"],
        phase["released_at"],
        second["finished_at"],
        phase["finished_at"],
    ]
    moments = [leaf.clock(value) for value in clocks]
    assert moments == sorted(moments)


def database_boundaries(before, after):
    a, b = before["fingerprint"], after["fingerprint"]
    assert set(a) == set(b) and len(a) == 72
    for key in set(a) - set(OPERATIONAL) - {"sequence_definition", "sequence_state"}:
        assert a[key] == b[key]
    # pg_sequences' last column is a runtime value, not a sequence definition.
    assert [row[:-1] for row in a["sequence_definition"]] == [
        row[:-1] for row in b["sequence_definition"]
    ]
    allowed = {
        "procrastinate_workers_id_seq",
        "procrastinate_jobs_id_seq",
        "procrastinate_events_id_seq",
    }
    sa, sb = dict(a["sequence_state"]), dict(b["sequence_state"])
    assert set(sa) == set(sb) and len(sa) == 13
    for key in set(sa) - allowed:
        assert sa[key] == sb[key]
    ma, mb = metadata(before), metadata(after)
    owned_keys = SCAN_KEYS | PRODUCER_KEYS
    assert {k: v for k, v in ma.items() if k not in owned_keys} == {
        k: v for k, v in mb.items() if k not in owned_keys
    }


def presence(engine, ready, *, present):
    with engine.connect() as connection:
        pids = list(
            connection.scalars(
                text(
                    "SELECT pid FROM pg_locks WHERE database=(SELECT oid FROM pg_database "
                    "WHERE datname=current_database()) AND locktype='advisory' AND classid=:a "
                    "AND objid=:b AND objsubid=2 AND mode='ExclusiveLock' AND granted"
                ),
                {"a": LOCK_KEY[0], "b": LOCK_KEY[1]},
            )
        )
        workers = list(connection.scalars(text("SELECT id FROM procrastinate_workers")))
    assert pids == ([ready["presence"]["backend_pid"]] if present else [])
    assert workers == ([ready["consumer"]["worker_id"]] if present else [])


def start(owned, output, name, env, deadline):
    started = child(
        output, name + "-start", ps("start-worker.ps1"), env, deadline=deadline, seconds=31
    )
    assert started["exit_code"] == 0
    index_path = control._index(database_target_fingerprint(owned.settings))
    index, _ = leaf._read(index_path)
    folder, launch, digest = control._launch(index["control_directory"])
    ready, _ = control._ready(folder, launch, digest)
    assert ready["launcher"]["parent_pid"] == started["pid"]
    worker = leaf.NativeProcess(ready["worker"]["pid"])
    try:
        launcher = leaf.NativeProcess(ready["launcher"]["pid"])
    except BaseException:
        worker.close()
        raise
    try:
        assert worker.identity == ready["worker"] and launcher.identity == ready["launcher"]
        assert worker.exit_code() == launcher.exit_code() == 259
        assert ready["identity"]["research_only"] is True
        assert ready["presence"]["database"] == owned.identity["database"]
        presence(owned.engine, ready, present=True)
        phase = {
            "name": name,
            "started_at": started["started_at"],
            "ready": ready,
            "children": [started],
            "index": str(index_path),
        }
        save(output, name + "-ready-original.json", ready)
        return phase, worker, launcher
    except BaseException:
        worker.close()
        launcher.close()
        raise


def end(owned, output, phase, worker, launcher, deadline):
    assert worker.wait(min(deadline, time.monotonic() + 10)) == 0
    assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
    phase["native_exit"] = {
        "worker": worker.identity,
        "launcher": launcher.identity,
        "worker_exit_code": 0,
        "launcher_exit_code": 0,
        "witness": "independently_held_windows_native_handles",
        "checked_at": now(),
    }
    assert files.identity(owned.engine) == owned.identity
    presence(owned.engine, phase["ready"], present=False)
    folder, launch, digest = control._launch(phase["ready"]["control_directory"], indexed=False)
    ready, ready_hash = control._ready(folder, launch, digest)
    result, _ = control._result(folder, launch, digest, ready, ready_hash)
    assert result["cleanup"] == control.CLEANUP
    phase["controls"] = {}
    for name in CONTROL_FILES:
        body = files.raw(folder / name)
        phase["controls"][name] = {
            "file": str(folder / name),
            "bytes": len(body),
            "sha256": sha(body),
        }
    phase["logs"] = {}
    for stream in ("stdout", "stderr"):
        log = ROOT / "artifacts" / f"worker-{ready['launch_id']}.{stream}.log"
        phase["logs"][stream] = blob(output, phase["name"] + f"-worker.{stream}.log", raw(log))
    assert not Path(phase["index"]).exists()
    phase["database_after"] = capture(owned.engine)
    scan_generation(phase["database_after"], ready)
    phase["finished_at"] = now()
    save(output, phase["name"] + ".json", phase)


def blocked(owned, ready, blocker_pid, job_id, deadline):
    bound = min(deadline, time.monotonic() + 10)
    with owned.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while time.monotonic() < bound:
            candidates = list(
                connection.execute(
                    text(
                        "SELECT pid,client_port,query,pg_blocking_pids(pid) FROM pg_stat_activity "
                        "WHERE datname=current_database() AND pid<>pg_backend_pid() "
                        "AND :blocker=ANY(pg_blocking_pids(pid))"
                    ),
                    {"blocker": blocker_pid},
                )
            )
            ports = files._api_pg_ports(ready["worker"]["pid"])
            matches = [
                row
                for row in candidates
                if row[1] in ports and row[2].startswith("INSERT INTO worker_checks")
            ]
            if len(matches) == 1:
                job = connection.execute(
                    text("SELECT status::text,worker_id FROM procrastinate_jobs WHERE id=:id"),
                    {"id": job_id},
                ).one()
                assert job == ("doing", ready["consumer"]["worker_id"])
                row = matches[0]
                return {
                    "checked_at": now(),
                    "backend_pid": row[0],
                    "client_port": row[1],
                    "query": row[2],
                    "blocker_pid": blocker_pid,
                    "blocking_pids": row[3],
                    "job_id": job_id,
                    "worker_id": job[1],
                }
            time.sleep(0.02)
    raise AssertionError("ORIGINAL_HEALTH_JOB_NOT_BLOCKED")


def exercise(owned, output, receipt, deadline):
    assert all(getattr(owned.settings, key) is False for key in GATES)
    assert files.identity(owned.engine) == owned.identity
    env = files.environment(owned.settings)
    receipt.update(
        identity=owned.identity,
        schema_revision="0046_forward_simulation",
        scope={
            "research_only": True,
            "source_gates": False,
            "api": False,
            "browser": False,
            "scanner_blocked": False,
        },
        database_before=capture(owned.engine),
        phases=[],
    )
    check_id, job_id = str(uuid4()), None
    for name in SCENARIOS:
        lock = None
        if name == "job-drain":
            app = create_task_app(owned.settings, synchronous=True)
            with app.open():
                job_id = app.tasks["platform.health_check"].defer(check_id=check_id)
            assert type(job_id) is int and job_id > 0
            receipt["health_input"] = {
                "job_id": job_id,
                "check_id": check_id,
                "snapshot": capture(owned.engine),
            }
            original_job(receipt["health_input"]["snapshot"], job_id, check_id, status="todo")
            lock = owned.engine.connect()
            lock.execute(text("LOCK TABLE worker_checks IN ACCESS EXCLUSIVE MODE"))
            blocker_pid = lock.scalar(text("SELECT pg_backend_pid()"))
        try:
            phase, worker, launcher = start(owned, output, name, env, deadline)
            receipt["phases"].append(phase)
            try:
                directory = phase["ready"]["control_directory"]
                if name == "job-drain":
                    phase["blocked"] = blocked(owned, phase["ready"], blocker_pid, job_id, deadline)
                    first = child(
                        output,
                        name + "-short-stop",
                        stop_cli(directory, 0.25),
                        env,
                        deadline=deadline,
                        seconds=5,
                    )
                    phase["children"].append(first)
                    assert first["exit_code"] == 1 and first["stdout"]["bytes"] == 0
                    body = reopen(output, first["stderr"])
                    assert body in (
                        b"LOCAL_WORKER_CONTROL_UNCONFIRMED\n",
                        b"LOCAL_WORKER_CONTROL_UNCONFIRMED\r\n",
                    )
                    original_stop = raw(Path(directory) / "STOP")
                    assert worker.exit_code() == launcher.exit_code() == 259
                    assert not (Path(directory) / "completed.json").exists()
                    presence(owned.engine, phase["ready"], present=True)
                    phase["timeout_observation"] = {
                        "checked_at": now(),
                        "both_original_processes_alive": True,
                        "completed_absent": True,
                        "presence_and_consumer_retained": True,
                        "stop_sha256": sha(original_stop),
                        "first_child_receipt_sha256": sha(raw(output / (first["name"] + ".json"))),
                    }
                    process, proof = child(
                        output, name + "-wait-stop", stop_cli(directory, 10), env, deadline=deadline
                    )
                    time.sleep(0.3)
                    assert process.poll() is None
                    phase["released_at"] = now()
                    lock.rollback()
                    lock.close()
                    lock = None
                    second = files.finish_child(
                        output, process, proof, deadline=deadline, seconds=11
                    )
                    phase["children"].append(second)
                    assert second["exit_code"] == 0
                    assert raw(Path(directory) / "STOP") == original_stop
                    assert (
                        sha(raw(output / (first["name"] + ".json")))
                        == phase["timeout_observation"]["first_child_receipt_sha256"]
                    )
                else:
                    # Stopping locates only the original private directory. A changed,
                    # unavailable current DB target must neither redirect nor veto it.
                    stop_env = env.copy()
                    stop_env["LAICAI_DATABASE_URL"] = (
                        "postgresql+psycopg://unused@127.0.0.1:1/unused"
                    )
                    stopped = child(
                        output,
                        name + "-stop",
                        ps("stop-worker.ps1", "-ControlDirectory", directory),
                        stop_env,
                        deadline=deadline,
                        seconds=31,
                    )
                    phase["children"].append(stopped)
                    assert stopped["exit_code"] == 0
                end(owned, output, phase, worker, launcher, deadline)
            finally:
                worker.close()
                launcher.close()
        finally:
            if lock is not None:
                primary = sys.exception()
                failures = []
                for close in (lock.rollback, lock.close):
                    try:
                        close()
                    except BaseException as error:
                        failures.append(error)
                if failures:
                    raise BaseExceptionGroup(
                        "Worker case and owned lock cleanup unconfirmed",
                        ([primary] if primary is not None else []) + failures,
                    )
    receipt["database_after"] = capture(owned.engine)
    validate(receipt)


def validate(receipt):
    assert receipt["schema_revision"] == "0046_forward_simulation"
    phases = receipt["phases"]
    assert [p["name"] for p in phases] == list(SCENARIOS)
    assert len({p["ready"]["identity"]["worker_instance_id"] for p in phases}) == 3
    for section in ("worker", "launcher"):
        assert (
            len(
                {
                    (p["ready"][section]["pid"], p["ready"][section]["created_at_ticks"])
                    for p in phases
                }
            )
            == 3
        )
    assert len({p["ready"]["presence"]["backend_pid"] for p in phases}) == 3
    assert [p["ready"]["consumer"]["worker_id"] for p in phases] == [1, 2, 3]
    base = receipt["database_before"]
    for name in OPERATIONAL[1:]:
        assert rows(base, name) == []
    idle = phases[0]["database_after"]
    for name in OPERATIONAL[1:]:
        assert rows(idle, name) == []
    for phase in phases:
        children_shape(phase)
        snapshot = phase["database_after"]
        database_boundaries(base, snapshot)
        scan_generation(snapshot, phase["ready"])
        assert phase["native_exit"]["worker_exit_code"] == 0
        assert phase["native_exit"]["launcher_exit_code"] == 0
    source = receipt["health_input"]
    job_id, check_id = source["job_id"], source["check_id"]
    assert job_id == 1 and str(UUID(check_id)) == check_id
    drain_shape(phases[1], source)
    before, events, _ = original_job(source["snapshot"], job_id, check_id, status="todo")
    after, delivered, _ = original_job(
        phases[1]["database_after"], job_id, check_id, status="succeeded"
    )
    for field in set(before) - {"status", "worker_id", "attempts"}:
        assert before[field] == after[field]
    assert delivered[:1] == events
    assert [event["id"] for event in delivered] == [1, 2, 3]
    for name in OPERATIONAL[1:]:
        assert (
            phases[1]["database_after"]["operational"][name]
            == phases[2]["database_after"]["operational"][name]
        )
    assert receipt["database_after"] == phases[2]["database_after"]
    for index, phase in enumerate(phases, 1):
        sequences = dict(phase["database_after"]["fingerprint"]["sequence_state"])
        assert sequences["procrastinate_workers_id_seq"] == [index, True] or sequences[
            "procrastinate_workers_id_seq"
        ] == (index, True)
        if index >= 2:
            assert tuple(sequences["procrastinate_jobs_id_seq"]) == (job_id, True)
            assert tuple(sequences["procrastinate_events_id_seq"]) == (delivered[-1]["id"], True)
        else:
            original_sequences = dict(base["fingerprint"]["sequence_state"])
            for key in ("procrastinate_jobs_id_seq", "procrastinate_events_id_seq"):
                assert tuple(sequences[key]) == tuple(original_sequences[key]) == (1, False)


def revalidate(output, *, receipt_name="receipt.json"):
    output = Path(output)
    receipt = read(output / receipt_name)
    assert receipt["contract"] == CONTRACT and receipt["status"] == "passed"
    validate(receipt)
    for phase in receipt["phases"]:
        assert read(output / (phase["name"] + ".json")) == phase
        assert read(output / (phase["name"] + "-ready-original.json")) == phase["ready"]
        for item in phase["children"]:
            assert item["contract"] == "local-worker-control-original-child/v1"
            assert item["exit_confirmed"] is True and type(item["exit_code"]) is int
            assert read(output / (item["name"] + ".json")) == item
            reopen(output, item["stdout"])
            reopen(output, item["stderr"])
        assert set(phase["logs"]) == {"stdout", "stderr"}
        for value in phase["logs"].values():
            reopen(output, value)
        folder, launch, digest = control._launch(phase["ready"]["control_directory"], indexed=False)
        original, ready_hash = control._ready(folder, launch, digest)
        assert original == phase["ready"]
        result, result_hash = control._result(folder, launch, digest, original, ready_hash)
        assert result["cleanup"] == control.CLEANUP
        completion, _ = leaf._read(folder / "completed.json")
        assert completion == control._completion(folder, launch, result_hash)
        if phase["name"] == "job-drain":
            first, second = phase["children"][1:]
            assert first["stdout"]["bytes"] == 0
            assert reopen(output, first["stderr"]) in (
                b"LOCAL_WORKER_CONTROL_UNCONFIRMED\n",
                b"LOCAL_WORKER_CONTROL_UNCONFIRMED\r\n",
            )
            assert json.loads(reopen(output, second["stdout"])) == completion
            assert second["stderr"]["bytes"] == 0
            original_timeout = phase["timeout_observation"]
            assert all(
                original_timeout[key] is True
                for key in (
                    "both_original_processes_alive",
                    "completed_absent",
                    "presence_and_consumer_retained",
                )
            )
            assert (
                sha(raw(output / (first["name"] + ".json")))
                == original_timeout["first_child_receipt_sha256"]
            )
            assert sha(raw(folder / "STOP")) == original_timeout["stop_sha256"]
        assert not Path(phase["index"]).exists()
        assert set(phase["controls"]) == set(CONTROL_FILES)
        for name, expected in phase["controls"].items():
            assert name in CONTROL_FILES and Path(expected["file"]) == folder / name
            body = raw(folder / name)
            assert len(body) == expected["bytes"] and sha(body) == expected["sha256"]
    return receipt["identity"]
