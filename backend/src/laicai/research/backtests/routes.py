import copy
import csv
import io
import json
import re
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC
from decimal import Decimal
from functools import partial
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from laicai.market.watchlist_routes import require_engine, verify_write_origin
from laicai.platform.tasks import create_task_app
from laicai.research.backtests import jobs, service
from laicai.research.backtests.dataset_preparation_schemas import (
    Preparation,
    Registration,
    ReviewedRegistration,
)
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord, BacktestRun
from laicai.research.backtests.schemas import CreateBacktest
from laicai.research.strategies.models import StrategyRelease

router = APIRouter(prefix="/backtests", tags=["historical-backtests"])
WRITES = [Depends(verify_write_origin)]
ReportId = Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]


def call(request: Request, response: Response, action: Callable):
    response.headers["Cache-Control"] = "no-store"
    engine = require_engine(request)
    try:
        with Session(engine) as session, session.begin():
            return action(session)
    except service.BacktestConflict as error:
        raise HTTPException(
            error.status,
            detail={
                "code": error.code,
                "message": {
                    "IDEMPOTENCY_CONFLICT": "此操作标识已用于不同回测，请重新确认。",
                    "EXECUTION_DATA_NOT_APPROVED": "执行数据尚未核验，不能启动回测。",
                    "RESEARCH_DISABLED": "该品种仅展示行情，已停用策略研究；历史报告仍可读取。",
                    "DERIVED_EXPORT_NOT_ALLOWED": "此数据来源尚未允许衍生报告导出。",
                    "FROZEN_STRATEGY_UNAVAILABLE": "当前运行环境与发布版本不一致，不能替换旧算法。",
                    "DATASET_TIMING_MISMATCH": "数据集与策略的延迟不同，请选择时点匹配的数据集。",
                    "DATASET_INTERVAL_MISMATCH": "数据集起止未对齐决策时点，不能静默缩短区间。",
                }.get(error.code, "回测请求无法执行；请检查所选版本和数据集。"),
            },
        ) from None
    except (SQLAlchemyError, ValidationError):
        raise HTTPException(
            503,
            detail={
                "code": "BACKTEST_STORAGE_UNAVAILABLE",
                "message": "回测存储暂不可用，请稍后重试。",
            },
        ) from None


@router.get("/datasets")
def datasets(
    request: Request,
    response: Response,
    instrument_id: Annotated[str | None, Query(max_length=64)] = None,
) -> dict:
    def read(session):
        query = select(BacktestDataset).order_by(
            BacktestDataset.created_at.desc(), BacktestDataset.id
        )
        if instrument_id:
            query = query.where(BacktestDataset.instrument_id == instrument_id)
        items = []
        for dataset in session.scalars(query.limit(100)):
            try:
                service.check_dataset(session, dataset)
            except service.BacktestConflict:
                continue
            items.append(service.dataset_dict(dataset))
        return {"items": items, "reason_code": None if items else "EXECUTION_DATA_NOT_APPROVED"}

    return call(request, response, read)


@router.post("/runs", dependencies=WRITES)
def create(body: CreateBacktest, request: Request, response: Response) -> dict:
    require_engine(request)
    task_app = create_task_app(request.app.state.settings, synchronous=True)
    return call(
        request,
        response,
        lambda session: service.run_dict(
            service.create_run(session, body, task_app.tasks["research.backtest"])
        ),
    )


@router.get("/runs")
def runs(
    request: Request,
    response: Response,
    release_id: Annotated[str | None, Query(max_length=36)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    def read(session):
        query = select(BacktestRun).order_by(BacktestRun.created_at.desc(), BacktestRun.id)
        if release_id:
            query = query.where(BacktestRun.release_id == release_id)
        return {"items": [service.run_dict(run) for run in session.scalars(query.limit(limit))]}

    return call(request, response, read)


def get_run(session, run_id):
    run = session.get(BacktestRun, str(run_id))
    if run is None:
        raise service.BacktestConflict("RUN_NOT_FOUND", 404)
    return run


@router.get("/runs/{run_id}")
def run(run_id: UUID, request: Request, response: Response) -> dict:
    return call(request, response, lambda session: service.run_dict(get_run(session, run_id)))


@router.post("/runs/{run_id}/cancel", dependencies=WRITES)
def cancel(run_id: UUID, request: Request, response: Response) -> dict:
    def update(session):
        get_run(session, run_id)
        return service.run_dict(jobs.cancel(session, str(run_id)))

    return call(request, response, update)


def get_report(session, report_id):
    report = session.get(BacktestReportRecord, report_id)
    if report is None:
        raise service.BacktestConflict("REPORT_NOT_FOUND", 404)
    return report


def public_report(report) -> dict:
    # Raw execution input stays frozen in the database, not in browser exports.
    payload = copy.deepcopy(report.payload)
    frozen = payload["result"]["manifest"]["input"]
    for key in ("bars", "dividends", "splits"):
        values = frozen.pop(key)
        frozen[key + "_summary"] = {"count": len(values), "sha256": service.digest(values)}
    sessions = frozen["calendar"].pop("sessions")
    frozen["calendar"]["sessions_summary"] = {
        "count": len(sessions),
        "sha256": service.digest(sessions),
    }
    for account_key in ("strategy_account", "benchmark_account"):
        account = payload["result"][account_key]
        for order in account["orders"]:
            for key in (
                "historical_volume",
                "historical_volume_at",
                "historical_volume_available_at",
            ):
                order["request"].pop(key, None)
            evidence = order.pop("evidence", None)
            order["evidence_summary"] = {
                "present": evidence is not None,
                "sha256": service.digest(evidence) if evidence is not None else None,
            }
        entitlements = account.pop("entitlements")
        account["entitlements_summary"] = {
            "count": len(entitlements),
            "sha256": service.digest(entitlements),
        }
    return {
        "id": report.id,
        "run_id": report.run_id,
        "created_at": report.created_at.astimezone(UTC).isoformat(),
        **payload,
    }


@router.get("/reports/{report_id}")
def report(report_id: ReportId, request: Request, response: Response) -> dict:
    return call(request, response, lambda session: public_report(get_report(session, report_id)))


EXPORT_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
EXPORT_ERRORS = {
    "BACKTEST_EXPORT_INVALID_QUERY": 422,
    "BACKTEST_EXPORT_STORAGE_INVALID": 503,
    "BACKTEST_STORAGE_UNAVAILABLE": 503,
    "REPORT_NOT_FOUND": 404,
    "DERIVED_EXPORT_NOT_ALLOWED": 403,
    "EXECUTION_DATA_NOT_APPROVED": 403,
    "FIXTURE_DATABASE_REQUIRED": 403,
    "CALENDAR_NOT_APPROVED": 403,
    "SEALED_INPUT_MISMATCH": 422,
    "SEALED_INPUT_REQUIRED": 422,
    "IDENTITY_NOT_VERIFIED": 422,
    "TRADING_DAY_GAP": 422,
}
EXPORT_RAW_KEYS = frozenset(
    {
        "bars",
        "dividends",
        "splits",
        "sessions",
        "entitlements",
        "evidence",
        "historical_volume",
        "historical_volume_at",
        "historical_volume_available_at",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "open_price",
        "source_hash",
        "gross_per_share",
        "withholding_rate",
        "record_at",
        "ex_at",
        "pay_at",
    }
)


def _export_error(code, status=None):
    expected = EXPORT_ERRORS.get(code) if type(code) is str else None
    if expected is None or (status is not None and status != expected):
        code, expected = "BACKTEST_EXPORT_STORAGE_INVALID", 503
    return HTTPException(
        expected,
        detail={
            "code": code,
            "message": "报告导出未通过核验；未生成下载文件，请核对原报告或稍后重试。",
        },
        headers=EXPORT_HEADERS,
    )


def _export_require(condition):
    if not condition:
        raise service.BacktestConflict("BACKTEST_EXPORT_STORAGE_INVALID", 503)


def _export_report(session, report_id):
    from laicai.research.strategies.service import digest as release_config_digest

    record = get_report(session, report_id)
    payload = record.payload
    _export_require(record.id == report_id and type(payload) is dict)
    _export_require(
        set(payload)
        <= {
            "kind",
            "data_mode",
            "release_id",
            "dataset_id",
            "environment",
            "strategy_config",
            "result",
            "replaces_report_id",
            "revision_reason",
            "dataset_basis",
        }
    )
    _export_require(service.digest({"run_id": record.run_id, "payload": payload}) == report_id)
    run = session.get(BacktestRun, record.run_id)
    _export_require(
        run is not None
        and run.id == record.run_id
        and run.status == "succeeded"
        and run.report_id == report_id
    )
    frozen = run.request["input"]
    _export_require(payload["kind"] == "historical_backtest")
    _export_require(
        payload["result"]["report_type"] == "historical_backtest"
        and payload["result"]["status"] in {"completed", "incomplete"}
    )
    _export_require(
        payload["release_id"] == run.release_id and payload["dataset_id"] == run.dataset_id
    )
    _export_require(payload["data_mode"] == run.request["data_mode"] == frozen["data_mode"])
    _export_require(payload["result"]["data_mode"] == payload["data_mode"])
    _export_require(
        payload["environment"] == run.environment
        and payload["strategy_config"] == run.request["strategy_config"]
    )
    _export_require(payload["result"]["manifest"]["input"] == frozen)
    _export_require(payload.get("dataset_basis") == run.request.get("dataset_basis"))
    _export_require(
        payload.get("replaces_report_id") == run.request.get("replaces_report_id")
        and payload.get("revision_reason") == run.request.get("revision_reason")
    )
    dataset = session.get(BacktestDataset, run.dataset_id)
    _export_require(
        dataset is not None
        and dataset.id == run.dataset_id
        and type(dataset.derived_export_allowed) is bool
    )
    _export_require(type(dataset.input) is dict and type(dataset.evidence) is dict)
    _export_require(dataset.input["dataset_id"] == dataset.id == frozen["dataset_id"])
    original = {**dataset.input, "dataset_id": "content-addressed"}
    _export_require(service.digest({"input": original, "evidence": dataset.evidence}) == dataset.id)
    _export_require(dataset.data_mode == payload["data_mode"] == dataset.input["data_mode"])
    _export_require(
        dataset.instrument_id == dataset.input["instrument_id"] == frozen["instrument_id"]
    )
    expected = {
        **dataset.input,
        "initial_cash": frozen["initial_cash"],
        "benchmark_budget": frozen["benchmark_budget"],
        "strategy": frozen["strategy"],
    }
    _export_require(expected == frozen and frozen["benchmark_budget"] == frozen["initial_cash"])
    release = session.get(StrategyRelease, run.release_id)
    _export_require(
        release is not None
        and release.id == run.release_id
        and release.config == payload["strategy_config"]
    )
    _export_require(release_config_digest(release.config) == release.config_hash)
    strategy = frozen["strategy"]
    _export_require(
        strategy["release_id"] == release.id and strategy["code_hash"] == release.code_hash
    )
    _export_require(
        strategy["algorithm_id"] == release.config["algorithm_id"]
        and type(strategy["parameters"]) is list
        and len(strategy["parameters"]) == len(release.config["parameters"])
        and dict(strategy["parameters"]) == release.config["parameters"]
    )
    _export_require(
        Decimal(strategy["max_position_weight"])
        == Decimal(release.config["risk"]["max_position_weight"])
    )
    _export_require(
        Decimal(strategy["min_cash_weight"]) == Decimal(release.config["risk"]["min_cash_weight"])
    )
    _export_require(strategy["minimum_history"] == release.config["minimum_history"])
    _export_require(frozen["decision_delay_minutes"] == release.config["timing"]["delay_minutes"])
    _export_require(frozen["currency"] == dataset.input["currency"])
    # Keep the original live policy check; historical readability is not export permission.
    service.check_dataset(session, dataset)
    allowed_now = dataset.data_mode == "fixture" or service.REAL_EXECUTION_APPROVALS.get(
        service.digest(dataset.evidence), False
    )
    if not dataset.derived_export_allowed or not allowed_now:
        raise service.BacktestConflict("DERIVED_EXPORT_NOT_ALLOWED", 403)
    public = public_report(record)

    def source_free(value):
        if isinstance(value, dict):
            _export_require(not EXPORT_RAW_KEYS.intersection(value))
            for item in value.values():
                source_free(item)
        elif isinstance(value, list):
            for item in value:
                source_free(item)

    source_free(public)
    return public


def _export_csv(result):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    columns = [
        "report_id",
        "kind",
        "data_mode",
        "quality",
        "release_id",
        "instrument_id",
        "currency",
        "unit",
        "as_of",
        "known_at",
        "strategy_nav",
        "benchmark_nav",
        "strategy_equity",
        "benchmark_equity",
        "strategy_return",
        "benchmark_return",
    ]
    writer.writerow(columns)
    data = result["result"]
    spec = data["manifest"]["input"]
    for point in data["series"]:
        writer.writerow(
            [
                result["id"],
                result["kind"],
                result["data_mode"],
                data["research_quality"],
                result["release_id"],
                spec["instrument_id"],
                spec["currency"],
                "nav=ratio;equity=currency",
                point["as_of"],
                point["known_at"],
                point["strategy"]["nav"],
                point["benchmark"]["nav"],
                point["strategy"]["equity"],
                point["benchmark"]["equity"],
                point["strategy_daily_return"],
                point["benchmark_daily_return"],
            ]
        )
    return "\ufeff" + buffer.getvalue()


@contextmanager
def _export_context(context, state):
    from laicai.platform.host_journal_export import managed_context

    with managed_context(context, state) as value:
        yield value


@contextmanager
def _export_read_guard(engine, state):
    from laicai.platform.host_journal_export import pool_read_guard

    with pool_read_guard(engine, state) as witness:
        yield witness


def _prepare_export(
    report_id: str,
    request: Request,
    response: Response,
    format: str = "json",
) -> tuple[Response, dict]:
    pairs = list(request.query_params.multi_items())
    if (
        type(report_id) is not str
        or not re.fullmatch(r"[0-9a-f]{64}", report_id)
        or type(format) is not str
        or format not in {"json", "csv"}
        or len(pairs) != len(dict(pairs))
        or not set(dict(pairs)) <= {"format"}
    ):
        raise _export_error("BACKTEST_EXPORT_INVALID_QUERY")
    try:
        state = request.app.state
        engine = state.engine
        if engine is None:
            require_engine(request)
            raise _export_error("BACKTEST_STORAGE_UNAVAILABLE")
        with _export_read_guard(engine, state):
            _export_require(require_engine(request) is engine)
            with _export_context(
                engine.connect().execution_options(isolation_level="REPEATABLE READ"), state
            ) as connection:
                with _export_context(connection.begin(), state):
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    with _export_context(Session(connection, autoflush=False), state) as session:
                        result = _export_report(session, report_id)
        headers = {
            **EXPORT_HEADERS,
            "Content-Disposition": f'attachment; filename="backtest-{result["id"]}.{format}"',
        }
        body = (
            json.dumps(result, ensure_ascii=False, allow_nan=False)
            if format == "json"
            else _export_csv(result)
        )
        prepared = Response(
            body, media_type="application/json" if format == "json" else "text/csv", headers=headers
        )
        return prepared, result
    except service.BacktestConflict as error:
        raise _export_error(error.code, error.status) from None
    except (HTTPException, SQLAlchemyError):
        raise _export_error("BACKTEST_STORAGE_UNAVAILABLE") from None
    except Exception:
        raise _export_error("BACKTEST_EXPORT_STORAGE_INVALID") from None


@router.get("/reports/{report_id}/export")
def export(report_id: str, request: Request, response: Response, format: str = "json") -> Response:
    from laicai.platform.host_journal_adapters import export_result
    from laicai.platform.host_journal_export import observe_export

    return observe_export(
        request,
        "report.prepare_export",
        lambda: _prepare_export(report_id, request, response, format),
        partial(export_result, format=format),
        rejected=lambda error: (
            type(error.detail) is dict
            and EXPORT_ERRORS.get(error.detail.get("code")) == error.status_code
            and error.status_code in {403, 404, 422}
        ),
        unavailable=lambda: _export_error("BACKTEST_STORAGE_UNAVAILABLE"),
    )


# Only these two new endpoints use this handler. Existing historical run,
# report, dataset-list and export route contracts remain independent.
PREPARATION_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
PREPARATION_ERRORS = {
    "DATASET_PREPARATION_INVALID_QUERY": 422,
    "DATASET_PREPARATION_METHOD_NOT_ALLOWED": 405,
    "DATASET_PREPARATION_STORAGE_INVALID": 503,
    "DATASET_REGISTRATION_UNCONFIRMED": 503,
    "DATASET_PREPARATION_CHANGED": 409,
    "DATASET_REVIEW_MISMATCH": 422,
    "DATASET_STORED_INVALID": 503,
    "DATASET_INSTRUMENT_UNSUPPORTED": 422,
    "RELEASE_NOT_FOUND": 404,
    "RESEARCH_DISABLED": 403,
    "FROZEN_STRATEGY_UNAVAILABLE": 409,
    "DATASET_TIMING_MISMATCH": 422,
    "DATASET_INTERVAL_MISMATCH": 422,
    "IDENTITY_NOT_VERIFIED": 422,
    "CALENDAR_NOT_APPROVED": 403,
    "SEALED_INPUT_REQUIRED": 422,
    "SEALED_INPUT_MISMATCH": 422,
    "TRADING_DAY_GAP": 422,
    "EXECUTION_DATA_NOT_APPROVED": 403,
    "REVIEWED_SOURCE_MISMATCH": 422,
    "DATABASE_NOT_CONFIGURED": 503,
    "DATABASE_UNAVAILABLE": 503,
    "ORIGIN_NOT_ALLOWED": 403,
}


def _preparation_error(code, status=None, *, headers=None):
    expected = PREPARATION_ERRORS.get(code) if type(code) is str else None
    if expected is None or (status is not None and status != expected):
        code, expected = "DATASET_PREPARATION_STORAGE_INVALID", 503
    return HTTPException(
        expected,
        detail={
            "code": code,
            "message": "准备或登记未通过核验；请保留原版本和确认信息，核对后显式重试。",
        },
        headers={**(headers or {}), **PREPARATION_HEADERS},
    )


class _PreparationRoute(APIRoute):
    async def handle(self, scope, receive, send):
        try:
            await super().handle(scope, receive, send)
        except StarletteHTTPException as error:
            # Method rejection occurs before get_route_handler, including under
            # FastAPI's included-router context. Keep it within this new family.
            if error.status_code == 405:
                raise _preparation_error(
                    "DATASET_PREPARATION_METHOD_NOT_ALLOWED", 405, headers=error.headers
                ) from None
            raise

    def get_route_handler(self):
        original = super().get_route_handler()

        async def closed_handler(request):
            try:
                result = await original(request)
            except RequestValidationError:
                raise _preparation_error("DATASET_PREPARATION_INVALID_QUERY") from None
            except service.BacktestConflict as error:
                raise _preparation_error(error.code, error.status) from None
            except HTTPException as error:
                detail = error.detail
                code = detail.get("code") if type(detail) is dict else None
                headers = error.headers if code == "ORIGIN_NOT_ALLOWED" else None
                raise _preparation_error(code, error.status_code, headers=headers) from None
            except Exception:
                code = (
                    "DATASET_REGISTRATION_UNCONFIRMED"
                    if request.method == "POST"
                    else "DATASET_PREPARATION_STORAGE_INVALID"
                )
                raise _preparation_error(code) from None
            result.headers.update(PREPARATION_HEADERS)
            return result

        return closed_handler


_preparation_router = APIRouter(route_class=_PreparationRoute)


def _preparation_query(request):
    from laicai.research.backtests.dataset_preparation_schemas import uuid_string

    pairs = list(request.query_params.multi_items())
    if len(pairs) != 1 or pairs[0][0] != "release_id":
        raise _preparation_error("DATASET_PREPARATION_INVALID_QUERY")
    try:
        return uuid_string(pairs[0][1])
    except (TypeError, ValueError):
        raise _preparation_error("DATASET_PREPARATION_INVALID_QUERY") from None


async def _preparation_body(request: Request):
    if (
        request.query_params
        or request.headers.get("content-type", "").split(";")[0].lower() != "application/json"
    ):
        raise _preparation_error("DATASET_PREPARATION_INVALID_QUERY")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise _preparation_error("DATASET_PREPARATION_INVALID_QUERY")
        body.extend(chunk)

    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError
            value[key] = item
        return value

    def invalid(_value):
        raise ValueError

    try:
        payload = json.loads(
            bytes(body).decode("utf-8"),
            object_pairs_hook=pairs,
            parse_float=invalid,
            parse_constant=invalid,
        )
        return ReviewedRegistration.model_validate(payload)
    except (ValueError, TypeError, UnicodeError):
        raise _preparation_error("DATASET_PREPARATION_INVALID_QUERY") from None


@_preparation_router.get("/dataset-preparation", response_model=Preparation)
def prepare_dataset(request: Request):
    from laicai.research.backtests import dataset_preparation

    release_id = _preparation_query(request)
    return dataset_preparation.read(request.app.state.engine, release_id)


@_preparation_router.post(
    "/datasets/reviewed-registration", dependencies=WRITES, response_model=Registration
)
def register_prepared_dataset(
    request: Request, body: Annotated[ReviewedRegistration, Depends(_preparation_body)]
):
    from laicai.research.backtests import dataset_preparation

    return dataset_preparation.write(request.app.state.engine, body)


router.include_router(_preparation_router)
