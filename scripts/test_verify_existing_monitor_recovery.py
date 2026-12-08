"""Pure sealed-history admission failures; no source, service, Task or SQL."""

import importlib.util
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "existing_recovery_under_test", Path(__file__).with_name("verify_existing_monitor_recovery.py")
)
recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recovery)


def ledger():
    return {
        "intraday_quotes": [
            {"id": "q1", "instrument_id": "SSE:510300", "payload": {"price": "4.10"}},
            {"id": "q2", "instrument_id": "SSE:510300", "payload": {"price": "4.09"}},
        ],
        "intraday_rules": [
            {
                "id": f"r{i}",
                "instrument_id": "SSE:510300",
                "last_quote_id": "q2",
                "version": 1,
                "enabled": True,
                "payload": {"threshold": "4.095", "direction": "cross_below"},
            }
            for i in range(96)
        ],
        "intraday_commands": [
            {"request_id": f"c{i}", "request_hash": "original", "payload": {"rule": f"r{i}"}}
            for i in range(96)
        ],
        "intraday_events": [
            {
                "id": "event",
                "payload": {
                    "id": "event",
                    "name": "原名称",
                    "quote_id": "q2",
                    "previous_quote_id": "q1",
                    "direction": "cross_below",
                    "threshold": "4.095",
                    "price": "4.09",
                    "quote_at": "2020-01-02T00:00:00+00:00",
                    "valid_until": "2020-01-02T00:03:00+00:00",
                    "time_policy": "five-minute-snapshot/v1",
                    "rule_snapshot": {"id": "r0"},
                },
            }
        ],
    }


def expected():
    return {
        "rule_count": 96,
        "command_count": 96,
        "require_nonempty_events": True,
        "require_unexpired_withdrawal": False,
    }


def resumed(reference):
    current = deepcopy(reference)
    for rule in current["intraday_rules"]:
        rule["last_quote_id"] = None
    current["intraday_runtime"] = [{"id": "collector", "status": "unavailable"}]
    return current


def monitor(reference):
    return {
        "contract": "intraday-monitor/v2",
        "quote_status": "unavailable",
        "collection_interval_seconds": 300,
        "poll_interval_seconds": 60,
        "time_policy": "five-minute-snapshot/v1",
        "checked_at": "2020-01-02T00:04:00+00:00",
        "instruments": [{"instrument_id": "SSE:510300", "last_price": None}],
        "alerts": [
            dict({k: v for k, v in e["payload"].items() if k != "rule_snapshot"}, active=False)
            for e in reference["intraday_events"]
        ],
        "has_more_alerts": False,
    }


def stamp(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = recovery.canonical(value)
    path.write_bytes(raw)
    return {"path": str(path), "bytes": len(raw), "sha256": recovery.digest(raw)}


def child(directory, pid, parent, kind, code):
    directory.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, body in (("stdout.bin", b"original stdout\n"), ("stderr.bin", b"")):
        (directory / name).write_bytes(body)
        files[name] = {"bytes": len(body), "sha256": recovery.digest(body)}
    return {
        "contract": "original-child-exit/v1",
        "kind": kind,
        "pid": pid,
        "exit_code": code,
        "finished_at": "2020-01-02T00:06:00+00:00",
        "native": {
            "pid": pid,
            "parent_pid": parent,
            "image": str(directory / "python.exe"),
            "created_at_ticks": 123456789,
        },
        "native_handles_closed": True,
        "original_native_admitted": True,
        "native_exit_code": code,
        "files": files,
    }


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    root = tmp_path / "LaicaiMonitorTests" / ("a" * 32)
    output = root / "live-source-acceptance" / ("b" * 32)
    wrapper_output = root / "wrapper" / "below"
    history = ledger()
    case = {
        "contract": "tencent-live-acceptance/v1",
        "status": "real_source_and_cross_verified",
        "root": str(root),
        "output": str(output),
        "run_id": "c" * 32,
        "profile_sha256": "d" * 64,
        "target_direction": "cross_below",
        "target_met": True,
        "stop_confirmed": True,
        "all_native_closed": True,
        "ports_released": True,
        "original_launcher_exit": 0,
        "production_modified": False,
        "quotes_or_clocks_modified": False,
        "test_rules_only": True,
        "sequences_unchanged": True,
        "samples": [{}, {}, {}],
        "sample_limit": 4,
        "real_cross_events": [deepcopy(history["intraday_events"][0]["payload"])],
        "target_cross_events": [deepcopy(history["intraday_events"][0]["payload"])],
        "finished_at": "2020-01-02T00:04:00+00:00",
    }
    case_ref = stamp(output / "result.json", case)
    driver = child(wrapper_output / "driver", 101, 200, "owner-driver", 0)
    driver["finished_at"] = "2020-01-02T00:04:30+00:00"
    driver_ref = stamp(wrapper_output / "driver/actual-exit.json", driver)
    wrapper = {
        "contract": "real-below-browser-orchestration/v1",
        "status": "verified",
        "root": str(root),
        "target_direction": "cross_below",
        "sample_limit": 4,
        "errors": [],
        "stages": {s: {"status": "passed"} for s in ("fresh", "candidate", "expired")},
        "selected_return_code": 0,
        "driver_exit": driver,
        "case_result": {
            "file": case_ref["path"],
            "sha256": case_ref["sha256"],
            "run_id": case["run_id"],
            "status": case["status"],
        },
        "finished_at": "2020-01-02T00:05:00+00:00",
    }
    wrapper_ref = stamp(wrapper_output / "orchestration-result.json", wrapper)
    actual = child(root / "wrapper", 200, 300, "frozen-below-wrapper", 0)
    actual_ref = stamp(root / "wrapper/actual-exit.json", actual)
    terminal = {
        "contract": "monitor-existing-legacy-terminal/v2",
        "observed_outer_exec_exit": 0,
        "original_wrapper_exit": 0,
        "original_wrapper_pid": 200,
        "original_driver_exit": 0,
        "original_driver_pid": 101,
        "case_result_file": case_ref["path"],
        "case_result_sha256": case_ref["sha256"],
        "parent_result_file": driver_ref["path"],
        "parent_result_sha256": driver_ref["sha256"],
        "wrapper_result": wrapper_ref,
        "wrapper_actual_exit": actual_ref,
        "native_stop_confirmed": True,
        "native_handles_closed": True,
        "ports_released": True,
        "older_failures_relabelled": False,
        "recorded_at": "2020-01-02T00:07:00+00:00",
    }
    snapshot = {
        "tables": {f"t{i}": {"count": 1, "sha256": "1" * 64} for i in range(74)},
        "sequences": {f"s{i}": [1, False] for i in range(15)},
    }
    snapshot["tables"].update(
        {table: {"count": len(history[table]), "sha256": "1" * 64} for table in recovery.HISTORY}
    )
    snapshot["tables"]["intraday_runtime"] = {"count": 1, "sha256": "1" * 64}
    loaded = {
        "case_result": case,
        "parent_result": driver,
        "terminal": terminal,
        "ledger": history,
        "database_snapshot": snapshot,
    }
    refs = {
        "case_result": case_ref,
        "parent_result": driver_ref,
        "terminal": stamp(root / "wrapper/terminal.json", terminal),
        "ledger": stamp(output / "ledger-3.json", history),
        "database_snapshot": stamp(output / "database-after.json", snapshot),
    }
    plan = {
        "contract": recovery.CONTRACT,
        "root": str(root),
        "deployment_id": "e" * 32,
        "deployment_sha256": "f" * 64,
        "legacy_run_id": case["run_id"],
        "evidence": refs,
        "expectations": expected(),
    }
    binding = SimpleNamespace(
        root=root,
        base_seal=case["profile_sha256"],
        bootstrap={
            "identity": {
                "owner": "laicai_test_monitor_owner",
                "database": "laicai_test_monitor_" + "a" * 12,
            }
        },
        deployment_document={
            "created_at": "2020-01-02T00:00:00+00:00",
            "admission": {"kind": "live-base", "run_id": case["run_id"]},
        },
    )
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    return SimpleNamespace(
        root=root,
        output=output,
        plan=plan,
        loaded=loaded,
        binding=binding,
        wrapper=wrapper,
        actual=actual,
    )


def test_closed_plan_and_full_reference_have_96_nonempty_baselines(bundle):
    assert recovery.valid_plan(bundle.plan) is bundle.plan
    assert recovery.reference_history(bundle.loaded["ledger"], expected()) == {
        "quotes": 2,
        "rules": 96,
        "commands": 96,
        "events": 1,
        "all_original_baselines_nonempty": True,
    }


@pytest.mark.parametrize(
    "change",
    [
        "extra",
        "missing",
        "relative",
        "short_seal",
        "bool_count",
        "weaker_count",
        "extra_ref",
        "bool_bytes",
        "oversize",
        "nonbool_coverage",
    ],
)
def test_plan_cannot_weaken_coverage_or_evidence_boundary(bundle, change):
    value = deepcopy(bundle.plan)
    if change == "extra":
        value["resume"] = True
    elif change == "missing":
        del value["legacy_run_id"]
    elif change == "relative":
        value["evidence"]["ledger"]["path"] = "relative.json"
    elif change == "short_seal":
        value["deployment_sha256"] = "a"
    elif change == "bool_count":
        value["expectations"]["rule_count"] = True
    elif change == "weaker_count":
        value["expectations"].update(rule_count=1, command_count=1)
    elif change == "extra_ref":
        value["evidence"]["ledger"]["trusted"] = True
    elif change == "bool_bytes":
        value["evidence"]["ledger"]["bytes"] = True
    elif change == "oversize":
        value["evidence"]["ledger"]["bytes"] = recovery.MAX_EVIDENCE + 1
    else:
        value["expectations"]["require_nonempty_events"] = 1
    with pytest.raises(recovery.Rejected):
        recovery.valid_plan(value)


@pytest.mark.parametrize("body", [b'{"same":1,"same":2}', b'{"x":NaN}', b'{"x":Infinity}', b""])
def test_json_keeps_strict_duplicate_constant_and_nonempty_boundaries(body):
    with pytest.raises(recovery.Rejected):
        recovery.strict_json(body, recovery.MAX_EVIDENCE)


def test_large_evidence_keeps_32k_controls_unchanged(bundle):
    from laicai.platform import local_control as control

    body = {"payload": "x" * 40000}
    ref = stamp(bundle.root / "large.json", body)
    assert recovery.read_reference(ref, bundle.root)[0] == body
    with pytest.raises(control.ControlError):
        control._read(Path(ref["path"]))


@pytest.mark.parametrize("change", ["hash", "length", "outside", "hardlink"])
def test_original_reference_is_not_a_copy_or_an_unchecked_path(bundle, tmp_path, change):
    import os

    ref = deepcopy(bundle.plan["evidence"]["ledger"])
    if change == "hash":
        ref["sha256"] = "0" * 64
    elif change == "length":
        ref["bytes"] += 1
    elif change == "outside":
        ref = stamp(tmp_path / "foreign.json", {"x": 1})
    else:
        os.link(ref["path"], bundle.root / "extra-link.json")
    with pytest.raises(ValueError):
        recovery.read_reference(ref, bundle.root)


def test_full_sets_and_all_columns_survive_only_baseline_reset():
    original = ledger()
    assert recovery.exact_history(original, resumed(original)) == {
        "full_immutable_history_equal": True,
        "rules_preserved": 96,
        "nonempty_baselines_cleared": 96,
        "unknown_tail": False,
    }


@pytest.mark.parametrize(
    "change",
    [
        "quote_tail",
        "command_tail",
        "event_tail",
        "missing",
        "price",
        "deadline",
        "command",
        "threshold",
        "enabled",
        "version",
        "baseline",
        "rule_tail",
    ],
)
def test_recovery_rejects_unknown_tail_and_any_rewrite(change):
    original = ledger()
    value = resumed(original)
    if change.endswith("_tail") and change != "rule_tail":
        table = {
            "quote_tail": "intraday_quotes",
            "command_tail": "intraday_commands",
            "event_tail": "intraday_events",
        }[change]
        value[table].append({"request_id" if table == "intraday_commands" else "id": "tail"})
    elif change == "missing":
        value["intraday_quotes"].pop()
    elif change == "price":
        value["intraday_quotes"][0]["payload"]["price"] = "4.100"
    elif change == "deadline":
        value["intraday_events"][0]["payload"]["valid_until"] = "renewed"
    elif change == "command":
        value["intraday_commands"][0]["request_hash"] = "new"
    elif change == "threshold":
        value["intraday_rules"][0]["payload"]["threshold"] = "4.10"
    elif change == "enabled":
        value["intraday_rules"][0]["enabled"] = False
    elif change == "version":
        value["intraday_rules"][0]["version"] = 2
    elif change == "baseline":
        value["intraday_rules"][0]["last_quote_id"] = "q2"
    else:
        value["intraday_rules"].append({"id": "new", "last_quote_id": None})
    with pytest.raises(recovery.Rejected):
        recovery.exact_history(original, value)


@pytest.mark.parametrize(
    "change",
    ["empty", "wrong_instrument", "missing_quote", "empty_events", "duplicate", "wrong_count"],
)
def test_reference_requires_complete_bound_nonempty_baselines(change):
    value = ledger()
    if change == "empty":
        value["intraday_rules"][0]["last_quote_id"] = None
    elif change == "wrong_instrument":
        value["intraday_quotes"][1]["instrument_id"] = "other"
    elif change == "missing_quote":
        value["intraday_events"][0]["payload"]["previous_quote_id"] = "missing"
    elif change == "empty_events":
        value["intraday_events"] = []
    elif change == "duplicate":
        value["intraday_commands"][1] = value["intraday_commands"][0]
    else:
        value["intraday_commands"].pop()
    with pytest.raises(recovery.Rejected):
        recovery.reference_history(value, expected())


def test_expired_and_unexpired_withdrawal_are_separate_and_deadline_is_fixed():
    value = ledger()
    response = monitor(value)
    assert recovery.withdrawn_monitor(response, value) == []
    response["checked_at"] = "2020-01-02T00:02:00+00:00"
    assert recovery.withdrawn_monitor(response, value) == ["event"]
    assert (
        response["alerts"][0]["valid_until"]
        == value["intraday_events"][0]["payload"]["valid_until"]
    )


@pytest.mark.parametrize(
    "change",
    ["active", "name", "deadline", "price", "unknown", "newprice", "interval", "duplicate"],
)
def test_current_monitor_cannot_revive_or_rewrite_historical_candidate(change):
    value = ledger()
    response = monitor(value)
    if change == "active":
        response["alerts"][0]["active"] = True
    elif change == "name":
        response["alerts"][0]["name"] = "换名"
    elif change == "deadline":
        response["alerts"][0]["valid_until"] = "2020-01-02T00:10:00+00:00"
    elif change == "price":
        response["alerts"][0]["price"] = "4.090"
    elif change == "unknown":
        response["alerts"][0]["id"] = "other"
    elif change == "newprice":
        response["instruments"][0]["last_price"] = "4.09"
    elif change == "interval":
        response["collection_interval_seconds"] = 60
    else:
        response["alerts"].append(response["alerts"][0])
    with pytest.raises(recovery.Rejected):
        recovery.withdrawn_monitor(response, value)


def test_v2_original_wrapper_driver_and_stdio_all_admitted(bundle):
    extra = {}
    assert (
        recovery.legacy_evidence(bundle.plan, bundle.loaded, bundle.binding, extra=extra)[
            "actual_below_verified"
        ]
        is True
    )
    assert set(extra) == {"wrapper_result", "wrapper_actual_exit"}


@pytest.mark.parametrize(
    "change",
    [
        "outer_unknown",
        "outer_bool",
        "driver_nonzero",
        "driver_native_nonzero",
        "handle_unknown",
        "foreign_driver",
        "wrapper_nonzero",
        "pending_relabelled",
        "case_hash",
        "stdio_missing",
        "stdio_changed",
        "extra_terminal",
        "old_failure",
        "wrong_ledger",
        "target_above",
    ],
)
def test_original_terminal_never_admits_unknown_or_relabeled_failure(bundle, change):
    plan, loaded = deepcopy(bundle.plan), deepcopy(bundle.loaded)
    if change == "outer_unknown":
        loaded["terminal"]["observed_outer_exec_exit"] = None
    elif change == "outer_bool":
        loaded["terminal"]["observed_outer_exec_exit"] = False
    elif change == "driver_nonzero":
        loaded["parent_result"]["exit_code"] = 2
    elif change == "driver_native_nonzero":
        loaded["parent_result"]["native_exit_code"] = 2
    elif change == "handle_unknown":
        loaded["parent_result"]["native_handles_closed"] = False
    elif change == "foreign_driver":
        loaded["parent_result"]["native"]["parent_pid"] = 201
    elif change == "wrapper_nonzero":
        loaded["terminal"]["original_wrapper_exit"] = 2
    elif change == "pending_relabelled":
        loaded["case_result"]["target_met"] = False
    elif change == "case_hash":
        loaded["terminal"]["case_result_sha256"] = "0" * 64
    elif change == "stdio_missing":
        Path(plan["evidence"]["parent_result"]["path"]).with_name("stdout.bin").unlink()
    elif change == "stdio_changed":
        Path(loaded["terminal"]["wrapper_actual_exit"]["path"]).with_name("stderr.bin").write_bytes(
            b"new"
        )
    elif change == "extra_terminal":
        loaded["terminal"]["trust"] = True
    elif change == "old_failure":
        loaded["case_result"]["original_error_code"] = "unknown"
    elif change == "wrong_ledger":
        plan["evidence"]["ledger"]["path"] = str(bundle.output / "ledger-2.json")
    else:
        loaded["case_result"]["target_cross_events"][0]["direction"] = "cross_above"
    with pytest.raises((ValueError, OSError)):
        recovery.legacy_evidence(plan, loaded, bundle.binding)


def test_pending_wrapper4_keeps_actual_driver0_and_below_pending(bundle):
    loaded = deepcopy(bundle.loaded)
    case, terminal = loaded["case_result"], loaded["terminal"]
    case.update(status="target_pending", target_met=False, target_cross_events=[])
    case["real_cross_events"][0]["direction"] = "cross_above"
    loaded["ledger"]["intraday_events"][0]["payload"]["direction"] = "cross_above"
    case["samples"].append({})
    bundle.plan["evidence"]["ledger"]["path"] = str(bundle.output / "ledger-4.json")
    wrapper = deepcopy(bundle.wrapper)
    wrapper.update(status="target_pending", selected_return_code=4)
    wrapper["stages"] = {"fresh": {"status": "passed"}}
    wrapper["case_result"]["status"] = "target_pending"
    actual = deepcopy(bundle.actual)
    actual.update(exit_code=4, native_exit_code=4)
    terminal.update(observed_outer_exec_exit=4, original_wrapper_exit=4)
    terminal["wrapper_result"] = stamp(Path(terminal["wrapper_result"]["path"]), wrapper)
    terminal["wrapper_actual_exit"] = stamp(Path(terminal["wrapper_actual_exit"]["path"]), actual)
    coverage = recovery.legacy_evidence(bundle.plan, loaded, bundle.binding)
    assert coverage["actual_below_verified"] is False
    assert coverage["legacy_status"] == "target_pending"
    assert coverage["wrapper_actual_exit"] == 4 and coverage["driver_actual_exit"] == 0


@pytest.mark.parametrize("code", [0, 4, None, False])
def test_original_terminal_v1_keeps_its_exact_zero_exit_semantics(bundle, code):
    loaded = deepcopy(bundle.loaded)
    loaded["parent_result"] = {
        "contract": "live-runner-parent-result/v1",
        "exit_code": 0,
        "original_runner_pid": 101,
    }
    loaded["terminal"].update(
        contract="live-runner-collected-terminal/v1",
        original_runner_exit=code,
        original_runner_pid=101,
        observed_outer_exec_exit=code,
    )
    if type(code) is int and code == 0:
        assert (
            recovery.legacy_evidence(bundle.plan, loaded, bundle.binding)[
                "outer_and_original_runner_exits"
            ]
            == 0
        )
    else:
        with pytest.raises(recovery.Rejected):
            recovery.legacy_evidence(bundle.plan, loaded, bundle.binding)


@pytest.mark.parametrize(
    "change",
    [
        "missing_table",
        "extra_table",
        "table_count",
        "count_bool",
        "hash",
        "sequence_bool",
        "sequence_kind",
    ],
)
def test_reference_snapshot_is_complete_and_binds_history_counts(bundle, change):
    value = deepcopy(bundle.loaded["database_snapshot"])
    if change == "missing_table":
        del value["tables"]["t0"]
    elif change == "extra_table":
        value["tables"]["new"] = {"count": 0, "sha256": "1" * 64}
    elif change == "table_count":
        value["tables"]["intraday_rules"]["count"] = 95
    elif change == "count_bool":
        value["tables"]["t0"]["count"] = True
    elif change == "hash":
        value["tables"]["t0"]["sha256"] = "bad"
    elif change == "sequence_bool":
        value["sequences"]["s0"][0] = True
    else:
        value["sequences"]["s0"][1] = 0
    with pytest.raises(recovery.Rejected):
        recovery.reference_snapshot(value, bundle.loaded["ledger"])


def test_empty_event_coverage_must_be_explicit_without_weakening_rule_history():
    value = ledger()
    value["intraday_events"] = []
    coverage = expected()
    coverage["require_nonempty_events"] = False
    assert recovery.reference_history(value, coverage)["events"] == 0
    assert recovery.exact_history(value, resumed(value))["nonempty_baselines_cleared"] == 96


def test_non_strict_endpoint_event_remains_full_history_even_if_not_real_target(bundle):
    extra = deepcopy(bundle.loaded["ledger"]["intraday_events"][0])
    extra["id"] = extra["payload"]["id"] = "endpoint"
    bundle.loaded["ledger"]["intraday_events"].append(extra)
    assert (
        recovery.legacy_evidence(bundle.plan, bundle.loaded, bundle.binding)[
            "actual_below_verified"
        ]
        is True
    )


@pytest.mark.parametrize(
    "value", [[{"id": "same"}, {"id": "same"}], [{"id": ""}], [{"id": True}], {}]
)
def test_row_identity_never_allows_duplicate_empty_or_bool(value):
    with pytest.raises(recovery.Rejected):
        recovery.rows(value, "id")


def test_full_load_is_inert_and_keeps_original_bytes(bundle, monkeypatch):
    from laicai.market import monitor_deployment as deployment

    monkeypatch.setattr(deployment, "load", lambda *a, **k: bundle.binding)
    monkeypatch.setattr(deployment, "activation_admission", lambda _: pytest.fail("no activation"))
    plan_ref = stamp(bundle.root / "plan.json", bundle.plan)
    result = recovery.load_inputs(plan_ref["path"], plan_ref["sha256"])
    assert result.history["rules"] == 96
    assert len(result.originals) == 7
    assert (
        result.originals["ledger"] == Path(bundle.plan["evidence"]["ledger"]["path"]).read_bytes()
    )


@pytest.mark.parametrize(
    "change",
    ["plan_sha", "production", "fresh", "wrong_run", "supervision", "cadence", "retry_output"],
)
def test_load_never_adopts_live_v2_or_reuses_a_recovery_root(bundle, monkeypatch, change):
    from laicai.market import monitor_deployment as deployment

    if change == "production":
        bundle.binding.bootstrap["identity"]["owner"] = "daily_owner"
    elif change == "fresh":
        bundle.binding.deployment_document["admission"]["kind"] = "fresh-test"
    elif change == "wrong_run":
        bundle.binding.deployment_document["admission"]["run_id"] = "0" * 32
    elif change == "supervision":
        (bundle.root / "supervisions").mkdir()
    elif change == "cadence":
        (bundle.root / "source-cadence").mkdir()
    elif change == "retry_output":
        (bundle.root / "existing-recovery-acceptance").mkdir()
    monkeypatch.setattr(deployment, "load", lambda *a, **k: bundle.binding)
    ref = stamp(bundle.root / "plan.json", bundle.plan)
    with pytest.raises(ValueError):
        recovery.load_inputs(ref["path"], "0" * 64 if change == "plan_sha" else ref["sha256"])


def test_help_is_inert_and_run_requires_complete_explicit_inputs(monkeypatch, capsys):
    from laicai.platform import safe_logging

    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(recovery, "run", lambda *_: pytest.fail("no implicit run"))
    assert recovery.main([]) == 0
    assert "--run" in capsys.readouterr().out
    assert recovery.main(["--run"]) == 2
    assert "EXISTING_RECOVERY_UNCONFIRMED" in capsys.readouterr().out


def test_source_journal_is_rechecked_after_actual_normal_stop_not_just_before(tmp_path):
    calls = []

    class Original:
        def normal_stop(self, owner, label):
            calls.append("original_stop")
            owner.closed = True

    cold = SimpleNamespace(Acceptance=Original, write=lambda path, value: calls.append(path.name))
    cls = recovery.acceptance_type(cold)
    instance = object.__new__(cls)
    instance.output, instance.proof = tmp_path, {}

    def summary(owner):
        assert owner.closed is True
        calls.append("final_journal")
        return {"upstream_attempts_total": 0}

    instance.summary = summary
    instance.normal_stop(SimpleNamespace(closed=False), "normal-stop")
    assert calls == ["original_stop", "final_journal", "normal-stop-final-source.json"]
    assert instance.proof["source_after_normal_stop"] == [{"upstream_attempts_total": 0}]


@pytest.fixture
def v3_bundle(bundle):
    """Windows venv-launcher -> base-interpreter -> driver, without processes."""
    bundle = deepcopy(bundle)
    bundle.binding.effective_document = {
        "python": sys.executable,
        "static_dir": str(bundle.root / "static"),
    }
    parent = {"pid": 500, "parent_pid": 600, "created_at_ticks": 10, "image": sys._base_executable}
    launcher = {"pid": 200, "parent_pid": 500, "created_at_ticks": 20, "image": sys.executable}
    interpreter = {
        "pid": 400,
        "parent_pid": 200,
        "created_at_ticks": 30,
        "image": sys._base_executable,
    }
    driver = {"pid": 101, "parent_pid": 400, "created_at_ticks": 40, "image": sys.executable}
    bundle.loaded["parent_result"]["native"] = driver
    parent_ref = stamp(
        Path(bundle.plan["evidence"]["parent_result"]["path"]), bundle.loaded["parent_result"]
    )
    bundle.plan["evidence"]["parent_result"] = parent_ref
    bundle.actual["native"] = launcher
    terminal = bundle.loaded["terminal"]
    terminal.update(
        contract="monitor-existing-legacy-terminal/v3", parent_result_sha256=parent_ref["sha256"]
    )
    terminal["wrapper_actual_exit"] = stamp(
        Path(terminal["wrapper_actual_exit"]["path"]), bundle.actual
    )
    bundle.wrapper["driver_exit"] = bundle.loaded["parent_result"]
    terminal["wrapper_result"] = stamp(Path(terminal["wrapper_result"]["path"]), bundle.wrapper)
    wrapper_file = Path(terminal["wrapper_actual_exit"]["path"]).with_name("original-native.json")
    driver_file = Path(parent_ref["path"]).with_name("original-native.json")
    wrapper_args = [
        sys.executable,
        "-I",
        "-B",
        str(recovery.REPO / "scripts/run_tencent_below_acceptance.py"),
        "--run",
        "--root",
        str(bundle.root),
        "--output",
        str(Path(terminal["wrapper_result"]["path"]).parent),
        "--static-dir",
        bundle.binding.effective_document["static_dir"],
    ]
    driver_args = [
        sys.executable,
        "-I",
        "-B",
        str(recovery.REPO / "scripts/verify_tencent_monitor_live.py"),
        "--run",
        "--root",
        str(bundle.root),
        "--target-direction",
        "cross_below",
        "--samples",
        "4",
    ]
    refs = []
    for file, native, kind, args, when in (
        (wrapper_file, launcher, "frozen-below-wrapper", wrapper_args, "2020-01-02T00:01:00Z"),
        (driver_file, driver, "owner-driver", driver_args, "2020-01-02T00:01:01Z"),
    ):
        refs.append(
            stamp(
                file,
                {
                    "contract": "original-child-launch/v1",
                    "kind": kind,
                    "args": args,
                    "native": native,
                    "pid": native["pid"],
                    "parent_pid": native["parent_pid"],
                    "started_at": when,
                },
            )
        )
    observer_dir = Path(terminal["wrapper_actual_exit"]["path"]).parent.parent
    parent_ref = stamp(
        observer_dir / "parent-native.json", {"at": "2020-01-02T00:00:00Z", "native": parent}
    )
    execution = {
        "contract": "original-wrapper-execution-observation/v1",
        "status": "original_exits_observed",
        "captured_at": "2020-01-02T00:02:00Z",
        "wrapper_original_file": refs[0]["path"],
        "wrapper_original_sha256": refs[0]["sha256"],
        "driver_original_file": refs[1]["path"],
        "driver_original_sha256": refs[1]["sha256"],
        "observer_pid": 700,
        "no_service_controls": True,
        "no_http_sql_source": True,
        "original_natives": {"launcher": launcher, "interpreter": interpreter, "driver": driver},
        "actual_exit_codes": {"launcher": 0, "interpreter": 0, "driver": 0},
        "native_handles_closed": {"launcher": True, "interpreter": True, "driver": True},
        "finished_at": "2020-01-02T00:06:01Z",
        "recorded_at": "2020-01-02T00:06:02Z",
    }
    waiting = {
        "contract": "original-wait-python-native-observation/v1",
        "status": "original_exit_observed",
        "parent_original_file": parent_ref["path"],
        "parent_original_sha256": parent_ref["sha256"],
        "wrapper_original_file": refs[0]["path"],
        "wrapper_original_sha256": refs[0]["sha256"],
        "captured_at": "2020-01-02T00:02:30Z",
        "observer_pid": 800,
        "no_http_sql_or_controls": True,
        "native_handle_closed": True,
        "original_native": parent,
        "actual_exit_code": 0,
        "exit_observed_at": "2020-01-02T00:06:03Z",
        "recorded_at": "2020-01-02T00:06:04Z",
    }
    stamp(
        observer_dir / "wrapper-execution-captured.json",
        {
            k: "unconfirmed" if k == "status" else execution[k]
            for k in recovery.EXECUTION_CAPTURE_KEYS
        },
    )
    stamp(
        observer_dir / "wait-python-native-captured.json",
        {
            k: "unconfirmed"
            if k == "status"
            else False
            if k == "native_handle_closed"
            else waiting[k]
            for k in recovery.WAIT_CAPTURE_KEYS
        },
    )
    terminal["wrapper_execution"] = stamp(observer_dir / "wrapper-execution-result.json", execution)
    terminal["waiting_parent"] = stamp(observer_dir / "wait-python-native-result.json", waiting)
    bundle.plan["evidence"]["terminal"] = stamp(
        Path(bundle.plan["evidence"]["terminal"]["path"]), terminal
    )
    bundle.execution, bundle.waiting = execution, waiting
    return bundle


def refresh_aux(bundle):
    for field, value in (
        ("wrapper_execution", bundle.execution),
        ("waiting_parent", bundle.waiting),
    ):
        ref = bundle.loaded["terminal"][field]
        bundle.loaded["terminal"][field] = stamp(Path(ref["path"]), value)


def test_v3_actual_windows_shape_has_strict_four_original_natives(v3_bundle):
    extra = {}
    coverage = recovery.legacy_evidence(
        v3_bundle.plan, v3_bundle.loaded, v3_bundle.binding, extra=extra
    )
    assert coverage["observed_tool_ps_exit"] == coverage["original_waiting_python_exit"] == 0
    assert coverage["actual_below_verified"] is True
    assert set(extra) == {
        "wrapper_execution",
        "waiting_parent",
        "execution_capture",
        "waiting_capture",
        "wrapper_original",
        "driver_original",
        "waiting_original",
        "wrapper_result",
        "wrapper_actual_exit",
    }


def test_v3_complete_sealed_load_reopens_all_auxiliary_original_bytes(v3_bundle, monkeypatch):
    from laicai.market import monitor_deployment as deployment

    monkeypatch.setattr(deployment, "load", lambda *a, **k: v3_bundle.binding)
    monkeypatch.setattr(deployment, "activation_admission", lambda _: pytest.fail("no activation"))
    ref = stamp(v3_bundle.root / "plan-v3.json", v3_bundle.plan)
    inputs = recovery.load_inputs(ref["path"], ref["sha256"])
    assert inputs.history["rules"] == 96 and inputs.coverage["actual_below_verified"] is True
    assert len(inputs.originals) == 14
    assert (
        inputs.originals["wrapper_execution"]
        == Path(v3_bundle.loaded["terminal"]["wrapper_execution"]["path"]).read_bytes()
    )


def test_v3_captured_original_changed_during_full_load_never_reaches_activation(
    v3_bundle, monkeypatch
):
    from laicai.market import monitor_deployment as deployment

    monkeypatch.setattr(deployment, "load", lambda *a, **k: v3_bundle.binding)
    original = recovery.original_document
    calls = 0

    def changing(path, sealed, root):
        nonlocal calls
        value = original(path, sealed, root)
        calls += 1
        if calls == 3:
            Path(path).write_bytes(b'{"changed":true}')
        return value

    monkeypatch.setattr(recovery, "original_document", changing)
    ref = stamp(v3_bundle.root / "plan-v3.json", v3_bundle.plan)
    with pytest.raises(recovery.Rejected):
        recovery.load_inputs(ref["path"], ref["sha256"])


def test_v3_tool_ps1_is_only_original_wait4_wrapper4_driver0_pending(v3_bundle):
    case, terminal = v3_bundle.loaded["case_result"], v3_bundle.loaded["terminal"]
    case.update(status="target_pending", target_met=False, target_cross_events=[])
    case["samples"].append({})
    case["real_cross_events"] = []
    terminal.update(observed_outer_exec_exit=1, original_wrapper_exit=4)
    v3_bundle.plan["evidence"]["case_result"] = stamp(
        Path(v3_bundle.plan["evidence"]["case_result"]["path"]), case
    )
    terminal["case_result_sha256"] = v3_bundle.plan["evidence"]["case_result"]["sha256"]
    v3_bundle.plan["evidence"]["ledger"]["path"] = str(v3_bundle.output / "ledger-4.json")
    v3_bundle.wrapper.update(
        status="target_pending", selected_return_code=4, stages={"fresh": {"status": "passed"}}
    )
    v3_bundle.wrapper["case_result"].update(
        status="target_pending", sha256=terminal["case_result_sha256"]
    )
    terminal["wrapper_result"] = stamp(Path(terminal["wrapper_result"]["path"]), v3_bundle.wrapper)
    v3_bundle.actual.update(exit_code=4, native_exit_code=4)
    terminal["wrapper_actual_exit"] = stamp(
        Path(terminal["wrapper_actual_exit"]["path"]), v3_bundle.actual
    )
    v3_bundle.execution["actual_exit_codes"].update(launcher=4, interpreter=4)
    v3_bundle.waiting["actual_exit_code"] = 4
    refresh_aux(v3_bundle)
    coverage = recovery.legacy_evidence(v3_bundle.plan, v3_bundle.loaded, v3_bundle.binding)
    assert (
        coverage["legacy_status"] == "target_pending" and coverage["actual_below_verified"] is False
    )
    assert coverage["observed_tool_ps_exit"] == 1 and coverage["original_waiting_python_exit"] == 4


@pytest.mark.parametrize(
    "change",
    [
        "tool1_on_success",
        "tool4",
        "tool_bool",
        "wait2",
        "wait_unknown",
        "wait_bool",
        "wait_not_closed",
        "interp2",
        "driver2",
        "launcher_unknown",
        "native_not_closed",
        "foreign_interp",
        "reused_birth",
        "base_image",
        "extra_result",
        "extra_terminal",
        "capture_missing",
        "capture_changed",
        "wrong_original_sha",
        "parent_original_changed",
    ],
)
def test_v3_never_uses_tool1_or_parent_pid_as_unknown_failure_escape(v3_bundle, change):
    terminal = v3_bundle.loaded["terminal"]
    if change == "tool1_on_success":
        terminal["observed_outer_exec_exit"] = 1
    elif change == "tool4":
        terminal["observed_outer_exec_exit"] = 4
    elif change == "tool_bool":
        terminal["observed_outer_exec_exit"] = False
    elif change == "wait2":
        v3_bundle.waiting["actual_exit_code"] = 2
    elif change == "wait_unknown":
        v3_bundle.waiting["actual_exit_code"] = None
    elif change == "wait_bool":
        v3_bundle.waiting["actual_exit_code"] = False
    elif change == "wait_not_closed":
        v3_bundle.waiting["native_handle_closed"] = False
    elif change == "interp2":
        v3_bundle.execution["actual_exit_codes"]["interpreter"] = 2
    elif change == "driver2":
        v3_bundle.execution["actual_exit_codes"]["driver"] = 2
    elif change == "launcher_unknown":
        v3_bundle.execution["actual_exit_codes"]["launcher"] = None
    elif change == "native_not_closed":
        v3_bundle.execution["native_handles_closed"]["interpreter"] = False
    elif change == "foreign_interp":
        v3_bundle.execution["original_natives"]["interpreter"]["parent_pid"] = 999
    elif change == "reused_birth":
        v3_bundle.execution["original_natives"]["interpreter"]["created_at_ticks"] = 999
    elif change == "base_image":
        v3_bundle.execution["original_natives"]["interpreter"]["image"] = str(
            v3_bundle.root / "foreign.exe"
        )
    elif change == "extra_result":
        v3_bundle.execution["assumed"] = True
    elif change == "extra_terminal":
        terminal["assumed"] = True
    elif change == "capture_missing":
        Path(terminal["wrapper_execution"]["path"]).with_name(
            "wrapper-execution-captured.json"
        ).unlink()
    elif change == "capture_changed":
        stamp(
            Path(terminal["waiting_parent"]["path"]).with_name("wait-python-native-captured.json"),
            {},
        )
    elif change == "wrong_original_sha":
        v3_bundle.execution["wrapper_original_sha256"] = "0" * 64
    else:
        stamp(
            Path(v3_bundle.waiting["parent_original_file"]),
            {"at": "2020-01-02T00:00:00Z", "native": {}},
        )
    refresh_aux(v3_bundle)
    with pytest.raises((ValueError, OSError)):
        recovery.legacy_evidence(v3_bundle.plan, v3_bundle.loaded, v3_bundle.binding)


def test_v2_direct_contract_is_not_relaxed_for_a_venv_interpreter(v3_bundle):
    value = deepcopy(v3_bundle.loaded)
    value["terminal"] = {
        k: v for k, v in value["terminal"].items() if k in recovery.TERMINAL_V2_KEYS
    }
    value["terminal"]["contract"] = "monitor-existing-legacy-terminal/v2"
    with pytest.raises(recovery.Rejected):
        recovery.legacy_evidence(v3_bundle.plan, value, v3_bundle.binding)


def test_artifacts_is_an_explicit_evidence_directory_not_a_business_target(
    bundle, tmp_path, monkeypatch
):
    monkeypatch.setattr(recovery, "REPO", tmp_path / "repo")
    ref = stamp(recovery.REPO / "artifacts" / "test-owned/body.json", {"actual": "original"})
    assert recovery.read_reference(ref, bundle.root)[0] == {"actual": "original"}
    other = stamp(recovery.REPO / "other/body.json", {"actual": "foreign"})
    with pytest.raises(recovery.Rejected):
        recovery.read_reference(other, bundle.root)
