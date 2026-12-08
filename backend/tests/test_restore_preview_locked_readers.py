"""Preview route admission only; no PG, service or browser resource starts."""

import asyncio

import pytest
from sqlalchemy import select, text
from test_restore_preview_contract import descriptor

from laicai.market.models import Instrument
from laicai.platform.restore_preview_contract import admit_descriptor
from laicai.platform.restore_preview_http import RestorePreviewMiddleware, allowed_request
from laicai.platform.restore_preview_readonly import PreviewDatabaseError, _admit

RELEASE = "10000000-0000-4000-8000-000000000001"
LOCKED = (
    (f"/api/v1/strategies/releases/{RELEASE}/observations", b"limit=20"),
    (f"/api/v1/predictions/releases/{RELEASE}", b"scope=formal&limit=20"),
    ("/api/v1/predictions/" + "a" * 64 + "/evaluations", b"context=original&limit=20"),
)


@pytest.mark.parametrize("path,query", LOCKED)
def test_preview_does_not_admit_normal_readers_requiring_original_row_locks(path, query):
    assert not allowed_request("GET", path, query)


@pytest.mark.parametrize("path,query", LOCKED)
def test_locked_reader_path_returns_closed_403_before_any_handler(path, query):
    invoked, sent = [], []

    async def app(scope, receive, send):
        invoked.append(scope)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"handler reached"})

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(value):
        sent.append(value)

    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query,
        "scheme": "http",
        "client": ("127.0.0.1", 9000),
        "server": ("127.0.0.1", 28059),
        "headers": [(b"host", b"127.0.0.1:28059")],
    }
    asyncio.run(
        RestorePreviewMiddleware(app, descriptor=admit_descriptor(descriptor()))(
            scope, receive, send
        )
    )
    assert not invoked and sent[0]["status"] == 403
    assert dict(sent[0]["headers"])[b"cache-control"] == b"no-store"
    assert dict(sent[0]["headers"])[b"x-content-type-options"] == b"nosniff"
    assert b'"RESTORE_PREVIEW_READ_ONLY"' in sent[1]["body"]


@pytest.mark.parametrize(
    "path,query",
    (
        (f"/api/v1/strategies/releases/{RELEASE}", b""),
        (f"/api/v1/strategies/releases/{RELEASE}/runtime", b""),
        (
            f"/api/v1/strategies/releases/{RELEASE}/accounts",
            b"scope=fixture&instrument_id=TEST%3AA&limit=20",
        ),
        (
            f"/api/v1/strategies/releases/{RELEASE}/backtests",
            b"scope=fixture&instrument_id=TEST%3AA&limit=20",
        ),
        ("/api/v1/backtests/reports/" + "a" * 64, b""),
        ("/api/v1/instruments/XSHG:510300/observations", b"view_context=original&limit=20"),
        (
            f"/api/v1/market-strategies/{RELEASE}/observations",
            b"instrument_id=TEST%3AA&scope=fixture&limit=20",
        ),
    ),
)
def test_independent_curated_release_report_and_rr_market_histories_remain_admitted(path, query):
    assert allowed_request("GET", path, query)


@pytest.mark.parametrize(
    "statement",
    (select(Instrument).with_for_update(), text("SELECT current_user")),
)
def test_unchanged_database_guard_keeps_locks_and_unknown_raw_sql_closed(statement):
    with pytest.raises(PreviewDatabaseError, match="RESTORE_PREVIEW_SQL_REJECTED"):
        _admit(statement)
