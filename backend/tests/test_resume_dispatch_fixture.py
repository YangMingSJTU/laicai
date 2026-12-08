"""Safety gates for private, synthetic, independent-process dispatch acceptance."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
import resume_dispatch_fixture as helper


class FakeEngine:
    def __init__(self, configured="laicai_test_resume_work20260920", connected=None):
        self.url = SimpleNamespace(database=configured)
        self.connected = configured if connected is None else connected
        self.connects = 0
        self.disposed = False

    def connect(self):
        self.connects += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def scalar(self, _statement):
        return self.connected

    def dispose(self):
        self.disposed = True


@pytest.fixture
def setup(monkeypatch):
    for name in helper.ISOLATION_FLAGS:
        monkeypatch.setenv(name, "1")
    engine = FakeEngine()
    monkeypatch.setattr(helper, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(helper, "database_health", lambda _: SimpleNamespace(status="ready"))
    return engine


@pytest.mark.parametrize(
    "values", [(None, None), ("1", None), (None, "1"), ("true", "1"), ("1", "0")]
)
def test_both_exact_flags_are_required_before_any_database_access(monkeypatch, values):
    for name, value in zip(helper.ISOLATION_FLAGS, values, strict=True):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setattr(helper, "create_database_engine", lambda _: pytest.fail("must not connect"))
    with pytest.raises(RuntimeError, match="Both explicit"):
        helper.checked_engine(object())


@pytest.mark.parametrize(
    "name",
    [
        "laicai",
        "laicai_test_other",
        "laicai_test_pipeline20260916",
        "laicai_test_resume_work20260920_copy",
        "laicai_test_resume_dispatch20260920_copy",
    ],
)
def test_personal_browser_and_approximate_databases_are_rejected(setup, name):
    setup.url.database = name
    with pytest.raises(RuntimeError, match="exact disposable"):
        helper.checked_engine(object())
    assert setup.connects == 0 and setup.disposed


@pytest.mark.parametrize("name", sorted(helper.DATABASES))
def test_only_the_two_exact_disposable_databases_are_accepted(setup, name):
    setup.url.database = setup.connected = name
    assert helper.checked_engine(object()) is setup
    assert setup.connects == 1 and not setup.disposed


def test_connected_database_mismatch_disposes_without_seeding(setup):
    setup.connected = "laicai"
    with pytest.raises(RuntimeError, match="differs"):
        helper.checked_engine(object())
    assert setup.disposed


def test_nonready_schema_disposes_without_seeding(setup, monkeypatch):
    monkeypatch.setattr(helper, "database_health", lambda _: SimpleNamespace(status="unavailable"))
    with pytest.raises(RuntimeError, match="migrated"):
        helper.checked_engine(object())
    assert setup.disposed


@pytest.mark.parametrize(
    "case", ["missing", "real", "normal_identity", "missing_opening", "other_helper"]
)
def test_only_owned_test_accounts_can_be_dispatched(monkeypatch, case):
    account_id = str(uuid4())
    row = SimpleNamespace(id=account_id, data_mode="fixture", instrument_id="TEST:OWNED")
    opening = SimpleNamespace(key=helper.KEY_PREFIX + uuid4().hex)
    if case == "missing":
        row = None
    elif case == "real":
        row.data_mode = "real"
    elif case == "normal_identity":
        row.instrument_id = "XSHG:510300"
    elif case == "missing_opening":
        opening = None
    else:
        opening.key = "some-other-fixture"
    session = SimpleNamespace(get=lambda *_: row, scalar=lambda _: opening)
    monkeypatch.setattr(helper.accounts, "read_account", lambda *_a, **_k: pytest.fail("not owned"))
    with pytest.raises(RuntimeError, match="Only accounts created"):
        helper._owned(session, account_id)


def test_owned_account_still_requires_exact_financial_history_verification(monkeypatch):
    account_id = str(uuid4())
    row = SimpleNamespace(id=account_id, data_mode="fixture", instrument_id="TEST:OWNED")
    session = SimpleNamespace(
        get=lambda *_: row, scalar=lambda _: SimpleNamespace(key=helper.KEY_PREFIX + "id")
    )
    calls = []
    monkeypatch.setattr(
        helper.accounts, "read_account", lambda s, key, **kw: calls.append((s, key, kw))
    )
    assert helper._owned(session, account_id) is row
    assert calls == [(session, account_id, {"test_scope": True})]


def test_cli_errors_hide_connection_secrets_and_dispose_owned_engine(setup, monkeypatch, capsys):
    monkeypatch.setattr(helper.sys, "argv", ["helper", "prepare"])

    def failure(_engine):
        raise RuntimeError("postgresql://secret:password@source.invalid/private")

    monkeypatch.setattr(helper, "prepare", failure)
    assert helper.main() == 1
    output = capsys.readouterr()
    assert not output.out and "password" not in output.err and "postgresql" not in output.err
    assert json.loads(output.err) == {
        "error": "RESUME_DISPATCH_FIXTURE_FAILED",
        "type": "RuntimeError",
    }
    assert setup.disposed


@pytest.mark.parametrize(
    "arguments",
    [
        ["dispatch"],
        ["readback", "--account-id", "not-uuid"],
        ["prepare", "--account-id", str(uuid4())],
    ],
)
def test_cli_invalid_targets_are_rejected_before_database_access(monkeypatch, arguments):
    monkeypatch.setattr(helper.sys, "argv", ["helper", *arguments])
    monkeypatch.setattr(helper, "checked_engine", lambda _: pytest.fail("must not connect"))
    with pytest.raises(SystemExit) as error:
        helper.main()
    assert error.value.code == 2


def test_manifest_never_claims_real_time_or_public_clock_control():
    result = helper._base("prepared", str(uuid4()))
    assert result["data_mode"] == "fixture"
    assert result["controlled_synthetic_clock"] is True
    assert result["system_clock"] is False and result["clock_control_exposed"] is False
    assert "does not prove real-time" in result["fixture_clock_note"]
