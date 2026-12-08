"""Opt-in recovery of sealed, nonempty REAL TEST history after its normal STOP.

No backend/cold-driver changes, direct SQL writes, quote/clock/threshold injection,
live-v2 adoption, direct source request, Task mutation or Kill. A sealed outer terminal
is mandatory; a case proof's own success label never supplies that evidence.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

REPO = Path(__file__).absolute().parents[1]
CONTRACT = "monitor-existing-recovery-plan/v1"
PLAN_KEYS = {
    "contract",
    "root",
    "deployment_id",
    "deployment_sha256",
    "legacy_run_id",
    "evidence",
    "expectations",
}
EVIDENCE = {"case_result", "parent_result", "terminal", "ledger", "database_snapshot"}
EXPECTATIONS = {
    "rule_count",
    "command_count",
    "require_nonempty_events",
    "require_unexpired_withdrawal",
}
HISTORY = ("intraday_quotes", "intraday_rules", "intraday_events", "intraday_commands")
MAX_EVIDENCE = 8 * 1024 * 1024
_RETAINED = []
TERMINAL_V2_KEYS = {
    "contract",
    "observed_outer_exec_exit",
    "original_wrapper_exit",
    "original_wrapper_pid",
    "original_driver_exit",
    "original_driver_pid",
    "case_result_file",
    "case_result_sha256",
    "parent_result_file",
    "parent_result_sha256",
    "wrapper_result",
    "wrapper_actual_exit",
    "native_stop_confirmed",
    "native_handles_closed",
    "ports_released",
    "older_failures_relabelled",
    "recorded_at",
}
TERMINAL_V3_KEYS = TERMINAL_V2_KEYS | {"wrapper_execution", "waiting_parent"}
EXECUTION_CAPTURE_KEYS = {
    "contract",
    "status",
    "captured_at",
    "wrapper_original_file",
    "wrapper_original_sha256",
    "driver_original_file",
    "driver_original_sha256",
    "observer_pid",
    "no_service_controls",
    "no_http_sql_source",
    "original_natives",
}
EXECUTION_RESULT_KEYS = EXECUTION_CAPTURE_KEYS | {
    "actual_exit_codes",
    "finished_at",
    "native_handles_closed",
    "recorded_at",
}
WAIT_CAPTURE_KEYS = {
    "contract",
    "status",
    "parent_original_file",
    "parent_original_sha256",
    "wrapper_original_file",
    "wrapper_original_sha256",
    "captured_at",
    "observer_pid",
    "no_http_sql_or_controls",
    "native_handle_closed",
    "original_native",
}
WAIT_RESULT_KEYS = WAIT_CAPTURE_KEYS | {"actual_exit_code", "exit_observed_at", "recorded_at"}


class Rejected(ValueError):
    def __init__(self, code="EXISTING_RECOVERY_UNCONFIRMED"):
        super().__init__(code)
        self.code = code


def require(value, code="EXISTING_RECOVERY_UNCONFIRMED"):
    if not value:
        raise Rejected(code)


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def digest(content):
    return hashlib.sha256(content).hexdigest()


def _pairs(values):
    result = {}
    for key, value in values:
        require(key not in result, "EXISTING_EVIDENCE_DUPLICATE_KEY")
        result[key] = value
    return result


def strict_json(content, cap):
    require(type(content) is bytes and 0 < len(content) <= cap)
    return json.loads(
        content.decode("utf-8"),
        object_pairs_hook=_pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(Rejected()),
    )


def valid_plan(value):
    require(type(value) is dict and set(value) == PLAN_KEYS and value["contract"] == CONTRACT)
    require(type(value["root"]) is str and Path(value["root"]).is_absolute())
    for key in ("deployment_id", "legacy_run_id"):
        require(type(value[key]) is str and re.fullmatch(r"[0-9a-f]{32}", value[key]))
    require(
        type(value["deployment_sha256"]) is str
        and re.fullmatch(r"[0-9a-f]{64}", value["deployment_sha256"])
    )
    require(type(value["evidence"]) is dict and set(value["evidence"]) == EVIDENCE)
    for ref in value["evidence"].values():
        valid_reference(ref)
    expected = value["expectations"]
    require(type(expected) is dict and set(expected) == EXPECTATIONS)
    require(
        all(type(expected[k]) is int and expected[k] == 96 for k in ("rule_count", "command_count"))
    )
    require(expected["rule_count"] == expected["command_count"])
    require(
        all(
            type(expected[k]) is bool
            for k in ("require_nonempty_events", "require_unexpired_withdrawal")
        )
    )
    return value


def valid_reference(ref):
    require(type(ref) is dict and set(ref) == {"path", "sha256", "bytes"})
    require(type(ref["path"]) is str and Path(ref["path"]).is_absolute())
    require(type(ref["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", ref["sha256"]))
    require(type(ref["bytes"]) is int and 0 < ref["bytes"] <= MAX_EVIDENCE)
    return ref


def read_reference(ref, root):
    from laicai.market.monitor_runtime import regular_bytes
    from laicai.platform import local_control as control

    valid_reference(ref)
    path = control._unlinked(Path(ref["path"]))
    require(evidence_location(path, root))
    content = regular_bytes(path, MAX_EVIDENCE)
    require(
        len(content) == ref["bytes"] and digest(content) == ref["sha256"],
        "EXISTING_EVIDENCE_SEAL_MISMATCH",
    )
    return strict_json(content, MAX_EVIDENCE), content


def evidence_location(path, root):
    return any(path.is_relative_to(base) for base in (root, REPO / ".local", REPO / "artifacts"))


def rows(values, key):
    require(type(values) is list)
    result = {}
    for value in values:
        require(
            type(value) is dict
            and type(value.get(key)) is str
            and bool(value[key])
            and value[key] not in result
        )
        result[value[key]] = value
    return result


def reference_history(value, expected):
    require(type(value) is dict and set(value) == set(HISTORY))
    quotes, rules, events, commands = (
        rows(value[k], "request_id" if k == "intraday_commands" else "id") for k in HISTORY
    )
    require(len(rules) == expected["rule_count"] and len(commands) == expected["command_count"])
    require(
        bool(quotes) and all(row["last_quote_id"] is not None for row in rules.values()),
        "EXISTING_NONEMPTY_BASELINES_REQUIRED",
    )
    for rule in rules.values():
        require(rule["last_quote_id"] in quotes)
        require(quotes[rule["last_quote_id"]]["instrument_id"] == rule["instrument_id"])
    require(
        not expected["require_nonempty_events"] or bool(events), "EXISTING_EVENT_COVERAGE_PENDING"
    )
    require(
        all(
            event["payload"]["quote_id"] in quotes
            and event["payload"]["previous_quote_id"] in quotes
            for event in events.values()
        )
    )
    return {
        "quotes": len(quotes),
        "rules": len(rules),
        "commands": len(commands),
        "events": len(events),
        "all_original_baselines_nonempty": True,
    }


def reference_snapshot(value, history):
    require(type(value) is dict and set(value) == {"tables", "sequences"})
    tables, sequences = value["tables"], value["sequences"]
    require(
        type(tables) is dict
        and len(tables) == 79
        and (set(HISTORY) | {"intraday_runtime"}) <= set(tables)
    )
    require(type(sequences) is dict and len(sequences) == 15)
    for table, entry in tables.items():
        require(type(table) is str and re.fullmatch(r"[a-z][a-z0-9_]*", table))
        require(type(entry) is dict and set(entry) == {"count", "sha256"})
        require(type(entry["count"]) is int and entry["count"] >= 0)
        require(type(entry["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]))
        require(table not in history or entry["count"] == len(history[table]))
    for name, entry in sequences.items():
        require(type(name) is str and re.fullmatch(r"[a-z][a-z0-9_]*", name))
        require(
            type(entry) is list
            and len(entry) == 2
            and type(entry[0]) is int
            and type(entry[1]) is bool
        )
    return value


def child_exit(value, code, *, kind=None):
    """Admit an original held-Popen/Native receipt, never a selected return code."""
    from laicai.platform import local_control as control

    require(
        type(value) is dict
        and set(value)
        == {
            "contract",
            "kind",
            "pid",
            "exit_code",
            "finished_at",
            "native",
            "native_handles_closed",
            "original_native_admitted",
            "files",
            "native_exit_code",
        }
    )
    require(value["contract"] == "original-child-exit/v1")
    require(type(code) is int and code in (0, 4))
    require(type(value["pid"]) is int and 0 < value["pid"] < 2**32)
    require(type(value["exit_code"]) is int and value["exit_code"] == code)
    require(type(value["native_exit_code"]) is int and value["native_exit_code"] == code)
    require(value["native_handles_closed"] is True and value["original_native_admitted"] is True)
    require(control._native(value["native"])["pid"] == value["pid"])
    require(kind is None or value["kind"] == kind)
    require(type(value["files"]) is dict and set(value["files"]) == {"stdout.bin", "stderr.bin"})
    for stamp in value["files"].values():
        require(type(stamp) is dict and set(stamp) == {"bytes", "sha256"})
        require(type(stamp["bytes"]) is int and 0 <= stamp["bytes"] <= MAX_EVIDENCE)
        require(type(stamp["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", stamp["sha256"]))
    require(control.clock(value["finished_at"]) <= control.clock(control.now()))
    return value


def child_stdio(value, directory, root):
    """Reopen the original bytes; EOF or a receipt's claim is not sufficient."""
    from laicai.market.monitor_runtime import regular_bytes
    from laicai.platform import local_control as control

    directory = control._unlinked(directory)
    require(evidence_location(directory, root))
    for name, stamp in value["files"].items():
        content = regular_bytes(directory / name, MAX_EVIDENCE)
        require(len(content) == stamp["bytes"] and digest(content) == stamp["sha256"])


def terminal_v2(plan, loaded, binding, extra):
    return terminal_admission(plan, loaded, binding, extra, version=2)


def terminal_v3(plan, loaded, binding, extra):
    return terminal_admission(plan, loaded, binding, extra, version=3)


def original_document(path, sealed, root):
    from laicai.market import monitor_runtime as profile
    from laicai.platform import local_control as control

    path = control._unlinked(Path(path))
    require(evidence_location(path, root))
    require(type(sealed) is str and re.fullmatch(r"[0-9a-f]{64}", sealed))
    raw = profile.regular_bytes(path, control.CAP)
    require(digest(raw) == sealed, "EXISTING_EXECUTION_ORIGINAL_MISMATCH")
    return strict_json(raw, control.CAP), raw


def execution_chain_v3(plan, loaded, binding, wrapper_actual, code, extra):
    """Admit separately held originals; a parent PID alone grants no bridge."""
    from laicai.market import monitor_runtime as profile
    from laicai.platform import local_control as control

    terminal, driver = loaded["terminal"], loaded["parent_result"]
    execution, execution_raw = read_reference(terminal["wrapper_execution"], binding.root)
    waiting, waiting_raw = read_reference(terminal["waiting_parent"], binding.root)
    require(type(execution) is dict and set(execution) == EXECUTION_RESULT_KEYS)
    require(type(waiting) is dict and set(waiting) == WAIT_RESULT_KEYS)
    require(
        execution["contract"] == "original-wrapper-execution-observation/v1"
        and execution["status"] == "original_exits_observed"
    )
    require(
        waiting["contract"] == "original-wait-python-native-observation/v1"
        and waiting["status"] == "original_exit_observed"
    )
    require(
        execution["no_service_controls"] is True
        and execution["no_http_sql_source"] is True
        and waiting["no_http_sql_or_controls"] is True
    )
    for value in (execution, waiting):
        require(type(value["observer_pid"]) is int and 0 < value["observer_pid"] < 2**32)
    roles = {"launcher", "interpreter", "driver"}
    require(
        type(execution["original_natives"]) is dict and set(execution["original_natives"]) == roles
    )
    require(
        type(execution["actual_exit_codes"]) is dict
        and set(execution["actual_exit_codes"]) == roles
    )
    require(
        type(execution["native_handles_closed"]) is dict
        and set(execution["native_handles_closed"]) == roles
    )
    require(all(value is True for value in execution["native_handles_closed"].values()))
    for role in roles:
        control._native(execution["original_natives"][role])
        require(
            type(execution["actual_exit_codes"][role]) is int
            and execution["actual_exit_codes"][role] == (0 if role == "driver" else code)
        )
    require(
        waiting["native_handle_closed"] is True
        and type(waiting["actual_exit_code"]) is int
        and waiting["actual_exit_code"] == code
    )
    wait_native = control._native(waiting["original_native"])
    launcher, interpreter, child = (
        execution["original_natives"][r] for r in ("launcher", "interpreter", "driver")
    )
    require(launcher == wrapper_actual["native"] and child == driver["native"])
    require(
        launcher["parent_pid"] == wait_native["pid"]
        and interpreter["parent_pid"] == launcher["pid"]
        and child["parent_pid"] == interpreter["pid"]
    )
    require(len({n["pid"] for n in (wait_native, launcher, interpreter, child)}) == 4)
    require(
        wait_native["created_at_ticks"]
        < launcher["created_at_ticks"]
        < interpreter["created_at_ticks"]
        < child["created_at_ticks"]
    )
    require(
        control._same_path(launcher["image"], binding.effective_document["python"])
        and control._same_path(child["image"], binding.effective_document["python"])
    )
    require(
        control._same_path(interpreter["image"], sys._base_executable)
        and control._same_path(wait_native["image"], interpreter["image"])
    )
    execution_path, wait_path = (
        Path(terminal[k]["path"]) for k in ("wrapper_execution", "waiting_parent")
    )
    require(
        execution_path.name == "wrapper-execution-result.json"
        and wait_path.name == "wait-python-native-result.json"
        and execution_path.parent == wait_path.parent
    )
    require(
        control._same_path(
            execution["wrapper_original_file"],
            Path(terminal["wrapper_actual_exit"]["path"]).parent / "original-native.json",
        )
    )
    require(
        control._same_path(
            execution["driver_original_file"],
            Path(plan["evidence"]["parent_result"]["path"]).parent / "original-native.json",
        )
    )
    require(
        control._same_path(waiting["wrapper_original_file"], execution["wrapper_original_file"])
        and waiting["wrapper_original_sha256"] == execution["wrapper_original_sha256"]
    )
    require(
        control._same_path(waiting["parent_original_file"], wait_path.parent / "parent-native.json")
    )
    wrapper_original, wrapper_raw = original_document(
        execution["wrapper_original_file"], execution["wrapper_original_sha256"], binding.root
    )
    driver_original, driver_raw = original_document(
        execution["driver_original_file"], execution["driver_original_sha256"], binding.root
    )
    parent_original, parent_raw = original_document(
        waiting["parent_original_file"], waiting["parent_original_sha256"], binding.root
    )
    require(
        type(parent_original) is dict
        and set(parent_original) == {"at", "native"}
        and control._native(parent_original["native"]) == wait_native
    )
    for original, native, kind, script in (
        (wrapper_original, launcher, "frozen-below-wrapper", "run_tencent_below_acceptance.py"),
        (driver_original, child, "owner-driver", "verify_tencent_monitor_live.py"),
    ):
        require(
            type(original) is dict
            and set(original)
            == {"args", "contract", "kind", "native", "parent_pid", "pid", "started_at"}
        )
        require(
            original["contract"] == "original-child-launch/v1"
            and original["kind"] == kind
            and control._native(original["native"]) == native
        )
        require(
            type(original["pid"]) is int
            and original["pid"] == native["pid"]
            and type(original["parent_pid"]) is int
            and original["parent_pid"] == native["parent_pid"]
        )
        args = original["args"]
        require(type(args) is list and all(type(v) is str for v in args) and len(args) == 11)
        require(
            control._same_path(args[0], binding.effective_document["python"])
            and args[1:3] == ["-I", "-B"]
            and control._same_path(args[3], REPO / "scripts" / script)
        )
        require(args[4:6] == ["--run", "--root"] and control._same_path(args[6], binding.root))
        if kind == "owner-driver":
            require(args[7:] == ["--target-direction", "cross_below", "--samples", "4"])
        else:
            require(
                args[7] == "--output"
                and control._same_path(args[8], Path(terminal["wrapper_result"]["path"]).parent)
                and args[9] == "--static-dir"
                and control._same_path(args[10], binding.effective_document["static_dir"])
            )
    require(
        control.clock(parent_original["at"])
        <= control.clock(wrapper_original["started_at"])
        <= control.clock(driver_original["started_at"])
    )
    capture = execution_path.with_name("wrapper-execution-captured.json")
    wait_capture = wait_path.with_name("wait-python-native-captured.json")
    capture_raw = profile.regular_bytes(capture, control.CAP)
    wait_capture_raw = profile.regular_bytes(wait_capture, control.CAP)
    captured, wait_captured = (
        strict_json(raw, control.CAP) for raw in (capture_raw, wait_capture_raw)
    )
    require(
        type(captured) is dict
        and set(captured) == EXECUTION_CAPTURE_KEYS
        and captured["status"] == "unconfirmed"
    )
    require(
        type(wait_captured) is dict
        and set(wait_captured) == WAIT_CAPTURE_KEYS
        and wait_captured["status"] == "unconfirmed"
        and wait_captured["native_handle_closed"] is False
    )
    require(
        canonical(captured)
        == canonical(
            {k: ("unconfirmed" if k == "status" else execution[k]) for k in EXECUTION_CAPTURE_KEYS}
        )
    )
    require(
        canonical(wait_captured)
        == canonical(
            {
                k: (
                    "unconfirmed"
                    if k == "status"
                    else False
                    if k == "native_handle_closed"
                    else waiting[k]
                )
                for k in WAIT_CAPTURE_KEYS
            }
        )
    )
    case_end = control.clock(loaded["case_result"]["finished_at"])
    require(
        control.clock(driver_original["started_at"])
        <= control.clock(execution["captured_at"])
        <= case_end
        <= control.clock(execution["finished_at"])
        <= control.clock(execution["recorded_at"])
        <= control.clock(terminal["recorded_at"])
    )
    require(
        control.clock(wrapper_original["started_at"])
        <= control.clock(waiting["captured_at"])
        <= case_end
        <= control.clock(waiting["exit_observed_at"])
        <= control.clock(waiting["recorded_at"])
        <= control.clock(terminal["recorded_at"])
    )
    extra.update(
        wrapper_execution=execution_raw,
        waiting_parent=waiting_raw,
        execution_capture=capture_raw,
        waiting_capture=wait_capture_raw,
        wrapper_original=wrapper_raw,
        driver_original=driver_raw,
        waiting_original=parent_raw,
    )


def terminal_admission(plan, loaded, binding, extra, *, version):
    """New closed boundary: pending wrapper4 is distinct from real-below wrapper0."""
    from laicai.platform import local_control as control

    case, parent, terminal = (loaded[k] for k in ("case_result", "parent_result", "terminal"))
    require(version in (2, 3))
    require(
        type(terminal) is dict
        and set(terminal) == (TERMINAL_V2_KEYS if version == 2 else TERMINAL_V3_KEYS)
    )
    require(terminal["contract"] == f"monitor-existing-legacy-terminal/v{version}")
    code = (
        terminal["original_wrapper_exit"] if version == 3 else terminal["observed_outer_exec_exit"]
    )
    require(type(code) is int and code in (0, 4))
    require(type(terminal["observed_outer_exec_exit"]) is int)
    require(terminal["observed_outer_exec_exit"] == (code if version == 2 or code == 0 else 1))
    require(
        type(terminal["original_wrapper_exit"]) is int and terminal["original_wrapper_exit"] == code
    )
    require(type(terminal["original_driver_exit"]) is int and terminal["original_driver_exit"] == 0)
    child_exit(parent, 0, kind="owner-driver")
    require(
        type(terminal["original_driver_pid"]) is int
        and terminal["original_driver_pid"] == parent["pid"]
    )
    wrapper, wrapper_raw = read_reference(terminal["wrapper_result"], binding.root)
    actual, actual_raw = read_reference(terminal["wrapper_actual_exit"], binding.root)
    child_exit(actual, code, kind="frozen-below-wrapper")
    require(
        type(terminal["original_wrapper_pid"]) is int
        and terminal["original_wrapper_pid"] == actual["pid"]
    )
    if version == 2:
        require(parent["native"]["parent_pid"] == actual["pid"])
    else:
        execution_chain_v3(plan, loaded, binding, actual, code, extra)
    require(wrapper["contract"] == "real-below-browser-orchestration/v1")
    require(wrapper["target_direction"] == "cross_below" and wrapper["sample_limit"] == 4)
    require(control._same_path(wrapper["root"], binding.root))
    require(
        wrapper["errors"] == []
        and type(wrapper["selected_return_code"]) is int
        and wrapper["selected_return_code"] == code
    )
    require(canonical(wrapper["driver_exit"]) == canonical(parent))
    case_ref = plan["evidence"]["case_result"]
    require(control._same_path(wrapper["case_result"]["file"], case_ref["path"]))
    require(wrapper["case_result"]["sha256"] == case_ref["sha256"])
    require(wrapper["case_result"]["run_id"] == plan["legacy_run_id"])
    require(wrapper["case_result"]["status"] == case["status"])
    require(case["target_met"] is (code == 0))
    require(wrapper["status"] == ("verified" if code == 0 else "target_pending"))
    require(case["status"] == ("real_source_and_cross_verified" if code == 0 else "target_pending"))
    expected_stages = {"fresh", "candidate", "expired"} if code == 0 else {"fresh"}
    require(type(wrapper["stages"]) is dict and set(wrapper["stages"]) == expected_stages)
    require(all(stage["status"] == "passed" for stage in wrapper["stages"].values()))
    require(code != 4 or len(case["samples"]) == 4)
    require(
        control.clock(case["finished_at"])
        <= control.clock(wrapper["finished_at"])
        <= control.clock(actual["finished_at"])
        <= control.clock(terminal["recorded_at"])
        <= control.clock(control.now())
    )
    require(
        control._same_path(
            Path(terminal["wrapper_result"]["path"]).parent / "driver/actual-exit.json",
            plan["evidence"]["parent_result"]["path"],
        )
    )
    child_stdio(parent, Path(plan["evidence"]["parent_result"]["path"]).parent, binding.root)
    child_stdio(actual, Path(terminal["wrapper_actual_exit"]["path"]).parent, binding.root)
    extra.update(wrapper_result=wrapper_raw, wrapper_actual_exit=actual_raw)
    return {
        "wrapper_actual_exit": code,
        "driver_actual_exit": 0,
        **(
            {
                "observed_tool_ps_exit": terminal["observed_outer_exec_exit"],
                "original_waiting_python_exit": code,
            }
            if version == 3
            else {}
        ),
    }


def exact_history(reference, current):
    require(set(reference) == set(HISTORY) and set(current) == set(HISTORY) | {"intraday_runtime"})
    for table in ("intraday_quotes", "intraday_commands", "intraday_events"):
        key = "request_id" if table == "intraday_commands" else "id"
        before, after = rows(reference[table], key), rows(current[table], key)
        require(set(before) == set(after), "EXISTING_UNKNOWN_HISTORY_TAIL")
        require(
            all(canonical(row) == canonical(after[key]) for key, row in before.items()),
            "EXISTING_IMMUTABLE_HISTORY_CHANGED",
        )
    before, after = rows(reference["intraday_rules"], "id"), rows(current["intraday_rules"], "id")
    require(set(before) == set(after))
    for key, original in before.items():
        require(
            original["last_quote_id"] is not None and after[key]["last_quote_id"] is None,
            "EXISTING_BASELINE_NOT_CLEARED",
        )
        require(
            canonical({k: v for k, v in original.items() if k != "last_quote_id"})
            == canonical({k: v for k, v in after[key].items() if k != "last_quote_id"}),
            "EXISTING_RULE_CHANGED",
        )
    return {
        "full_immutable_history_equal": True,
        "rules_preserved": len(before),
        "nonempty_baselines_cleared": len(before),
        "unknown_tail": False,
    }


def withdrawn_monitor(monitor, reference):
    """Compare every returned historical field; GET cannot renew its deadline."""
    from laicai.platform import local_control as control

    require(
        monitor["contract"] == "intraday-monitor/v2" and monitor["quote_status"] == "unavailable"
    )
    require(
        monitor["collection_interval_seconds"] == 300 and monitor["poll_interval_seconds"] == 60
    )
    require(monitor["time_policy"] == "five-minute-snapshot/v1")
    require(not any(item["last_price"] is not None for item in monitor["instruments"]))
    events = rows(reference["intraday_events"], "id")
    visible = rows(monitor["alerts"], "id")
    require(set(visible) <= set(events))
    require(bool(visible) == bool(events))
    require(
        type(monitor["has_more_alerts"]) is bool
        and monitor["has_more_alerts"] == (len(events) > len(visible))
    )
    unexpired = []
    for identity, event in visible.items():
        require(event["active"] is False)
        original = {k: v for k, v in events[identity]["payload"].items() if k != "rule_snapshot"}
        original.setdefault("time_policy", "minute-monitor/v1")
        require(
            canonical({k: v for k, v in event.items() if k != "active"}) == canonical(original),
            "EXISTING_EVENT_RENEWED",
        )
        if control.clock(event["valid_until"]) > control.clock(monitor["checked_at"]):
            unexpired.append(identity)
    return unexpired


def legacy_evidence(plan, loaded, binding, *, extra=None):
    from laicai.platform import local_control as control

    case, parent, terminal = (loaded[k] for k in ("case_result", "parent_result", "terminal"))
    require(
        case["contract"] == "tencent-live-acceptance/v1"
        and case["status"] in {"real_source_and_cross_verified", "target_pending"}
    )
    require(case["target_direction"] == "cross_below" and case["run_id"] == plan["legacy_run_id"])
    require(
        control._same_path(case["root"], binding.root)
        and case["profile_sha256"] == binding.base_seal
    )
    require(case["stop_confirmed"] is True and case["all_native_closed"] is True)
    require(case["ports_released"] is True)
    require(type(case["original_launcher_exit"]) is int and case["original_launcher_exit"] == 0)
    require(
        case["production_modified"] is False
        and case["quotes_or_clocks_modified"] is False
        and case["test_rules_only"] is True
        and case["sequences_unchanged"] is True
    )
    require(not any(key in case for key in ("original_error_code", "cleanup_error_code")))
    if terminal["contract"] == "monitor-existing-legacy-terminal/v3":
        exit_coverage = terminal_v3(plan, loaded, binding, extra if extra is not None else {})
    elif terminal["contract"] == "monitor-existing-legacy-terminal/v2":
        exit_coverage = terminal_v2(plan, loaded, binding, extra if extra is not None else {})
    else:
        require(
            parent["contract"] == "live-runner-parent-result/v1"
            and type(parent["exit_code"]) is int
            and parent["exit_code"] == 0
        )
        require(terminal["contract"] == "live-runner-collected-terminal/v1")
        require(
            all(
                type(terminal[k]) is int and terminal[k] == 0
                for k in ("observed_outer_exec_exit", "original_runner_exit")
            )
        )
        require(
            terminal["original_runner_pid"] == parent["original_runner_pid"]
            and type(parent["original_runner_pid"]) is int
        )
        exit_coverage = {"outer_and_original_runner_exits": 0}
    require(
        terminal["native_handles_closed"] is True
        and terminal["native_stop_confirmed"] is True
        and terminal["ports_released"] is True
        and terminal["older_failures_relabelled"] is False
    )
    for key in ("case_result", "parent_result"):
        ref = plan["evidence"][key]
        require(control._same_path(terminal[key + "_file"], ref["path"]))
        require(terminal[key + "_sha256"] == ref["sha256"])
    for key in ("case_result", "ledger", "database_snapshot"):
        require(Path(plan["evidence"][key]["path"]).is_relative_to(Path(case["output"])))
    require(
        control._same_path(Path(case["output"]).parent, binding.root / "live-source-acceptance")
    )
    require(
        control._same_path(
            plan["evidence"]["case_result"]["path"], Path(case["output"]) / "result.json"
        )
    )
    require(
        type(case["samples"]) is list and 3 <= len(case["samples"]) <= case["sample_limit"] == 4
    )
    require(
        control._same_path(
            plan["evidence"]["ledger"]["path"],
            Path(case["output"]) / f"ledger-{len(case['samples'])}.json",
        )
    )
    require(
        control._same_path(
            plan["evidence"]["database_snapshot"]["path"],
            Path(case["output"]) / "database-after.json",
        )
    )
    event_rows = rows(loaded["ledger"]["intraday_events"], "id")
    event_ids = set(event_rows)
    real_events = rows(case["real_cross_events"], "id")
    require(set(real_events) <= event_ids)
    require(
        all(
            canonical(event) == canonical(event_rows[key]["payload"])
            for key, event in real_events.items()
        )
    )
    targets = rows(case["target_cross_events"], "id")
    require(
        set(targets) <= set(real_events)
        and all(
            e["direction"] == "cross_below" and canonical(e) == canonical(real_events[key])
            for key, e in targets.items()
        )
    )
    require(type(case["target_met"]) is bool and case["target_met"] == bool(targets))
    require((case["status"] == "real_source_and_cross_verified") == bool(targets))
    require(
        control.clock(binding.deployment_document["created_at"])
        <= control.clock(case["finished_at"])
    )
    require(control.clock(case["finished_at"]) <= control.clock(control.now()))
    return {
        "legacy_status": case["status"],
        "target_direction": "cross_below",
        "actual_below_verified": case["status"] == "real_source_and_cross_verified"
        and case["target_met"] is True,
        **exit_coverage,
    }


def cold_module():
    path = REPO / "scripts/verify_monitor_recovery.py"
    spec = importlib.util.spec_from_file_location("sealed_existing_cold_helpers", path)
    require(spec is not None and spec.loader is not None)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, digest(path.read_bytes())


def load_inputs(path, expected_sha):
    from laicai.market import monitor_deployment as deployment
    from laicai.market import monitor_runtime as profile
    from laicai.platform import local_control as control

    require(type(expected_sha) is str and re.fullmatch(r"[0-9a-f]{64}", expected_sha))
    plan, sealed = control._read(Path(path))
    require(sealed == expected_sha, "EXISTING_PLAN_SEAL_MISMATCH")
    valid_plan(plan)
    binding = deployment.load(
        plan["root"], plan["deployment_id"], expected_seal=plan["deployment_sha256"]
    )
    require(
        control._same_path(
            binding.root.parent, Path(os.environ["LOCALAPPDATA"]) / "LaicaiMonitorTests"
        )
    )
    identity = binding.bootstrap["identity"]
    require(
        identity["owner"] == "laicai_test_monitor_owner"
        and re.fullmatch(r"laicai_test_monitor_[0-9a-f]{12,32}", identity["database"])
    )
    admission = binding.deployment_document["admission"]
    require(admission["kind"] == "live-base" and admission["run_id"] == plan["legacy_run_id"])
    require(
        not any(
            (binding.root / n).exists()
            for n in (
                "supervisions",
                "supervisor-active.json",
                "supervisor-last.json",
                "supervisor-control",
                "source-cadence",
                "existing-recovery-acceptance",
            )
        )
    )
    loaded, originals = {}, {}
    for name, ref in plan["evidence"].items():
        loaded[name], originals[name] = read_reference(ref, binding.root)
    extra = {}
    coverage = legacy_evidence(plan, loaded, binding, extra=extra)
    originals.update(extra)
    history = reference_history(loaded["ledger"], plan["expectations"])
    reference_snapshot(loaded["database_snapshot"], loaded["ledger"])
    events = loaded["ledger"]["intraday_events"]
    if plan["expectations"]["require_unexpired_withdrawal"]:
        require(
            any(control.clock(e["payload"]["valid_until"]) > datetime.now(UTC) for e in events),
            "EXISTING_UNEXPIRED_WITHDRAWAL_PENDING",
        )
    for name, ref in plan["evidence"].items():
        require(profile.regular_bytes(Path(ref["path"]), MAX_EVIDENCE) == originals[name])
    if extra:
        reopened = {}
        admit = (
            terminal_v3
            if loaded["terminal"]["contract"] == "monitor-existing-legacy-terminal/v3"
            else terminal_v2
        )
        admit(plan, loaded, binding, reopened)
        require(reopened == extra, "EXISTING_EVIDENCE_SEAL_MISMATCH")
    return SimpleNamespace(
        plan=plan,
        seal=sealed,
        binding=binding,
        loaded=loaded,
        originals=originals,
        coverage=coverage,
        history=history,
    )


def acceptance_type(cold):
    class ExistingAcceptance(cold.Acceptance):
        def __init__(self, inputs, output):
            super().__init__(inputs.binding, output, cold.helpers(), wait_source_seconds=0)
            self.inputs = inputs
            self.baseline, self.reference = (
                inputs.loaded["database_snapshot"],
                inputs.loaded["ledger"],
            )
            self.proof.update(
                contract="monitor-existing-recovery-acceptance/v1",
                plan_sha256=inputs.seal,
                rule_coverage="sealed_nonempty_reference",
                source_acceptance=inputs.coverage,
                reference_counts=inputs.history,
                source_success_claimed=False,
                rules_or_thresholds_changed=False,
                candidate_withdrawal_coverage="pending",
            )
            self.proof["limitations"] = [
                "No new source/market/multi-day/OS reboot or Task retry proof",
                "Expired events cannot prove unexpired-candidate withdrawal",
            ]

        def normal_stop(self, owner, label):
            super().normal_stop(owner, label)
            # The final journal is read after every owned process has actually
            # exited; a pre-STOP observation cannot rule out a late attempt.
            source = self.summary(owner)
            cold.write(self.output / f"{label}-final-source.json", source)
            self.proof.setdefault("source_after_normal_stop", []).append(source)

        def stage(self, owner, label):
            self.current_owned(owner)
            identity = self.profile.inspect_database(self.raw_url, self.binding.bootstrap)
            require(identity == self.binding.bootstrap["identity"])
            current = self.ledger()
            history = exact_history(self.reference, current)
            database = self.snapshot(self.settings(database_url=self.raw_url))
            delta = cold.database_delta(self.baseline, database)
            require(
                set(delta["changed_tables"]) <= {"intraday_rules", "intraday_runtime"},
                "EXISTING_UNKNOWN_HISTORY_TAIL",
            )
            local = f"http://127.0.0.1:{self.binding.bootstrap['local_port']}"
            monitor = self.http.request(local)
            monitor_body = dict(self.http.latest)
            unexpired = withdrawn_monitor(monitor, self.reference)
            reference_events = rows(self.reference["intraday_events"], "id")
            if not self.proof["stages"]:
                self.proof["candidate_withdrawal_coverage"] = (
                    "visible_unexpired_withdrawn"
                    if unexpired
                    else "historical_expired_only"
                    if reference_events
                    else "not_covered_empty_reference"
                )
                require(
                    not self.inputs.plan["expectations"]["require_unexpired_withdrawal"]
                    or unexpired,
                    "EXISTING_UNEXPIRED_WITHDRAWAL_PENDING",
                )
            from laicai.platform.runtime_identity import expected_identity

            expected = expected_identity(
                self.host.safe_settings(
                    self.raw_url, self.binding.bootstrap, self.binding.effective_document
                )[0]
            )
            runtime = self.http.request(local, "/api/v1/runtime")
            runtime_body = dict(self.http.latest)
            runtime = cold.startup_runtime(runtime, expected, owner.ticket[3]["created_at"])
            require(runtime["source_fingerprint"] == self.binding.effective_source_hash)
            public = self.http.request(f"http://127.0.0.1:{self.binding.bootstrap['public_port']}")
            public_body = dict(self.http.latest)
            require(
                public["quote_status"] == "unconfigured"
                and public["source_id"] is None
                and public["instruments"] == public["rules"] == public["alerts"] == []
            )
            source = self.summary(owner)
            self.current_owned(owner)
            require(self.profile.inspect_database(self.raw_url, self.binding.bootstrap) == identity)
            require(
                self.snapshot(self.settings(database_url=self.raw_url)) == database,
                "EXISTING_GET_CHANGED_DATABASE",
            )
            reset, reset_sha = self.control._read(owner.ticket[1] / "baseline-reset.json")
            require(
                reset["baselines_cleared"] is True
                and reset["current_withdrawn"] is True
                and reset["immutable_history_modified"] is False
                and reset["engine_cleanup_confirmed"] is True
            )
            record = {
                "label": label,
                "supervision": cold.supervisor_signature(owner.sup),
                "ticket": cold.child_signature(owner.ticket),
                "original_natives": owner.current,
                "database_identity": identity,
                "history": history,
                "database_delta": delta,
                "all_79_tables_and_15_sequences_same_across_get": True,
                "source": source,
                "runtime": runtime,
                "runtime_body": runtime_body,
                "monitor_body": monitor_body,
                "public_body": public_body,
                "public_scope": "local_public_app_only",
                "visible_unexpired_withdrawn": unexpired,
                "baseline_reset_sha256": reset_sha,
                "checked_at": cold.now(),
            }
            cold.write(self.output / f"{label}-ledger.json", current)
            cold.write(self.output / f"{label}-database.json", database)
            cold.write(self.output / f"{label}.json", record)
            self.proof["stages"].append(record)
            self.emit(
                label,
                rules=history["rules_preserved"],
                source_attempts=source["upstream_attempts_total"],
            )
            return current

    return ExistingAcceptance


def run(path, expected_sha):
    from laicai.market import monitor_deployment as deployment
    from laicai.market.monitor_windows import StoreLease
    from laicai.platform import local_control as control

    inputs = load_inputs(path, expected_sha)
    binding, root = inputs.binding, inputs.binding.root
    with StoreLease(root):
        deployment.activation_admission(binding)
    parent = control._private(root / "existing-recovery-acceptance", create=True)
    output = control._private(parent / uuid4().hex, create=True)
    cold, dependency_sha = cold_module()
    app = acceptance_type(cold)(inputs, output)
    cold.write(output / "plan.json", control.encode(inputs.plan))
    for name, content in inputs.originals.items():
        cold.write(output / f"original-{name}.json", content)
    app.proof["cold_dependency_sha256"] = dependency_sha
    cold.write(output / "intent.json", app.proof)
    active, primary = None, None
    try:
        app.supervisor.set_desired(binding, "running")
        active = app.start("supervisor-1")
        app.stage(active, "generation-1-existing")
        old_generation, old_roles = active.generation, dict(cold.roles(active.ticket))
        app.fault(active, "host_exit", "host-fault")
        exits = app.wait_old(active, old_roles, "host-fault")
        require(
            exits["host"]["actual_exit_code"] == exits["host_launcher"]["actual_exit_code"] == 86
        )
        active = app.await_generation(active, previous=old_generation.name)
        app.archive(old_generation, "host-fault")
        app.close(active, old_roles)
        app.stage(active, "generation-2-host-recovered")
        app.proof["faults"].append(
            {"kind": "host_exit", "actual_host_exit": 86, "original_run_outcome": "unknown"}
        )
        old, old_generation, old_current = active, active.generation, dict(active.current)
        app.fault(old, "supervisor_exit", "supervisor-fault")
        require(old.child.wait(timeout=30) == 87)
        exits = app.wait_old(old, old_current, "supervisor-fault")
        require(
            exits["supervisor"]["actual_exit_code"]
            == exits["supervisor_launcher"]["actual_exit_code"]
            == 87
        )
        require(not any(control._listeners(port) for port in app.supervisor._ports(binding)))
        active = None
        active = app.start("supervisor-2")
        app.archive(old_generation, "supervisor-fault")
        app.close(old, old_current)
        require(not old.natives)
        old.closed = True
        app.stage(active, "generation-3-supervisor-recovered")
        app.proof["faults"].append(
            {
                "kind": "supervisor_exit",
                "actual_supervisor_exit": 87,
                "kernel_kill_on_close_observed": True,
                "original_run_outcome": "unknown",
            }
        )
        app.normal_stop(active, "normal-stop-1")
        active = None
        app.stopped_probe()
        app.supervisor.set_desired(binding, "running")
        active = app.start("supervisor-3")
        app.stage(active, "generation-4-explicit-resume")
        app.normal_stop(active, "normal-stop-2")
        active = None
        app.proof.update(
            status="nonempty_history_recovery_verified", desired_stopped_probe="verified"
        )
    except BaseException as error:
        primary = (
            error.code
            if isinstance(error, (Rejected, cold.Rejected))
            else "EXISTING_RECOVERY_UNCONFIRMED"
        )
        app.proof["original_error_code"] = primary
    finally:
        if active is not None and not active.closed:
            try:
                app.normal_stop(active, "separate-exception-stop")
            except BaseException:
                app.proof["cleanup_error_code"] = "EXISTING_ORIGINAL_STOP_UNCONFIRMED"
        _RETAINED.extend(owner for owner in app.owners if not owner.closed)
        _RETAINED.extend(app.pending_launches)
        try:
            app.http.client.close()
        except BaseException:
            app.proof["cleanup_error_code"] = "EXISTING_HTTP_CLOSE_UNCONFIRMED"
        closed = not app.pending_launches and all(owner.closed for owner in app.owners)
        if primary is not None or "cleanup_error_code" in app.proof or not closed:
            app.proof["status"] = "unconfirmed"
        app.proof.update(all_original_owners_closed=closed, finished_at=cold.now())
        cold.write(output / "result.json", app.proof)
    app.emit("finished", status=app.proof["status"])
    return 0 if app.proof["status"] != "unconfirmed" else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--plan-sha256")
    args = parser.parse_args(argv)
    if not args.run:
        parser.print_help()
        return 0
    try:
        from laicai.platform.safe_logging import configure_safe_logging

        configure_safe_logging()
        require(args.plan is not None and args.plan_sha256 is not None)
        return run(args.plan, args.plan_sha256)
    except BaseException:
        print('{"status":"unconfirmed","code":"EXISTING_RECOVERY_UNCONFIRMED"}', flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
