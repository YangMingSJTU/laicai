"""Pure acceptance-oracle and original-ownership failures; no service or DB."""

import importlib.util
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

SPEC = importlib.util.spec_from_file_location(
    "verify_monitor_recovery_under_test", Path(__file__).with_name("verify_monitor_recovery.py")
)
recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recovery)


def ledger():
    return {
        "intraday_quotes": [{"id": "q", "payload": {"price": "1.20", "quote_at": "original"}}],
        "intraday_rules": [
            {
                "id": "r",
                "last_quote_id": "q",
                "version": 1,
                "payload": {"threshold": "1.25"},
                "enabled": True,
            }
        ],
        "intraday_commands": [
            {"request_id": "c", "request_hash": "original", "payload": {"rule": "r"}}
        ],
        "intraday_events": [{"id": "e", "payload": {"valid_until": "original"}}],
        "intraday_runtime": [{"id": "collector", "status": "ready"}],
    }


def test_full_history_is_preserved_while_only_rule_baseline_clears():
    before, after = ledger(), ledger()
    after["intraday_rules"][0]["last_quote_id"] = None
    after["intraday_runtime"][0]["status"] = "unavailable"
    assert recovery.unchanged_history(before, after) == {
        "immutable_prefix_preserved": True,
        "rules_preserved": 1,
        "commands_preserved": 1,
        "baselines_cleared": True,
    }


@pytest.mark.parametrize(
    "change",
    [
        "quote",
        "event",
        "command",
        "deleted",
        "rule_version",
        "rule_payload",
        "rule_enabled",
        "rule_added",
        "baseline",
    ],
)
def test_bad_or_unpreserved_facts_never_become_recovery_success(change):
    before, after = ledger(), ledger()
    after["intraday_rules"][0]["last_quote_id"] = None
    if change == "quote":
        after["intraday_quotes"][0]["payload"]["price"] = "1.2"
    elif change == "event":
        after["intraday_events"][0]["payload"]["valid_until"] = "renewed"
    elif change == "command":
        after["intraday_commands"][0]["request_hash"] = "different"
    elif change == "deleted":
        after["intraday_quotes"] = []
    elif change == "rule_version":
        after["intraday_rules"][0]["version"] = 2
    elif change == "rule_payload":
        after["intraday_rules"][0]["payload"]["threshold"] = "1.30"
    elif change == "rule_enabled":
        after["intraday_rules"][0]["enabled"] = False
    elif change == "rule_added":
        after["intraday_rules"].append({"id": "other", "last_quote_id": None})
    else:
        after["intraday_rules"][0]["last_quote_id"] = "q"
    with pytest.raises(recovery.Rejected):
        recovery.unchanged_history(before, after)


@pytest.mark.parametrize("values", [[{"id": "same"}, {"id": "same"}], [{"id": True}], {}])
def test_row_map_rejects_duplicates_and_bad_identity(values):
    with pytest.raises(recovery.Rejected):
        recovery.row_map(values, "id")


def database():
    tables = {table: {"count": 0, "sha256": "empty"} for table in recovery.TABLES}
    tables.update({f"fixed_{index}": {"count": 1, "sha256": "original"} for index in range(74)})
    return {"tables": tables, "sequences": {f"sequence_{index}": [1, False] for index in range(15)}}


def test_only_five_monitor_tables_may_change_and_all_sequences_remain_exact():
    before, after = database(), database()
    after["tables"]["intraday_runtime"] = {"count": 1, "sha256": "unavailable"}
    assert recovery.database_delta(before, after) == {
        "changed_tables": ["intraday_runtime"],
        "other_74_tables_unchanged": True,
        "sequences_unchanged": True,
    }


@pytest.mark.parametrize(
    "change",
    ["unrelated", "sequence", "missing_table", "extra_table", "missing_sequence", "extra_key"],
)
def test_database_delta_is_not_a_monitor_only_claim_when_other_state_changes(change):
    before, after = database(), database()
    if change == "unrelated":
        after["tables"]["fixed_0"]["sha256"] = "modified"
    elif change == "sequence":
        after["sequences"]["sequence_0"] = [2, True]
    elif change == "missing_table":
        del after["tables"]["fixed_0"]
    elif change == "extra_table":
        after["tables"]["foreign"] = {}
    elif change == "missing_sequence":
        del after["sequences"]["sequence_0"]
    else:
        after["unexpected"] = True
    with pytest.raises(recovery.Rejected):
        recovery.database_delta(before, after)


@pytest.mark.parametrize("change", ["parent", "child", "host_parent"])
def test_foreign_parent_or_venv_lineage_cannot_authorize_stop(change):
    launch = {"host": {"pid": 101, "parent_pid": 100}, "launcher": {"pid": 100, "parent_pid": 99}}
    if change == "parent":
        launch["launcher"]["parent_pid"] = 88
    elif change == "child":
        launch["launcher"]["pid"] = 77
    else:
        launch["host"]["parent_pid"] = 66
    with pytest.raises(recovery.Rejected):
        recovery.original_parent(launch, 100, 99)


def test_original_parent_is_not_inferred_from_process_image():
    launch = {"host": {"pid": 101, "parent_pid": 100}, "launcher": {"pid": 100, "parent_pid": 99}}
    assert recovery.original_parent(launch, 100, 99) == launch["launcher"]


@pytest.mark.parametrize("proven", [False, True])
def test_waiting_for_known_predecessor_requires_actual_previous_exit(proven):
    ticket = (Path("TEST-root"), Path("TEST-root/original"), "index", {"host": {}}, "launch", None)
    prior = SimpleNamespace(
        sup=ticket, exited_confirmed=proven, child=SimpleNamespace(poll=lambda: 87)
    )
    owner = object()
    if proven:
        assert recovery.predecessor_pending(ticket, owner, [prior]) is True
    else:
        with pytest.raises(recovery.Rejected):
            recovery.predecessor_pending(ticket, owner, [prior])


def test_foreign_supervisor_is_never_treated_as_a_known_predecessor():
    known = (Path("TEST-root"), Path("TEST-root/original"), "index", {"host": {}}, "launch", None)
    foreign = (Path("TEST-root"), Path("TEST-root/foreign"), "other", {"host": {}}, "other", None)
    prior = SimpleNamespace(
        sup=known, exited_confirmed=True, child=SimpleNamespace(poll=lambda: 87)
    )
    assert recovery.predecessor_pending(foreign, object(), [prior]) is False
    with pytest.raises(recovery.Rejected):
        recovery.original_parent(
            {"host": {"pid": 200, "parent_pid": 199}, "launcher": None}, 123, 99
        )


@pytest.mark.parametrize(
    "change", [None, "source", "database", "access", "missing", "uuid", "before"]
)
def test_actual_runtime_must_bind_complete_approved_startup_identity(change):
    expected = SimpleNamespace(
        schema_revision="0051_intraday_monitor",
        source_fingerprint="a" * 64,
        database_target_fingerprint="b" * 64,
        access_policy_fingerprint="c" * 64,
    )
    value = {
        "contract": "local-runtime/v2",
        "scope": "api_process",
        **vars(expected),
        "api_instance_id": str(uuid4()),
        "started_at": "2026-12-07T03:00:01+00:00",
    }
    if change == "source":
        value["source_fingerprint"] = "d" * 64
    elif change == "database":
        value["database_target_fingerprint"] = "d" * 64
    elif change == "access":
        value["access_policy_fingerprint"] = "d" * 64
    elif change == "missing":
        del value["contract"]
    elif change == "uuid":
        value["api_instance_id"] = "invalid"
    elif change == "before":
        value["started_at"] = "2026-12-07T02:59:59+00:00"
    if change is None:
        result = recovery.startup_runtime(value, expected, "2026-12-07T03:00:00+00:00")
        assert result["source_fingerprint"] == "a" * 64
    else:
        with pytest.raises(ValueError):
            recovery.startup_runtime(value, expected, "2026-12-07T03:00:00+00:00")


def cadence():
    binding = {
        "contract": "monitor-source-cadence-binding/v1",
        "profile_root": "TEST-owned-root",
        "provider": "tencent",
        "symbols": ["1.600519", "1.510300"],
    }
    binding["source_key"] = recovery.sha(recovery.raw(binding))
    record = {
        "contract": "monitor-source-cadence-record/v1",
        "source_key": binding["source_key"],
        "sequence": 0,
        "previous_sha256": None,
        "kind": "activation",
        "epoch": "a" * 32,
        "recorded_at": "2026-12-07T03:00:00+00:00",
        "monotonic_ns": "100",
        "not_before": "2026-12-07T03:05:00+00:00",
    }
    content = recovery.raw(record) + b"\n"
    head = {
        "contract": "monitor-source-cadence-head/v1",
        "source_key": binding["source_key"],
        "sequence": 0,
        "record_sha256": recovery.sha(content[:-1]),
        "journal_bytes": len(content),
        "tail_offset": 0,
    }
    return binding, record, content, head


def test_complete_cold_cadence_prefix_proves_zero_attempts_without_invented_summary():
    binding, record, content, head = cadence()
    result = recovery.cadence_prefix(content, binding, head)
    assert result["attempts"] == 0 and result["records"] == [record]
    assert result["journal_sha256"] == recovery.sha(content)


@pytest.mark.parametrize(
    "change",
    [
        "missing_tail",
        "truncated",
        "record_hash",
        "sequence",
        "previous",
        "extra",
        "head_bytes",
        "head_bool",
        "binding",
    ],
)
def test_bad_cadence_prefix_cannot_hide_an_upstream_attempt(change):
    binding, record, content, head = cadence()
    if change == "missing_tail":
        content += content
    elif change == "truncated":
        content = content[:-1]
    elif change == "record_hash":
        head["record_sha256"] = "f" * 64
    elif change == "sequence":
        record["sequence"] = True
        content = recovery.raw(record) + b"\n"
    elif change == "previous":
        record["previous_sha256"] = "f" * 64
        content = recovery.raw(record) + b"\n"
    elif change == "extra":
        record["extra"] = True
        content = recovery.raw(record) + b"\n"
    elif change == "head_bytes":
        head["journal_bytes"] += 1
    elif change == "head_bool":
        head["tail_offset"] = False
    else:
        binding["source_key"] = "f" * 64
    with pytest.raises(ValueError):
        recovery.cadence_prefix(content, binding, head)


def test_missing_run_option_is_read_only_help(monkeypatch, capsys):
    monkeypatch.setattr(recovery, "run", lambda *a, **k: pytest.fail("No work without --run"))
    assert recovery.main([]) == 0
    assert "--wait-source-seconds" in capsys.readouterr().out


def test_explicit_source_wait_is_passed_without_changing_production_interval(monkeypatch):
    called = []
    monkeypatch.setattr(recovery, "run", lambda *a, **k: called.append((a, k)) or 0)
    assert (
        recovery.main(
            [
                "--run",
                "--root",
                "TEST-owned",
                "--deployment",
                "d" * 32,
                "--wait-source-seconds",
                "1800",
            ]
        )
        == 0
    )
    assert called == [((Path("TEST-owned"), "d" * 32), {"wait_source_seconds": 1800})]


def test_created_parent_is_retained_when_native_capture_is_unknown(tmp_path, monkeypatch):
    child = SimpleNamespace(pid=123)
    app = recovery.Acceptance.__new__(recovery.Acceptance)
    app.output, app.root = tmp_path, tmp_path
    app.binding = SimpleNamespace(deployment_id="d" * 32)
    app.host = SimpleNamespace(child_environment=lambda: {})
    app.control = SimpleNamespace(
        NativeProcess=lambda pid: (_ for _ in ()).throw(ValueError("TEST denied"))
    )
    app.pending_launches, app.owners = [], []
    monkeypatch.setattr(recovery.subprocess, "Popen", lambda *a, **k: child)
    with pytest.raises(ValueError):
        app.start("TEST")
    assert app.pending_launches == [child] and not app.owners
    assert (tmp_path / "TEST-created-process.json").exists()


def test_unknown_current_ownership_never_calls_normal_stop(tmp_path):
    app = recovery.Acceptance.__new__(recovery.Acceptance)
    app.output = tmp_path
    app.current_owned = lambda owner: (_ for _ in ()).throw(recovery.Rejected("TEST foreign"))
    app.supervisor = SimpleNamespace(
        stop=lambda root: pytest.fail("No adoption of current occupant")
    )
    with pytest.raises(recovery.Rejected):
        app.normal_stop(object(), "TEST")
    assert not list(tmp_path.iterdir())


def test_fault_targets_only_original_captured_generation_not_discovered_replacement(tmp_path):
    generation = tmp_path / "original-generation"
    generation.mkdir()
    app = recovery.Acceptance.__new__(recovery.Acceptance)
    app.output, app.root, app.binding = tmp_path, tmp_path, object()
    app.current_owned = lambda owner: None
    app.emit = lambda *a, **k: None
    saved = []
    app.control = SimpleNamespace(_write=lambda path, value: saved.append((path, value)))
    app.supervisor = SimpleNamespace(
        _test_scope=lambda binding: None,
        inject_test_fault=lambda *a: pytest.fail("Do not discover another generation"),
    )
    sup = (tmp_path, tmp_path / "supervisor", "index", {"host": {}}, "original-sup-sha", None)
    child = (tmp_path, tmp_path / "original-run", "index", {}, "launch", {}, "ready")
    owner = SimpleNamespace(sup=sup, ticket=child, generation=generation)
    app.fault(owner, "host_exit", "TEST-fault")
    assert len(saved) == 1 and saved[0][0] == generation / "TEST-FAULT"
    assert saved[0][1]["generation_id"] == generation.name
    assert saved[0][1]["supervision_sha256"] == "original-sup-sha"


@pytest.mark.parametrize("code", [259, None, False])
def test_old_native_must_actually_exit_without_bool_coercion(tmp_path, code):
    app = recovery.Acceptance.__new__(recovery.Acceptance)
    app.output = tmp_path
    identity = {"pid": 123}
    owner = SimpleNamespace(natives={123: SimpleNamespace(wait=lambda deadline: code)})
    with pytest.raises(recovery.Rejected):
        app.wait_old(owner, {"host": identity}, "TEST")
    assert not list(tmp_path.iterdir())


def test_old_immutable_prefix_order_is_irrelevant_but_complete_rows_are_not():
    before, after = ledger(), ledger()
    before["intraday_quotes"].append({"id": "q2", "payload": {"price": "2"}})
    after["intraday_quotes"] = list(reversed(deepcopy(before["intraday_quotes"])))
    after["intraday_rules"][0]["last_quote_id"] = None
    assert recovery.unchanged_history(before, after)["immutable_prefix_preserved"] is True
