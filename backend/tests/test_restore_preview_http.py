import asyncio

import pytest

from laicai.platform.restore_preview_contract import admit_descriptor
from laicai.platform.restore_preview_http import RestorePreviewMiddleware, allowed_request


@pytest.mark.parametrize(
    "method,path,query",
    [
        ("POST", "/api/v1/watchlist", b""),
        ("GET", "/api/v1/simulations/accounts/x", b""),
        ("GET", "/api/v1/backtests/datasets", b""),
        ("GET", "/api/v1/backup-schedule", b""),
        ("GET", "/api/v1/system-alerts", b"scope=real"),
        ("GET", "/api/v1/security-audit", b""),
        ("GET", "/api/v1/backtests/reports/" + "a" * 64 + "/export", b"format=json"),
        ("GET", "/api/v1/instruments", b"q=x&q=y"),
        ("GET", "/api/v1/runtime", b"unexpected=x"),
        ("GET", "/api/v1/instruments/XSHG:510300/overview", b"view_context=ignored"),
        ("HEAD", "/api/v1/runtime", b""),
        ("POST", "/api/v1/instruments/XSHG:600519/stock-share-evidence", b""),
        ("GET", "/api/v1/instruments/XSHG:600519/stock-share-evidence", b"collect=1"),
        ("POST", "/api/v1/auth/login", b"next=x"),
    ],
)
def test_explicit_read_scope_never_admits_writes_locks_or_unknown_queries(method, path, query):
    assert not allowed_request(method, path, query)


@pytest.mark.parametrize(
    "path,query",
    [
        ("/api/v1/runtime", b""),
        ("/api/v1/restore-preview", b""),
        ("/api/v1/instruments/XSHG:600519/stock-share-evidence", b""),
        ("/api/v1/instruments/XSHG:510300/bars", b"view_context=original&interval=all"),
        ("/api/v1/market-experiments", b"instrument_id=TEST%3AETF&scope=fixture&limit=20"),
        ("/api/v1/backtests/reports/" + "a" * 64, b""),
        ("/", b"page=strategies&release=" + b"a" * 36),
    ],
)
def test_audited_read_routes_keep_their_original_queries(path, query):
    assert allowed_request("GET", path, query)


def test_middleware_rejects_spoofing_without_calling_the_handler():
    from test_restore_preview_contract import descriptor

    invoked, sent = [], []

    async def app(scope, receive, send):
        invoked.append(scope)

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(value):
        sent.append(value)

    middleware = RestorePreviewMiddleware(app, descriptor=admit_descriptor(descriptor()))
    valid = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/restore-preview",
        "raw_path": b"/api/v1/restore-preview",
        "query_string": b"",
        "scheme": "http",
        "client": ("127.0.0.1", 9000),
        "server": ("127.0.0.1", 28059),
        "headers": [(b"host", b"127.0.0.1:28059")],
    }
    for update in (
        {"client": ("192.0.2.4", 1)},
        {"server": ("0.0.0.0", 28059)},
        {"headers": [(b"host", b"evil"), (b"forwarded", b"host=127.0.0.1:28059")]},
        {"headers": valid["headers"] * 2},
        {"method": "POST"},
        {"raw_path": b"/api%2fv1/restore-preview"},
    ):
        sent.clear()
        asyncio.run(middleware(valid | update, receive, send))
        assert sent[0]["status"] == 403 and not invoked
    asyncio.run(middleware(valid, receive, send))
    assert invoked == [valid]
