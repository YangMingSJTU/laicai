"""Explicit creation and original-key reconciliation, never client-source admission."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.execution import accounts, creation_service
from laicai.execution.creation_contract import CreationCommand, CreationInput
from laicai.market.watchlist_routes import verify_write_origin
from laicai.platform.health import database_health

router = APIRouter(prefix="/simulations", tags=["simulation-creation"])
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
WRITES = [Depends(verify_write_origin)]
_ERRORS = {
    "RELEASE_NOT_FOUND": (404, "指定发布版本不存在。"),
    "FROZEN_RELEASE_MISMATCH": (409, "发布版本或当前实现不匹配，未创建账户。"),
    "SIMULATION_MODE_IDENTITY_MISMATCH": (403, "品种身份和所选模式不匹配。"),
    "SIMULATION_DATABASE_MISMATCH": (403, "实际数据库与配置不匹配。"),
    "FIXTURE_TEST_DATABASE_REQUIRED": (403, "TEST实验仅允许专用隔离数据库。"),
    "FIXTURE_IDENTITY_REQUIRED": (403, "此品种不是已登记的TEST身份。"),
    "REAL_SIMULATION_IDENTITY_REQUIRED": (403, "此品种尚无已核验的真实身份。"),
    "INVALID_COMMAND_KEY": (422, "原操作标识无效。"),
    "SIMULATION_ACCOUNT_MODE_BINDING_MISMATCH": (403, "账户与原模式绑定不匹配。"),
    "CREATION_READINESS_BLOCKED": (403, "当前来源、规则或用途未通过，未创建实验。"),
    "CREATION_CHECK_CHANGED": (409, "原核对条件已变化，请保留输入并重新核对。"),
    "CREATION_CHECK_EXPIRED": (409, "核对已过期，请保留输入并重新核对。"),
    "IDEMPOTENCY_CONFLICT": (409, "原操作标识属于不同请求，未重复创建。"),
    "CREATION_COMMAND_SCOPE_MISMATCH": (409, "原操作不属于此发布和模式。"),
    "CREATION_COMMAND_INTEGRITY_INVALID": (409, "原操作结果无法完整核对，未推断为成功。"),
}


def _reject(code, status=503):
    known_status, message = _ERRORS.get(code, (503, "创建条件或结果暂不可确认，请保留原操作标识。"))
    public_code = code if code in _ERRORS else "SIMULATION_CREATION_UNAVAILABLE"
    return HTTPException(
        known_status, detail={"code": public_code, "message": message}, headers=HEADERS
    )


def _query(request, keys):
    if set(request.query_params) != set(keys) or any(
        len(request.query_params.getlist(key)) != 1 for key in keys
    ):
        raise HTTPException(
            422,
            detail={"code": "INVALID_CREATION_QUERY", "message": "创建查询参数无效。"},
            headers=HEADERS,
        )


def _call(request, response, action, *, readonly):
    response.headers.update(HEADERS)
    engine = request.app.state.engine
    try:
        if engine is None or database_health(engine).status != "ready":
            raise _reject("SIMULATION_CREATION_UNAVAILABLE")
        if readonly:
            with engine.connect().execution_options(
                isolation_level="REPEATABLE READ"
            ) as connection:
                with connection.begin():
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    with Session(bind=connection, autoflush=False) as session:
                        result = action(session)
        else:
            with Session(engine) as session, session.begin():
                result = action(session)
        # Transaction, session and connection exits are part of the known result.
        return result
    except accounts.AccountConflict as error:
        raise _reject(error.code, error.status) from None
    except Exception:
        # No SQL, provider text, private evidence or cleanup exception is public.
        raise _reject("SIMULATION_CREATION_UNAVAILABLE") from None


@router.post("/creation-check", dependencies=WRITES)
def check_creation(body: CreationInput, request: Request, response: Response):
    _query(request, set())
    return _call(
        request,
        response,
        lambda session: creation_service.prepare(session, body).preview,
        readonly=True,
    )


@router.post("", dependencies=WRITES, status_code=201)
def create_simulation(body: CreationCommand, request: Request, response: Response):
    _query(request, set())
    return _call(
        request, response, lambda session: creation_service.create(session, body), readonly=False
    )


@router.get("/creation-commands/{key}")
def get_creation_command(
    key: Annotated[str, Path(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")],
    request: Request,
    response: Response,
    scope: Literal["real", "fixture"],
    release_id: str,
):
    _query(request, {"scope", "release_id"})
    return _call(
        request,
        response,
        lambda session: creation_service.lookup(
            session, key=key, scope=scope, release_id=release_id
        ),
        readonly=True,
    )
