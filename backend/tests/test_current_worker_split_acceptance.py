"""Offline coordinator checks: no PostgreSQL, source, subprocess or Worker IO."""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_split_acceptance as acceptance
import pytest
from process_database_support import RedactedEnvironment
from sqlalchemy.engine import make_url


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    for name in ("create_database_engine", "isolated_process_database", "owned_worker"):
        monkeypatch.setattr(
            acceptance, name, Mock(side_effect=AssertionError("resource forbidden"))
        )


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(
        acceptance.ADMIN_VARIABLE,
        "postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/"
        "laicai_test_worker_split_admin",
    )


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_no_opt_in_has_no_output_or_resources(monkeypatch, tmp_path, opted_in, flag):
    monkeypatch.delenv(flag)
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.run_acceptance(tmp_path / "priced", "missing")
    assert list(tmp_path.iterdir()) == []
    acceptance.create_database_engine.assert_not_called()
    acceptance.isolated_process_database.assert_not_called()


@pytest.mark.parametrize("args,code", [([], 2), (["--help"], 0), (["--unknown"], 2)])
def test_explicit_command_is_required_before_resources(monkeypatch, args, code):
    monkeypatch.setattr(acceptance, "run_all", Mock(side_effect=AssertionError("resource")))
    assert acceptance.main(args) == code
    acceptance.run_all.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"database": "laicai_local_20261020"},
        {"database": "laicai_test_worker_dividend_admin"},
        {"database": "laicai_test_worker_valuation_admin"},
        {"query": {"service": "foreign"}},
        {"password": ""},
    ],
)
def test_exact_admin_placeholder_only(monkeypatch, opted_in, change):
    url = make_url(acceptance.os.environ[acceptance.ADMIN_VARIABLE]).set(**change)
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, url.render_as_string(hide_password=False))
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_TARGET_INVALID") as caught:
        acceptance.source_settings()
    assert "private-sentinel" not in str(caught.value)


def test_settings_explicitly_close_all_five_gates_and_static(monkeypatch, opted_in):
    for key in acceptance.SETTING_GATES:
        monkeypatch.setenv("LAICAI_" + key.upper(), "1")
    monkeypatch.setenv("LAICAI_STATIC_DIR", "untrusted-static")
    settings = acceptance.source_settings()
    assert settings.static_dir is None
    assert all(getattr(settings, key) is False for key in acceptance.SETTING_GATES)
    assert "private-sentinel" not in repr(settings)


@pytest.mark.parametrize("key", ["SCHEMA_REVISION", "COVERAGE"])
def test_current_head_and_complete_scan_contract_required(monkeypatch, opted_in, key):
    monkeypatch.setattr(acceptance, key, "0033_stock_profiles" if key == "SCHEMA_REVISION" else ())
    with pytest.raises(acceptance.AcceptanceRejected, match="CURRENT_CODE_REQUIRED"):
        acceptance.require_opt_in()


@pytest.mark.parametrize("variant", ["missing", "complete", "unknown", True, [], None])
def test_variant_rejected_before_source_settings(monkeypatch, opted_in, tmp_path, variant):
    monkeypatch.setattr(acceptance, "source_settings", Mock(side_effect=AssertionError("admin")))
    with pytest.raises(acceptance.AcceptanceRejected, match="VARIANT_INVALID"):
        acceptance.run_acceptance(tmp_path / "priced", variant)
    acceptance.source_settings.assert_not_called()


def _manifest(monkeypatch, tmp_path):
    now = datetime(2026, 10, 20, 12, tzinfo=UTC)
    descriptor = {
        "contract": "current-worker-split-fixture/v1",
        "database": "laicai_test_process_" + "a" * 32,
        "schema_revision": acceptance.HEAD,
        "variant": "priced",
    }
    environments = {
        "financial_environment": {"source": "financial-seal"},
        "valuation_environment": {"source": "valuation-seal"},
        "comparison_environment": {"source": "comparison-seal"},
    }
    expected_environments = deepcopy(environments)
    monkeypatch.setattr(acceptance, "utc_now", lambda: now)
    monkeypatch.setattr(acceptance, "runtime_environments", lambda: deepcopy(expected_environments))

    def validate(value):
        if value != descriptor:
            raise ValueError("private-sentinel")

    monkeypatch.setattr(acceptance.fixture_module, "validate_descriptor", validate)
    value = {
        "contract": acceptance.CONTRACT,
        "identity": {"database": descriptor["database"]},
        "fixture": descriptor,
        **environments,
        "created_at": (now - timedelta(seconds=2)).isoformat(),
    }
    path = tmp_path / "manifest.json"

    def save(raw=None):
        path.write_bytes(json.dumps(value).encode() if raw is None else raw)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        monkeypatch.setenv(acceptance.MANIFEST_HASH, digest)
        return digest

    save()
    return path, value, save


def test_manifest_binds_three_runtime_seals_and_explicit_child_hash(
    monkeypatch, tmp_path, opted_in
):
    path, value, save = _manifest(monkeypatch, tmp_path)
    digest = save()
    monkeypatch.setenv(acceptance.MANIFEST_HASH, "0" * 64)
    assert acceptance.load_manifest(path, expected_hash=digest) == value
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)
    acceptance.create_database_engine.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        "financial_environment",
        "valuation_environment",
        "comparison_environment",
        "contract",
        "extra",
        "missing",
        "fixture",
        "foreign_database",
        "naive",
        "future",
    ],
)
def test_manifest_drift_rejected_before_database(monkeypatch, tmp_path, opted_in, change):
    path, value, save = _manifest(monkeypatch, tmp_path)
    if change.endswith("_environment"):
        value[change]["source"] = "different"
    elif change == "contract":
        value[change] = "current-worker-dividend/v1"
    elif change == "extra":
        value["arbitrary"] = "private-sentinel"
    elif change == "missing":
        del value["comparison_environment"]
    elif change == "fixture":
        value["fixture"]["variant"] = "priced"
        # Expected descriptor must remain independent of the mutated envelope.
        monkeypatch.setattr(
            acceptance.fixture_module, "validate_descriptor", Mock(side_effect=ValueError)
        )
    elif change == "foreign_database":
        value["identity"]["database"] = "laicai_local_20261020"
    else:
        value["created_at"] = (
            "2026-10-20T11:00:00" if change == "naive" else "2026-10-20T12:00:00.000001Z"
        )
    save()
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)
    acceptance.create_database_engine.assert_not_called()


@pytest.mark.parametrize(
    "raw",
    [
        b'{"contract":1,"contract":2}',
        b'{"bad":NaN}',
        b"not-json",
        b"\xff",
        b"x" * (acceptance.MAX_MANIFEST_BYTES + 1),
    ],
    ids=["duplicate", "nonfinite", "malformed", "non-utf8", "oversize"],
)
def test_manifest_encoding_duplicates_and_size_are_closed(monkeypatch, tmp_path, opted_in, raw):
    path, _, save = _manifest(monkeypatch, tmp_path)
    save(raw)
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)


def test_manifest_wrong_filename_or_relative_path_is_closed(monkeypatch, tmp_path, opted_in):
    path, _, _ = _manifest(monkeypatch, tmp_path)
    for candidate in (path.relative_to(path.anchor), path.with_name("other.json")):
        with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
            acceptance.load_manifest(candidate)


def test_child_closes_read_session_but_retains_detached_inputs_until_original_main(
    monkeypatch, tmp_path, opted_in
):
    import laicai.worker as worker_module

    events = []
    monkeypatch.setattr(acceptance, "load_manifest", lambda _: {"identity": {}, "fixture": {}})
    monkeypatch.setattr(
        acceptance,
        "Settings",
        lambda: SimpleNamespace(static_dir=None, **dict.fromkeys(acceptance.SETTING_GATES, False)),
    )
    engine = object()
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(acceptance, "identity", lambda *_: events.append("identity"))

    @contextmanager
    def reading(_):
        events.append("session-open")
        try:
            yield object()
        finally:
            events.append("session-closed")

    @contextmanager
    def inputs(*_):
        events.append("inputs-entered")
        try:
            yield
        finally:
            events.append("inputs-exited")

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance.fixture_module, "provide_inputs", inputs)
    monkeypatch.setattr(acceptance, "_dispose", lambda _: events.append("disposed") or True)
    monkeypatch.setattr(acceptance.sys, "argv", ["original"])

    def main():
        assert acceptance.sys.argv == ["laicai.worker"]
        assert events[-1] == "session-closed"
        events.append("original-worker-main")

    monkeypatch.setattr(worker_module, "main", main)
    acceptance.worker_fixture(tmp_path / "manifest.json")
    assert events == [
        "identity",
        "session-open",
        "inputs-entered",
        "session-closed",
        "original-worker-main",
        "inputs-exited",
        "disposed",
    ]


@pytest.mark.parametrize("fault", ["static", *acceptance.SETTING_GATES])
def test_child_all_external_off_before_engine(monkeypatch, tmp_path, fault):
    monkeypatch.setattr(acceptance, "load_manifest", lambda _: {})
    values = dict.fromkeys(acceptance.SETTING_GATES, False)
    if fault != "static":
        values[fault] = True
    monkeypatch.setattr(
        acceptance,
        "Settings",
        lambda: SimpleNamespace(static_dir="static" if fault == "static" else None, **values),
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="EXTERNAL_SOURCES_MUST_BE_OFF"):
        acceptance.worker_fixture(tmp_path / "manifest.json")
    acceptance.create_database_engine.assert_not_called()


def test_unknown_and_nested_codes_are_safe_and_preserve_recursively():
    private = RuntimeError("postgresql://private-sentinel@host/sql SELECT secret")
    private.code = []
    preserved = acceptance.AcceptanceRejected("CURRENT_SPLIT_ENGINE_CLEANUP_UNCONFIRMED")
    group = ExceptionGroup("private-sentinel", [private, ExceptionGroup("nested", [preserved])])
    group.code = []
    bridge = acceptance.source_context_error(group)
    assert bridge.code == "CURRENT_SPLIT_NESTED_OUTCOME_UNCONFIRMED"
    assert acceptance.error_is_preserved(bridge)
    assert "private-sentinel" not in json.dumps(acceptance.safe_failure(group))
    assert acceptance.source_context_error(private) is private
    assert acceptance.AcceptanceRejected([]).code == "CURRENT_SPLIT_ACCEPTANCE_FAILED"


@pytest.mark.parametrize("cleanup", [False, "raised"])
def test_child_cleanup_unknown_has_a_preservation_code(monkeypatch, tmp_path, cleanup):
    import laicai.worker as worker_module

    monkeypatch.setattr(acceptance, "load_manifest", lambda _: {"identity": {}, "fixture": {}})
    monkeypatch.setattr(
        acceptance,
        "Settings",
        lambda: SimpleNamespace(static_dir=None, **dict.fromkeys(acceptance.SETTING_GATES, False)),
    )
    monkeypatch.setattr(acceptance, "create_database_engine", lambda _: object())
    monkeypatch.setattr(acceptance, "identity", lambda *_: None)

    @contextmanager
    def reading(*_):
        yield object()

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance.fixture_module, "provide_inputs", reading)
    monkeypatch.setattr(worker_module, "main", lambda: None)
    monkeypatch.setattr(acceptance.sys, "argv", ["original"])

    def dispose(_):
        if cleanup == "raised":
            raise RuntimeError("private-sentinel")
        return cleanup

    monkeypatch.setattr(acceptance, "_dispose", dispose)
    with pytest.raises(acceptance.AcceptanceRejected, match="ENGINE_CLEANUP_UNCONFIRMED") as caught:
        acceptance.worker_fixture(tmp_path / "manifest.json")
    assert acceptance.error_is_preserved(caught.value)
    assert "private-sentinel" not in str(caught.value)


def test_rejected_manifest_never_creates_engine(monkeypatch, tmp_path):
    def invalid(_):
        raise acceptance.AcceptanceRejected("CURRENT_SPLIT_MANIFEST_INVALID")

    monkeypatch.setattr(acceptance, "load_manifest", invalid)
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.worker_fixture(tmp_path / "manifest.json")
    acceptance.create_database_engine.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    [None, "owner", "user", "marker", "head", "tables", "trigger", "retired", "health", "expected"],
)
def test_identity_uses_f_gate_and_checks_head_owner_guards(monkeypatch, opted_in, fault):
    for flag in acceptance.dividend.FLAGS:
        if flag not in acceptance.FLAGS:
            monkeypatch.delenv(flag, raising=False)
    name = "laicai_test_process_" + "a" * 32
    row = [name, 123, "laicai", "laicai", "laicai-process-smoke-owner:" + "b" * 32]
    if fault in {"owner", "user", "marker"}:
        row[{"owner": 2, "user": 3, "marker": 4}[fault]] = "foreign"
    guards = [("table", "guard", "D" if fault == "trigger" else "O", "ddl", "function")]

    class ReadOnlyDouble:
        def execute(self, statement):
            sql = str(statement)
            assert "FOR UPDATE" not in sql and sql.startswith("SELECT")
            return SimpleNamespace(one=lambda: row, all=lambda: guards)

        def scalars(self, _statement):
            return SimpleNamespace(
                all=lambda: ["0033_stock_profiles" if fault == "head" else acceptance.HEAD]
            )

        def scalar(self, statement):
            if "count(*)" in str(statement):
                return 53 if fault == "tables" else 72
            return "runtime_database_identity" if fault == "retired" else None

    @contextmanager
    def reading(_):
        yield ReadOnlyDouble()

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(
        acceptance,
        "database_health",
        lambda _: SimpleNamespace(status="not_ready" if fault == "health" else "ready"),
    )
    monkeypatch.setattr(acceptance, "assert_worker_safe", Mock())
    engine = SimpleNamespace(
        url=make_url("postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/" + name)
    )
    if fault is None:
        result = acceptance.identity(engine)
        assert result["database"] == name and result["table_count"] == 72
        assert result["trigger_count"] == 1
        acceptance.assert_worker_safe.assert_called_once_with(engine)
    else:
        with pytest.raises(acceptance.AcceptanceRejected, match="IDENTITY_(INVALID|CHANGED)"):
            acceptance.identity(engine, expected={} if fault == "expected" else None)
        acceptance.assert_worker_safe.assert_not_called()


def test_connection_quiescence_failure_is_preserved(monkeypatch):
    monkeypatch.setattr(
        acceptance.common, "wait_stopped", Mock(side_effect=RuntimeError("private-sentinel"))
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="CONNECTIONS_UNCONFIRMED") as caught:
        acceptance.wait_stopped(object())
    assert acceptance.error_is_preserved(caught.value)


def _pipeline(monkeypatch, tmp_path, *, fail=None, variant="priced"):
    events = []
    overall = tmp_path / "artifacts" / "overall"
    overall.mkdir(parents=True)
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "require_opt_in", lambda: None)
    monkeypatch.setattr(acceptance, "source_settings", lambda: object())
    monkeypatch.setattr(
        acceptance.common, "check_runtime_window", lambda *_a, **_kw: events.append("window")
    )
    monkeypatch.setattr(acceptance.chain_fixture, "scenario", lambda *_: object())
    monkeypatch.setattr(
        acceptance.chain_fixture, "synthetic_times", lambda _: {"next_close": "future"}
    )
    database_name = "laicai_test_process_" + "a" * 32
    descriptor = {
        "contract": "current-worker-split-fixture/v1",
        "variant": variant,
        "database": database_name,
        "chain": {"synthetic_times": {"next_close": "future"}},
    }

    @contextmanager
    def database(_, *, preserve_on_error_codes):
        assert preserve_on_error_codes == acceptance.PRESERVE_ERRORS
        events.append("database-create-attempt")
        if fail == "setup":
            raise RuntimeError("private-sentinel")
        events.append("database-created")
        try:
            yield SimpleNamespace(settings=object())
        except BaseException as error:
            code = vars(error).get("code")
            keep = type(code) is str and code in preserve_on_error_codes
            events.append("database-retained" if keep else "database-dropped")
            if fail == "context_cleanup":
                raise RuntimeError("private-sentinel") from None
            raise
        else:
            if fail == "context_cleanup":
                raise RuntimeError("private-sentinel")
            events.append("database-dropped")

    @contextmanager
    def transaction():
        events.append("transaction-enter")
        yield object()
        if fail in ("commit", "commit_diagnostic"):
            raise RuntimeError("private-sentinel")
        events.append("transaction-committed")

    @contextmanager
    def reading(_=None):
        yield object()

    monkeypatch.setattr(acceptance, "isolated_process_database", database)
    monkeypatch.setattr(acceptance, "external_sources_disabled", reading)
    monkeypatch.setattr(
        acceptance, "create_database_engine", lambda _: SimpleNamespace(begin=transaction)
    )
    monkeypatch.setattr(acceptance, "identity", lambda *_: {"database": database_name})
    monkeypatch.setattr(acceptance.fixture_module, "prepare_submitted", lambda *_: descriptor)
    monkeypatch.setattr(
        acceptance.fixture_module, "seal_after_commit", lambda *_: events.append("sealed")
    )
    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance, "initial_snapshot", lambda *_: {"initial": "pending"})
    monkeypatch.setattr(
        acceptance,
        "runtime_environments",
        lambda: {
            "financial_environment": {"sealed": "financial"},
            "valuation_environment": {"sealed": "valuation"},
            "comparison_environment": {"sealed": "comparison"},
        },
    )
    monkeypatch.setattr(acceptance, "checked_child_environment", lambda *_: RedactedEnvironment())

    def workers(_engine, _lease, sealed, output, receipt, environment):
        events.append("workers")
        assert sealed == descriptor
        assert all(environment[flag] == "1" for flag in acceptance.FLAGS)
        assert (
            environment[acceptance.MANIFEST_HASH]
            == hashlib.sha256((output / "manifest.json").read_bytes()).hexdigest()
        )
        receipt.update(worker_start_attempted=True, worker_started=True, worker_exit_confirmed=True)
        if fail in ("unknown_exit", "body"):
            raise acceptance.WorkerProcessError(
                "CURRENT_WORKER_CLEANUP_UNCONFIRMED"
                if fail == "unknown_exit"
                else "CURRENT_WORKER_BODY_FAILED"
            )
        if fail == "nested":
            raise ExceptionGroup(
                "private-sentinel",
                [acceptance.WorkerProcessError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")],
            )
        return {
            "final": {"reports": "unchanged"},
            "cycles": [{"run_id": "first"}, {"run_id": "second"}],
        }

    def dispose(_):
        events.append("engine-disposed")
        if fail == "dispose_raise":
            raise RuntimeError("private-sentinel")
        return fail != "dispose_false"

    monkeypatch.setattr(acceptance, "run_workers", workers)
    monkeypatch.setattr(acceptance, "_dispose", dispose)
    original_stage = acceptance.stage

    def stage(path, receipt, name):
        if fail in ("diagnostic", "commit_diagnostic") and name == "database_cleanup":
            raise OSError("private-sentinel")
        return original_stage(path, receipt, name)

    monkeypatch.setattr(acceptance, "stage", stage)
    return overall / variant, events


@pytest.mark.parametrize("variant", acceptance.VARIANTS)
def test_mock_success_only_after_owned_context_cleanup(monkeypatch, tmp_path, variant):
    output, events = _pipeline(monkeypatch, tmp_path, variant=variant)
    result = acceptance.run_acceptance(output, variant)
    assert result["status"] == "passed" and result["owned_database_removed"] is True
    assert result["creation_attempted"] is True and result["owned_database_created"] is True
    assert events.index("sealed") < events.index("workers")
    assert events[-2:] == ["engine-disposed", "database-dropped"]
    assert "private-sentinel" not in (output / "receipt.json").read_text()
    manifest = json.loads((output / "manifest.json").read_text())
    assert set(manifest) == {
        "contract",
        "identity",
        "fixture",
        "created_at",
        "financial_environment",
        "valuation_environment",
        "comparison_environment",
    }


@pytest.mark.parametrize(
    "kind", ["commit", "unknown_exit", "dispose_false", "dispose_raise", "nested"]
)
def test_unknown_outcomes_reach_owned_helper_and_retain(monkeypatch, tmp_path, kind):
    output, events = _pipeline(monkeypatch, tmp_path, fail=kind)
    result = acceptance.run_acceptance(output, "priced")
    assert result["status"] == "failed" and result["database_cleanup_confirmed"] is False
    assert result["owned_database_retained"] is True
    assert events[-2:] == ["engine-disposed", "database-retained"]
    assert "private-sentinel" not in (output / "receipt.json").read_text()


def test_setup_unknown_does_not_claim_database_was_never_created(monkeypatch, tmp_path):
    output, events = _pipeline(monkeypatch, tmp_path, fail="setup")
    result = acceptance.run_acceptance(output, "priced")
    assert result["status"] == "failed" and result["creation_attempted"] is True
    assert result["owned_database_created"] is None
    assert result["database_cleanup_confirmed"] is None
    assert "owned_database_removed" not in result and "engine-disposed" not in events


@pytest.mark.parametrize("kind", ["body", "diagnostic"])
def test_confirmed_stop_ordinary_failure_still_disposes_and_drops(monkeypatch, tmp_path, kind):
    output, events = _pipeline(monkeypatch, tmp_path, fail=kind)
    result = acceptance.run_acceptance(output, "priced")
    assert result["status"] == "failed" and result["database_cleanup_confirmed"] is True
    assert events[-2:] == ["engine-disposed", "database-dropped"]


def test_diagnostic_error_never_masks_unknown_commit_retention(monkeypatch, tmp_path):
    output, events = _pipeline(monkeypatch, tmp_path, fail="commit_diagnostic")
    result = acceptance.run_acceptance(output, "priced")
    assert result["terminal_failure"]["code"] == "CURRENT_SPLIT_PREPARATION_COMMIT_UNCONFIRMED"
    assert result["database_cleanup_confirmed"] is False
    assert "workers" not in events and events[-1] == "database-retained"


def test_cleanup_manager_replacement_error_is_not_claimed_as_removed(monkeypatch, tmp_path):
    output, _ = _pipeline(monkeypatch, tmp_path, fail="context_cleanup")
    result = acceptance.run_acceptance(output, "priced")
    assert result["status"] == "failed" and result["database_cleanup_confirmed"] is None
    assert "owned_database_removed" not in result


def test_existing_or_wrong_output_rejected_before_create(monkeypatch, tmp_path):
    output, events = _pipeline(monkeypatch, tmp_path)
    output.mkdir()
    for candidate in (output, output.with_name("missing"), tmp_path / "outside"):
        with pytest.raises(acceptance.AcceptanceRejected, match="NEW_OUTPUT_REQUIRED"):
            acceptance.run_acceptance(candidate, "priced")
    assert "database-create-attempt" not in events


def _workers(monkeypatch, *, duplicate=None, fault=None):
    clock, events, timeouts = [0.0], [], []
    state = {"cycle": 0, "poll": 0, "audit": 0, "loads": 0}
    descriptor, identity = {"variant": "priced"}, {"database": "owned-test"}
    manifest = {"fixture": descriptor, "identity": identity, "created_at": "sealed-once"}
    monkeypatch.setattr(
        acceptance,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0], sleep=lambda _: clock.__setitem__(0, clock[0] + 1)
        ),
    )
    monkeypatch.setattr(acceptance, "identity", lambda *_: identity)
    monkeypatch.setattr(acceptance, "stage", lambda *_: None)

    def command(path, *, acceptance):
        assert acceptance == "split" and path.name == "manifest.json"
        return ["pinned-split-child"]

    def load(path, *, expected_hash):
        assert path.name == "manifest.json" and expected_hash == "a" * 64
        state["loads"] += 1
        value = deepcopy(manifest)
        if fault == "manifest" and state["loads"] == 2:
            value["created_at"] = "changed-stamp"
        return value

    def enqueue(_):
        state["cycle"] += 1
        state["poll"] = 0
        clock[0] += 91 if fault == "queue" else 1
        return f"check-{state['cycle']}"

    @contextmanager
    def worker(*_args, timeout):
        cycle = state["cycle"]
        timeouts.append(timeout)
        events.append(f"start-{cycle}")
        try:
            yield SimpleNamespace(
                pid=101 if duplicate == "pid" else 100 + cycle, check=lambda: None
            )
        finally:
            events.append(f"stop-{cycle}")

    @contextmanager
    def reading(_):
        yield object()

    def operational(*_args, **_kwargs):
        state["poll"] += 1
        cycle = state["cycle"]
        return {
            "run_id": "same" if duplicate == "run_id" else f"run-{cycle}",
            "presence_pid": 11 if duplicate == "presence_pid" else 10 + cycle,
            "health_check_id": "same" if duplicate == "health_check_id" else f"check-{cycle}",
            "records": {
                key: "failed" if fault == key else "returned"
                for key in (
                    "corporate_action",
                    "account_valuation",
                    "account_comparison",
                )
            },
        }

    def audit(*_args, **_kwargs):
        state["audit"] += 1
        if fault == "audit":
            clock[0] = 91
        changed = (fault == "restart" and state["cycle"] == 2) or (
            fault == "stopped" and state["audit"] == 2
        )
        return {
            "immutable_reports": "changed" if changed else "fixed-original",
            "input_receipt_time": "never-regenerated",
        }

    def stopped(_):
        clock[0] += 1
        events.append("connections-closed")

    monkeypatch.setattr(acceptance, "direct_python_command", command)
    monkeypatch.setattr(acceptance, "load_manifest", load)
    monkeypatch.setattr(acceptance, "enqueue_health", enqueue)
    monkeypatch.setattr(acceptance, "owned_worker", worker)
    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance, "process_snapshot", operational)
    monkeypatch.setattr(
        acceptance.checks,
        "ready_to_audit",
        lambda *_: state["poll"] >= 2 if fault == "partial" else True,
    )
    monkeypatch.setattr(acceptance.checks, "snapshot", audit)
    monkeypatch.setattr(acceptance, "wait_stopped", stopped)
    return descriptor, identity, events, timeouts


def _run_workers(tmp_path, descriptor, identity):
    receipt = {"identity": identity, "stages": [], "worker_exit_confirmed": None}
    result = acceptance.run_workers(
        object(),
        SimpleNamespace(settings=object()),
        descriptor,
        tmp_path,
        receipt,
        {acceptance.MANIFEST_HASH: "a" * 64},
    )
    return result, receipt


@pytest.mark.parametrize("fault", [None, "partial"])
def test_two_worker_identities_use_same_manifest_and_shared_90s_budget(
    monkeypatch, tmp_path, fault
):
    descriptor, identity, events, timeouts = _workers(monkeypatch, fault=fault)
    result, receipt = _run_workers(tmp_path, descriptor, identity)
    assert receipt["worker_exit_confirmed"] is True
    assert [cycle["run_id"] for cycle in result["cycles"]] == ["run-1", "run-2"]
    assert all(cycle["process_exited_connections_closed"] for cycle in result["cycles"])
    assert events == [
        "start-1",
        "stop-1",
        "connections-closed",
        "start-2",
        "stop-2",
        "connections-closed",
    ]
    assert 0 < timeouts[1] < timeouts[0] < 90


@pytest.mark.parametrize("duplicate", ["pid", "presence_pid", "run_id", "health_check_id"])
def test_restart_requires_distinct_actual_process_and_scan_identity(
    monkeypatch, tmp_path, duplicate
):
    descriptor, identity, events, _ = _workers(monkeypatch, duplicate=duplicate)
    with pytest.raises(acceptance.AcceptanceRejected, match="SCAN_INVALID"):
        _run_workers(tmp_path, descriptor, identity)
    assert events[-1] == "stop-2"


@pytest.mark.parametrize("fault", ["queue", "audit"])
def test_deadline_rechecked_after_queue_and_read_audit(monkeypatch, tmp_path, fault):
    descriptor, identity, events, _ = _workers(monkeypatch, fault=fault)
    with pytest.raises(acceptance.AcceptanceRejected, match="FINITE_DEADLINE_EXCEEDED"):
        _run_workers(tmp_path, descriptor, identity)
    assert events == ([] if fault == "queue" else ["start-1", "stop-1"])


@pytest.mark.parametrize(
    "fault,code",
    [
        ("corporate_action", "SCAN_INVALID"),
        ("account_valuation", "SCAN_INVALID"),
        ("account_comparison", "SCAN_INVALID"),
        ("restart", "RESTART_CHANGED_HISTORY"),
        ("stopped", "STOP_CHANGED_HISTORY"),
        ("manifest", "MANIFEST_INVALID"),
    ],
)
def test_failed_producer_or_changed_sealed_evidence_cannot_pass(monkeypatch, tmp_path, fault, code):
    descriptor, identity, events, _ = _workers(monkeypatch, fault=fault)
    with pytest.raises(acceptance.AcceptanceRejected, match=code):
        _run_workers(tmp_path, descriptor, identity)
    assert "stop-1" in events
    assert not events[-1].startswith("start-")


@pytest.mark.parametrize("raise_at", [None, "priced"])
def test_single_scenario_aggregate_never_retries_failed_preflight(
    monkeypatch, tmp_path, opted_in, raise_at
):
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    (tmp_path / "artifacts").mkdir()
    output = tmp_path / "artifacts" / "new-total"
    called = []

    def run(path, variant):
        called.append((path, variant))
        if variant == raise_at:
            raise RuntimeError("private-sentinel")
        return {"variant": variant, "status": "passed", "proof": "original-priced"}

    monkeypatch.setattr(acceptance, "run_acceptance", run)
    result = acceptance.run_all(output)
    assert json.loads((output / "receipt.json").read_text()) == result
    assert result["status"] == ("passed" if raise_at is None else "failed")
    assert [item[1] for item in called] == ["priced"]
    if raise_at is None:
        assert result["scenarios"][0]["proof"] == "original-priced"
    else:
        assert result["scenarios"][0]["database_cleanup_confirmed"] is None
    assert "private-sentinel" not in (output / "receipt.json").read_text()


def test_prior_acceptance_flags_do_not_authorize_split(monkeypatch):
    monkeypatch.setenv("LAICAI_E2E_DATABASE_ISOLATED", "1")
    for key in ("CONFIRMATION", "DIVIDEND", "VALUATION"):
        monkeypatch.setenv(f"LAICAI_CURRENT_WORKER_{key}_ACCEPTANCE", "1")
    monkeypatch.delenv("LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE", raising=False)
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.require_opt_in()
    acceptance.create_database_engine.assert_not_called()
    acceptance.isolated_process_database.assert_not_called()


@pytest.mark.parametrize("counts", [(0, 0), (1, 0), (0, 1)])
def test_initial_snapshot_refuses_any_preexecuted_report(monkeypatch, counts):
    chain = {"original": "frozen-chain"}
    monkeypatch.setattr(
        acceptance.checks,
        "financial_snapshot",
        Mock(return_value={"financial": "pending-original-orders"}),
    )
    values = iter(counts)
    session = SimpleNamespace(scalar=lambda _: next(values))
    if counts == (0, 0):
        assert acceptance.initial_snapshot(session, {"chain": chain}) == {
            "financial": "pending-original-orders"
        }
    else:
        with pytest.raises(acceptance.AcceptanceRejected, match="PREEXECUTED"):
            acceptance.initial_snapshot(session, {"chain": chain})
    acceptance.checks.financial_snapshot.assert_called_once_with(session, chain, complete=False)
