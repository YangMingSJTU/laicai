"""Closed CLI and HTTP argument tests; no database, source, process or global hook."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.market import stock_daily_collection as cli
from laicai.market import stock_daily_routes as routes
from laicai.platform import health


@pytest.fixture
def output(monkeypatch, capsys):
    monkeypatch.setattr(cli, "configure_safe_logging", lambda: None)
    monkeypatch.delenv("LAICAI_STOCK_DAILY_DISPLAY_ENABLED", raising=False)
    for name in ("Settings", "create_database_engine", "sweep", "dispose"):
        monkeypatch.setattr(cli, name, None)
    return capsys


@pytest.mark.parametrize(
    "args", [[], ["--force"], ["--once", "--symbol=600000"], ["--once", "--once"]]
)
def test_cli_requires_one_fixed_command_before_any_runtime_work(args, output, monkeypatch):
    monkeypatch.setattr(cli, "check_once", lambda *_a, **_k: pytest.fail("source forbidden"))
    assert cli.main(args) == 2
    assert "STOCK_DAILY_COMMAND_REQUIRED" in output.readouterr().out


def test_cli_help_and_default_off_do_not_open_database(output):
    assert cli.main(["--help"]) == 0
    assert "display only" in output.readouterr().out
    assert cli.main(["--once"]) == 2
    assert "STOCK_DAILY_COLLECTION_DISABLED" in output.readouterr().out


def test_collection_checks_current_database_before_source(monkeypatch):
    from stock_daily_test_support import STARTED

    from laicai.market import stock_daily_refresh as refresh

    monkeypatch.setattr(
        refresh, "database_health", lambda _engine: health.DependencyHealth(status="schema_pending")
    )
    with pytest.raises(ValueError, match="STOCK_DAILY_REFRESH_DATABASE_NOT_READY"):
        refresh.sweep(object(), now=STARTED, collect=lambda: pytest.fail("source forbidden"))


@pytest.mark.parametrize(
    "query",
    [
        "?limit=1",
        "?snapshot_id=x",
        "?receipt_id=" + "a" * 64,
        "?snapshot_id=" + "a" * 64,
        "?snapshot_id=" + "a" * 64 + "&receipt_id=" + "b" * 64 + "&receipt_id=" + "b" * 64,
    ],
)
def test_route_rejects_unknown_partial_duplicate_query_before_database(query):
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        response = client.get("/api/v1/instruments/XSHG:600519/stock-daily" + query)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"


def test_route_has_no_database_fallback_or_etf_stock_alias():
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        assert client.get("/api/v1/instruments/XSHG:510300/stock-daily").status_code == 404
        response = client.get("/api/v1/instruments/XSHG:600519/stock-daily")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"


def test_generic_etf_history_does_not_misreport_new_stock_display_as_unapproved():
    from laicai.market.catalog import stock_candidate_instrument
    from laicai.market.routes import empty_observations, stock_history_quality
    from laicai.market.schemas import InstrumentSummary

    raw = stock_candidate_instrument().model_dump(mode="json")
    raw["capabilities"]["daily_bars"] = {
        "status": "available",
        "reason_code": "STOCK_DAILY_DISPLAY_VERIFIED",
        "reason": "display only",
    }
    instrument = InstrumentSummary.model_validate(raw)
    assert stock_history_quality(instrument).reason_code == "STOCK_DAILY_SEPARATE_READ"
    assert empty_observations(instrument).quality.reason_code == "STOCK_RESEARCH_NOT_APPROVED"
    assert (
        stock_history_quality(stock_candidate_instrument()).reason_code
        == "STOCK_DAILY_BARS_NOT_APPROVED"
    )


def test_cli_unknown_failure_never_prints_private_error_and_disposes_engine(output, monkeypatch):
    monkeypatch.setenv("LAICAI_STOCK_DAILY_DISPLAY_ENABLED", "1")
    stopped = []
    engine = SimpleNamespace(dispose=lambda: stopped.append(True))
    monkeypatch.setattr(cli, "Settings", lambda: SimpleNamespace(stock_daily_display_enabled=True))
    monkeypatch.setattr(cli, "create_database_engine", lambda _settings: engine)
    monkeypatch.setattr(cli, "dispose", lambda value: value.dispose() or True)

    def fail(_engine):
        raise RuntimeError("PRIVATE_SQL_AND_PASSWORD")

    monkeypatch.setattr(cli, "check_once", fail)
    assert cli.main(["--once"]) == 1
    text = output.readouterr().out
    assert "PRIVATE" not in text and '"status": "unconfirmed"' in text
    assert stopped == [True]
