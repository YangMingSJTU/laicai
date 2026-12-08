"""C3 acceptance must not seed personal/reused DBs or invent future reports."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import accept_comparison_ui as helper
import pytest
from fastapi.testclient import TestClient

from laicai.execution import kernel
from laicai.platform.config import Settings

NOW = datetime(2026, 9, 22, 7, tzinfo=UTC)


@pytest.mark.parametrize("enabled", [(), (helper.FLAGS[0],), (helper.FLAGS[1],)])
def test_both_flags_are_required_before_engine_creation(monkeypatch, enabled):
    for flag in helper.FLAGS:
        monkeypatch.delenv(flag, raising=False)
    for flag in enabled:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(
        helper, "create_database_engine", lambda *_: pytest.fail("unexpected engine")
    )
    with pytest.raises(RuntimeError, match="both explicit"):
        helper.checked_engine(None)


def test_flags_must_be_exact_one(monkeypatch):
    monkeypatch.setenv(helper.FLAGS[0], "true")
    monkeypatch.setenv(helper.FLAGS[1], "1")
    with pytest.raises(RuntimeError):
        helper.check_flags()


@pytest.mark.parametrize(
    "host,port,database",
    [
        ("127.0.0.1", 15434, "laicai"),
        ("127.0.0.1", 15434, "laicai_test_comparison_acceptance20260921"),
        ("127.0.0.1", 15434, "laicai_test_comparison_restore20260921"),
        ("127.0.0.1", 15434, helper.DATABASE + "_copy"),
        ("127.0.0.1", 15432, helper.DATABASE),
        ("localhost", 15434, helper.DATABASE),
        ("remote.example", 15434, helper.DATABASE),
    ],
)
def test_exact_loopback_identity_before_connection(monkeypatch, host, port, database):
    for flag in helper.FLAGS:
        monkeypatch.setenv(flag, "1")
    disposed = []
    engine = SimpleNamespace(
        url=SimpleNamespace(host=host, port=port, database=database),
        connect=lambda: pytest.fail("wrong DB must not be contacted"),
        dispose=lambda: disposed.append(True),
    )
    monkeypatch.setattr(helper, "create_database_engine", lambda _: engine)
    with pytest.raises(RuntimeError, match="exact loopback"):
        helper.checked_engine(None)
    assert disposed == [True]


@pytest.mark.parametrize("hour,minute,second", [(15, 0, 0), (15, 59, 59), (16, 0, 0), (16, 0, 10)])
def test_no_curve_hides_a_completed_but_unpublished_close(hour, minute, second):
    with pytest.raises(RuntimeError, match="publication"):
        helper.historical_schedule(NOW.replace(hour=hour, minute=minute, second=second))


@pytest.mark.parametrize("hour", [0, 7, 14, 17, 23])
def test_three_daily_closes_and_all_publications_precede_real_clock(hour):
    now = NOW.replace(hour=hour)
    created, closes = helper.historical_schedule(now)
    assert len(closes) == 3 and created < closes[0] < closes[1] < closes[2]
    assert closes[-1] + timedelta(hours=1, seconds=10) < now
    assert closes[0] == created + timedelta(hours=23)
    assert all(b - a == timedelta(days=1) for a, b in zip(closes[:-1], closes[1:], strict=True))


def test_timezone_inputs_are_normalized_and_naive_clocks_refused():
    assert helper.historical_schedule(NOW.astimezone()) == helper.historical_schedule(NOW)
    with pytest.raises(ValueError):
        helper.historical_schedule(NOW.replace(tzinfo=None))


def test_expanding_test_calendar_never_rewrites_existing_sessions():
    created, closes = helper.historical_schedule(NOW)
    first = kernel.Session(closes[0] - timedelta(hours=6), closes[0])
    old = kernel.Calendar(
        (first,), created - timedelta(days=3), closes[0] + timedelta(hours=8), created
    )
    expanded = helper.expanded_calendar(old, closes)
    assert expanded.sessions[0] is first
    assert len(old.sessions) == 1 and len(expanded.sessions) == 4
    assert expanded.available_at == old.available_at and expanded.covers_through > NOW


def manifest():
    return {
        "contract": helper.CONTRACT,
        "database": helper.DATABASE,
        "marker": helper.MARKER,
        "data_mode": "fixture",
        "items": [
            {"mode": mode, "instrument_id": "TEST:" + mode, "pair_id": mode}
            for mode in helper.MODES
        ],
    }


@pytest.mark.parametrize(
    "field,value",
    [("contract", "old"), ("database", "laicai"), ("marker", "live"), ("data_mode", "real")],
)
def test_worker_refuses_wrong_manifest_identity(field, value):
    value_set = manifest()
    value_set[field] = value
    with pytest.raises(RuntimeError, match="manifest"):
        helper.validate_manifest(value_set)


def test_worker_requires_two_distinct_test_pairs():
    valid = manifest()
    helper.validate_manifest(valid)
    for mutation in ("real", "duplicate", "missing"):
        value = deepcopy(valid)
        if mutation == "real":
            value["items"][0]["instrument_id"] = "XSHG:510300"
        elif mutation == "duplicate":
            value["items"][1]["pair_id"] = value["items"][0]["pair_id"]
        else:
            value["items"].pop()
        with pytest.raises(RuntimeError):
            helper.validate_manifest(value)


def test_any_existing_data_is_checked_before_seed_transaction(monkeypatch):
    calls = []
    monkeypatch.setattr(helper, "fingerprint", lambda _: {"existing": True})

    def refuse(*_args):
        calls.append(True)
        raise RuntimeError("retained data refused")

    monkeypatch.setattr(helper, "assert_fresh", refuse)
    monkeypatch.setattr(helper, "Session", lambda _: pytest.fail("seed transaction must not start"))
    with pytest.raises(RuntimeError, match="retained"):
        helper.seed(None, None)
    assert calls == [True]


def test_diagnostics_never_include_secret_exception_text():
    try:
        raise RuntimeError("postgresql://user:secret@host/database")
    except RuntimeError as error:
        diagnostic = helper.safe_error(error, stage="seed")
    assert "postgresql://user:secret@host/database" not in str(diagnostic)
    assert diagnostic["error_type"] == "RuntimeError"


def test_ui_listener_is_explicit_separate_stage_not_started_by_all(monkeypatch):
    # The CLI creates no listener unless the operator later invokes --stage serve.
    import inspect

    source = inspect.getsource(helper.run)
    assert 'for stage in ("seed", "scan", "repeat", "read")' in source
    assert 'if args.stage == "serve"' in source
    assert helper.PORT == 8022


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "SHOW transaction_isolation",
        "SELECT id FROM simulation_accounts FOR UPDATE",
        " SET TRANSACTION READ ONLY ",
        "SET TRANSACTION READ ONLY;",
    ],
)
def test_sql_guard_allows_only_reads_and_read_only_transaction_setup(sql):
    helper.guard_sql(None, None, sql)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE simulation_accounts SET archived=true",
        "DELETE FROM comparison_jobs",
        "INSERT INTO t VALUES (1)",
        "DROP TABLE t",
        "ALTER TABLE t ADD c int",
        "TRUNCATE t",
        "CREATE TABLE t(id int)",
        "WITH changed AS (DELETE FROM t RETURNING *) SELECT * FROM changed",
        "SELECT 1; DELETE FROM t",
        "SET TRANSACTION READ WRITE",
        "SET session_replication_role=replica",
    ],
)
def test_sql_guard_rejects_dml_ddl_and_read_write_switches(sql):
    with pytest.raises(RuntimeError):
        helper.guard_sql(None, None, sql)


def test_readonly_app_refuses_all_mutating_methods_before_route_or_db(monkeypatch):
    monkeypatch.setattr(helper.valuation_sources, "PROVIDERS", {})
    monkeypatch.setattr(helper.valuation_sources, "TRUSTED_REGISTRY", ())
    with TestClient(helper.read_only_app(Settings(database_url=None))) as client:
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            response = client.request(
                method, "/api/v1/simulations/accounts/id/state?scope=fixture", json={}
            )
            assert response.status_code == 405
            assert response.json()["detail"]["code"] == "ACCEPTANCE_READ_ONLY"
            assert response.headers["allow"] == "GET, HEAD"
        assert client.get("/api/v1/health").status_code == 200
        with pytest.raises(RuntimeError, match="cannot load"):
            helper.comparison_service.refresh(None, None)


def test_readonly_app_refuses_provider_configuration(monkeypatch):
    monkeypatch.setattr(helper.valuation_sources, "PROVIDERS", {"TEST:X": object()})
    with pytest.raises(RuntimeError, match="providers"):
        helper.read_only_app(Settings(database_url=None))
