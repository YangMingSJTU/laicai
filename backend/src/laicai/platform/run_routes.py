"""Read-only job diagnostics. No public endpoint can submit arbitrary provider payloads."""

from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market.watchlist_routes import fail, require_engine
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.platform.research_jobs import utc_now

router = APIRouter(tags=["research-jobs"])


def serialize_run(run: ResearchRun) -> dict:
    return {
        key: getattr(run, key)
        for key in (
            "id",
            "instrument_id",
            "decision_date",
            "kind",
            "data_mode",
            "window_start",
            "window_end",
            "created_at",
            "updated_at",
            "next_attempt_at",
            "status",
            "reason_code",
            "attempt",
            "observation_id",
            "snapshot_id",
        )
    }


@router.get("/research/collection-status")
def collection_status(request: Request, response: Response) -> dict:
    from laicai.market.collection import collection_state

    response.headers["Cache-Control"] = "no-store"
    now = utc_now()
    try:
        state = collection_state(
            request.app.state.engine,
            enabled=request.app.state.settings.market_collection_enabled,
            now=now,
        )
    except SQLAlchemyError:
        raise fail("DATABASE_UNAVAILABLE", "暂时无法读取自动观察状态。") from None
    last_scan = state["worker_last_scan"]
    worker_status = "unknown"
    if last_scan is not None:
        age = now - last_scan
        if timedelta(0) <= age <= timedelta(minutes=3):
            worker_status = "online"
        elif age > timedelta(minutes=3):
            worker_status = "late"
    blocked_messages = {
        "COLLECTION_DISABLED": "自动观察尚未启用。",
        "DATABASE_NOT_CONFIGURED": "未配置数据库，自动观察尚未就绪。",
        "CALENDAR_NOT_READY": "品种登记或交易日历尚未就绪。",
        "CALENDAR_COVERAGE_EXPIRED": "交易日历已过期，等待更新后恢复自动观察。",
        "METADATA_REFRESH_FAILED": "品种与日历更新失败，等待后台重试。",
    }
    worker_messages = {
        "online": "最近三分钟内已有后台扫描记录；具体采集结果以任务记录为准。",
        "late": "近期未收到后台扫描记录，请检查本机后台进程。",
        "unknown": "尚无可确认的后台扫描记录。",
    }
    configured = state["status"] == "configured"
    message = (
        "来源和交易日历已就绪。"
        if configured
        else blocked_messages.get(state["reason_code"], "自动观察尚未就绪。")
    )
    return {
        "status": state["status"],
        "reason_code": state["reason_code"],
        "metadata_as_of": state["metadata_as_of"],
        "worker_status": worker_status,
        "worker_last_scan": last_scan,
        "worker_reason": state["worker_reason"],
        "scheduler": "worker_minute_scan",
        "window": "session_close+30m..session_close+6h",
        "retry_minutes": 15,
        "simulation_enabled": False,
        "message": message + worker_messages[worker_status],
    }


@router.get("/research/runs")
def list_runs(
    request: Request,
    response: Response,
    instrument_id: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    engine = require_engine(request)
    try:
        with Session(engine) as session:
            statement = select(ResearchRun).order_by(ResearchRun.created_at.desc(), ResearchRun.id)
            if instrument_id is not None:
                statement = statement.where(
                    ResearchRun.instrument_id == instrument_id.strip().upper()
                )
            return {
                "items": [serialize_run(run) for run in session.scalars(statement.limit(limit))]
            }
    except SQLAlchemyError:
        raise fail("DATABASE_UNAVAILABLE", "暂时无法读取任务状态。") from None


@router.get("/research/runs/{run_id}")
def get_run(run_id: UUID, request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    engine = require_engine(request)
    try:
        with Session(engine) as session:
            run = session.get(ResearchRun, str(run_id))
            if run is None:
                raise fail("RUN_NOT_FOUND", "任务不存在。", status=404)
            result = serialize_run(run)
            result["attempts"] = [
                {
                    key: getattr(attempt, key)
                    for key in (
                        "number",
                        "queued_at",
                        "started_at",
                        "finished_at",
                        "status",
                        "reason_code",
                    )
                }
                for attempt in session.scalars(
                    select(ResearchAttempt)
                    .where(ResearchAttempt.run_id == run.id)
                    .order_by(ResearchAttempt.number)
                )
            ]
            return result
    except SQLAlchemyError:
        raise fail("DATABASE_UNAVAILABLE", "暂时无法读取任务状态。") from None
