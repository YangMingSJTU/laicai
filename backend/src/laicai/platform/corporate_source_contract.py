"""Private company-action cursor edges, never a payment or financial authorization."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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

CONTRACT = "platform-corporate-source/v1"
STABLE_CONTEXT_FIELDS = (
    "account_id",
    "visible_account_id",
    "account_role",
    "binding_hash",
    "pair_id",
    "instrument_id",
    "currency",
    "data_mode",
    "venue",
    "timezone",
)
CORPORATE_WAIT_CODES = frozenset(
    {
        "CORPORATE_EVIDENCE_MISSING",
        "CORPORATE_APPROVAL_EXPIRED",
        "ACTION_FINALIZATION_APPROVAL_EXPIRED",
        "ACTION_FINALIZATION_NOT_APPROVED",
        "SOURCE_NOT_APPROVED",
        "APPROVAL_NOT_YET_AVAILABLE",
        "APPROVAL_WINDOW_INCOMPLETE",
        "EVIDENCE_STALE",
        "COVERAGE_UNPROVEN",
        "COVERAGE_INCOMPLETE",
        "ACTION_ORDER_UNSETTLED",
        "ACTION_PAYMENT_UNCONFIRMED",
        "ACTION_EXECUTION_UNRESOLVED",
    }
)
CORPORATE_ERROR_CODES = frozenset(
    {
        "ACTION_HISTORY_OMITTED",
        "ACTION_TERMS_CONFLICT",
        "ACTION_ORDER_AMBIGUOUS",
        "ACTION_FRACTIONAL_UNSUPPORTED",
        "ACTION_SPLIT_ORDERING_CONFLICT",
        "ACTION_FINALIZATIONS_INCOMPLETE",
        "ACTION_FINALIZATION_INVALID",
        "ACTION_UNSUPPORTED",
        "CORPORATE_PROVIDER_UNAVAILABLE",
        "RESUME_PROVIDER_UNAVAILABLE",
        "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
    }
)
CorporateReason = Literal[
    "CORPORATE_EVIDENCE_MISSING",
    "CORPORATE_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_NOT_APPROVED",
    "SOURCE_NOT_APPROVED",
    "APPROVAL_NOT_YET_AVAILABLE",
    "APPROVAL_WINDOW_INCOMPLETE",
    "EVIDENCE_STALE",
    "COVERAGE_UNPROVEN",
    "COVERAGE_INCOMPLETE",
    "ACTION_ORDER_UNSETTLED",
    "ACTION_PAYMENT_UNCONFIRMED",
    "ACTION_EXECUTION_UNRESOLVED",
    "ACTION_HISTORY_OMITTED",
    "ACTION_TERMS_CONFLICT",
    "ACTION_ORDER_AMBIGUOUS",
    "ACTION_FRACTIONAL_UNSUPPORTED",
    "ACTION_SPLIT_ORDERING_CONFLICT",
    "ACTION_FINALIZATIONS_INCOMPLETE",
    "ACTION_FINALIZATION_INVALID",
    "ACTION_UNSUPPORTED",
    "CORPORATE_PROVIDER_UNAVAILABLE",
    "RESUME_PROVIDER_UNAVAILABLE",
    "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
    "ACTION_CLOCK_INVALID",
    "ACTION_DATABASE_MISMATCH",
    "ACTION_FAILED",
    "ACTION_HEAD_REGRESSED",
    "ACTION_JOB_NOT_FOUND",
    "ACTION_JOB_STATE_INVALID",
    "ACTION_RECHECK_NOT_FUTURE",
    "ACTION_REFERENCE_INVALID",
    "ACTION_REFRESH_RESULT_INVALID",
    "ACCOUNT_NOT_FOUND",
    "ACCOUNT_HISTORY_INVALID",
    "PROJECTION_MISMATCH",
    "FACT_COMMAND_MISMATCH",
    "CORPORATE_CLOCK_REGRESSED",
    "CORPORATE_INPUT_INVALID",
    "CORPORATE_TIME_INVALID",
    "ACTION_CANDIDATE_CHANGED",
    "ACTION_PRICE_UNIT_MISMATCH",
    "ACTION_RECEIPT_FROM_FUTURE",
    "ACTION_RECEIPT_MISMATCH",
    "ACTION_RECEIPT_MISSING",
    "ACTION_FINALIZATION_TERMS_MISMATCH",
    "ACTION_PAYMENT_CONFIRMATION_INVALID",
    "ACTION_TERMS_NOT_FINAL",
    "ACTION_ACCRUAL_MISSING",
    "ACTION_BEFORE_ACCOUNT",
    "ACTION_CLOCK_REGRESSED",
    "ACTION_CURRENCY_MISMATCH",
    "ACTION_DUPLICATE_KEY",
    "ACTION_HISTORY_INVALID",
    "ACTION_INPUT_INVALID",
    "ACTION_KEY_MISMATCH",
    "ACTION_NOT_DUE",
    "ACTION_PHASE_INVALID",
    "ACTION_RECEIPT_INVALID",
    "ACTION_RECORD_MISSING",
    "ACTION_SPLIT_MISSING",
    "ACTION_TERMS_HASH_MISMATCH",
    "AMBIGUOUS_APPROVAL",
    "APPROVAL_SCOPE_MISMATCH",
    "APPROVED_PAYLOAD_MISMATCH",
    "EVIDENCE_TIME_ORDER_INVALID",
    "FREE_AUTOMATIC_SOURCE_REQUIRED",
    "IDENTITY_CURRENCY_OR_MODE_MISMATCH",
    "ACTION_CAPABILITIES_UNPROVEN",
    "ACTION_IDENTITY_MISMATCH",
    "ACTION_NOT_YET_AVAILABLE",
    "DUPLICATE_ACTION_ID",
    "DUPLICATE_KNOWN_CASE",
    "KNOWN_CASE_ADAPTER_MISMATCH",
    "KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE",
    "KNOWN_CASE_MARKET_MISMATCH",
    "KNOWN_CASE_NORMALIZATION_MISMATCH",
    "KNOWN_CASE_NOT_APPROVED",
    "KNOWN_CASE_NOT_YET_AVAILABLE",
    "KNOWN_CASE_OUTSIDE_EVIDENCE",
    "KNOWN_EVENT_ADAPTATION_UNPROVEN",
    "FIXTURE_TEST_DATABASE_REQUIRED",
    "FIXTURE_IDENTITY_REQUIRED",
    "CORPORATE_REASON_UNRECOGNIZED",
]
CORPORATE_REASON_CODES = frozenset(get_args(CorporateReason))
JobStatus = Literal["waiting", "ready", "blocked", "unknown"]


def _clock_input(value):
    if not isinstance(value, (str, datetime)):
        raise ValueError("Corporate source clocks need explicit timestamps")
    return value


Clock = Annotated[AwareDatetime, BeforeValidator(_clock_input)]


class CorporateContext(CaptureModel):
    account_id: RunId
    visible_account_id: RunId
    account_role: Literal["strategy", "benchmark"]
    binding_hash: Hash
    pair_id: Hash | None
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    venue: Annotated[str, Field(strict=True, pattern=r"^[A-Z][A-Z0-9]{1,15}$")]
    timezone: Annotated[str, Field(strict=True, min_length=1, max_length=64)]
    head_revision: Counter
    head_state_hash: Hash
    head_fact_id: Hash | None

    @model_validator(mode="after")
    def isolated_identity(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Invalid captured corporate timezone") from None
        if (
            self.venue != self.instrument_id.split(":", 1)[0]
            or (self.head_revision == 0) != (self.head_fact_id is None)
            or (
                self.account_role == "strategy"
                and (self.visible_account_id != self.account_id or self.pair_id is not None)
            )
            or (
                self.account_role == "benchmark"
                and (self.visible_account_id == self.account_id or self.pair_id is None)
            )
        ):
            raise ValueError("Invalid captured corporate identity")
        return self


class CorporateJobState(CaptureModel):
    account_id: RunId
    status: JobStatus
    reason_code: CorporateReason | None
    last_seen_revision: Counter | None
    last_input_hash: Hash | None
    last_checked_at: Clock | None
    next_check_at: Clock

    @model_validator(mode="after")
    def original_check(self):
        if self.last_checked_at is None:
            if self.status != "waiting" or any(
                value is not None
                for value in (self.reason_code, self.last_seen_revision, self.last_input_hash)
            ):
                raise ValueError("An unchecked cursor has no fabricated progress")
        elif self.last_seen_revision is None or self.last_checked_at >= self.next_check_at:
            raise ValueError("Invalid captured corporate check clocks")
        # The normal cursor API permits a nullable retained input reference.
        # Missing or reused input is a proof concern, not permission to abort its writer.
        return self


class CorporateSourceEvent(CaptureModel):
    id: Positive
    contract: Literal["platform-corporate-source/v1"]
    source_relation: Literal["action_jobs"]
    run_id: RunId
    captured_at: Clock
    operation: Literal["insert", "update"]
    before: CorporateJobState | None
    after: CorporateJobState
    context: CorporateContext

    @model_validator(mode="after")
    def row_identity(self):
        if (
            (self.before is None) != (self.operation == "insert")
            or self.before == self.after
            or self.run_id != self.context.account_id
        ):
            raise ValueError("Invalid corporate source edge")
        for row in (self.before, self.after):
            if row is None:
                continue
            if row.account_id != self.run_id or (
                row.last_seen_revision is not None
                and row.last_seen_revision > self.context.head_revision
            ):
                raise ValueError("Captured corporate row belongs to another head")
            if row.last_checked_at is not None and row.last_checked_at > self.captured_at:
                raise ValueError("Corporate capture cannot represent a future check")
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
            raise ValueError("Corporate progress cannot regress")
        return self


def stable_context(context):
    """Stable identity includes the original instrument venue and timezone."""
    if not isinstance(context, CorporateContext):
        raise ValueError("Corporate context required")
    checked = CorporateContext.model_validate(context.model_dump(mode="python"))
    return {name: getattr(checked, name) for name in STABLE_CONTEXT_FIELDS}


def validate_corporate_source_event(value, *, capture_started_at=None):
    if type(value) is not dict:
        raise ValueError("Corporate source object required")
    raw = dict(value)
    outer = raw.get("captured_at")
    if isinstance(outer, datetime) and outer.utcoffset() is not None:
        raw["captured_at"] = outer.astimezone(UTC)
    result = CorporateSourceEvent.model_validate(raw)
    if capture_started_at is not None and (
        not isinstance(capture_started_at, datetime)
        or capture_started_at.utcoffset() is None
        or result.captured_at < capture_started_at
    ):
        raise ValueError("Corporate capture cannot precede its installation")
    return result


def source_fingerprint(source):
    if not isinstance(source, CorporateSourceEvent):
        raise ValueError("Corporate source required")
    checked = CorporateSourceEvent.model_validate(source.model_dump(mode="python"))
    canonical = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
