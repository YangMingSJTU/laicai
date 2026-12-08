"""Offline scanner drain oracles; no Worker, SQL, source or listener starts."""

import copy
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import local_scanner_drain_pg as s
import pytest

from laicai.platform.scan_records import (
    Profile,
    ScanRecord,
    encode_profile,
    encode_record,
    metadata_key,
)

NOW = datetime(2026, 10, 24, tzinfo=UTC)
INSTANCE = "b3f9114a-6ee7-4bad-9467-f0a0e50b5c5a"
RUN = INSTANCE.replace("-", "")


def stamp(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def scan_values(cycle):
    start = 0 if cycle == 1 else 61.05
    values = {
        s.PROFILE_KEY: encode_profile(
            Profile(
                RUN, cycle, "research_only", *([False] * 6), True, NOW + timedelta(seconds=start)
            )
        ),
        **s.w.EMPTY_CURSOR_VALUES,
    }
    for index, key in enumerate(s.COVERAGE):
        phase = "disabled" if key in s.DISABLED else "skipped" if key in s.SKIPPED else "returned"
        number = s.RETURN_ORDER.index(key) if key in s.RETURNED else index
        begin = NOW + timedelta(seconds=0.5 + number / 10 if cycle == 1 else 62.1 + number / 10)
        end = begin + timedelta(seconds=0.05)
        values[metadata_key(key)] = encode_record(
            ScanRecord(
                RUN,
                cycle,
                phase,
                begin if key in s.RETURNED else None,
                end if key in s.RETURNED else None,
            )
        )
        if key == "registered_observation":
            values["registered_observation_scan.real"] = begin.isoformat()
    return values


def snapshot(cycle=None):
    values = {"foreign-key": "unchanged"}
    if cycle:
        values.update(scan_values(cycle))
    op = {
        name: sorted(json.dumps(row) for row in rows)
        for name, rows in {
            "platform_metadata": [{"key": key, "value": value} for key, value in values.items()],
            **{key: [] for key in s.w.OPERATIONAL[1:]},
        }.items()
    }
    fp = {f"table_{index}": "a" * 64 for index in range(64)}
    fp.update(
        {name: s.w.sha(json.dumps(rows, ensure_ascii=False).encode()) for name, rows in op.items()}
    )
    sequences = [
        "procrastinate_workers_id_seq",
        "procrastinate_jobs_id_seq",
        "procrastinate_events_id_seq",
        *(f"seq_{i}" for i in range(10)),
    ]
    fp.update(
        triggers=[["table", f"protection_{i}", "O", "definition"] for i in range(106)],
        sequence_definition=[
            ["public", key, 1 if cycle and key == sequences[0] else None] for key in sequences
        ],
        sequence_state=[
            [key, [1, bool(cycle) if key == sequences[0] else False]] for key in sequences
        ],
    )
    return {"fingerprint": fp, "operational": op}


def native(pid, parent):
    return {
        "pid": pid,
        "parent_pid": parent,
        "created_at_ticks": 134000000000000000 + pid,
        "image": str(Path.cwd() / "python.exe"),
    }


def child(name, code, start, end, pid, arguments):
    empty = {"file": "empty.bin", "bytes": 0, "sha256": s.w.sha(b"")}
    return {
        "contract": "local-worker-control-original-child/v1",
        "name": name,
        "arguments": arguments,
        "started_at": stamp(start),
        "finished_at": stamp(end),
        "exit_code": code,
        "exit_confirmed": True,
        "pid": pid,
        "process_identity": {
            "pid": pid,
            "created_at_ticks": str(134000000000000000 + pid),
            "witness": "original_windows_process_handle",
        },
        "stdout": empty.copy(),
        "stderr": empty.copy(),
    }


def phase():
    ready = {
        "contract": "local-worker-control-ready/v1",
        "control_directory": str(Path.cwd() / "synthetic-control"),
        "launch_id": "b" * 32,
        "launch_sha256": "c" * 64,
        "identity": {
            "research_only": True,
            "worker_instance_id": INSTANCE,
            "schema_revision": "0046_forward_simulation",
        },
        "presence": {
            "instance_id": INSTANCE,
            "database": "laicai_test_process_" + "d" * 32,
            "backend_pid": 103,
        },
        "consumer": {
            "worker_id": 1,
            "queues": ["platform", "research"],
            "concurrency": 1,
            "wait": True,
        },
        "worker": native(101, 102),
        "launcher": native(102, 100),
    }
    return {
        "contract": s.CONTRACT,
        "name": "scanner",
        "identity": {"database": ready["presence"]["database"]},
        "started_at": stamp(0),
        "finished_at": stamp(64),
        "ready": ready,
        "index": str(Path.cwd() / "absent-index.json"),
        "children": [
            child(
                "scanner-start",
                0,
                0,
                0.3,
                100,
                ["pwsh", "-NoProfile", "-File", str(s.w.ROOT / "scripts/start-worker.ps1")],
            ),
            child(
                "scanner-short-stop",
                1,
                61.12,
                61.5,
                104,
                s.w.stop_cli(ready["control_directory"], 0.25),
            ),
            child(
                "scanner-wait-stop", 0, 61.6, 63, 105, s.w.stop_cli(ready["control_directory"], 10)
            ),
        ],
        "database_before": snapshot(),
        "database_after": snapshot(2),
        "cycle1": {"checked_at": stamp(1), "snapshot": snapshot(1)},
        "lock": {
            "mode": "SHARE",
            "table": "public.platform_metadata",
            "backend_pid": 106,
            "acquired_at": stamp(1.2),
        },
        "blocked": {
            "checked_at": stamp(61.11),
            "backend_pid": 107,
            "client_port": 42000,
            "worker_tcp_ports": [42000, 42001],
            "query": s.UPSERT.replace("%(key)s", "$1").replace("%(value)s", "$2"),
            "query_start": stamp(61.06),
            "server_observed_at": stamp(61.1),
            "blocker_pid": 106,
            "blocking_pids": [106],
            "state": "active",
            "wait_event_type": "Lock",
        },
        "timeout_observation": {
            "checked_at": stamp(61.55),
            "consumer_ids": [],
            "presence_pids": [103],
            "backend_pids": [103],
            "both_original_processes_alive": True,
            "result_absent": True,
            "completed_absent": True,
            "stop_sha256": "e" * 64,
            "first_child_receipt_sha256": "f" * 64,
        },
        "second_started_at": stamp(61.6),
        "release_requested_at": stamp(61.99),
        "released_at": stamp(62),
        "native_exit": {
            "worker": ready["worker"],
            "launcher": ready["launcher"],
            "worker_exit_code": 0,
            "launcher_exit_code": 0,
            "witness": "independently_held_windows_native_handles",
            "checked_at": stamp(63.1),
        },
        "controls": {},
        "logs": {},
        "progress": [{"stage": value} for value in s.STAGES],
    }


def replace_metadata(value, key, replacement):
    rows = s._rows(value, "platform_metadata")
    for row in rows:
        if row["key"] == key:
            row["value"] = replacement
            break
    else:
        rows.append({"key": key, "value": replacement})
    value["operational"]["platform_metadata"] = sorted(json.dumps(row) for row in rows)
    value["fingerprint"]["platform_metadata"] = s.w.sha(
        json.dumps(value["operational"]["platform_metadata"], ensure_ascii=False).encode()
    )


def test_normal_oracle_preserves_original_60_seconds_and_all_15_components():
    original = phase()
    s.validate(original)
    profile, records = s.generation(original["database_after"], original["ready"], 2)
    assert profile.cycle == 2
    assert {item.phase for item in records.values()} == {"disabled", "skipped", "returned"}
    assert len(s.DISABLED) == 6 and len(s.SKIPPED) == 5 and len(s.RETURNED) == 4
    s.validate(json.loads(json.dumps(original)))


@pytest.mark.parametrize("component", s.COVERAGE)
@pytest.mark.parametrize("bad_phase", ["pending", "running", "raised", "dispatch_errors"])
def test_false_or_failed_phase_after_recording_outage_never_proves_drain(component, bad_phase):
    original = phase()
    item = s.decode_record(s._metadata(original["database_after"])[metadata_key(component)])
    begin = NOW + timedelta(seconds=62.1)
    invalid = ScanRecord(
        item.run_id,
        2,
        bad_phase,
        None if bad_phase == "pending" else begin,
        begin if bad_phase in {"raised", "dispatch_errors"} else None,
    )
    replacement = encode_record(invalid)
    replace_metadata(original["database_after"], metadata_key(component), replacement)
    with pytest.raises((AssertionError, ValueError)):
        s.validate(original)


def test_executor_return_with_old_profile_is_not_successful_cycle2_recording():
    original = phase()
    original["database_after"] = snapshot(1)
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize("cycle", [1, 3])
def test_other_generation_cannot_be_relabelled_cycle2(cycle):
    original = phase()
    original["database_after"] = snapshot(cycle)
    with pytest.raises(AssertionError):
        s.validate(original)


def test_component_from_another_worker_is_rejected():
    original = phase()
    replace_metadata(
        original["database_after"],
        metadata_key("backtest"),
        encode_record(ScanRecord("a" * 32, 2, "returned", NOW, NOW)),
    )
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize(
    ("section", "field", "value"),
    [
        ("blocked", "query", "INSERT INTO worker_checks (id) VALUES ($1)"),
        ("blocked", "query", s.UPSERT + "; SELECT 1"),
        ("blocked", "client_port", 45000),
        ("blocked", "backend_pid", 103),
        ("blocked", "blocking_pids", [106, 999]),
        ("blocked", "state", "idle"),
        ("blocked", "wait_event_type", "Client"),
        ("lock", "mode", "ACCESS EXCLUSIVE"),
        ("timeout_observation", "consumer_ids", [1]),
        ("timeout_observation", "presence_pids", []),
        ("timeout_observation", "backend_pids", []),
        ("timeout_observation", "result_absent", False),
        ("timeout_observation", "completed_absent", False),
        ("timeout_observation", "both_original_processes_alive", False),
        ("native_exit", "worker_exit_code", 1),
        ("native_exit", "launcher_exit_code", 259),
        ("native_exit", "witness", "worker_self_reported"),
    ],
)
def test_wrong_blocker_connection_presence_or_exit_cannot_pass(section, field, value):
    original = phase()
    original[section][field] = value
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize("delay", [3, 3.000001, 4])
def test_release_at_or_beyond_original_sql_timeout_rejects(delay):
    original = phase()
    original["released_at"] = (
        s.leaf.clock(original["blocked"]["query_start"]) + timedelta(seconds=delay)
    ).isoformat()
    with pytest.raises(AssertionError):
        s.validate(original)


def test_shortened_scan_wait_cannot_pass():
    original = phase()
    value = s.decode_profile(s._metadata(original["database_after"])[s.PROFILE_KEY])
    changed = Profile(
        value.run_id, value.cycle, value.mode, *([False] * 6), True, NOW + timedelta(seconds=59.99)
    )
    replace_metadata(original["database_after"], s.PROFILE_KEY, encode_profile(changed))
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize(
    "key",
    [
        "foreign-key",
        "prediction:issuance_cursor",
        "prediction:maturity_cursor",
        "registered_observation_cursor.real",
    ],
)
def test_metadata_is_not_generically_allowed_to_change(key):
    original = phase()
    replace_metadata(original["database_after"], key, "unexpected")
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize(
    "table",
    ["procrastinate_jobs", "procrastinate_events", "worker_checks", "procrastinate_workers"],
)
def test_scanner_only_acceptance_cannot_claim_a_queue_job_or_retained_consumer(table):
    original = phase()
    original["database_after"]["operational"][table].append('{"id":1}')
    original["database_after"]["fingerprint"][table] = s.w.sha(
        json.dumps(original["database_after"]["operational"][table], ensure_ascii=False).encode()
    )
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize(
    "name", ["procrastinate_jobs_id_seq", "procrastinate_events_id_seq", "seq_1"]
)
def test_even_empty_job_tables_do_not_hide_consumed_sequence_values(name):
    original = phase()
    for row in original["database_after"]["fingerprint"]["sequence_state"]:
        if row[0] == name:
            row[1] = [2, True]
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize(
    "body", [b"LOCAL_WORKER_CONTROL_UNCONFIRMED\n", b"LOCAL_WORKER_CONTROL_UNCONFIRMED\r\n"]
)
def test_exact_platform_newline_timeout_is_preserved(body):
    s._timeout_diagnostic(body)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b" LOCAL_WORKER_CONTROL_UNCONFIRMED\n",
        b"LOCAL_WORKER_CONTROL_UNCONFIRMED\n\n",
        b"LOCAL_WORKER_CONTROL_UNCONFIRMED",
        b"LOCAL_API_CONTROL_UNCONFIRMED\n",
    ],
)
def test_arbitrary_whitespace_or_other_timeout_code_is_not_admitted(body):
    with pytest.raises(AssertionError):
        s._timeout_diagnostic(body)


def test_stop_has_only_the_original_explicit_directory_and_ignores_current_db_env(monkeypatch):
    monkeypatch.setenv("LAICAI_DATABASE_URL", "not-a-current-startup-target")
    original = {"LAICAI_DATABASE_URL": "source-private", "PATH": "unchanged"}
    changed = s.stop_environment(original)
    assert original["LAICAI_DATABASE_URL"] == "source-private"
    assert changed == {
        "LAICAI_DATABASE_URL": "postgresql+psycopg://unused@127.0.0.1:1/unused",
        "PATH": "unchanged",
        "PGHOST": "127.0.0.1",
    }
    args = s.w.stop_cli("original-ticket", 0.25)
    assert args[2:] == [
        "laicai.worker_control",
        "stop",
        "--control-directory",
        "original-ticket",
        "--timeout-seconds",
        "0.25",
    ]
    assert "not-a-current-startup-target" not in args


def test_release_upper_bound_uses_original_pg_clock_and_always_rolls_back_first():
    calls = []

    class Lock:
        moments = iter([NOW + timedelta(seconds=2.8), NOW + timedelta(seconds=2.9)])

        def scalar(self, query):
            calls.append(str(query))
            return next(self.moments)

        def rollback(self):
            calls.append("rollback")

    before, after = s._release(Lock(), {"query_start": NOW.isoformat()})
    assert s.leaf.clock(before) < s.leaf.clock(after)
    assert calls == ["SELECT clock_timestamp()", "rollback", "SELECT clock_timestamp()"]


def test_release_past_three_seconds_remains_unknown_even_if_thread_would_return():
    class Lock:
        moments = iter([NOW + timedelta(seconds=2.9), NOW + timedelta(seconds=3)])

        def scalar(self, _query):
            return next(self.moments)

        def rollback(self):
            pass

    with pytest.raises(AssertionError):
        s._release(Lock(), {"query_start": NOW.isoformat()})


def test_fingerprint_and_raw_operational_rows_must_agree():
    original = phase()
    original["database_after"]["fingerprint"]["platform_metadata"] = "b" * 64
    with pytest.raises(AssertionError):
        s.validate(original)


def test_duplicate_json_keys_in_operational_rows_fail_closed():
    original = phase()
    original["database_after"]["operational"]["platform_metadata"] = [
        '{"key":"a","key":"b","value":"c"}'
    ]
    with pytest.raises((AssertionError, ValueError)):
        s.generation(original["database_after"], original["ready"], 2)


def saved_phase(tmp_path, monkeypatch, *, full_progress=False):
    """Closed synthetic file transport; native/SQL/production guards are not faked as live."""
    value = phase()
    original = tmp_path / "original-private-controls"
    original.mkdir()
    copies = tmp_path / "scanner-controls"
    copies.mkdir()
    value["ready"]["control_directory"] = str(original)
    value["index"] = str(tmp_path / "absent-index.json")
    completion = {"contract": "synthetic-test-completion/v1", "exit_code": 0}
    for name in s.w.CONTROL_FILES:
        body = json.dumps({"synthetic": name}).encode()
        (original / name).write_bytes(body)
        value["controls"][name] = {
            "original": str(original / name),
            "copy": s.w.blob(copies, name, body),
        }
    for index, item in enumerate(value["children"]):
        if index:
            item["arguments"] = s.w.stop_cli(str(original), 0.25 if index == 1 else 10)
        out = json.dumps(completion).encode() if index == 2 else b""
        err = b"LOCAL_WORKER_CONTROL_UNCONFIRMED\r\n" if index == 1 else b""
        for stream, body in (("stdout", out), ("stderr", err)):
            item[stream] = s.w.blob(tmp_path, item["name"] + f".{stream}.bin", body)
        s.w.save(tmp_path, item["name"] + ".json", item)
    value["timeout_observation"]["first_child_receipt_sha256"] = s.w.sha(
        s.w.raw(tmp_path / "scanner-short-stop.json")
    )
    value["timeout_observation"]["stop_sha256"] = s.w.sha(s.w.raw(original / "STOP"))
    value["logs"] = {
        "stdout": s.w.blob(tmp_path, "scanner-worker.stdout.log", b""),
        "stderr": s.w.blob(
            tmp_path,
            "scanner-worker.stderr.log",
            b"\n".join(
                json.dumps({"time": stamp(at), "level": "INFO", "event": event}).encode()
                for at, event in ((0, "worker_started"), (63.5, "worker_stopped"))
            )
            + b"\n",
        ),
    }
    value["progress"] = []
    for index, stage in enumerate(s.STAGES, 1):
        filename = f"scanner-progress-{index:02d}.json"
        s.w.save(
            tmp_path,
            filename,
            {
                "contract": s.CONTRACT,
                "stage": stage,
                "checked_at": stamp(index),
                "phase": copy.deepcopy(value)
                if full_progress
                else {"ready": value["ready"], "progress": copy.deepcopy(value["progress"])},
            },
        )
        body = s.w.raw(tmp_path / filename)
        value["progress"].append(
            {"stage": stage, "file": filename, "bytes": len(body), "sha256": s.w.sha(body)}
        )
    s.w.save(tmp_path, "scanner-ready-original.json", value["ready"])
    s.w.save(tmp_path, "scanner.json", value)
    result = {
        "cleanup": s.control.CLEANUP,
        "stop_sha256": value["timeout_observation"]["stop_sha256"],
        "consumer_returned_at": stamp(62.8),
        "recorded_at": stamp(62.9),
    }
    monkeypatch.setattr(s.control, "_launch", lambda _directory, **_kw: (original, {}, "a" * 64))
    monkeypatch.setattr(s.control, "_ready", lambda *_args: (value["ready"], "b" * 64))
    monkeypatch.setattr(s.control, "_result", lambda *_args: (result, "c" * 64))
    monkeypatch.setattr(s.control, "_completion", lambda *_args: completion)
    monkeypatch.setattr(
        s.leaf,
        "_read",
        lambda path: (
            (completion, "d" * 64)
            if path.name == "completed.json"
            else pytest.fail("UNEXPECTED_CONTROL_READ")
        ),
    )
    monkeypatch.setattr(
        s.w.files, "identity", lambda *_args: pytest.fail("REOPEN_MUST_NOT_QUERY_DB")
    )
    monkeypatch.setattr(
        s.control, "ready", lambda *_args: pytest.fail("REOPEN_MUST_NOT_ADMIT_CURRENT_ENV")
    )
    return value


def test_saved_originals_reopen_without_current_env_or_new_sql(tmp_path, monkeypatch):
    value = saved_phase(tmp_path, monkeypatch)
    monkeypatch.setenv("LAICAI_DATABASE_URL", "intentionally-unusable-current-env")
    assert s.revalidate(tmp_path, value) is None


def test_full_phase_progress_larger_than_control_cap_reopens_as_evidence(tmp_path, monkeypatch):
    value = saved_phase(tmp_path, monkeypatch, full_progress=True)
    body = s.w.raw(tmp_path / "scanner-progress-10.json")
    assert s.leaf.CAP < len(body) < s.w.files.CAP
    assert s.revalidate(tmp_path, value) is None


def test_evidence_exact_1mib_bound_does_not_change_the_32kib_control_contract(monkeypatch):
    control_cap = s.leaf.CAP
    assert control_cap == 32 * 1024 and s.w.files.CAP == 1024 * 1024
    prefix, suffix = b'{"payload":"', b'"}'
    body = prefix + b"x" * (s.w.files.CAP - len(prefix) - len(suffix)) + suffix
    monkeypatch.setattr(s.w, "raw", lambda *_args: pytest.fail("DECODER_MUST_NOT_REREAD"))
    assert len(body) == s.w.files.CAP
    assert len(s._evidence_json(body)["payload"]) == s.w.files.CAP - len(prefix) - len(suffix)
    with pytest.raises(AssertionError):
        s._evidence_json(body + b" ")
    assert s.leaf.CAP == control_cap


@pytest.mark.parametrize(
    "body",
    [
        b"",
        "{}",
        bytearray(b"{}"),
        b'{"a":1,"a":2}',
        b'{"a":{"k":1,"k":2}}',
        b'{"a":1.0}',
        b'{"a":1e0}',
        b'{"a":[1.2]}',
        b'{"a":NaN}',
        b'{"a":Infinity}',
        b'{"a":-Infinity}',
        b'{"a":1} trailing',
        '{"a":1}'.encode("utf-16"),
    ],
)
def test_evidence_decoder_rejects_empty_wrong_type_duplicate_float_or_nonfinite(body):
    with pytest.raises((AssertionError, ValueError, UnicodeError)):
        s._evidence_json(body)


@pytest.mark.parametrize(
    "filename",
    [
        "scanner-short-stop.json",
        "scanner-worker.stderr.log",
        "scanner-progress-05.json",
        "scanner-controls/STOP",
        "original-private-controls/STOP",
    ],
)
def test_reopen_rejects_changed_original_timeout_logs_progress_or_stop(
    tmp_path, monkeypatch, filename
):
    value = saved_phase(tmp_path, monkeypatch)
    path = tmp_path / filename
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises((AssertionError, ValueError)):
        s.revalidate(tmp_path, value)


def test_new_owned_unknown_bridge_is_required_before_any_resource_access(tmp_path, monkeypatch):
    monkeypatch.setattr(s.w.files, "identity", lambda *_args: pytest.fail("NO_DB_BEFORE_BRIDGE"))
    monkeypatch.setattr(s.w, "start", lambda *_args: pytest.fail("NO_START_BEFORE_BRIDGE"))
    with pytest.raises(AssertionError):
        s.exercise(SimpleNamespace(outcome_unconfirmed=False), tmp_path, 0)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("index", range(3))
def test_boolean_child_codes_are_not_native_integer_exit_codes(index):
    original = phase()
    original["children"][index]["exit_code"] = bool(original["children"][index]["exit_code"])
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize("field", ["worker_exit_code", "launcher_exit_code"])
def test_false_native_codes_are_not_zero_exit_proof(field):
    original = phase()
    original["native_exit"][field] = False
    with pytest.raises(AssertionError):
        s.validate(original)


def test_producer_can_resume_inside_the_actual_rollback_observation_interval():
    original = phase()
    original["released_at"] = stamp(62.11)
    s.validate(original)


def test_original_birth_wire_uses_decimal_string_and_is_not_rewritten():
    original = phase()
    wire = {
        "created_at_ticks": "134373108281078194",
        "pid": 37776,
        "witness": "original_windows_process_handle",
    }
    original["children"][0]["pid"] = wire["pid"]
    original["children"][0]["process_identity"] = wire
    before = json.dumps(wire, sort_keys=True)
    s.validate(original)
    assert json.dumps(wire, sort_keys=True) == before


@pytest.mark.parametrize("ticks", ["1", "18446744073709551615"])
def test_canonical_positive_uint64_string_birth_bounds(ticks):
    original = phase()
    original["children"][0]["process_identity"]["created_at_ticks"] = ticks
    s.validate(original)
    assert original["children"][0]["process_identity"]["created_at_ticks"] == ticks


@pytest.mark.parametrize(
    "ticks",
    [
        134373108281078194,
        True,
        False,
        1.0,
        None,
        "",
        "0",
        "01",
        "+1",
        " 1",
        "1 ",
        "1\n",
        "-1",
        "1.0",
        "1e1",
        "18446744073709551616",
        "1" * 21,
        "١",
        "１２",
    ],
)
def test_birth_rejects_fake_int_bool_empty_noncanonical_or_overflow(ticks):
    original = phase()
    original["children"][0]["process_identity"]["created_at_ticks"] = ticks
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize(
    "interval",
    [
        timedelta(seconds=59, microseconds=987008),
        timedelta(seconds=59, microseconds=968750),
    ],
)
def test_original_windows_two_tick_cycle_quantization_is_admitted(interval):
    original = phase()
    _first, records = s.generation(original["cycle1"]["snapshot"], original["ready"], 1)
    last1 = max(records[key].finished_at for key in s.RETURNED)
    profile = s.decode_profile(s._metadata(original["database_after"])[s.PROFILE_KEY])
    replace_metadata(
        original["database_after"],
        s.PROFILE_KEY,
        encode_profile(replace(profile, started_at=last1 + interval)),
    )
    s.validate(original)


def test_one_microsecond_before_fixed_cycle_lower_bound_is_rejected():
    original = phase()
    _first, records = s.generation(original["cycle1"]["snapshot"], original["ready"], 1)
    last1 = max(records[key].finished_at for key in s.RETURNED)
    profile = s.decode_profile(s._metadata(original["database_after"])[s.PROFILE_KEY])
    replace_metadata(
        original["database_after"],
        s.PROFILE_KEY,
        encode_profile(
            replace(profile, started_at=last1 + s.CYCLE_LOWER_BOUND - timedelta(microseconds=1))
        ),
    )
    with pytest.raises(AssertionError):
        s.validate(original)


def test_cross_clock_bound_is_fixed_and_next_microsecond_is_rejected():
    assert s.CLOCK_QUANTIZATION == timedelta(microseconds=31_250)
    assert s.CYCLE_LOWER_BOUND == timedelta(seconds=59, microseconds=968750)
    s._cross_clock_order(NOW + s.CLOCK_QUANTIZATION, NOW)
    with pytest.raises(AssertionError):
        s._cross_clock_order(NOW + s.CLOCK_QUANTIZATION + timedelta(microseconds=1), NOW)


@pytest.mark.parametrize("extra", [timedelta(0), timedelta(microseconds=1)])
def test_worker_profile_to_pg_query_has_only_the_fixed_cross_clock_bound(extra):
    original = phase()
    query = s.leaf.clock(original["blocked"]["query_start"])
    profile = s.decode_profile(s._metadata(original["database_after"])[s.PROFILE_KEY])
    replace_metadata(
        original["database_after"],
        s.PROFILE_KEY,
        encode_profile(replace(profile, started_at=query + s.CLOCK_QUANTIZATION + extra)),
    )
    if extra:
        with pytest.raises(AssertionError):
            s.validate(original)
    else:
        s.validate(original)


@pytest.mark.parametrize("extra", [timedelta(0), timedelta(microseconds=1)])
def test_pg_release_before_to_worker_producer_has_only_the_fixed_bound(extra):
    original = phase()
    _profile, records = s.generation(original["database_after"], original["ready"], 2)
    first = min(records[key].started_at for key in s.RETURNED)
    before = first + s.CLOCK_QUANTIZATION + extra
    original["release_requested_at"] = before.isoformat()
    original["released_at"] = (before + timedelta(milliseconds=1)).isoformat()
    if extra:
        with pytest.raises(AssertionError):
            s.validate(original)
    else:
        s.validate(original)


def test_python_parent_clock_order_is_not_relaxed_by_pg_clock_quantization():
    original = phase()
    original["children"][1]["finished_at"] = (
        s.leaf.clock(original["timeout_observation"]["checked_at"]) + timedelta(microseconds=1)
    ).isoformat()
    with pytest.raises(AssertionError):
        s.validate(original)


def test_pg_local_clock_order_is_not_relaxed_by_python_clock_quantization():
    original = phase()
    original["blocked"]["server_observed_at"] = (
        s.leaf.clock(original["blocked"]["query_start"]) - timedelta(microseconds=1)
    ).isoformat()
    with pytest.raises(AssertionError):
        s.validate(original)


@pytest.mark.parametrize(
    "edge", ["lock-acquired", "blocked-observation", "second-start", "second-finish"]
)
@pytest.mark.parametrize("extra", [timedelta(0), timedelta(microseconds=1)])
def test_parent_pg_observation_edges_have_only_the_fixed_bound(edge, extra):
    original = phase()
    bound = s.CLOCK_QUANTIZATION + extra
    if edge == "lock-acquired":
        original["lock"]["acquired_at"] = (
            s.leaf.clock(original["cycle1"]["checked_at"]) - bound
        ).isoformat()
    elif edge == "blocked-observation":
        original["blocked"]["server_observed_at"] = (
            s.leaf.clock(original["blocked"]["checked_at"]) + bound
        ).isoformat()
    elif edge == "second-start":
        at = s.leaf.clock(original["release_requested_at"]) + bound
        original["children"][2]["started_at"] = original["second_started_at"] = at.isoformat()
    else:
        original["released_at"] = (
            s.leaf.clock(original["children"][2]["finished_at"]) + bound
        ).isoformat()
    if extra:
        with pytest.raises(AssertionError):
            s.validate(original)
    else:
        s.validate(original)


def test_public_revalidate_cannot_replace_a_missing_original_scanner_seal(tmp_path, monkeypatch):
    original = saved_phase(tmp_path, monkeypatch)
    (tmp_path / "scanner.json").unlink()
    assert s._reopen_phase(tmp_path, original) is None
    with pytest.raises(AssertionError):
        s.revalidate(tmp_path, original)


def test_checkpoint_after_second_client_exit_is_not_lifecycle_evidence(tmp_path, monkeypatch):
    original = saved_phase(tmp_path, monkeypatch)
    impossible = {
        "cleanup": s.control.CLEANUP,
        "stop_sha256": original["timeout_observation"]["stop_sha256"],
        "consumer_returned_at": stamp(62.8),
        "recorded_at": stamp(63.000001),
    }
    monkeypatch.setattr(s.control, "_result", lambda *_args: (impossible, "c" * 64))
    with pytest.raises(AssertionError):
        s.revalidate(tmp_path, original)
