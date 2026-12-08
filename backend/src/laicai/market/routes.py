from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market.capabilities import research_disabled
from laicai.market.catalog import (
    CatalogIdentityUnavailable,
    configured_instruments,
    empty_context_id,
    find_instrument,
    registered_instrument,
    search_instruments,
)
from laicai.market.categories import (
    CategoryConfigurationUnavailable,
    category_error,
    visible_categories,
)
from laicai.market.coverage import CoverageRejected
from laicai.market.distributions import DistributionRejected
from laicai.market.distributions import load_page as distribution_page
from laicai.market.etf_seals import EtfSealRejected
from laicai.market.history import (
    HistoryRejected,
    MarketView,
    bars_data,
    decode_cursor,
    load_view,
    observation_page,
    overview_data,
)
from laicai.market.profile_read import profile_response
from laicai.market.profile_refresh_read import refresh_response
from laicai.market.schemas import (
    EmptyOverview,
    EmptySection,
    InstrumentList,
    InstrumentSummary,
    Quality,
    ViewContext,
)
from laicai.market.stock_profile_read import stock_profile_response
from laicai.market.stock_profile_refresh_read import refresh_response as stock_refresh_response
from laicai.platform.health import database_health
from laicai.research.predictions.input_contract import InputRejected

router = APIRouter(prefix="/instruments", tags=["market"])


def public_view(
    view: MarketView, instrument: InstrumentSummary, context: str | None = None
) -> MarketView:
    """Hide research, retaining the exact sealed quote snapshot and read watermark."""
    if not research_disabled(instrument):
        return view
    projected = MarketView(
        f"v1:{view.snapshot.id}:none:{view.watermark}", view.snapshot, None, view.watermark
    )
    if context is not None and context != projected.id:
        raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
    return projected


def empty_observations(instrument: InstrumentSummary) -> EmptySection:
    if instrument.asset_type == "stock":
        return EmptySection(
            instrument_id=instrument.id, quality=stock_history_quality(instrument, research=True)
        )
    if research_disabled(instrument):
        return EmptySection(
            instrument_id=instrument.id,
            quality=Quality(
                reason_code="RESEARCH_DISABLED",
                reason="该品种仅展示行情，已停用策略研究；行情来源与覆盖仍须独立核验。",
            ),
        )
    return EmptySection(instrument_id=instrument.id)


def public_bars(session: Session, view: MarketView, instrument: InstrumentSummary, interval: str):
    payload = bars_data(session, view, interval, identity=instrument)
    if research_disabled(instrument):
        return {
            **payload,
            "items": [{**item, "ma5": None, "ma20": None} for item in payload["items"]],
        }
    return payload


def public_overview(session: Session, view: MarketView, instrument: InstrumentSummary):
    payload = overview_data(session, instrument.model_dump(mode="json"), view)
    if research_disabled(instrument):
        return {**payload, "strategy_lagging": False, "strategy_inputs_changed": False}
    return payload


def ensure_candidate(instrument_id: str) -> InstrumentSummary:
    instrument = find_instrument(instrument_id)
    if instrument is None:
        raise HTTPException(404, detail={"code": "INSTRUMENT_NOT_FOUND"})
    return instrument


def stock_history_quality(instrument=None, *, research=False) -> Quality:
    daily = instrument.capabilities.get("daily_bars") if instrument is not None else None
    if daily is not None and daily.status == "available":
        return Quality(
            reason_code="STOCK_RESEARCH_NOT_APPROVED" if research else "STOCK_DAILY_SEPARATE_READ",
            reason=(
                "独立个股日线仅供展示；策略研究仍未开放。"
                if research
                else "个股日线使用独立行情接口；本通用ETF接口不混用股票快照。"
            ),
        )
    return Quality(
        reason_code="STOCK_DAILY_BARS_NOT_APPROVED",
        reason="股票资料可独立查看；本接口不提供未经独立核验的股票历史行情或策略观察。",
    )


def stock_registered_identity(engine, configured):
    """Validate the stock registration without ever entering ETF history loaders."""
    if engine is None:
        return configured
    try:
        with Session(engine) as session:
            return registered_instrument(session, configured)
    except (SQLAlchemyError, CatalogIdentityUnavailable) as error:
        raise history_error(error) from None


def history_engine(request: Request):
    engine = request.app.state.engine
    if engine is None:
        return None
    health = database_health(engine)
    if health.status != "ready":
        raise HTTPException(
            503,
            detail={"code": health.reason_code, "message": "历史数据暂不可用。"},
            headers={"Cache-Control": "no-store"},
        )
    return engine


def history_error(error: Exception) -> HTTPException:
    if isinstance(error, (CoverageRejected, EtfSealRejected, InputRejected)):
        return HTTPException(
            503,
            detail={"code": "MARKET_COVERAGE_UNAVAILABLE"},
            headers={"Cache-Control": "no-store"},
        )
    if isinstance(error, CatalogIdentityUnavailable):
        return HTTPException(
            503,
            detail={"code": "CATALOG_UNAVAILABLE", "message": "品种身份登记暂不可用。"},
            headers={"Cache-Control": "no-store"},
        )
    if isinstance(error, HistoryRejected):
        return HTTPException(
            409 if error.code == "VIEW_CONTEXT_MISMATCH" else 400,
            detail={"code": error.code},
            headers={"Cache-Control": "no-store"},
        )
    return HTTPException(
        503,
        detail={"code": "DATABASE_UNAVAILABLE", "message": "历史数据暂不可用。"},
        headers={"Cache-Control": "no-store"},
    )


@contextmanager
def history_session(engine):
    """One established read snapshot owns identity, anchors, seals and clock."""
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SELECT 1"))
            with Session(connection, autoflush=False) as session:
                yield session


@router.get("", response_model=InstrumentList)
def instruments(
    request: Request,
    response: Response,
    q: Annotated[str, Query(max_length=80)] = "",
    asset_type: Annotated[str | None, Query(max_length=16)] = None,
    venue: Annotated[str | None, Query(max_length=16)] = None,
    category_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> InstrumentList:
    response.headers["Cache-Control"] = "no-store"
    items = configured_instruments()
    if category_id is not None:
        try:
            category = next(
                (item for item in visible_categories(items) if item.id == category_id), None
            )
        except CategoryConfigurationUnavailable:
            raise category_error() from None
        if category is None:
            raise HTTPException(404, detail={"code": "CATEGORY_NOT_FOUND"})
        members = set(category.instrument_ids)
        items = [item for item in items if item.id in members]
    source = "configured_candidate"
    engine = history_engine(request)
    if engine is not None:
        try:
            with Session(engine) as session:
                items = [registered_instrument(session, item) for item in items]
            source = "registered_catalog"
        except (SQLAlchemyError, CatalogIdentityUnavailable) as error:
            raise history_error(error) from None
    return InstrumentList(
        items=search_instruments(items, q, asset_type, venue), catalog_source=source
    )


@router.get("/{instrument_id}/overview", response_model=None)
def overview(instrument_id: str, request: Request, response: Response):
    instrument = ensure_candidate(instrument_id)
    response.headers["Cache-Control"] = "no-store"
    engine = history_engine(request)
    if instrument.asset_type == "stock":
        instrument = stock_registered_identity(engine, instrument)
        return EmptyOverview(
            instrument=instrument,
            quality=stock_history_quality(instrument),
            view_context=ViewContext(
                id=empty_context_id(instrument_id), instrument_id=instrument_id
            ),
        )
    if engine is not None:
        try:
            with history_session(engine) as session:
                instrument = registered_instrument(session, instrument)
                view = load_view(session, instrument_id)
                if view is not None:
                    view = public_view(view, instrument)
                    return public_overview(session, view, instrument)
        except (
            SQLAlchemyError,
            HistoryRejected,
            CatalogIdentityUnavailable,
            CoverageRejected,
            EtfSealRejected,
            InputRejected,
        ) as error:
            raise history_error(error) from None
    return EmptyOverview(
        instrument=instrument,
        view_context=ViewContext(id=empty_context_id(instrument_id), instrument_id=instrument_id),
    )


@router.get("/{instrument_id}/cash-yield", response_model=None)
def cash_yield(instrument_id: str, request: Request, response: Response):
    from laicai.market.fund_cash_yield_read import cash_yield_response

    return cash_yield_response(request, response, instrument_id, engine_factory=history_engine)


@router.get("/{instrument_id}/bars", response_model=None)
def bars(
    instrument_id: str,
    request: Request,
    response: Response,
    view_context: str | None = None,
    interval: Literal["1m", "3m", "6m", "1y", "all"] = "3m",
):
    instrument = ensure_candidate(instrument_id)
    response.headers["Cache-Control"] = "no-store"
    if instrument.asset_type == "stock":
        if view_context is not None and view_context != empty_context_id(instrument_id):
            raise HTTPException(
                409,
                detail={"code": "VIEW_CONTEXT_MISMATCH"},
                headers={"Cache-Control": "no-store"},
            )
        instrument = stock_registered_identity(history_engine(request), instrument)
        return {
            **EmptySection(
                instrument_id=instrument_id, quality=stock_history_quality(instrument)
            ).model_dump(mode="json"),
            "session_projection": None,
        }
    engine = history_engine(request)
    if engine is not None:
        try:
            with history_session(engine) as session:
                instrument = registered_instrument(session, instrument)
                if view_context != empty_context_id(instrument_id):
                    view = load_view(session, instrument_id, view_context)
                    if view is not None:
                        view = public_view(view, instrument, view_context)
                        return public_bars(session, view, instrument, interval)
        except (
            SQLAlchemyError,
            HistoryRejected,
            CatalogIdentityUnavailable,
            CoverageRejected,
            EtfSealRejected,
            InputRejected,
        ) as error:
            raise history_error(error) from None
    if view_context is not None and view_context != empty_context_id(instrument_id):
        raise HTTPException(
            409,
            detail={"code": "VIEW_CONTEXT_MISMATCH"},
            headers={"Cache-Control": "no-store"},
        )
    return {
        **EmptySection(instrument_id=instrument_id).model_dump(mode="json"),
        "session_projection": None,
    }


@router.get("/{instrument_id}/profile", response_model=None)
def profile(instrument_id: str, request: Request, response: Response):
    return profile_response(request, response, instrument_id, engine_factory=history_engine)


@router.get("/{instrument_id}/profile-refresh", response_model=None)
def profile_refresh(instrument_id: str, request: Request, response: Response):
    return refresh_response(request, response, instrument_id, engine_factory=history_engine)


@router.get("/{instrument_id}/stock-profile", response_model=None)
def stock_profile(instrument_id: str, request: Request, response: Response):
    return stock_profile_response(request, response, instrument_id, engine_factory=history_engine)


@router.get("/{instrument_id}/stock-profile-refresh", response_model=None)
def stock_profile_refresh(instrument_id: str, request: Request, response: Response):
    return stock_refresh_response(request, response, instrument_id, engine_factory=history_engine)


@router.get("/{instrument_id}/distributions", response_model=None)
def records(
    instrument_id: str,
    request: Request,
    response: Response,
    cursor: Annotated[str | None, Query(max_length=1000)] = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
):
    instrument = ensure_candidate(instrument_id)
    response.headers["Cache-Control"] = "no-store"
    if instrument.asset_type != "etf":
        raise HTTPException(
            404,
            detail={"code": "INSTRUMENT_NOT_FOUND"},
            headers={"Cache-Control": "no-store"},
        )
    engine = history_engine(request)
    if engine is not None:
        try:
            with Session(engine) as session:
                session.execute(text("SET TRANSACTION READ ONLY"))
                payload = distribution_page(session, instrument_id, cursor=cursor, limit=limit)
                if payload is not None:
                    return payload
        except DistributionRejected as error:
            raise HTTPException(
                403
                if error.code == "DISTRIBUTIONS_DISABLED"
                else 400
                if error.code.startswith("DISTRIBUTION_CURSOR_")
                else 503,
                detail={"code": error.code, "message": "基金分配资料暂不可用。"},
            ) from None
        except SQLAlchemyError as error:
            raise history_error(error) from None
    if cursor is not None:
        raise HTTPException(400, detail={"code": "CURSOR_NOT_AVAILABLE"})
    return EmptySection(
        instrument_id=instrument_id,
        quality=Quality(
            reason_code="DISTRIBUTIONS_NOT_CONNECTED",
            reason="基金分配公告尚未采集；缺少记录不等于没有分红。",
        ),
    )


@router.get("/{instrument_id}/observations", response_model=None)
def observations(
    instrument_id: str,
    request: Request,
    response: Response,
    view_context: str | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
):
    instrument = ensure_candidate(instrument_id)
    response.headers["Cache-Control"] = "no-store"
    if instrument.asset_type == "stock":
        if view_context is not None and view_context != empty_context_id(instrument_id):
            raise HTTPException(
                409,
                detail={"code": "VIEW_CONTEXT_MISMATCH"},
                headers={"Cache-Control": "no-store"},
            )
        if cursor is not None:
            raise HTTPException(
                400,
                detail={"code": "CURSOR_NOT_AVAILABLE"},
                headers={"Cache-Control": "no-store"},
            )
        instrument = stock_registered_identity(history_engine(request), instrument)
        return empty_observations(instrument)
    engine = history_engine(request)
    try:
        before = None
        if cursor:
            cursor_context, before = decode_cursor(cursor)
            if view_context is not None and view_context != cursor_context:
                raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
            view_context = cursor_context
        if engine is not None:
            with Session(engine) as session:
                instrument = registered_instrument(session, instrument)
                if view_context != empty_context_id(instrument_id):
                    view = load_view(session, instrument_id, view_context)
                    if view is not None:
                        view = public_view(view, instrument, view_context)
                        if research_disabled(instrument):
                            if before is not None and before > view.watermark:
                                raise HistoryRejected("INVALID_CURSOR")
                            return empty_observations(instrument)
                        return observation_page(session, view, limit=limit, before=before)
        if view_context is not None and view_context != empty_context_id(instrument_id):
            raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
        if cursor is not None:
            raise HistoryRejected("CURSOR_NOT_AVAILABLE")
    except (SQLAlchemyError, HistoryRejected, CatalogIdentityUnavailable) as error:
        raise history_error(error) from None
    return empty_observations(instrument)
