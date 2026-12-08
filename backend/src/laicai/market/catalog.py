from pydantic import ValidationError
from sqlalchemy.orm import Session

from laicai.market.models import Instrument
from laicai.market.schemas import Capability, InstrumentSummary

CANDIDATE_ID = "XSHG:510300"
STOCK_CANDIDATE_ID = "XSHG:600519"
STOCK_PROFILE_PUBLIC_REASON = (
    "公司资料、估值、财报和来源报告的分红记录按各自时点展示；实施与支付状态未核验，"
    "不代表完整TTM覆盖、研究或交易许可。"
)
STOCK_DISTRIBUTION_PUBLIC_REASON = (
    "仅展示来源报告的分红记录；实施、支付及完整公司行动覆盖均未核验。"
)
_STOCK_LEGACY_REASONS = {
    ("profile", "STOCK_DISPLAY_PROFILE"): (
        "公司资料、估值、财报和已实施分红按各自来源时点展示；不代表完整TTM覆盖、研究或交易许可。",
        STOCK_PROFILE_PUBLIC_REASON,
    ),
    ("distributions", "STOCK_DISTRIBUTIONS_NOT_APPROVED"): (
        "已实施分红仅随股票资料展示；独立完整公司行动覆盖尚未核验。",
        STOCK_DISTRIBUTION_PUBLIC_REASON,
    ),
}


def public_instrument_summary(summary: InstrumentSummary) -> InstrumentSummary:
    """Project known legacy display wording; never mutate stored permissions."""
    if summary.id != STOCK_CANDIDATE_ID:
        return summary
    capabilities = {}
    for key, value in summary.capabilities.items():
        wording = _STOCK_LEGACY_REASONS.get((key, value.reason_code))
        capabilities[key] = (
            value.model_copy(update={"reason": wording[1]})
            if wording is not None and value.reason in wording
            else value.model_copy()
        )
    return summary.model_copy(update={"capabilities": capabilities})


class CatalogIdentityUnavailable(Exception):
    """The registered identity is absent, invalid, or conflicts with the local catalog."""


def candidate_instrument() -> InstrumentSummary:
    unavailable = Capability(
        status="not_connected",
        reason_code="SOURCE_NOT_VERIFIED",
        reason="首批候选品种；身份、来源条件与数据覆盖尚待核验。",
    )
    return InstrumentSummary(
        id=CANDIDATE_ID,
        symbol="510300",
        venue="XSHG",
        name="沪深300 ETF（接入候选）",
        asset_type="etf",
        currency="CNY",
        timezone="Asia/Shanghai",
        capabilities={
            "daily_bars": unavailable,
            "profile": unavailable,
            "distributions": unavailable,
            "research": unavailable,
            "simulation": Capability(
                status="disabled",
                reason_code="SIMULATION_NOT_IMPLEMENTED",
                reason="模拟盘尚未实现，自动数据门槛尚未通过。",
            ),
        },
    )


def stock_candidate_instrument() -> InstrumentSummary:
    """Display-only stock registration never inherits the ETF's data permissions."""
    return InstrumentSummary(
        id=STOCK_CANDIDATE_ID,
        symbol="600519",
        venue="XSHG",
        name="贵州茅台",
        asset_type="stock",
        currency="CNY",
        timezone="Asia/Shanghai",
        capabilities={
            "profile": Capability(
                status="not_connected",
                reason_code="STOCK_PROFILE_NOT_COLLECTED",
                reason="尚未收取已核验的股票资料；不以ETF行情或演示数据补齐。",
            ),
            "daily_bars": Capability(
                status="disabled",
                reason_code="STOCK_DAILY_BARS_NOT_APPROVED",
                reason="个股行情历史尚未独立核验；股票资料不授予ETF行情许可。",
            ),
            "distributions": Capability(
                status="disabled",
                reason_code="STOCK_DISTRIBUTIONS_NOT_APPROVED",
                reason=STOCK_DISTRIBUTION_PUBLIC_REASON,
            ),
            "research": Capability(
                status="disabled",
                reason_code="STOCK_RESEARCH_NOT_APPROVED",
                reason="个股研究尚未独立核验；股票资料不授予策略研究许可。",
            ),
            "simulation": Capability(
                status="disabled",
                reason_code="STOCK_SIMULATION_NOT_APPROVED",
                reason="个股模拟尚未独立核验；股票资料不授予交易或财务入账许可。",
            ),
        },
    )


def empty_context_id(instrument_id: str) -> str:
    return f"m0-unavailable:{instrument_id}"


def configured_instruments() -> list[InstrumentSummary]:
    """The configured identity catalog is available even without market data or a DB."""
    return [candidate_instrument(), stock_candidate_instrument()]


def registered_instrument(session: Session, configured: InstrumentSummary) -> InstrumentSummary:
    """Read registered identity and capabilities without claiming any missing market data."""
    registered = session.get(Instrument, configured.id)
    fields = ("id", "symbol", "venue", "asset_type", "currency", "timezone")
    if registered is None or any(
        getattr(registered, field) != getattr(configured, field) for field in fields
    ):
        raise CatalogIdentityUnavailable
    try:
        summary = InstrumentSummary.model_validate(registered, from_attributes=True)
    except ValidationError:
        raise CatalogIdentityUnavailable from None
    if not summary.name.strip():
        raise CatalogIdentityUnavailable
    return public_instrument_summary(summary)


def find_instrument(instrument_id: str) -> InstrumentSummary | None:
    # A symbol is not an identity: identical symbols on different venues stay distinct.
    return next((item for item in configured_instruments() if item.id == instrument_id), None)


def search_instruments(
    items: list[InstrumentSummary],
    query: str = "",
    asset_type: str | None = None,
    venue: str | None = None,
) -> list[InstrumentSummary]:
    needle = query.strip().casefold()
    kind = asset_type.strip().casefold() if asset_type else None
    exchange = venue.strip().casefold() if venue else None
    return [
        item
        for item in items
        if (not kind or item.asset_type.casefold() == kind)
        and (not exchange or item.venue.casefold() == exchange)
        and (
            not needle
            or any(
                needle in field.casefold()
                for field in (item.id, item.symbol, item.name, item.venue)
            )
        )
    ]
