"""Independent monitor HTTP surface. GET has no collector or external-source I/O."""

from fastapi import APIRouter, HTTPException, Request, Response

from laicai.market import intraday_service as service
from laicai.market.intraday_contract import (
    CreateRule,
    IntradayRejected,
    SetRuleEnabled,
    request_identity,
)
from laicai.market.watchlist_routes import verify_write_origin
from laicai.platform.health import database_health

router = APIRouter(prefix="/monitor", tags=["intraday-monitor"])


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "监控请求尚未确认，请保留原操作标识核对。"},
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def _database(request):
    engine = request.app.state.engine
    if engine is None:
        raise IntradayRejected("INTRADAY_DATABASE_UNAVAILABLE")
    health = database_health(engine)
    if health.status != "ready":
        raise IntradayRejected(
            "MIGRATIONS_REQUIRED" if health.status == "schema_pending" else "DATABASE_UNAVAILABLE"
        )
    return engine


def _headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


def _closed(operation):
    try:
        return operation()
    except IntradayRejected as error:
        raise _error(error.status, error.code) from None
    except Exception:
        raise _error(503, "INTRADAY_UNCONFIRMED") from None


def _query(request):
    if request.query_params:
        raise _error(422, "INTRADAY_QUERY_INVALID")


@router.get("")
def monitor(request: Request, response: Response):
    _query(request)
    _headers(response)

    def read():
        engine = request.app.state.engine
        if engine is not None:
            _database(request)
        return service.read_monitor(engine, request.app.state.settings)

    return _closed(read)


@router.post("/rules")
def create(command: CreateRule, request: Request, response: Response):
    _query(request)
    _headers(response)
    verify_write_origin(request)
    return _closed(
        lambda: service.create_rule(
            _database(request), command, settings=request.app.state.settings
        )
    )


@router.post("/rules/{rule_id}/enabled")
def enabled(rule_id: str, command: SetRuleEnabled, request: Request, response: Response):
    _query(request)
    _headers(response)
    verify_write_origin(request)
    try:
        request_identity(rule_id)
    except ValueError:
        raise _error(422, "INTRADAY_RULE_ID_INVALID") from None
    return _closed(
        lambda: service.set_enabled(
            _database(request), rule_id, command, settings=request.app.state.settings
        )
    )


@router.get("/commands/{request_id}")
def command_receipt(request_id: str, request: Request, response: Response):
    _query(request)
    _headers(response)
    try:
        request_identity(request_id)
    except ValueError:
        raise _error(422, "INTRADAY_REQUEST_ID_INVALID") from None
    return _closed(lambda: service.read_command(_database(request), request_id))
