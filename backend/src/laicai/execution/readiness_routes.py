"""Public simulation prerequisites are read-only; there is no input-upload route."""

from fastapi import APIRouter, HTTPException, Request, Response

from laicai.execution import readiness_service as service
from laicai.execution import source_inventory
from laicai.market.catalog import find_instrument
from laicai.market.exchange_schedule_read import ReferenceUnavailable, get_reference

router = APIRouter(prefix="/simulations", tags=["simulation-readiness"])


def fail(code: str, status: int, message: str) -> HTTPException:
    return HTTPException(
        status,
        detail={"code": code, "message": message},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/session-reference")
def session_reference(request: Request, response: Response, instrument_id: str | None = None):
    response.headers["Cache-Control"] = "no-store"
    if (
        list(request.query_params.keys()) != ["instrument_id"]
        or len(request.query_params.getlist("instrument_id")) != 1
        or instrument_id is None
        or not 1 <= len(instrument_id) <= 64
        or instrument_id != instrument_id.strip().upper()
    ):
        raise fail("EXCHANGE_SESSION_REFERENCE_QUERY_INVALID", 422, "只接受一个规范品种标识。")
    if instrument_id.startswith("TEST:"):
        raise fail("FIXTURE_NOT_ALLOWED", 403, "合成数据不能获得真实交易所时段依据。")
    instrument = find_instrument(instrument_id)
    if instrument is None:
        raise fail("INSTRUMENT_NOT_FOUND", 404, "品种不在当前目录中。")
    try:
        return get_reference(instrument, getattr(request.app.state, "engine", None))
    except ReferenceUnavailable as error:
        raise fail(
            error.code, error.status, "交易所常规时段参考暂不可用，不会推断开盘或成交。"
        ) from None


@router.get("/sources")
def sources(request: Request, response: Response, instrument_id: str | None = None) -> dict:
    response.headers["Cache-Control"] = "no-store"
    if (
        list(request.query_params.keys()) != ["instrument_id"]
        or len(request.query_params.getlist("instrument_id")) != 1
        or instrument_id is None
        or not 1 <= len(instrument_id) <= 64
        or not instrument_id.strip()
    ):
        raise fail(
            "SOURCE_INVENTORY_QUERY_INVALID", 422, "只接受一个有效品种标识，不接受时钟或权限参数。"
        )
    instrument_id = instrument_id.strip().upper()
    if instrument_id.startswith("TEST:"):
        raise fail("FIXTURE_NOT_ALLOWED", 403, "合成夹具不能通过公开服务获得真实来源库存。")
    instrument = find_instrument(instrument_id)
    if instrument is None:
        raise fail("INSTRUMENT_NOT_FOUND", 404, "品种不在当前目录中。")
    try:
        return source_inventory.get_inventory(
            instrument, getattr(request.app.state, "engine", None)
        )
    except source_inventory.InventoryUnavailable as error:
        raise fail(error.code, error.status, "真实来源库存暂不可用，不会启用模拟盘。") from None


@router.get("/readiness")
def readiness(request: Request, response: Response, instrument_id: str | None = None) -> dict:
    response.headers["Cache-Control"] = "no-store"
    if (
        list(request.query_params.keys()) != ["instrument_id"]
        or len(request.query_params.getlist("instrument_id")) != 1
        or instrument_id is None
        or not 1 <= len(instrument_id) <= 64
        or not instrument_id.strip()
    ):
        raise fail("READINESS_QUERY_INVALID", 422, "只接受一个有效品种标识，不接受时钟或权限参数。")
    instrument = find_instrument(instrument_id.strip().upper())
    if instrument is None:
        raise fail("INSTRUMENT_NOT_FOUND", 404, "品种不在当前目录中。")
    try:
        return service.get_readiness(instrument, getattr(request.app.state, "engine", None))
    except service.ReadinessUnavailable as error:
        messages = {
            "FIXTURE_NOT_ALLOWED": "合成夹具不能通过公开服务获得真实模拟盘资格。",
            "READINESS_STORAGE_UNAVAILABLE": "核验所需的数据库暂不可用，请稍后重试。",
            "READINESS_IDENTITY_UNAVAILABLE": "品种身份登记暂不可用，请稍后重试。",
        }
        raise fail(
            error.code,
            error.status,
            messages.get(error.code, "数据前置核验暂不可用，不会启用模拟盘。"),
        ) from None
