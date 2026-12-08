"""Complete operational scan coverage, never task success or incident history."""

from datetime import timedelta
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

from laicai.platform.scan_records import (
    COMPONENT_SCOPES,
    COVERAGE,
    DISPATCH_ERROR_COMPONENTS,
    FINANCIAL,
)

Scope = Literal["real", "fixture"]
ScanKey = Literal[
    "market_collection",
    "registered_observation",
    "market_research",
    "fund_distributions",
    "fund_profiles",
    "fund_cash_sources",
    "stock_profiles",
    "stock_daily",
    "backtest",
    "prediction",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "decision_window",
    "order_confirmation",
]
ScanState = Literal[
    "fresh",
    "late",
    "missing",
    "invalid",
    "disabled",
    "not_scheduled",
    "pending",
    "running",
    "failed",
]
Reason = Literal[
    "RECENT_SCAN",
    "SCAN_OVERDUE",
    "SCAN_NOT_RECORDED",
    "SCAN_RECORD_INVALID",
    "COMPONENT_DISABLED",
    "COMPONENT_OTHER_SCOPE",
    "RESEARCH_ONLY_NOT_SCHEDULED",
    "REAL_SIMULATION_NOT_SCHEDULED",
    "SCAN_PENDING",
    "SCAN_RUNNING",
    "SCAN_RAISED",
    "SCAN_CONFIGURATION_MISMATCH",
]
REASONS = {
    "fresh": "RECENT_SCAN",
    "late": "SCAN_OVERDUE",
    "missing": "SCAN_NOT_RECORDED",
    "invalid": "SCAN_RECORD_INVALID",
    "disabled": "COMPONENT_DISABLED",
    "pending": "SCAN_PENDING",
    "running": "SCAN_RUNNING",
    "failed": "SCAN_RAISED",
}


class PublicModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ScanItem(PublicModel):
    key: ScanKey
    execution_scope: Literal["real", "fixture", "shared"]
    state: ScanState
    started_at: AwareDatetime | None
    last_scan: AwareDatetime | None
    outcome: Literal["returned", "dispatch_errors", "raised"] | None
    reason_code: Reason

    @field_validator("started_at", "last_scan")
    @classmethod
    def utc_time(cls, value):
        if value is not None and value.utcoffset() != timedelta(0):
            raise ValueError("Scan clocks must be UTC")
        return value

    @model_validator(mode="after")
    def coherent(self):
        if self.outcome == "dispatch_errors" and self.key not in DISPATCH_ERROR_COMPONENTS:
            raise ValueError(
                "Partial dispatch/discovery errors require an actual structured producer"
            )
        # Frozen incident snapshots retain their original five fixture scanner
        # scopes. Current ScanStatus below requires today's exact shared scope.
        if self.execution_scope != COMPONENT_SCOPES[self.key] and not (
            self.key in FINANCIAL and self.execution_scope == "fixture"
        ):
            raise ValueError("A shared scanner cannot be relabelled as private business scope")
        if self.state == "not_scheduled":
            if self.reason_code not in {
                "COMPONENT_OTHER_SCOPE",
                "RESEARCH_ONLY_NOT_SCHEDULED",
                "REAL_SIMULATION_NOT_SCHEDULED",
            }:
                raise ValueError("Skipped scans require an explicit policy")
        elif self.reason_code != REASONS[self.state] and not (
            self.state == "invalid" and self.reason_code == "SCAN_CONFIGURATION_MISMATCH"
        ):
            raise ValueError("Scan reason must match its state")
        if self.state in {"missing", "invalid", "disabled", "not_scheduled", "pending"} and (
            self.started_at is not None or self.last_scan is not None or self.outcome is not None
        ):
            raise ValueError("Unobserved or skipped checks cannot borrow completion clocks")
        if self.state == "running" and (
            self.started_at is None or self.last_scan is not None or self.outcome is not None
        ):
            raise ValueError("A running scan has a start but no invented completion")
        if self.outcome is not None and (
            self.started_at is None or self.last_scan is None or self.last_scan < self.started_at
        ):
            raise ValueError("A scan outcome needs its ordered actual call clocks")
        if self.state == "fresh" and self.outcome not in {"returned", "dispatch_errors"}:
            raise ValueError("Freshness proves a returned scan, never business success")
        if (self.state == "failed") != (self.outcome == "raised"):
            raise ValueError("A raised scan is separate from returned dispatch errors")
        if self.state == "late" and self.outcome not in {None, "returned", "dispatch_errors"}:
            raise ValueError("Old raised checks remain failed, not a synthetic new scan")
        if self.state == "late" and self.outcome is None and self.last_scan is not None:
            raise ValueError("A late unfinished scan has no completion clock")
        if self.state == "disabled" and self.key not in {
            "market_collection",
            "fund_distributions",
            "fund_profiles",
            "fund_cash_sources",
            "stock_profiles",
            "stock_daily",
        }:
            raise ValueError("Only independently configured collectors can be disabled")
        if self.reason_code == "SCAN_CONFIGURATION_MISMATCH" and self.key not in {
            "market_collection",
            "fund_distributions",
            "fund_profiles",
            "fund_cash_sources",
            "stock_profiles",
            "stock_daily",
        }:
            raise ValueError("Configuration differences do not relabel other scanners")
        return self


class ScanStatus(PublicModel):
    scope: Scope
    checked_at: AwareDatetime
    expires_at: AwareDatetime
    threshold_seconds: Annotated[StrictInt, Field(ge=180, le=180)]
    coverage: tuple[
        Literal["market_collection"],
        Literal["registered_observation"],
        Literal["market_research"],
        Literal["fund_distributions"],
        Literal["fund_profiles"],
        Literal["fund_cash_sources"],
        Literal["stock_profiles"],
        Literal["stock_daily"],
        Literal["backtest"],
        Literal["prediction"],
        Literal["corporate_action"],
        Literal["account_valuation"],
        Literal["account_comparison"],
        Literal["decision_window"],
        Literal["order_confirmation"],
    ]
    worker_mode: Literal["full", "research_only"] | None
    configuration_match: Literal["matched", "mismatch", "unrecorded"]
    cycle_started_at: AwareDatetime | None
    items: Annotated[list[ScanItem], Field(min_length=15, max_length=15)]

    @field_validator("checked_at", "expires_at", "cycle_started_at")
    @classmethod
    def utc_times(cls, value):
        if value is not None and value.utcoffset() != timedelta(0):
            raise ValueError("Scan clocks must be UTC")
        return value

    @model_validator(mode="after")
    def coherent(self):
        if tuple(item.key for item in self.items) != COVERAGE:
            raise ValueError("All fifteen scan components and their order are required")
        known = self.worker_mode is not None
        if (
            known != (self.cycle_started_at is not None)
            or known == (self.configuration_match == "unrecorded")
            or (self.cycle_started_at is not None and self.cycle_started_at > self.checked_at)
        ):
            raise ValueError("A worker mode requires a trustworthy cycle reference")
        mismatch = any(item.reason_code == "SCAN_CONFIGURATION_MISMATCH" for item in self.items)
        if mismatch != (self.configuration_match == "mismatch") or (
            mismatch and self.scope == "fixture"
        ):
            raise ValueError("Only observed real collector configuration differences are reported")
        expiry = self.checked_at + timedelta(seconds=60)
        for item in self.items:
            if item.execution_scope != COMPONENT_SCOPES[item.key]:
                raise ValueError("Current scanner evidence requires its exact operational scope")
            other_scope = item.execution_scope not in {self.scope, "shared"}
            research_skip = self.worker_mode == "research_only" and item.key in FINANCIAL
            expected_skip = (
                (
                    "COMPONENT_OTHER_SCOPE"
                    if self.scope == "fixture"
                    else "REAL_SIMULATION_NOT_SCHEDULED"
                )
                if other_scope
                else "RESEARCH_ONLY_NOT_SCHEDULED"
                if research_skip
                else None
            )
            if expected_skip is not None:
                if item.state != "not_scheduled" or item.reason_code != expected_skip:
                    raise ValueError(
                        "Components outside this execution policy cannot be made fresh"
                    )
                continue
            if item.state == "not_scheduled" or (
                not known and item.state not in {"missing", "invalid"}
            ):
                raise ValueError("Applicable components need their own recorded policy and state")
            for moment in (item.started_at, item.last_scan):
                if moment is not None and (
                    moment > self.checked_at
                    or self.cycle_started_at is None
                    or moment < self.cycle_started_at
                ):
                    raise ValueError("Observed scan clocks must belong to this cycle")
            anchor = (
                item.last_scan
                if item.outcome in {"returned", "dispatch_errors"}
                else item.started_at
                if item.started_at is not None
                else self.cycle_started_at
            )
            if item.state in {"fresh", "running", "pending", "late"}:
                if anchor is None:
                    raise ValueError("Scan age requires a trustworthy observed anchor")
                recent = self.checked_at - anchor <= timedelta(seconds=self.threshold_seconds)
                if (item.state != "late") != recent:
                    raise ValueError("Scan freshness must match the observed anchor")
                if recent:
                    expiry = min(expiry, anchor + timedelta(seconds=self.threshold_seconds))
        if self.expires_at != expiry:
            raise ValueError("A cached response cannot outlive any current scan threshold")
        return self
