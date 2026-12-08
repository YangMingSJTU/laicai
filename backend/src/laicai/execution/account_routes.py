"""Read accounts and confirm lifecycle actions, never create orders or price evidence."""

from collections.abc import Callable
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
)
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.execution import (
    account_exports,
    account_views,
    accounts,
    decision_history,
    resume_commands,
)
from laicai.market.watchlist_routes import verify_write_origin
from laicai.platform import host_journal_export
from laicai.platform.health import database_health
from laicai.platform.host_journal_domain_exports import account_result
from laicai.platform.pool_read_guard import pool_read_guard
from laicai.research.strategies.schemas import CommandKey

router = APIRouter(prefix="/simulations/accounts", tags=["simulation-accounts"])
Scope = Literal["real", "fixture"]
WRITES = [Depends(verify_write_origin)]


class LifecycleCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    expected_revision: Annotated[StrictInt, Field(ge=0)]
    idempotency_key: CommandKey
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation is required")
        return value


class StateCommand(LifecycleCommand):
    state: Literal["paused", "stopped"]


class VisibilityCommand(LifecycleCommand):
    archived: StrictBool


class ResumeCommand(LifecycleCommand):
    check_id: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def _query(request: Request, names: set[str]) -> None:
    if set(request.query_params) - names or any(
        len(request.query_params.getlist(name)) != 1 for name in request.query_params
    ):
        raise HTTPException(
            422, detail={"code": "INVALID_ACCOUNT_QUERY", "message": "不支持的账户查询参数。"}
        )


def call(
    request: Request, response: Response, action: Callable[[Session], dict], *, cleanup_state=None
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    engine = request.app.state.engine
    health = database_health(engine)
    if health.status != "ready":
        raise HTTPException(
            503,
            detail={
                "code": health.reason_code,
                "message": "账户存储暂不可用，请检查数据库与迁移。",
            },
        )
    try:
        if cleanup_state is None:
            with Session(engine) as session, session.begin():
                return action(session)
        with (
            host_journal_export.managed_context(Session(engine), cleanup_state) as session,
            host_journal_export.managed_context(session.begin(), cleanup_state),
        ):
            return action(session)
    except accounts.AccountConflict as error:
        raise HTTPException(
            error.status,
            detail={
                "code": error.code,
                "message": {
                    "REVISION_CONFLICT": "账户已更新，请重新读取后确认；未覆盖较新的记录。",
                    "IDEMPOTENCY_CONFLICT": "操作标识与原请求不一致，未重复执行。",
                    "ORDER_OR_STATE_REJECTED": "当前订单已锁定或状态不允许此操作，请刷新查看。",
                    "FIXTURE_TEST_DATABASE_REQUIRED": (
                        "合成账户只能在明确隔离的测试数据库中查看和操作。"
                    ),
                    "FROZEN_BINDING_MISMATCH": (
                        "此账户绑定另一运行版本，当前服务不会改用新算法计算。"
                    ),
                    "PROJECTION_MISMATCH": "账户缓存与历史不一致，已阻止继续操作。",
                    "ACCOUNT_SCOPE_MISMATCH": "账户模式与请求不符，未混用合成和真实记录。",
                    "RESUME_CHECK_CHANGED": "账户恢复条件已变化，请重新检查并确认。",
                    "RESUME_CHECK_EXPIRED": "恢复检查已过期，未改变账户状态。",
                    "BENCHMARK_ACCOUNT_READ_ONLY": (
                        "独立买入持有基准只在关联实验中查看，不接受策略或账户控制操作。"
                    ),
                    "INVALID_ACCOUNT_LIST_CONTEXT": (
                        "账户列表上下文无效或筛选条件已变化，请刷新列表。"
                    ),
                    "INVALID_ACCOUNT_LIST_CURSOR": "分页不属于当前账户列表，请刷新列表。",
                    "ACCOUNT_LIST_CONTEXT_CHANGED": (
                        "账户列表成员或归档资格已变化，未重排已有分页；请刷新列表。"
                    ),
                }.get(error.code, "账户操作未完成，原历史记录保留。"),
            },
        ) from None
    except (SQLAlchemyError, ValidationError, ValueError, KeyError, TypeError, OSError):
        raise HTTPException(
            503,
            detail={
                "code": "ACCOUNT_STORAGE_UNAVAILABLE",
                "message": "账户记录暂不可读取，未以零余额替代。",
            },
        ) from None


@router.get("")
def get_accounts(
    request: Request,
    response: Response,
    scope: Scope = "real",
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    context: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
) -> dict:
    _query(request, {"scope", "include_archived", "limit", "context", "cursor"})
    return call(
        request,
        response,
        lambda session: account_views.list_accounts(
            session,
            scope=scope,
            include_archived=include_archived,
            limit=limit,
            context=context,
            cursor=cursor,
        ),
    )


@router.get("/{account_id}")
def get_account(
    account_id: str, request: Request, response: Response, scope: Scope = "real"
) -> dict:
    _query(request, {"scope"})
    return call(
        request, response, lambda session: account_views.detail(session, account_id, scope=scope)
    )


@router.get("/{account_id}/decisions")
def get_decisions(
    account_id: str,
    request: Request,
    response: Response,
    scope: Scope = "real",
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
) -> dict:
    """History is a read-only snapshot, not the lifecycle mutator transaction."""
    _query(request, {"scope", "limit", "cursor"})
    response.headers["Cache-Control"] = "no-store"
    engine = request.app.state.engine
    health = database_health(engine)
    if health.status != "ready":
        raise HTTPException(
            503, detail={"code": health.reason_code, "message": "决策历史存储暂不可用。"}
        )
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with Session(connection) as session:
                    return decision_history.load_page(
                        session, account_id, scope=scope, limit=limit, cursor=cursor
                    )
    except accounts.AccountConflict as error:
        raise HTTPException(
            error.status,
            detail={
                "code": error.code,
                "message": "决策历史不可用或分页条件已变化，请刷新；原始记录未被修改。",
            },
        ) from None
    except (SQLAlchemyError, ValidationError, ValueError, KeyError, TypeError, OSError):
        raise HTTPException(
            503,
            detail={
                "code": "DECISION_HISTORY_STORAGE_UNAVAILABLE",
                "message": "暂时无法读取决策历史，未推断为无需交易。",
            },
        ) from None


@router.get("/{account_id}/export")
def export_account(
    account_id: str,
    request: Request,
    response: Response,
    expected_revision: Annotated[int, Query(ge=0)],
    scope: Scope = "real",
    format: account_exports.ExportFormat = "csv",
) -> Response:
    return host_journal_export.observe_export(
        request,
        "account.prepare_export",
        lambda: _prepare_account_export(
            account_id, request, response, expected_revision, scope, format
        ),
        partial(account_result, format=format),
        rejected=_export_rejected,
        unavailable=_export_unavailable,
    )


def _prepare_account_export(account_id, request, response, expected_revision, scope, format):
    _query(request, {"scope", "format", "expected_revision"})
    state = request.app.state
    with host_journal_export.pool_read_guard(getattr(state, "engine", None), state):
        payload = call(
            request,
            response,
            lambda session: account_exports.load(
                session, account_id, scope=scope, expected_revision=expected_revision
            ),
            cleanup_state=state,
        )
    exported = account_exports.render(payload, format)
    account = payload["account"]
    prepared = Response(
        exported.content,
        media_type=exported.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{exported.filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Laicai-Ledger-Id": payload["ledger_id"],
            "X-Laicai-Account-Id": account["id"],
            "X-Laicai-Account-Revision": str(account["revision"]),
            "X-Laicai-State-Hash": account["state_hash"],
            "X-Laicai-Binding-Hash": account["binding_hash"],
            "X-Laicai-Data-Mode": account["data_mode"],
            "X-Laicai-Currency": account["currency"],
        },
    )
    return prepared, payload


def _export_rejected(error: HTTPException) -> bool:
    if type(error.detail) is not dict or type(error.detail.get("code")) is not str:
        return False
    return (error.status_code, error.detail.get("code")) in {
        (404, "ACCOUNT_NOT_FOUND"),
        (422, "INVALID_ACCOUNT_QUERY"),
        (422, "INVALID_ACCOUNT_SCOPE"),
        (422, "INVALID_ACCOUNT_EXPORT_REVISION"),
        (403, "DERIVED_EXPORT_NOT_ALLOWED"),
        (403, "FIXTURE_TEST_DATABASE_REQUIRED"),
        (403, "ACCOUNT_SCOPE_MISMATCH"),
        (403, "BENCHMARK_ACCOUNT_READ_ONLY"),
        (409, "REVISION_CONFLICT"),
    }


def _export_unavailable() -> HTTPException:
    return HTTPException(
        503,
        detail={
            "code": "ACCOUNT_STORAGE_UNAVAILABLE",
            "message": "账户记录暂不可读取，未以零余额替代。",
        },
    )


def _lifecycle(
    session: Session, account_id: str, scope: Scope, action: Callable[[Session], dict]
) -> dict:
    # Check mode before applying a command, not only while rendering its response.
    # Opening metadata is immutable. Do not acquire the account lock here:
    # every mutator must keep command-key -> account lock order to avoid deadlocks.
    from laicai.execution.models import SimulationAccount

    row = session.get(SimulationAccount, account_id)
    if row is None:
        raise accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
    account_views.require_scope(session, scope, row)
    account_views.require_strategy(row)
    action(session)
    return account_views.detail(session, account_id, scope=scope)


_RESUME_COMMAND_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_RESUME_COMMAND_ERRORS = {
    "INVALID_RESUME_COMMAND_QUERY": (422, "原恢复操作的查询参数无效。"),
    "ACCOUNT_NOT_FOUND": (404, "原账户不存在，未切换到其他账户。"),
    "ACCOUNT_SCOPE_MISMATCH": (403, "原账户与查询模式不一致。"),
    "FIXTURE_TEST_DATABASE_REQUIRED": (403, "TEST账户只能在专用隔离数据库中核对。"),
    "FIXTURE_IDENTITY_REQUIRED": (403, "原TEST品种身份暂不可核验。"),
    "REAL_SIMULATION_IDENTITY_REQUIRED": (403, "原真实品种身份暂不可核验。"),
    "SIMULATION_DATABASE_MISMATCH": (403, "实际数据库与原账户配置不一致。"),
    "SIMULATION_MODE_IDENTITY_MISMATCH": (403, "原账户模式与品种身份不一致。"),
    "SIMULATION_ACCOUNT_MODE_BINDING_MISMATCH": (403, "原账户的冻结身份绑定不一致。"),
    "BENCHMARK_ACCOUNT_READ_ONLY": (403, "独立基准不接受恢复命令查询。"),
    "RESUME_COMMAND_BINDING_MISMATCH": (409, "原操作标识不属于此账户和恢复请求。"),
    "RESUME_COMMAND_INTEGRITY_INVALID": (409, "原恢复记录未通过完整核验，未推断为成功。"),
    "RESUME_COMMAND_UNAVAILABLE": (503, "原恢复结果暂不可确认，请保留原操作标识。"),
}


def _resume_command_error(code):
    public_code = code if code in _RESUME_COMMAND_ERRORS else "RESUME_COMMAND_UNAVAILABLE"
    status, message = _RESUME_COMMAND_ERRORS[public_code]
    return HTTPException(
        status,
        detail={"code": public_code, "message": message},
        headers=_RESUME_COMMAND_HEADERS,
    )


def _resume_command_call(request, response, action):
    response.headers.update(_RESUME_COMMAND_HEADERS)
    primary = None
    try:
        engine = request.app.state.engine
        if engine is None:
            raise accounts.AccountConflict("RESUME_COMMAND_UNAVAILABLE", 503)
        with pool_read_guard(engine):
            if database_health(engine).status != "ready":
                raise accounts.AccountConflict("RESUME_COMMAND_UNAVAILABLE", 503)
            with engine.connect() as connection:
                try:
                    connection = connection.execution_options(isolation_level="REPEATABLE READ")
                    with connection.begin():
                        try:
                            connection.execute(text("SET TRANSACTION READ ONLY"))
                            with Session(bind=connection, autoflush=False) as session:
                                try:
                                    result = action(session)
                                except BaseException as error:
                                    primary = error
                                    raise
                        except BaseException as error:
                            if primary is None:
                                primary = error
                            raise
                except BaseException as error:
                    if primary is None:
                        primary = error
                    raise
        # No success escapes before transaction, Session and connection cleanup finish.
        return result
    except BaseException as error:
        failure = primary if primary is not None else error
        if not isinstance(failure, Exception):
            raise failure from None
        if isinstance(failure, accounts.AccountConflict):
            raise _resume_command_error(failure.code) from None
        raise _resume_command_error("RESUME_COMMAND_UNAVAILABLE") from None


@router.get("/{account_id}/resume-commands/{key}")
def get_resume_command(account_id: str, key: str, request: Request, response: Response) -> dict:
    # Parse this closed read boundary here so rejected values never use the default
    # validation response, which can echo arbitrary caller text and omit our headers.
    query = request.query_params
    try:
        if set(query) != {"scope", "expected_revision", "check_id"} or any(
            len(query.getlist(name)) != 1 for name in query
        ):
            raise ValueError
        raw_revision = query["expected_revision"]
        revision = int(raw_revision)
        if str(revision) != raw_revision:
            raise ValueError
        resume_commands.admit(
            account_id,
            key=key,
            scope=query["scope"],
            expected_revision=revision,
            check_id=query["check_id"],
        )
    except (ValueError, TypeError):
        raise _resume_command_error("INVALID_RESUME_COMMAND_QUERY") from None
    return _resume_command_call(
        request,
        response,
        lambda session: resume_commands.load(
            session,
            account_id,
            key=key,
            scope=query["scope"],
            expected_revision=revision,
            check_id=query["check_id"],
        ),
    )


@router.get("/{account_id}/resume-check")
def check_resume(
    account_id: str, request: Request, response: Response, scope: Scope = "real"
) -> dict:
    _query(request, {"scope"})
    return call(
        request,
        response,
        lambda session: account_views.resume_check(session, account_id, scope=scope),
    )


@router.post("/{account_id}/resume", dependencies=WRITES)
def resume_account(
    account_id: str,
    body: ResumeCommand,
    request: Request,
    response: Response,
    scope: Scope = "real",
) -> dict:
    _query(request, {"scope"})
    return call(
        request,
        response,
        lambda session: _lifecycle(
            session,
            account_id,
            scope,
            lambda session: accounts.resume_account(
                session,
                account_id,
                expected_revision=body.expected_revision,
                check_id=body.check_id,
                key=body.idempotency_key,
                test_scope=scope == "fixture",
            ),
        ),
    )


@router.post("/{account_id}/state", dependencies=WRITES)
def change_state(
    account_id: str, body: StateCommand, request: Request, response: Response, scope: Scope = "real"
) -> dict:
    _query(request, {"scope"})
    return call(
        request,
        response,
        lambda session: _lifecycle(
            session,
            account_id,
            scope,
            lambda session: accounts.set_state(
                session,
                account_id,
                state=body.state,
                expected_revision=body.expected_revision,
                key=body.idempotency_key,
                test_scope=scope == "fixture",
            ),
        ),
    )


@router.post("/{account_id}/orders/{order_id}/cancel", dependencies=WRITES)
def cancel_order(
    account_id: str,
    order_id: str,
    body: LifecycleCommand,
    request: Request,
    response: Response,
    scope: Scope = "real",
) -> dict:
    _query(request, {"scope"})
    return call(
        request,
        response,
        lambda session: _lifecycle(
            session,
            account_id,
            scope,
            lambda session: accounts.cancel_order(
                session,
                account_id,
                order_id=order_id,
                expected_revision=body.expected_revision,
                key=body.idempotency_key,
                test_scope=scope == "fixture",
            ),
        ),
    )


@router.put("/{account_id}/visibility", dependencies=WRITES)
def change_visibility(
    account_id: str,
    body: VisibilityCommand,
    request: Request,
    response: Response,
    scope: Scope = "real",
) -> dict:
    _query(request, {"scope"})
    return call(
        request,
        response,
        lambda session: _lifecycle(
            session,
            account_id,
            scope,
            lambda session: accounts.set_archived(
                session,
                account_id,
                archived=body.archived,
                expected_revision=body.expected_revision,
                key=body.idempotency_key,
                test_scope=scope == "fixture",
            ),
        ),
    )
