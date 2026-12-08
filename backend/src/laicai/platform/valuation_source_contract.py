"""Private valuation cursor edges; not financial authorization or current balances."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal, get_args

from pydantic import AwareDatetime, BeforeValidator, Field, model_validator

from laicai.execution import subjects
from laicai.platform.task_source_contract import (
    CaptureModel,
    Counter,
    Hash,
    InstrumentId,
    Positive,
    RunId,
)

CONTRACT = "platform-valuation-source/v1"
STABLE_CONTEXT_FIELDS = (
    "account_id",
    "visible_account_id",
    "account_role",
    "binding_hash",
    "pair_id",
    "instrument_id",
    "currency",
    "data_mode",
)
VALUATION_WAIT_CODES = frozenset(
    {
        "VALUATION_EVIDENCE_MISSING",
        "VALUATION_CALENDAR_UNAPPROVED",
        "VALUATION_MARKET_UNAPPROVED",
        "VALUATION_ACTIONS_UNAPPROVED",
        "EXECUTION_UNRESOLVED",
        "PRICE_MISSING",
        "PRICE_STALE",
        "ACTION_COVERAGE_MISSING",
        "ACTION_COVERAGE_INCOMPLETE",
        "CORPORATE_ACTION_UNACCOUNTED",
    }
)
VALUATION_ERROR_CODES = frozenset(
    {
        "ACCOUNT_INTEGRITY_ISSUE",
        "VALUATION_HISTORY_INVALID",
        "VALUATION_SNAPSHOT_PRICE_MISMATCH",
        "VALUATION_ARTIFACT_MISMATCH",
        "VALUATION_PROVIDER_UNAVAILABLE",
        "VALUATION_PROVIDER_STORAGE_UNAVAILABLE",
        "VALUATION_PRICE_FROM_FUTURE",
        "VALUATION_CLOSE_MISMATCH",
        "VALUATION_PRICE_IDENTITY_MISMATCH",
        "VALUATION_DUPLICATE_PRICE",
    }
)
ValuationReason = Literal[
    "VALUATION_EVIDENCE_MISSING",
    "VALUATION_CALENDAR_UNAPPROVED",
    "VALUATION_MARKET_UNAPPROVED",
    "VALUATION_ACTIONS_UNAPPROVED",
    "EXECUTION_UNRESOLVED",
    "PRICE_MISSING",
    "PRICE_STALE",
    "ACTION_COVERAGE_MISSING",
    "ACTION_COVERAGE_INCOMPLETE",
    "CORPORATE_ACTION_UNACCOUNTED",
    "ACCOUNT_INTEGRITY_ISSUE",
    "VALUATION_HISTORY_INVALID",
    "VALUATION_SNAPSHOT_PRICE_MISMATCH",
    "VALUATION_ARTIFACT_MISMATCH",
    "VALUATION_PROVIDER_UNAVAILABLE",
    "VALUATION_PROVIDER_STORAGE_UNAVAILABLE",
    "VALUATION_PRICE_FROM_FUTURE",
    "VALUATION_CLOSE_MISMATCH",
    "VALUATION_PRICE_IDENTITY_MISMATCH",
    "VALUATION_DUPLICATE_PRICE",
    "VALUATION_CLOCK_INVALID",
    "VALUATION_DATABASE_MISMATCH",
    "VALUATION_FAILED",
    "VALUATION_HEAD_REGRESSED",
    "VALUATION_JOB_NOT_FOUND",
    "VALUATION_JOB_STATE_INVALID",
    "VALUATION_RECHECK_NOT_FUTURE",
    "VALUATION_REFERENCE_INVALID",
    "VALUATION_CLOCK_REGRESSED",
    "VALUATION_REPORT_INVALID",
    "VALUATION_ACTION_INPUT_INVALID",
    "VALUATION_CALENDAR_INPUT_INVALID",
    "VALUATION_INPUT_INVALID",
    "VALUATION_INPUT_TIME_INVALID",
    "VALUATION_PRICE_INPUT_INVALID",
    "VALUATION_ACCOUNT_IDENTITY_MISMATCH",
    "VALUATION_ACTION_FROM_FUTURE",
    "VALUATION_ACTION_IDENTITY_MISMATCH",
    "VALUATION_DUPLICATE_ACTION",
    "VALUATION_HASH_INVALID",
    "VALUATION_STATE_HASH_MISMATCH",
    "VALUATION_TIME_INVALID",
    "VALUATION_REASON_UNRECOGNIZED",
]
VALUATION_REASON_CODES = frozenset(get_args(ValuationReason))
JobStatus = Literal["waiting", "ready", "incomplete", "blocked", "unknown"]


def _clock_input(value):
    if not isinstance(value, (str, datetime)):
        raise ValueError("Valuation source clocks need explicit timestamps")
    return value


Clock = Annotated[AwareDatetime, BeforeValidator(_clock_input)]


class ValuationContext(CaptureModel):
    account_id: RunId
    visible_account_id: RunId
    account_role: Literal["strategy", "benchmark"]
    binding_hash: Hash
    pair_id: Hash | None
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    head_revision: Counter
    head_state_hash: Hash
    head_fact_id: Hash | None

    @model_validator(mode="after")
    def isolated_identity(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        if (
            (self.head_revision == 0) != (self.head_fact_id is None)
            or (
                self.account_role == "strategy"
                and (self.visible_account_id != self.account_id or self.pair_id is not None)
            )
            or (
                self.account_role == "benchmark"
                and (self.visible_account_id == self.account_id or self.pair_id is None)
            )
        ):
            raise ValueError("Invalid captured valuation identity")
        return self


class ValuationJobState(CaptureModel):
    account_id: RunId
    status: JobStatus
    reason_code: ValuationReason | None
    last_seen_revision: Counter | None
    last_input_hash: Hash | None
    last_report_id: Hash | None
    last_checked_at: Clock | None
    next_check_at: Clock

    @model_validator(mode="after")
    def original_check(self):
        if self.last_checked_at is None:
            if self.status != "waiting" or any(
                value is not None
                for value in (
                    self.reason_code,
                    self.last_seen_revision,
                    self.last_input_hash,
                    self.last_report_id,
                )
            ):
                raise ValueError("An unchecked initial cursor has no fabricated progress")
        elif self.last_seen_revision is None or self.last_checked_at >= self.next_check_at:
            raise ValueError("Invalid captured valuation check clocks")
        if self.status in {"ready", "incomplete"} and (
            self.last_input_hash is None
            or self.last_report_id is None
            or (self.status == "ready" and self.reason_code is not None)
        ):
            raise ValueError("A report-producing cursor needs its original references")
        return self


class ValuationSourceEvent(CaptureModel):
    id: Positive
    contract: Literal["platform-valuation-source/v1"]
    source_relation: Literal["valuation_jobs"]
    run_id: RunId  # Shared private storage key, always the actual account UUID.
    captured_at: Clock
    operation: Literal["insert", "update"]
    before: ValuationJobState | None
    after: ValuationJobState
    context: ValuationContext

    @model_validator(mode="after")
    def row_identity(self):
        if (
            (self.before is None) != (self.operation == "insert")
            or self.before == self.after
            or self.run_id != self.context.account_id
        ):
            raise ValueError("Invalid valuation source edge")
        for row in (self.before, self.after):
            if row is None:
                continue
            if row.account_id != self.run_id or (
                row.last_seen_revision is not None
                and row.last_seen_revision > self.context.head_revision
            ):
                raise ValueError("Captured valuation row belongs to another head")
            if row.last_checked_at is not None and row.last_checked_at > self.captured_at:
                raise ValueError("Valuation capture cannot represent a future check")
        if self.after.last_checked_at is not None and (
            self.after.last_seen_revision != self.context.head_revision
        ):
            raise ValueError("Completed check must describe its captured current head")
        if (
            self.before is not None
            and self.before.last_checked_at is not None
            and (
                self.after.last_checked_at is None
                or self.after.last_checked_at < self.before.last_checked_at
                or self.after.last_seen_revision < self.before.last_seen_revision
            )
        ):
            raise ValueError("Valuation progress cannot regress")
        return self


def stable_context(context):
    """Only these eight fields stay fixed; per-source head witnesses may advance."""
    if not isinstance(context, ValuationContext):
        raise ValueError("Valuation context required")
    checked = ValuationContext.model_validate(context.model_dump(mode="python"))
    return {name: getattr(checked, name) for name in STABLE_CONTEXT_FIELDS}


def validate_valuation_source_event(value, *, capture_started_at=None):
    if type(value) is not dict:
        raise ValueError("Valuation source object required")
    raw = dict(value)
    outer = raw.get("captured_at")
    if isinstance(outer, datetime) and outer.utcoffset() is not None:
        raw["captured_at"] = outer.astimezone(UTC)
    result = ValuationSourceEvent.model_validate(raw)
    if capture_started_at is not None and (
        not isinstance(capture_started_at, datetime)
        or capture_started_at.utcoffset() is None
        or result.captured_at < capture_started_at
    ):
        raise ValueError("Valuation capture cannot precede its installation")
    return result


def source_fingerprint(source):
    if not isinstance(source, ValuationSourceEvent):
        raise ValueError("Valuation source required")
    checked = ValuationSourceEvent.model_validate(source.model_dump(mode="python"))
    canonical = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
