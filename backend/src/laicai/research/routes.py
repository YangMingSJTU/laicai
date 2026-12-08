import re
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market.capabilities import research_disabled
from laicai.market.catalog import (
    CANDIDATE_ID,
    CatalogIdentityUnavailable,
    candidate_instrument,
    registered_instrument,
)
from laicai.market.history import HistoryRejected, load_view, observation_dict
from laicai.market.models import DataSnapshot, Instrument
from laicai.market.schemas import InstrumentSummary
from laicai.platform.health import database_health
from laicai.research.pipeline import STRATEGY_ID

router = APIRouter(tags=["research"])
_CONTEXT = re.compile(r"v1:([0-9a-f]{64}):(none|[0-9a-f]{64}):([1-9][0-9]{0,18})\Z")
_FIXTURE_ID = re.compile(r"TEST:[A-Za-z0-9._-]{1,47}\Z")


def _rejected(status: int, code: str):
    return HTTPException(
        status,
        detail={"code": code, "message": "固定策略上下文暂不可用。"},
        headers={"Cache-Control": "no-store"},
    )


def _focus_query(request):
    pairs = list(request.query_params.multi_items())
    if any(key not in {"instrument_id", "data_mode", "context"} for key, _ in pairs) or len(
        {key for key, _ in pairs}
    ) != len(pairs):
        raise _rejected(400, "FIXED_STRATEGY_QUERY_INVALID")
    query = dict(pairs)
    instrument = query.get("instrument_id", CANDIDATE_ID)
    mode = query.get("data_mode", "real")
    context = query.get("context")
    if mode not in {"real", "fixture"}:
        raise _rejected(400, "FIXED_STRATEGY_QUERY_INVALID")
    if (mode == "real" and instrument != CANDIDATE_ID) or (
        mode == "fixture" and instrument != CANDIDATE_ID and not _FIXTURE_ID.fullmatch(instrument)
    ):
        raise _rejected(404, "INSTRUMENT_NOT_FOUND")
    if context is not None and (
        not (matched := _CONTEXT.fullmatch(context)) or int(matched.group(3)) > 9223372036854775807
    ):
        raise _rejected(400, "FIXED_STRATEGY_QUERY_INVALID")
    if context is not None and mode == "fixture" and not _FIXTURE_ID.fullmatch(instrument):
        raise _rejected(403, "FIXTURE_TEST_INSTRUMENT_REQUIRED")
    return instrument, mode, context


def _fixture_instrument(session, instrument_id):
    row = session.get(Instrument, instrument_id)
    if row is None:
        raise _rejected(404, "INSTRUMENT_NOT_FOUND")
    try:
        instrument = InstrumentSummary.model_validate(row, from_attributes=True)
        if (
            instrument.id != instrument_id
            or instrument.venue != "TEST"
            or instrument.symbol != instrument_id.removeprefix("TEST:")
            or instrument.verification_status != "fixture"
            or not instrument.name.strip()
            or re.fullmatch(r"[A-Z]{3}", instrument.currency) is None
        ):
            raise ValueError
        ZoneInfo(instrument.timezone)
        return instrument
    except Exception:
        raise CatalogIdentityUnavailable() from None


@router.get("/strategies/{strategy_id}")
def strategy(strategy_id: str, request: Request, response: Response) -> dict:
    if strategy_id != "ma-5-20":
        raise _rejected(404, "STRATEGY_NOT_FOUND")
    response.headers["Cache-Control"] = "no-store"
    instrument_id, mode, context = _focus_query(request)
    result = {
        "contract": "fixed-market-strategy/v1",
        "id": "ma-5-20",
        "strategy_version_id": STRATEGY_ID,
        "instrument_id": instrument_id,
        "data_mode": mode,
        "state": "rules_only",
        "view_context": None,
        "observation": None,
        "parameters": {"fast_period": 5, "slow_period": 20},
        "price_basis": "unadjusted",
        "rule": "MA5 > MA20 为偏多，否则中性；仅使用连续、已完成日线。",
        "output_type": "trend_observation",
        "limitations": ["不复权价格可能受除权除息影响", "不是交易信号或收益预测"],
    }
    # Rules-only is static even for fixture: no synthetic read/calculation or
    # current judgment, and never a reason to query latest or grant data access.
    if context is None:
        return result
    engine = request.app.state.engine
    if engine is None:
        raise _rejected(503, "DATABASE_NOT_CONFIGURED")
    try:
        health = database_health(engine)
        if health.status != "ready":
            raise _rejected(
                503,
                "MIGRATIONS_REQUIRED"
                if health.status == "schema_pending"
                else "DATABASE_UNAVAILABLE",
            )
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                actual = session.scalar(text("SELECT current_database()"))
                if type(actual) is not str or actual != engine.url.database:
                    raise _rejected(503, "DATABASE_IDENTITY_MISMATCH")
                if mode == "fixture" and "test" not in actual.lower().split("_"):
                    raise _rejected(403, "FIXTURE_TEST_DATABASE_REQUIRED")
                instrument = (
                    _fixture_instrument(session, instrument_id)
                    if mode == "fixture"
                    else registered_instrument(session, candidate_instrument())
                )
                if research_disabled(instrument):
                    raise _rejected(403, "RESEARCH_DISABLED")
                view = load_view(session, instrument_id, context)
                fields = context.split(":")
                if (
                    view is None
                    or view.id != context
                    or view.snapshot.id != fields[1]
                    or view.snapshot.instrument_id != instrument_id
                    or view.snapshot.data_mode != mode
                    or view.watermark != int(fields[3])
                    or (view.strategy is None) != (fields[2] == "none")
                ):
                    raise _rejected(409, "VIEW_CONTEXT_MISMATCH")
                if view.strategy is not None:
                    saved = view.strategy
                    inputs = (
                        view.snapshot
                        if saved.snapshot_id == view.snapshot.id
                        else session.get(DataSnapshot, saved.snapshot_id)
                    )
                    if (
                        saved.id != fields[2]
                        or saved.instrument_id != instrument_id
                        or saved.strategy_version_id != STRATEGY_ID
                        or saved.kind not in {"formal", "initialization"}
                        or saved.status not in {"bullish", "neutral"}
                        or saved.sequence > view.watermark
                        or saved.decision_date > view.snapshot.decision_date
                        or inputs is None
                        or inputs.id != saved.snapshot_id
                        or inputs.instrument_id != instrument_id
                        or inputs.data_mode != mode
                        or inputs.input_hash != saved.input_hash
                        or inputs.decision_date != saved.decision_date
                    ):
                        raise _rejected(409, "VIEW_CONTEXT_MISMATCH")
                result.update(
                    state="observed",
                    view_context=view.context(),
                    observation=observation_dict(view.strategy)
                    if view.strategy is not None
                    else None,
                )
    except HTTPException:
        raise
    except HistoryRejected:
        raise _rejected(409, "VIEW_CONTEXT_MISMATCH") from None
    except CatalogIdentityUnavailable:
        raise _rejected(503, "CATALOG_UNAVAILABLE") from None
    except Exception:
        raise _rejected(503, "DATABASE_UNAVAILABLE") from None
    return result
