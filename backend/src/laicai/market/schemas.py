from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field


class Capability(BaseModel):
    status: Literal["not_connected", "disabled", "available"]
    reason_code: str
    reason: str


class InstrumentSummary(BaseModel):
    id: str
    symbol: str
    venue: str
    name: str
    asset_type: Literal["etf", "stock"]
    currency: str
    timezone: str
    verification_status: Literal["unverified", "verified", "fixture"] = "unverified"
    capabilities: dict[str, Capability]


class InstrumentList(BaseModel):
    items: list[InstrumentSummary]
    catalog_source: Literal["configured_candidate", "registered_catalog"] = "configured_candidate"


class MarketCategorySummary(BaseModel):
    id: str
    label: str
    description: str
    instrument_ids: list[str]


class MarketCategoryList(BaseModel):
    items: list[MarketCategorySummary]


class WatchlistEntry(BaseModel):
    instrument: InstrumentSummary
    added_at: AwareDatetime


class WatchlistResponse(BaseModel):
    items: list[WatchlistEntry]
    total: int


class Quality(BaseModel):
    status: Literal["not_connected"] = "not_connected"
    reason_code: str = "SOURCE_NOT_VERIFIED"
    reason: str = "真实数据源、交易日历与覆盖尚未核验，当前无真实行情。"


class ViewContext(BaseModel):
    id: str
    instrument_id: str
    quote_cutoff: AwareDatetime | None = None
    strategy_result_id: str | None = None
    snapshot_id: str | None = None


class EmptyOverview(BaseModel):
    instrument: InstrumentSummary
    data_mode: Literal["unavailable"] = "unavailable"
    quote: None = None
    metrics: list = Field(default_factory=list)
    strategy: None = None
    quality: Quality = Field(default_factory=Quality)
    view_context: ViewContext


class EmptySection(BaseModel):
    instrument_id: str
    data_mode: Literal["unavailable"] = "unavailable"
    quality: Quality = Field(default_factory=Quality)
    items: list = Field(default_factory=list)
    summary: None = None
    next_cursor: None = None
    as_of: None = None
