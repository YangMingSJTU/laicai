"""Explicit restored-copy reads; GET is not by itself permission or SQL safety."""

import re
from datetime import UTC
from urllib.parse import parse_qsl, unquote_to_bytes, urlsplit

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

from laicai.platform.restore_preview_contract import public_status

UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HASH = r"[0-9a-f]{64}"
INSTRUMENT = r"[A-Z][A-Z0-9]{1,15}:[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
RULES = (
    (
        r"/(?:runtime|ready|health|auth/session|restore-preview|market-categories|watchlist|market-summaries|market-analysis-markers)",
        frozenset(),
    ),
    (r"/instruments", frozenset({"q", "asset_type", "venue", "category_id"})),
    (rf"/instruments/{INSTRUMENT}/overview", frozenset()),
    (rf"/instruments/{INSTRUMENT}/cash-yield", frozenset({"view_context"})),
    (
        rf"/instruments/{INSTRUMENT}/(?:profile|profile-refresh|stock-profile|stock-profile-refresh|stock-daily-refresh|stock-cash-evidence|stock-share-evidence)",
        frozenset(),
    ),
    (r"/instruments/XSHG:510300/fund-cash-refresh", frozenset()),
    (rf"/instruments/{INSTRUMENT}/stock-daily", frozenset({"snapshot_id", "receipt_id"})),
    (rf"/instruments/{INSTRUMENT}/bars", frozenset({"interval", "view_context"})),
    (rf"/instruments/{INSTRUMENT}/distributions", frozenset({"limit", "cursor"})),
    (rf"/instruments/{INSTRUMENT}/stock-distributions", frozenset({"limit", "cursor"})),
    (rf"/instruments/{INSTRUMENT}/observations", frozenset({"limit", "cursor", "view_context"})),
    (
        r"/market-strategies",
        frozenset({"instrument_id", "scope", "include_archived", "limit", "context", "cursor"}),
    ),
    (rf"/market-strategies/{UUID}", frozenset({"instrument_id", "scope", "include_archived"})),
    (
        rf"/market-strategies/{UUID}/observations",
        frozenset({"instrument_id", "scope", "include_archived", "limit", "cursor", "context"}),
    ),
    (
        r"/market-experiments",
        frozenset({"instrument_id", "scope", "include_archived", "limit", "context", "cursor"}),
    ),
    (
        rf"/market-experiments/{UUID}",
        frozenset(
            {
                "instrument_id",
                "scope",
                "include_archived",
                "release_id",
                "report_id",
                "start_at",
                "end_at",
            }
        ),
    ),
    (
        rf"/market-experiments/{UUID}/reports",
        frozenset(
            {
                "instrument_id",
                "scope",
                "include_archived",
                "release_id",
                "limit",
                "context",
                "cursor",
            }
        ),
    ),
    (rf"/strategies/releases/{UUID}", frozenset()),
    (rf"/strategies/releases/{UUID}/runtime", frozenset()),
    (
        rf"/strategies/releases/{UUID}/accounts",
        frozenset({"scope", "instrument_id", "limit", "context", "cursor", "include_archived"}),
    ),
    (
        rf"/strategies/releases/{UUID}/backtests",
        frozenset({"scope", "instrument_id", "limit", "context", "cursor"}),
    ),
    (
        rf"/strategies/releases/{UUID}/backtests/{UUID}",
        frozenset({"scope", "instrument_id", "report_id"}),
    ),
    (rf"/backtests/reports/{HASH}", frozenset()),
)
DOCUMENT_KEYS = frozenset(
    {
        "page",
        "release",
        "release_scope",
        "release_instrument",
        "release_run",
        "release_report",
        "strategy_from",
        "market_strategy",
        "market_instrument",
        "market_mode",
        "market_context",
        "account",
        "account_instrument",
        "simulation_scope",
        "account_release",
        "account_from",
        "include_archived",
        "prediction_release",
        "prediction_scope",
        "prediction_mode",
        "market_experiment_scope",
        "market_experiment_instrument",
        "market_experiment_account",
        "market_experiment_release",
        "market_experiment_archived",
        "market_experiment_report",
        "market_experiment_start",
        "market_experiment_end",
        "market_observation_scope",
        "market_observation_instrument",
        "market_observation_kind",
        "market_observation_release",
        "market_observation_archived",
    }
)
router = APIRouter()


def _query(raw, allowed):
    if type(raw) is not bytes or len(raw) > 8192:
        return False
    try:
        pairs = parse_qsl(raw.decode("ascii"), keep_blank_values=True, strict_parsing=True)
    except (ValueError, UnicodeError):
        return False
    return (
        len(pairs) <= 32 and len(dict(pairs)) == len(pairs) and all(k in allowed for k, _ in pairs)
    )


def allowed_request(method, path, query=b""):
    if method == "POST":
        return path in {"/api/v1/auth/login", "/api/v1/auth/logout"} and not query
    if method not in {"GET", "HEAD"}:
        return False
    if path in {"/", "/market", "/strategies", "/simulation"}:
        return _query(query, DOCUMENT_KEYS)
    if re.fullmatch(r"/assets/[A-Za-z0-9][A-Za-z0-9._-]{0,180}\.(?:js|css|svg|woff2?)", path):
        return not query
    if method != "GET" or not path.startswith("/api/v1/"):
        return False
    relative = path.removeprefix("/api/v1")
    return any(re.fullmatch(pattern, relative) and _query(query, keys) for pattern, keys in RULES)


class RestorePreviewMiddleware:
    def __init__(self, app, *, descriptor):
        self.app, self.descriptor = app, descriptor
        self.target = urlsplit(descriptor.origin)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers", [])
        hosts = [v for k, v in headers if k.lower() == b"host"]
        try:
            raw = scope.get("raw_path", scope["path"].encode("ascii"))
            path_ok = (
                unquote_to_bytes(raw).decode("utf-8", errors="strict") == scope["path"]
                and not re.search(rb"%(?:2f|5c|25)", raw, flags=re.I)
                and "\\" not in scope["path"]
                and ".." not in scope["path"]
            )
        except (UnicodeError, TypeError):
            path_ok = False
        permitted = (
            hosts == [self.target.netloc.encode("ascii")]
            and scope.get("client", (None,))[0] == "127.0.0.1"
            and scope.get("server") == ("127.0.0.1", self.target.port)
            and scope.get("scheme") == "http"
            and path_ok
            and allowed_request(scope["method"], scope["path"], scope.get("query_string", b""))
        )
        if not permitted:
            response = JSONResponse(
                {
                    "detail": {
                        "code": "RESTORE_PREVIEW_READ_ONLY",
                        "message": "恢复副本仅允许已审核的只读阅读。",
                    }
                },
                status_code=403,
                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


@router.get("/restore-preview")
def preview_status(request: Request):
    descriptor = getattr(request.app.state, "restore_preview_descriptor", None)
    runtime = request.app.state.local_runtime_identity
    if descriptor is None or runtime is None:
        return JSONResponse(
            {"detail": {"code": "RESTORE_PREVIEW_NOT_AVAILABLE"}},
            status_code=404,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )
    value = public_status(descriptor, started_at=runtime.started_at.astimezone(UTC).isoformat())
    return JSONResponse(
        value, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    )
