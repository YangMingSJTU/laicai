"""Private decision-window row edges and immutable result anchors; never trading permission."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BeforeValidator, Field, model_validator

from laicai.execution import subjects
from laicai.platform.task_source_contract import (
    CaptureModel,
    Hash,
    InstrumentId,
    Positive,
    RunId,
)

CONTRACT = "platform-decision-source/v1"
STABLE_CONTEXT_FIELDS = (
    "window_id",
    "account_id",
    "release_id",
    "resume_fact_id",
    "binding_hash",
    "instrument_id",
    "currency",
    "data_mode",
    "calendar_hash",
    "decision_close",
    "window_start",
    "window_end",
    "opens_at",
    "execution_closes_at",
    "created_at",
    "venue",
    "timezone",
    "resume_revision",
    "resume_processed_at",
)
DECISION_WAIT_CODES = frozenset(
    {
        "REGISTERED_FORMAL_OBSERVATION_REQUIRED",
        "ACTIVE_ORDER_REQUIRES_CONFIRMATION",
        "RESUME_EVIDENCE_MISSING",
        "RESUME_EVIDENCE_EXPIRED",
        "RESUME_HISTORY_INSUFFICIENT",
        "RESUME_EXECUTION_COVERAGE_INCOMPLETE",
    }
)
NO_TRADE_REASONS = frozenset({"TARGET_ALREADY_MET", "CASH_RESERVE_LIMIT", "BELOW_LOT_SIZE"})
DecisionReason = Literal[
    "ACCOUNT_ARCHIVED",
    "ACCOUNT_HISTORY_INVALID",
    "ACCOUNT_NOT_FOUND",
    "ACCOUNT_ROLE_INVALID",
    "ACTION_ACCRUAL_MISSING",
    "ACTION_BEFORE_ACCOUNT",
    "ACTION_CANDIDATE_CHANGED",
    "ACTION_CAPABILITIES_UNPROVEN",
    "ACTION_CLOCK_REGRESSED",
    "ACTION_CURRENCY_MISMATCH",
    "ACTION_DUPLICATE_KEY",
    "ACTION_EXECUTION_UNRESOLVED",
    "ACTION_FINALIZATIONS_INCOMPLETE",
    "ACTION_FINALIZATION_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_INVALID",
    "ACTION_FINALIZATION_NOT_APPROVED",
    "ACTION_FINALIZATION_TERMS_MISMATCH",
    "ACTION_FRACTIONAL_UNSUPPORTED",
    "ACTION_HISTORY_INVALID",
    "ACTION_HISTORY_OMITTED",
    "ACTION_IDENTITY_MISMATCH",
    "ACTION_INPUT_INVALID",
    "ACTION_KEY_MISMATCH",
    "ACTION_NOT_DUE",
    "ACTION_NOT_YET_AVAILABLE",
    "ACTION_ORDER_AMBIGUOUS",
    "ACTION_ORDER_UNSETTLED",
    "ACTION_PAYMENT_CONFIRMATION_INVALID",
    "ACTION_PAYMENT_UNCONFIRMED",
    "ACTION_PHASE_INVALID",
    "ACTION_PRICE_TIME_MISMATCH",
    "ACTION_PRICE_UNIT_MISMATCH",
    "ACTION_RECEIPT_FROM_FUTURE",
    "ACTION_RECEIPT_INVALID",
    "ACTION_RECEIPT_MISMATCH",
    "ACTION_RECEIPT_MISSING",
    "ACTION_RECORD_MISSING",
    "ACTION_SPLIT_MISSING",
    "ACTION_SPLIT_ORDERING_CONFLICT",
    "ACTION_TERMS_CONFLICT",
    "ACTION_TERMS_HASH_MISMATCH",
    "ACTION_TERMS_NOT_FINAL",
    "ACTION_UNSUPPORTED",
    "ACTIVE_ORDER_REQUIRES_CONFIRMATION",
    "ALGORITHM_NOT_REGISTERED",
    "AMBIGUOUS_APPROVAL",
    "APPROVAL_NOT_YET_AVAILABLE",
    "APPROVAL_SCOPE_MISMATCH",
    "APPROVAL_WINDOW_INCOMPLETE",
    "APPROVED_PAYLOAD_MISMATCH",
    "BELOW_LOT_SIZE",
    "BENCHMARK_ACCOUNT_READ_ONLY",
    "BENCHMARK_CONTROL_FORBIDDEN",
    "CASH_BUFFER_EXCEEDS_CAPITAL",
    "CASH_RESERVE_LIMIT",
    "CONFIRMATION_NOT_DUE",
    "CORPORATE_APPROVAL_EXPIRED",
    "CORPORATE_CLOCK_REGRESSED",
    "CORPORATE_EVIDENCE_MISSING",
    "CORPORATE_INPUT_INVALID",
    "CORPORATE_PROVIDER_UNAVAILABLE",
    "CORPORATE_TIME_INVALID",
    "COVERAGE_INCOMPLETE",
    "COVERAGE_UNPROVEN",
    "CURRENCY_MISMATCH",
    "DECISION_BINDING_INVALID",
    "DECISION_CALENDAR_MISMATCH",
    "DECISION_CLOCK_INVALID",
    "DECISION_CONSUMPTION_WINDOW_MISMATCH",
    "DECISION_DATABASE_MISMATCH",
    "DECISION_FAILED",
    "DECISION_ORDER_ID_REQUIRED",
    "DECISION_ORDER_ID_UNEXPECTED",
    "DECISION_ORIGINAL_OPPORTUNITY_MISMATCH",
    "DECISION_OUTPUT_INVALID",
    "DECISION_PROOF_INVALID",
    "DECISION_REASON_UNRECOGNIZED",
    "DECISION_RESUME_EPOCH_INVALID",
    "DECISION_WINDOW_BINDING_INVALID",
    "DECISION_WINDOW_CONFLICT",
    "DECISION_WINDOW_EMPTY",
    "DECISION_WINDOW_EXPIRED",
    "DECISION_WINDOW_INVALID",
    "DECISION_WINDOW_MISMATCH",
    "DECISION_WINDOW_NOT_FOUND",
    "DECISION_WINDOW_OR_READINESS_EXPIRED",
    "DECISION_WINDOW_TERMINAL",
    "DUPLICATE_ACTION_ID",
    "DUPLICATE_KNOWN_CASE",
    "EVIDENCE_STALE",
    "EVIDENCE_TIME_ORDER_INVALID",
    "FACT_COMMAND_MISMATCH",
    "FIXTURE_IDENTITY_REQUIRED",
    "FIXTURE_TEST_DATABASE_REQUIRED",
    "FREE_AUTOMATIC_SOURCE_REQUIRED",
    "FROZEN_BINDING_MISMATCH",
    "FROZEN_CONFIG_MISMATCH",
    "FROZEN_RELEASE_MISMATCH",
    "FROZEN_STRATEGY_UNAVAILABLE",
    "FUTURE_INPUT",
    "FUTURE_OR_INCOMPLETE_INPUT",
    "HISTORICAL_AVAILABILITY_UNKNOWN",
    "IDEMPOTENCY_CONFLICT",
    "IDENTITY_CURRENCY_OR_MODE_MISMATCH",
    "INSTRUMENT_OR_SNAPSHOT_MISMATCH",
    "INSUFFICIENT_SAMPLES",
    "INVALID_ARCHIVE_STATE",
    "INVALID_AVAILABILITY_TIME",
    "INVALID_COMMAND_KEY",
    "INVALID_CONFIG",
    "INVALID_DATE_ORDER",
    "INVALID_PRICE",
    "INVALID_RESUME_CHECK",
    "INVALID_REVISION",
    "INVALID_STATE",
    "INVALID_VALIDITY_WINDOW",
    "KNOWN_CASE_ADAPTER_MISMATCH",
    "KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE",
    "KNOWN_CASE_MARKET_MISMATCH",
    "KNOWN_CASE_NORMALIZATION_MISMATCH",
    "KNOWN_CASE_NOT_APPROVED",
    "KNOWN_CASE_NOT_YET_AVAILABLE",
    "KNOWN_CASE_OUTSIDE_EVIDENCE",
    "KNOWN_EVENT_ADAPTATION_UNPROVEN",
    "LOADED_ARTIFACT_MISMATCH",
    "LOOKBACK_INVALID",
    "NAIVE_TIME",
    "NEXT_COVERAGE_MISSING",
    "OPENING_COMMAND_MISMATCH",
    "OPEN_EVIDENCE_CONTEXT_MISMATCH",
    "OPEN_EVIDENCE_NOT_FOUND",
    "ORDER_NOT_FOUND",
    "ORDER_OR_STATE_REJECTED",
    "OUTPUT_WEIGHT_INVALID",
    "PARAMETERS_INVALID",
    "PAUSE_OR_STOP_BEFORE_ARCHIVE",
    "PERIODS_INVALID",
    "PROJECTION_MISMATCH",
    "REGISTERED_ACCOUNT_BINDING_MISMATCH",
    "REGISTERED_FORMAL_OBSERVATION_REQUIRED",
    "REGISTERED_SNAPSHOT_NOT_FOUND",
    "REGISTERED_VALIDITY_EXPIRED",
    "RELEASE_NOT_FOUND",
    "RESUME_ACCOUNT_BINDING_INVALID",
    "RESUME_ACCOUNT_STATE_INVALID",
    "RESUME_ACCOUNT_UNSETTLED",
    "RESUME_BINDING_MISMATCH",
    "RESUME_CHECK_CHANGED",
    "RESUME_CHECK_EXPIRED",
    "RESUME_CORPORATE_ACTION_UNACCOUNTED",
    "RESUME_DECISION_MISSING",
    "RESUME_EPOCH_INACTIVE",
    "RESUME_EVIDENCE_EXPIRED",
    "RESUME_EVIDENCE_MISSING",
    "RESUME_EXECUTION_COVERAGE_INCOMPLETE",
    "RESUME_EXECUTION_SESSION_MISSING",
    "RESUME_FUTURE_DECISION_MISSING",
    "RESUME_HISTORY_INSUFFICIENT",
    "RESUME_PROVIDER_IDENTITY_MISMATCH",
    "RESUME_PROVIDER_INPUT_INVALID",
    "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
    "RESUME_PROVIDER_UNAVAILABLE",
    "RESUME_READINESS_BLOCKED",
    "RESUME_REQUIRES_READINESS",
    "RESUME_RULES_CHANGED",
    "RESUME_SNAPSHOT_MARKET_MISMATCH",
    "RESUME_SNAPSHOT_REQUIRED",
    "RESUME_SNAPSHOT_WINDOW_MISMATCH",
    "RESUME_SUBMISSION_WINDOW_CHANGED",
    "RESUME_SUBMISSION_WINDOW_EMPTY",
    "RESUME_SUBMISSION_WINDOW_EXPIRED",
    "RESUME_SUBMISSION_WINDOW_INVALID",
    "RESUME_TIME_INVALID",
    "REVISION_CONFLICT",
    "RISK_LIMITS_INVALID",
    "SCHEDULED_DISPATCH_REQUIRED",
    "SERVER_CLOCK_REGRESSED",
    "SIGNAL_ACCOUNT_FROM_FUTURE",
    "SIGNAL_ACCOUNT_INSTRUMENT_MISMATCH",
    "SIGNAL_ACCOUNT_NOT_RUNNING",
    "SIGNAL_ACCOUNT_VALUATION_UNSUPPORTED",
    "SIGNAL_ACTIVE_ORDER",
    "SIGNAL_BAR_EVIDENCE_INVALID",
    "SIGNAL_BEFORE_RESUME_BOUNDARY",
    "SIGNAL_CALENDAR_INVALID",
    "SIGNAL_CALENDAR_MISMATCH",
    "SIGNAL_CALENDAR_NOT_FOUND",
    "SIGNAL_CONFIG_HASH_MISMATCH",
    "SIGNAL_CONFIG_INVALID",
    "SIGNAL_FIXTURE_IDENTITY_REQUIRED",
    "SIGNAL_FORMAL_OBSERVATION_REQUIRED",
    "SIGNAL_LATER_SESSION_COMPLETED",
    "SIGNAL_NEXT_OPEN_UNAVAILABLE",
    "SIGNAL_NO_ORDER",
    "SIGNAL_ORDER_REJECTED",
    "SIGNAL_OUTPUT_UNAVAILABLE",
    "SIGNAL_OUTSIDE_FORMAL_WINDOW",
    "SIGNAL_PLANNING_INVALID",
    "SIGNAL_PROSPECTIVE_TIME_REQUIRED",
    "SIGNAL_SNAPSHOT_EMPTY",
    "SIGNAL_SNAPSHOT_NOT_FOUND",
    "SIGNAL_SNAPSHOT_NOT_VALID",
    "SIGNAL_STRATEGY_VERSION_UNAVAILABLE",
    "SIGNAL_SUBMISSION_CUTOFF_PASSED",
    "SIGNAL_TIME_INVALID",
    "SOURCE_NOT_APPROVED",
    "TARGET_ALREADY_MET",
    "THRESHOLD_INVALID",
    "TRADING_DAY_GAP",
    "WINDOW_EXPIRED",
]
DECISION_REASON_CODES = frozenset(get_args(DecisionReason))
DECISION_ERROR_CODES = (
    DECISION_REASON_CODES
    - DECISION_WAIT_CODES
    - NO_TRADE_REASONS
    - {
        "WINDOW_EXPIRED",
        "DECISION_WINDOW_EXPIRED",
        "REGISTERED_VALIDITY_EXPIRED",
        "RESUME_EPOCH_INACTIVE",
        "SIGNAL_BEFORE_RESUME_BOUNDARY",
        "NEXT_COVERAGE_MISSING",
        "DECISION_REASON_UNRECOGNIZED",
    }
)
JobStatus = Literal[
    "waiting",
    "waiting_input",
    "blocked",
    "submitted",
    "no_trade",
    "missed",
    "superseded",
    "unknown",
]
ACTIVE = frozenset({"waiting", "waiting_input", "blocked"})
TERMINAL = frozenset({"submitted", "no_trade", "missed", "superseded"})


def _clock_input(value):
    if not isinstance(value, (str, datetime)):
        raise ValueError("Decision source clocks need explicit timestamps")
    return value


Clock = Annotated[AwareDatetime, BeforeValidator(_clock_input)]


class DecisionNoTradeAnchor(CaptureModel):
    receipt_id: Hash
    sequence: Positive
    account_revision: Positive
    head_fact_id: Hash
    state_hash: Hash
    consumed_at: Clock


class DecisionContext(CaptureModel):
    window_id: Hash
    account_id: RunId
    release_id: RunId
    resume_fact_id: Hash
    binding_hash: Hash
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    calendar_hash: Hash
    decision_close: Clock
    window_start: Clock
    window_end: Clock
    opens_at: Clock
    execution_closes_at: Clock
    created_at: Clock
    venue: Annotated[str, Field(strict=True, pattern=r"^[A-Z][A-Z0-9]{1,15}$")]
    timezone: Annotated[str, Field(strict=True, min_length=1, max_length=64)]
    resume_revision: Positive
    resume_processed_at: Clock
    prefix_revision: Positive
    prefix_state_hash: Hash
    prefix_fact_id: Hash
    no_trade: DecisionNoTradeAnchor | None

    @model_validator(mode="after")
    def original_binding(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Invalid captured decision timezone") from None
        if (
            self.venue != self.instrument_id.split(":", 1)[0]
            or not self.resume_processed_at
            <= self.created_at
            < self.decision_close
            <= self.window_start
            < self.window_end
            <= self.opens_at
            < self.execution_closes_at
            or self.prefix_revision < self.resume_revision
            or (self.prefix_revision == self.resume_revision)
            != (self.prefix_fact_id == self.resume_fact_id)
        ):
            raise ValueError("Invalid original decision binding or registered prefix")
        if self.no_trade is not None and (
            not self.resume_revision <= self.no_trade.account_revision <= self.prefix_revision
            or not self.window_start <= self.no_trade.consumed_at < self.window_end
            or self.no_trade.account_revision == self.prefix_revision
            and (
                self.no_trade.head_fact_id != self.prefix_fact_id
                or self.no_trade.state_hash != self.prefix_state_hash
            )
            or self.no_trade.account_revision == self.resume_revision
            and self.no_trade.head_fact_id != self.resume_fact_id
        ):
            raise ValueError("No-trade anchor must retain its original window and prefix")
        return self


class DecisionWindowState(CaptureModel):
    id: Hash
    status: JobStatus
    reason_code: DecisionReason | None
    successor_reason_code: Literal["NEXT_COVERAGE_MISSING"] | None
    last_checked_at: Clock | None
    next_check_at: Clock | None
    order_id: Hash | None

    @model_validator(mode="after")
    def original_check(self):
        if self.status in TERMINAL:
            if self.last_checked_at is None or self.next_check_at is not None:
                raise ValueError("A terminal window retains its check, not another retry")
        elif self.status in ACTIVE:
            if self.next_check_at is None:
                raise ValueError("An active window retains its original next check")
            if self.last_checked_at is None and (
                self.status != "waiting" or self.reason_code is not None
            ):
                raise ValueError("An unchecked window cannot invent a diagnosis")
            if self.last_checked_at is not None and self.next_check_at <= self.last_checked_at:
                raise ValueError("Decision retries must follow the original check")
        if (self.status == "submitted") != (self.order_id is not None):
            raise ValueError("Only submitted windows carry an original order")
        if self.status == "submitted" and self.reason_code is not None:
            raise ValueError("Submission is not a diagnostic failure")
        if self.status == "no_trade" and self.reason_code not in NO_TRADE_REASONS:
            raise ValueError("No-trade requires an original closed planning reason")
        if self.successor_reason_code is not None and self.status not in {
            "submitted",
            "no_trade",
            "missed",
        }:
            raise ValueError("A successor gap never replaces the original outcome")
        return self


class DecisionSourceEvent(CaptureModel):
    id: Positive
    contract: Literal["platform-decision-source/v1"]
    source_relation: Literal["decision_windows"]
    run_id: Hash
    captured_at: Clock
    operation: Literal["insert", "update"]
    before: DecisionWindowState | None
    after: DecisionWindowState
    context: DecisionContext

    @model_validator(mode="after")
    def original_edge(self):
        context = self.context
        if (
            (self.before is None) != (self.operation == "insert")
            or self.before == self.after
            or self.run_id != context.window_id
            or context.created_at > self.captured_at
            or (self.after.status == "no_trade") != (context.no_trade is not None)
        ):
            raise ValueError("Invalid captured decision edge")
        for row in (self.before, self.after):
            if row is None:
                continue
            checked, planned = row.last_checked_at, row.next_check_at
            if (
                row.id != self.run_id
                or checked is not None
                and not (context.created_at <= checked <= self.captured_at)
            ):
                raise ValueError("Decision edge has another window or a future check")
            if row.status in ACTIVE:
                if not context.window_start <= planned <= context.window_end:
                    raise ValueError("A retry cannot extend the original opportunity")
                if checked is None and planned != context.window_start:
                    raise ValueError("Unchecked windows retain the original start")
                if checked is not None and checked >= context.window_end:
                    raise ValueError("An active check cannot persist after the original end")
            # A deduplication repair can happen after the exclusive end. The
            # original receipt/fact, not this later check, proves consumption.
            if row.status in {"submitted", "no_trade"} and checked < context.window_start:
                raise ValueError("An outcome check cannot predate its original opportunity")
            if row.status == "missed" and checked < context.window_start:
                raise ValueError("A missed opportunity cannot precede the original start")
            if (
                row.status == "missed"
                and row.reason_code in {"WINDOW_EXPIRED", "DECISION_WINDOW_EXPIRED"}
                and checked < context.window_end
            ):
                raise ValueError("Deadline expiry cannot predate the original deadline")
        if context.no_trade is not None and (
            context.no_trade.consumed_at > self.after.last_checked_at
            or context.no_trade.consumed_at > self.captured_at
        ):
            raise ValueError("No-trade cannot borrow a later consumption")
        if self.before is not None:
            old, new = self.before, self.after
            if old.last_checked_at is not None and (
                new.last_checked_at is None or new.last_checked_at < old.last_checked_at
            ):
                raise ValueError("Window checks cannot regress")
            if old.status in TERMINAL and (
                new.status != old.status
                or new.reason_code != old.reason_code
                or new.order_id != old.order_id
                or new.last_checked_at != old.last_checked_at
                or old.successor_reason_code is not None
                and new.successor_reason_code != old.successor_reason_code
            ):
                raise ValueError("A terminal outcome cannot be rewritten or recovered")
        return self


def stable_context(context):
    if not isinstance(context, DecisionContext):
        raise ValueError("Decision context required")
    checked = DecisionContext.model_validate(context.model_dump(mode="python"))
    return {name: getattr(checked, name) for name in STABLE_CONTEXT_FIELDS}


def validate_decision_source_event(value, *, capture_started_at=None):
    if type(value) is not dict:
        raise ValueError("Decision source object required")
    raw = dict(value)
    outer = raw.get("captured_at")
    if isinstance(outer, datetime) and outer.utcoffset() is not None:
        raw["captured_at"] = outer.astimezone(UTC)
    result = DecisionSourceEvent.model_validate(raw)
    if capture_started_at is not None and (
        not isinstance(capture_started_at, datetime)
        or capture_started_at.utcoffset() is None
        or result.captured_at < capture_started_at
    ):
        raise ValueError("Decision capture cannot precede its installation")
    return result


def source_fingerprint(source):
    if not isinstance(source, DecisionSourceEvent):
        raise ValueError("Decision source required")
    checked = DecisionSourceEvent.model_validate(source.model_dump(mode="python"))
    canonical = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
