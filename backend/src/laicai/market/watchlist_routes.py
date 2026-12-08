from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import ValidationError
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from laicai.market.catalog import find_instrument
from laicai.market.schemas import InstrumentSummary, WatchlistEntry, WatchlistResponse
from laicai.market.watchlist import (
    CatalogIdentityUnavailable,
    add_watchlist,
    list_watchlist,
    remove_watchlist,
)
from laicai.platform.health import database_health

router = APIRouter(prefix="/watchlist", tags=["watchlist"])
InstrumentId = Annotated[str, Path(min_length=1, max_length=64)]
TRUSTED_LOCAL_ORIGINS = {
    ("http", host, port) for host in ("localhost", "127.0.0.1") for port in (5173, 8000)
}


def fail(code: str, message: str, status: int = 503) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


def origin_tuple(value: str) -> tuple[str, str | None, int] | None:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            return None
        return (
            parsed.scheme,
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )
    except ValueError:
        return None


def verify_write_origin(request: Request) -> None:
    # Do not trust a matching Origin/Host pair on an arbitrary DNS name (DNS rebinding).
    # This module is local-only; a future authenticated deployment must define its own policy.
    if request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise _audited_origin_failure(
            request, "WRITE_HOST_REJECTED", "仅本机来源可以修改本地自选。"
        )
    origin = request.headers.get("origin")
    # Non-browser tools do not send Origin. No cookie/account authentication exists in this stage.
    if origin is None:
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            raise _audited_origin_failure(
                request, "CROSS_SITE_WRITE_REJECTED", "该来源不允许修改本地自选。"
            )
        return
    source = origin_tuple(origin)
    target = origin_tuple(str(request.base_url))
    if source is None or (source != target and source not in TRUSTED_LOCAL_ORIGINS):
        raise _audited_origin_failure(
            request, "WRITE_ORIGIN_REJECTED", "该来源不允许修改本地自选。"
        )


def _audited_origin_failure(request, reason, message):
    headers = {"Cache-Control": "no-store", "X-Laicai-Security-Audit-Status": "unconfirmed"}
    try:
        from laicai.platform.security_audit_capture import audit_write_rejection

        headers = audit_write_rejection(request, reason)
    except Exception:
        pass

    return HTTPException(
        403,
        detail={"code": "ORIGIN_NOT_ALLOWED", "message": message},
        headers=headers,
    )


def require_engine(request: Request) -> Engine:
    engine = request.app.state.engine
    dependency = database_health(engine)
    messages = {
        "not_configured": "未配置数据库，暂时无法读取或保存自选。",
        "unreachable": "数据库暂不可用，请稍后重试。",
        "schema_pending": "数据库迁移尚未完成，暂时无法读取或保存自选。",
    }
    if dependency.status != "ready":
        raise fail(dependency.reason_code or "DATABASE_UNAVAILABLE", messages[dependency.status])
    return engine


def require_instrument(instrument_id: InstrumentId) -> InstrumentSummary:
    instrument = find_instrument(instrument_id.strip().upper())
    if instrument is None:
        raise fail("INSTRUMENT_NOT_FOUND", "品种不存在；演示品种不能加入真实自选。", status=404)
    return instrument


@router.get("", response_model=WatchlistResponse)
def get_watchlist(request: Request, response: Response) -> WatchlistResponse:
    response.headers["Cache-Control"] = "no-store"
    engine = require_engine(request)
    try:
        return list_watchlist(engine)
    except (SQLAlchemyError, ValidationError):
        raise fail("DATABASE_UNAVAILABLE", "暂时无法读取自选，请稍后重试。") from None


@router.put(
    "/{instrument_id}", response_model=WatchlistEntry, dependencies=[Depends(verify_write_origin)]
)
def put_watchlist(
    request: Request,
    response: Response,
    instrument: Annotated[InstrumentSummary, Depends(require_instrument)],
) -> WatchlistEntry:
    response.headers["Cache-Control"] = "no-store"
    engine = require_engine(request)
    try:
        return add_watchlist(engine, instrument)
    except CatalogIdentityUnavailable:
        raise fail("CATALOG_UNAVAILABLE", "品种身份登记尚未就绪，暂时无法加入自选。") from None
    except SQLAlchemyError:
        raise fail("DATABASE_UNAVAILABLE", "暂时无法保存自选，请稍后重试。") from None


@router.delete("/{instrument_id}", status_code=204, dependencies=[Depends(verify_write_origin)])
def delete_watchlist(
    request: Request,
    instrument_id: InstrumentId,
) -> Response:
    canonical_id = instrument_id.strip().upper()
    configured = find_instrument(canonical_id)
    # Obviously non-qualified demo/unknown IDs cannot refer to registered venue identities.
    if configured is None and (":" not in canonical_id or not all(canonical_id.split(":"))):
        raise fail("INSTRUMENT_NOT_FOUND", "品种不存在。", status=404)
    engine = require_engine(request)
    try:
        found = remove_watchlist(engine, canonical_id, allow_unregistered=configured is not None)
    except SQLAlchemyError:
        raise fail("DATABASE_UNAVAILABLE", "暂时无法移除自选，请稍后重试。") from None
    if not found:
        raise fail("INSTRUMENT_NOT_FOUND", "品种不存在。", status=404)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
