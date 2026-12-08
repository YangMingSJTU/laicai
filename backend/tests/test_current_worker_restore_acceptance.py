"""Offline coordinator protocol tests; every database/process boundary is doubled."""

import json
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

import current_worker_restore_acceptance as acceptance
import pytest
from current_worker_process_support import SETTING_GATES
from sqlalchemy.engine import make_url


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(
        acceptance.ADMIN_VARIABLE,
        "postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/"
        "laicai_test_current_restore_admin",
    )


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_opt_in_before_any_resource(monkeypatch, tmp_path, flag):
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    monkeypatch.delenv(flag)
    monkeypatch.setattr(acceptance, "source_settings", lambda: pytest.fail("admin"))
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.run_acceptance(tmp_path / "never-created")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("args,code", [([], 2), (["--help"], 0), (["--unknown"], 2)])
def test_explicit_command_before_resource(monkeypatch, args, code):
    monkeypatch.setattr(acceptance, "run_acceptance", lambda *_: pytest.fail("resource"))
    monkeypatch.setattr(acceptance, "source_settings", lambda: pytest.fail("admin"))
    assert acceptance.main(args) == code


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"drivername": "postgresql"},
        {"database": "laicai_local_20261020"},
        {"database": "laicai_test_process_" + "a" * 32},
        {"query": {"service": "other"}},
    ],
)
def test_exact_admin_placeholder_only(monkeypatch, opted_in, change):
    url = make_url(acceptance.os.environ[acceptance.ADMIN_VARIABLE]).set(**change)
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, url.render_as_string(hide_password=False))
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_TARGET_INVALID") as caught:
        acceptance.source_settings()
    assert "private-sentinel" not in str(caught.value)


@pytest.mark.parametrize("value", [None, "", "not-a-url"])
def test_invalid_or_missing_admin_redacted(monkeypatch, opted_in, value):
    if value is None:
        monkeypatch.delenv(acceptance.ADMIN_VARIABLE)
    else:
        monkeypatch.setenv(acceptance.ADMIN_VARIABLE, value)
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_TARGET_INVALID"):
        acceptance.source_settings()


@pytest.mark.parametrize("module", [acceptance, acceptance.fixture, acceptance.dividend])
def test_version_drift_refuses_before_database(monkeypatch, opted_in, module):
    monkeypatch.setattr(module, "SCHEMA_REVISION" if module is acceptance else "HEAD", "old")
    with pytest.raises(acceptance.AcceptanceRejected, match="CURRENT_VERSION_REQUIRED"):
        acceptance.source_settings()


def test_admin_settings_close_all_enabled_external_sources(monkeypatch, opted_in):
    for name in SETTING_GATES:
        monkeypatch.setenv("LAICAI_" + name.upper(), "1")
    settings = acceptance.source_settings()
    assert settings.static_dir is None
    assert not any(getattr(settings, name) for name in SETTING_GATES)
    assert "private-sentinel" not in repr(settings)


def test_nested_unknown_error_bridges_top_level_only_source_manager():
    nested = ExceptionGroup(
        "private-sentinel",
        [
            ValueError("raw-data"),
            ExceptionGroup(
                "inner", [acceptance.tools.ToolRejected("CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED")]
            ),
        ],
    )
    bridged = acceptance.source_context_error(nested)
    assert bridged is not nested
    assert bridged.code == "CURRENT_RESTORE_NESTED_OUTCOME_UNCONFIRMED"
    assert vars(bridged)["code"] in acceptance.PRESERVE_ERRORS
    assert "private-sentinel" not in str(bridged)


def test_ordinary_error_is_not_spuriously_preserved():
    ordinary = ExceptionGroup("raw", [ValueError("private"), RuntimeError("sentinel")])
    assert acceptance.source_context_error(ordinary) is ordinary
    assert not acceptance.error_is_preserved(ordinary)


@pytest.fixture
def pipeline(monkeypatch, tmp_path, opted_in):
    """Source fake deliberately matches the established TOP-LEVEL-only manager."""
    events = []
    failures = {}
    source_identity = {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 123,
        "owner": "laicai",
        "marker": "source-owner",
        "schema_revision": acceptance.HEAD,
        "table_count": 72,
        "trigger_count": 112,
        "trigger_hash": "b" * 64,
    }
    target_identity = {
        "database": "laicai_test_restore_" + "c" * 32,
        "oid": 124,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "target-owner",
    }
    fingerprint = {"logical": {"tables": 58}, "protection_and_sequences": {"hash": "d" * 64}}
    financial = {"strategy": {"cash": "70240"}, "benchmark": {"cash": "10720"}}
    source_settings, target_settings = object(), object()
    source = SimpleNamespace(name=source_identity["database"], settings=source_settings)
    target = SimpleNamespace(name=target_identity["database"], settings=target_settings)
    engines = {
        source_settings: SimpleNamespace(label="source"),
        target_settings: SimpleNamespace(label="target"),
    }
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    output = artifacts / ("current-worker-restore-20261020T120000Z-" + "e" * 32)
    monkeypatch.setattr(acceptance, "source_settings", lambda: source_settings)
    monkeypatch.setattr(acceptance, "utc_now", lambda: datetime(2026, 10, 20, 12, tzinfo=UTC))
    monkeypatch.setattr(acceptance, "external_sources_disabled", nullcontext)
    monkeypatch.setattr(acceptance.dividend.common, "check_runtime_window", lambda *_a, **_k: None)

    def maybe_fail(name):
        if name in failures:
            raise failures[name]

    @contextmanager
    def database_context(label, lease, codes, recursive):
        events.append(label + "-create")
        maybe_fail(label + "-setup")
        try:
            yield lease
        except BaseException as error:
            preserve = (
                acceptance.error_is_preserved(error)
                if recursive
                else vars(error).get("code") in codes
            )
            events.append(label + ("-retain" if preserve else "-drop"))
            maybe_fail(label + "-cleanup")
            raise
        else:
            events.append(label + "-drop")
            maybe_fail(label + "-cleanup")

    monkeypatch.setattr(
        acceptance,
        "isolated_process_database",
        lambda _s, *, preserve_on_error_codes: database_context(
            "source", source, preserve_on_error_codes, False
        ),
    )
    monkeypatch.setattr(
        acceptance.restore_database,
        "empty_restore_database",
        lambda _s, *, preserve_on_error_codes: database_context(
            "target", target, preserve_on_error_codes, True
        ),
    )

    def dispose(engine):
        events.append(engine.label + "-dispose")
        return failures.get(engine.label + "-dispose") is None

    monkeypatch.setattr(acceptance, "create_database_engine", engines.__getitem__)
    monkeypatch.setattr(acceptance, "_dispose", dispose)
    monkeypatch.setattr(
        acceptance.dividend,
        "wait_stopped",
        lambda engine: events.append(engine.label + "-no-sessions"),
    )
    monkeypatch.setattr(
        acceptance.dividend, "identity", lambda _e, _expected=None: deepcopy(source_identity)
    )

    def target_check(empty):
        events.append("target-empty" if empty else "target-identity")
        return deepcopy(target_identity)

    monkeypatch.setattr(acceptance.restore_database, "check_empty", lambda _l: target_check(True))
    monkeypatch.setattr(
        acceptance.restore_database, "check_identity", lambda _l: target_check(False)
    )

    def verify_tools():
        events.append("toolchain")
        maybe_fail("toolchain")
        return {"pg_dump": "17.11", "pg_restore": "17.11"}

    def prepare(_e, _l, _o, receipt):
        events.extend(["worker-1-stopped", "worker-2-stopped"])
        receipt["workers"] = {"final": deepcopy(financial), "worker_exit_confirmed": True}
        return {"database": source.name, "context_hash": "original-never-rewritten"}, datetime(
            2026, 10, 20, 12, tzinfo=UTC
        )

    def snapshot(engine):
        events.append(engine.label + "-snapshot")
        maybe_fail(engine.label + "-snapshot")
        return deepcopy(failures.get(engine.label + "-fingerprint", fingerprint))

    def read_financial(engine, descriptor, _started):
        events.append(engine.label + "-read-financial")
        assert descriptor["database"] == source.name
        assert descriptor["context_hash"] == "original-never-rewritten"
        return deepcopy(failures.get(engine.label + "-financial", financial))

    def dump(lease, directory, *, source_identity):
        events.append("dump")
        assert lease is source
        assert source_identity["oid"] == 123
        maybe_fail("dump")
        return acceptance.tools.BackupInfo(
            directory / "backup.dump", 50, "f" * 64, source.name, 123
        )

    def restore(lease, _backup):
        events.append("restore")
        assert lease is target
        maybe_fail("restore")

    monkeypatch.setattr(acceptance.tools, "verify_toolchain", verify_tools)
    monkeypatch.setattr(acceptance.tools, "dump_database", dump)
    monkeypatch.setattr(acceptance.tools, "restore_database", restore)
    monkeypatch.setattr(acceptance, "prepare_and_run", prepare)
    monkeypatch.setattr(acceptance.checks, "snapshot", snapshot)
    monkeypatch.setattr(acceptance, "read_financial", read_financial)
    return SimpleNamespace(
        output=output,
        events=events,
        failures=failures,
        source=source,
        target=target,
        source_identity=source_identity,
        target_identity=target_identity,
        engines=engines,
        fingerprint=fingerprint,
    )


def test_full_mock_pipeline_stops_writers_and_restores_once_into_empty_target(pipeline):
    receipt = acceptance.run_acceptance(pipeline.output)
    events = pipeline.events
    assert receipt["status"] == "passed"
    assert receipt["actual_dump_restore"] is True  # Doubled protocol, not a live assertion.
    assert receipt["restored_worker_started"] is False
    assert receipt["source"]["removed"] is receipt["target"]["removed"] is True
    assert receipt["source"]["cleanup_confirmed"] is receipt["target"]["cleanup_confirmed"] is True
    assert receipt["logical_match"] is receipt["financial_match"] is True
    assert receipt["read_only_unchanged"] is True
    assert (
        events.index("worker-2-stopped") < events.index("source-no-sessions") < events.index("dump")
    )
    assert (
        events.index("dump")
        < events.index("target-create")
        < events.index("target-empty")
        < events.index("restore")
    )
    assert (
        events.index("restore")
        < events.index("target-read-financial")
        < events.index("target-drop")
    )
    assert events.index("target-drop") < events.index("source-drop")
    assert events[events.index("target-drop") - 2] == "target-dispose"
    assert events[events.index("source-drop") - 1] == "source-dispose"
    saved = json.loads((pipeline.output / "receipt.json").read_text(encoding="utf-8"))
    assert saved == receipt
    assert "private-sentinel" not in json.dumps(saved)


@pytest.mark.parametrize("code", sorted(acceptance.tools.PRESERVE_ERRORS))
def test_unknown_restore_outcome_retains_both_owned_databases(pipeline, code):
    pipeline.failures["restore"] = acceptance.tools.ToolRejected(code)
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["primary_failure"]["code"] == code
    for role in ("source", "target"):
        assert receipt[role]["retained"] is True
        assert receipt[role]["removed"] is False
        assert role + "-retain" in pipeline.events
        assert role + "-drop" not in pipeline.events


def test_nested_unknown_restore_outcome_reaches_top_level_only_source_context(pipeline):
    pipeline.failures["restore"] = ExceptionGroup(
        "private-sentinel",
        [
            RuntimeError("raw rows"),
            ExceptionGroup(
                "inner", [acceptance.tools.ToolRejected("CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED")]
            ),
        ],
    )
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["terminal_failure"]["code"] == "CURRENT_RESTORE_NESTED_OUTCOME_UNCONFIRMED"
    assert receipt["source"]["retained"] is receipt["target"]["retained"] is True
    assert "source-drop" not in pipeline.events
    assert "target-drop" not in pipeline.events
    assert "private-sentinel" not in json.dumps(receipt)
    assert "raw rows" not in json.dumps(receipt)


def test_target_cleanup_failure_preserves_source_without_claiming_target_cleanup(pipeline):
    pipeline.failures["target-cleanup"] = RuntimeError("private-sentinel")
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["target"]["cleanup_confirmed"] is None
    assert receipt["target"].get("removed") is not True
    assert receipt["source"]["retained"] is True
    assert "source-drop" not in pipeline.events
    assert receipt["terminal_failure"]["code"] == "CURRENT_RESTORE_TARGET_CLEANUP_UNCONFIRMED"


def test_source_cleanup_failure_never_claims_success_or_confirmed_removal(pipeline):
    pipeline.failures["source-cleanup"] = RuntimeError("private-sentinel")
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["source"]["cleanup_confirmed"] is None
    assert receipt["source"].get("removed") is not True
    assert receipt["target"]["removed"] is True


@pytest.mark.parametrize("label", ["source", "target"])
def test_unknown_creation_result_is_never_reported_as_not_created_or_cleaned(pipeline, label):
    pipeline.failures[label + "-setup"] = RuntimeError("CREATE outcome unknown")
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt[label]["creation_attempted"] is True
    assert receipt[label]["created"] is None
    assert receipt[label]["cleanup_confirmed"] is None
    assert receipt[label].get("removed") is not True
    if label == "target":
        assert receipt["source"]["retained"] is True


def test_failed_toolchain_preflight_creates_no_database(pipeline):
    pipeline.failures["toolchain"] = acceptance.tools.ToolRejected(
        "CURRENT_RESTORE_TOOLCHAIN_INVALID"
    )
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["source"]["created"] is receipt["target"]["created"] is False
    assert pipeline.events == ["toolchain"]


@pytest.mark.parametrize("which", ["target-fingerprint", "target-financial", "source-financial"])
def test_wrong_restoration_is_rejected_and_known_contexts_cleaned(pipeline, which):
    pipeline.failures[which] = {"bad": "content"}
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["source"]["removed"] is True
    if which != "source-financial":
        assert receipt["target"]["removed"] is True
    assert not receipt.get("actual_dump_restore", False)


def test_post_read_mutation_is_rejected(pipeline, monkeypatch):
    call_count = 0

    def snapshot(engine):
        nonlocal call_count
        call_count += 1
        if engine.label == "target" and call_count >= 5:
            return {"mutated": True}
        return deepcopy(pipeline.fingerprint)

    monkeypatch.setattr(acceptance.checks, "snapshot", snapshot)
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["terminal_failure"]["code"] == "CURRENT_RESTORE_READ_CHANGED_DATABASE"
    assert receipt["source"]["removed"] is receipt["target"]["removed"] is True


@pytest.mark.parametrize("field", ["database", "oid"])
def test_distinct_target_identity_is_required(pipeline, field):
    pipeline.target_identity[field] = pipeline.source_identity[field]
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["terminal_failure"]["code"] == "CURRENT_RESTORE_DISTINCT_IDENTITIES_REQUIRED"
    assert "restore" not in pipeline.events


@pytest.mark.parametrize("label", ["source", "target"])
def test_parent_engine_dispose_unknown_preserves_owned_state(pipeline, label):
    pipeline.failures[label + "-dispose"] = RuntimeError("unknown")
    receipt = acceptance.run_acceptance(pipeline.output)
    assert receipt["status"] == "failed"
    assert receipt["source"]["retained"] is True
    if label == "target":
        assert receipt["target"]["retained"] is True
    assert "source-drop" not in pipeline.events


def test_existing_output_is_not_adopted(pipeline):
    pipeline.output.mkdir()
    with pytest.raises(acceptance.AcceptanceRejected, match="NEW_OUTPUT_REQUIRED"):
        acceptance.run_acceptance(pipeline.output)
    assert pipeline.events == []


def test_output_outside_artifacts_is_refused(pipeline):
    with pytest.raises(acceptance.AcceptanceRejected, match="NEW_OUTPUT_REQUIRED"):
        acceptance.run_acceptance(pipeline.output.parent.parent / "outside")
    assert pipeline.events == []
