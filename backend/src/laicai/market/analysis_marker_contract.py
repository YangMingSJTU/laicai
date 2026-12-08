"""Registered release counts and original fixed-MA markers, not online badges."""

from datetime import date
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, StrictInt, model_validator

from laicai.market.summary_contract import (
    TTL,
    Clock,
    Frozen,
    Hash,
    SummaryInstrument,
    SummaryQuality,
)

CONTRACT = "market-analysis-markers/v1"
CAPACITY = 200


class MarkerObservation(Frozen):
    id: Hash
    kind: Literal["formal", "initialization", "backfill", "revision"]
    status: Literal["bullish", "neutral", "unavailable"]
    reason_code: Literal["INSUFFICIENT_SAMPLES"] | None
    decision_date: date
    observed_at: Clock
    snapshot_id: Hash
    input_hash: Hash
    strategy_version_id: Literal["ma-5-20/v1"]

    @model_validator(mode="after")
    def original_result(self):
        if self.status == "unavailable":
            if self.reason_code != "INSUFFICIENT_SAMPLES" or self.kind in {
                "formal",
                "initialization",
            }:
                raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        elif self.reason_code is not None:
            raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        return self


class FixedMaMarker(Frozen):
    state: Literal["recorded", "not_collected", "not_applicable", "not_permitted"]
    observation: MarkerObservation | None
    quality: SummaryQuality | None

    @model_validator(mode="after")
    def recorded_only(self):
        if self.state == "recorded":
            if (
                self.observation is None
                or self.quality is None
                or self.quality.status == "unavailable"
            ):
                raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
            if (
                self.quality.status == "latest_completed"
                and self.quality.reason_code != "LATEST_COMPLETED_SESSION"
            ) or (
                self.quality.status == "older_snapshot"
                and self.quality.reason_code
                not in {"LATER_COMPLETED_SESSION", "CALENDAR_COVERAGE_ENDED"}
            ):
                raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        elif self.observation is not None or self.quality is not None:
            raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        return self


class AnalysisMarkerItem(Frozen):
    instrument: SummaryInstrument
    registered_release_count: Annotated[StrictInt, Field(ge=0, le=CAPACITY)]
    fixed_ma: FixedMaMarker

    @model_validator(mode="after")
    def asset_scope(self):
        if (self.instrument.asset_type == "stock") != (self.fixed_ma.state == "not_applicable"):
            raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        observation = self.fixed_ma.observation
        if (
            observation is not None
            and observation.decision_date
            > observation.observed_at.astimezone(ZoneInfo(self.instrument.timezone)).date()
        ):
            raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        return self


class AnalysisMarkers(Frozen):
    contract: Literal["market-analysis-markers/v1"]
    scope: Literal["real", "fixture"]
    checked_at: Clock
    expires_at: Clock
    capacity: Annotated[StrictInt, Field(ge=CAPACITY, le=CAPACITY)]
    items: Annotated[tuple[AnalysisMarkerItem, ...], Field(min_length=2, max_length=2)]

    @model_validator(mode="after")
    def one_bounded_scope(self):
        if (
            not self.checked_at < self.expires_at <= self.checked_at + TTL
            or sum(item.registered_release_count for item in self.items) > CAPACITY
        ):
            raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        if [item.instrument.asset_type for item in self.items] != ["etf", "stock"] or len(
            {item.instrument.id for item in self.items}
        ) != 2:
            raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        for item in self.items:
            if (self.scope == "fixture") != item.instrument.id.startswith("TEST:") or (
                self.scope == "fixture"
            ) != (item.instrument.venue == "TEST"):
                raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
            if (
                item.fixed_ma.observation is not None
                and item.fixed_ma.observation.observed_at > self.checked_at
            ):
                raise ValueError("MARKET_ANALYSIS_MARKER_INVALID")
        return self
