"""Private pair-job row edges and captured witnesses, never comparison permission."""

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
from laicai.platform.valuation_source_contract import ValuationReason

CONTRACT = "platform-comparison-source/v1"
STABLE_CONTEXT_FIELDS = (
    "pair_id",
    "strategy_account_id",
    "benchmark_account_id",
    "strategy_binding_hash",
    "benchmark_binding_hash",
    "policy_hash",
    "instrument_id",
    "currency",
    "data_mode",
    "created_at",
    "venue",
    "timezone",
)
COMPARISON_WAIT_CODES = frozenset(
    {
        "COMPARISON_EVIDENCE_MISSING",
        "COMPARISON_CALENDAR_COVERAGE",
        "COMPARISON_CALENDAR_UNAPPROVED",
        "COMPARISON_NO_COMPLETED_SESSION",
    }
)
ComparisonReason = Literal[
    "COMPARISON_EVIDENCE_MISSING",
    "COMPARISON_CALENDAR_COVERAGE",
    "COMPARISON_CALENDAR_UNAPPROVED",
    "COMPARISON_NO_COMPLETED_SESSION",
    "COMPARISON_INCOMPLETE",
    "COMPARISON_PROVIDER_UNAVAILABLE",
    "COMPARISON_PROVIDER_STORAGE_UNAVAILABLE",
    "COMPARISON_ACTION_TERMS_CHANGED",
    "COMPARISON_AMOUNT_INVALID",
    "COMPARISON_ARTIFACT_MISMATCH",
    "COMPARISON_CALENDAR_CHANGED",
    "COMPARISON_CALENDAR_PROOF_INVALID",
    "COMPARISON_CALENDAR_TOO_LARGE",
    "COMPARISON_CLOCK_INVALID",
    "COMPARISON_CLOCK_REGRESSED",
    "COMPARISON_CLOSE_MISMATCH",
    "COMPARISON_DATABASE_MISMATCH",
    "COMPARISON_FAILED",
    "COMPARISON_HASH_INVALID",
    "COMPARISON_HEAD_INVALID",
    "COMPARISON_HEAD_REGRESSED",
    "COMPARISON_HISTORICAL_FACTS_CHANGED",
    "COMPARISON_IDENTITY_INVALID",
    "COMPARISON_INPUT_INVALID",
    "COMPARISON_JOB_NOT_FOUND",
    "COMPARISON_JOB_REFERENCE_INVALID",
    "COMPARISON_JOB_STATE_INVALID",
    "COMPARISON_PAYLOAD_HASH_INVALID",
    "COMPARISON_POINT_CALENDAR_INVALID",
    "COMPARISON_POINT_ORDER_INVALID",
    "COMPARISON_PREFIX_CONFLICT",
    "COMPARISON_PREFIX_REGRESSED",
    "COMPARISON_PRICE_CORRUPT",
    "COMPARISON_PRICE_MISMATCH",
    "COMPARISON_PRICE_REQUIRED",
    "COMPARISON_PROGRESS_INVALID",
    "COMPARISON_RANGE_ENDPOINT_INVALID",
    "COMPARISON_REFERENCE_FROM_FUTURE",
    "COMPARISON_REFERENCE_INVALID",
    "COMPARISON_REFERENCE_TIME_INVALID",
    "COMPARISON_REPORT_INVALID",
    "COMPARISON_REPORT_NOT_FOUND",
    "COMPARISON_RUNTIME_UNAVAILABLE",
    "COMPARISON_VALUATION_BLOCK_INVALID",
    "COMPARISON_VALUATION_BLOCKED",
    "COMPARISON_WATERMARK_EXCEEDED",
    "COMPARISON_WATERMARK_INVALID",
    "COMPARISON_WATERMARK_REGRESSED",
    "BENCHMARK_PAIR_INVALID",
    "FIXTURE_IDENTITY_REQUIRED",
    "FIXTURE_TEST_DATABASE_REQUIRED",
    "ACCOUNT_NOT_FOUND",
    "ACCOUNT_HISTORY_INVALID",
    "ACCOUNT_INTEGRITY_ISSUE",
    "PROJECTION_MISMATCH",
    "FACT_COMMAND_MISMATCH",
    "COMPARISON_REASON_UNRECOGNIZED",
]
COMPARISON_REASON_CODES = frozenset(get_args(ComparisonReason))
COMPARISON_ERROR_CODES = (
    COMPARISON_REASON_CODES
    - COMPARISON_WAIT_CODES
    - {
        "COMPARISON_INCOMPLETE",
        "COMPARISON_REASON_UNRECOGNIZED",
    }
)
JobStatus = Literal["waiting", "ready", "incomplete", "blocked", "unknown"]


def _clock_input(value):
    if not isinstance(value, (str, datetime)):
        raise ValueError("Comparison source clocks need explicit timestamps")
    return value


Clock = Annotated[AwareDatetime, BeforeValidator(_clock_input)]


class ComparisonValuationBlock(CaptureModel):
    status: Literal["blocked"]
    reason_code: ValuationReason | None
    last_checked_at: Clock | None
    last_seen_revision: Counter | None
    last_report_id: Hash | None


VALUATION_ANCHOR_FIELDS = (
    "valuation_report_id",
    "valuation_account_revision",
    "valuation_state_hash",
    "valuation_input_hash",
    "valuation_manifest_hash",
    "valuation_payload_hash",
    "valuation_as_of",
    "valuation_known_at",
    "valuation_recorded_at",
)


class ComparisonSideWitness(CaptureModel):
    head_revision: Counter
    head_state_hash: Hash
    head_fact_id: Hash | None
    valuation_sequence: Counter
    valuation_report_id: Hash | None
    valuation_account_revision: Counter | None
    valuation_state_hash: Hash | None
    valuation_input_hash: Hash | None
    valuation_manifest_hash: Hash | None
    valuation_payload_hash: Hash | None
    valuation_as_of: Clock | None
    valuation_known_at: Clock | None
    valuation_recorded_at: Clock | None
    valuation_block: ComparisonValuationBlock | None

    @model_validator(mode="after")
    def original_witness(self):
        if (self.head_revision == 0) != (self.head_fact_id is None):
            raise ValueError("A captured head needs its exact original fact")
        values = [getattr(self, name) for name in VALUATION_ANCHOR_FIELDS]
        if self.valuation_sequence == 0:
            if any(value is not None for value in values):
                raise ValueError("An absent valuation watermark cannot invent an anchor")
        elif any(value is None for value in values) or (
            self.valuation_account_revision > self.head_revision
            or not self.valuation_as_of <= self.valuation_known_at <= self.valuation_recorded_at
            or self.valuation_account_revision == self.head_revision
            and self.valuation_state_hash != self.head_state_hash
        ):
            raise ValueError("Invalid captured valuation watermark anchor")
        block = self.valuation_block
        if (
            block is not None
            and block.last_seen_revision is not None
            and block.last_seen_revision > self.head_revision
        ):
            raise ValueError("Valuation blocker belongs to a future financial head")
        return self


class ComparisonContext(CaptureModel):
    pair_id: Hash
    strategy_account_id: RunId
    benchmark_account_id: RunId
    strategy_binding_hash: Hash
    benchmark_binding_hash: Hash
    policy_hash: Hash
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    created_at: Clock
    venue: Annotated[str, Field(strict=True, pattern=r"^[A-Z][A-Z0-9]{1,15}$")]
    timezone: Annotated[str, Field(strict=True, min_length=1, max_length=64)]
    strategy: ComparisonSideWitness
    benchmark: ComparisonSideWitness

    @model_validator(mode="after")
    def isolated_identity(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Invalid captured comparison timezone") from None
        if (
            self.strategy_account_id == self.benchmark_account_id
            or self.venue != self.instrument_id.split(":", 1)[0]
        ):
            raise ValueError("Comparison capture requires two isolated TEST accounts")
        return self


class ComparisonJobState(CaptureModel):
    pair_id: Hash
    last_strategy_revision: Counter | None
    last_benchmark_revision: Counter | None
    last_strategy_valuation_sequence: Counter | None
    last_benchmark_valuation_sequence: Counter | None
    last_input_hash: Hash | None
    last_report_id: Hash | None
    next_check_at: Clock
    last_checked_at: Clock | None
    status: JobStatus
    reason_code: ComparisonReason | None

    @model_validator(mode="after")
    def original_check(self):
        progress = tuple(
            getattr(self, name)
            for name in (
                "last_strategy_revision",
                "last_benchmark_revision",
                "last_strategy_valuation_sequence",
                "last_benchmark_valuation_sequence",
            )
        )
        if self.last_checked_at is None:
            if self.status != "waiting" or any(
                value is not None
                for value in (
                    *progress,
                    self.last_input_hash,
                    self.last_report_id,
                    self.reason_code,
                )
            ):
                raise ValueError("An unchecked pair has no invented progress or report")
        elif any(value is None for value in progress) or self.last_checked_at >= self.next_check_at:
            raise ValueError("Invalid comparison cursor progress or chronology")
        if self.status in {"ready", "incomplete"} and (
            self.last_input_hash is None
            or self.last_report_id is None
            or self.status == "ready"
            and self.reason_code is not None
        ):
            raise ValueError("Report-producing checks retain both original references")
        return self


class ComparisonSourceEvent(CaptureModel):
    id: Positive
    contract: Literal["platform-comparison-source/v1"]
    source_relation: Literal["comparison_jobs"]
    run_id: Hash
    captured_at: Clock
    operation: Literal["insert", "update"]
    before: ComparisonJobState | None
    after: ComparisonJobState
    context: ComparisonContext

    @model_validator(mode="after")
    def row_identity(self):
        if (
            (self.before is None) != (self.operation == "insert")
            or self.before == self.after
            or self.run_id != self.context.pair_id
            or self.context.created_at > self.captured_at
        ):
            raise ValueError("Invalid captured comparison edge")
        for row in (self.before, self.after):
            if row is None:
                continue
            if (
                row.pair_id != self.run_id
                or row.last_checked_at is not None
                and not self.context.created_at <= row.last_checked_at <= self.captured_at
            ):
                raise ValueError("Comparison edge belongs to another pair or a future check")
            for side in ("strategy", "benchmark"):
                witness = getattr(self.context, side)
                for suffix, limit in (
                    ("revision", witness.head_revision),
                    ("valuation_sequence", witness.valuation_sequence),
                ):
                    value = getattr(row, f"last_{side}_{suffix}")
                    if value is not None and value > limit:
                        raise ValueError("Comparison cursor exceeds the captured side witness")
                    if row is self.after and row.last_checked_at is not None and value != limit:
                        raise ValueError(
                            "Completed check must describe both captured current sides"
                        )
        for side in (self.context.strategy, self.context.benchmark):
            if (
                side.valuation_recorded_at is not None
                and side.valuation_recorded_at > self.captured_at
            ):
                raise ValueError("A valuation watermark cannot be captured from the future")
            if (
                side.valuation_block is not None
                and side.valuation_block.last_checked_at is not None
                and side.valuation_block.last_checked_at > self.captured_at
            ):
                raise ValueError("A blocker cannot be captured from the future")
        if self.before is not None and self.before.last_checked_at is not None:
            if (
                self.after.last_checked_at is None
                or self.after.last_checked_at < self.before.last_checked_at
                or any(
                    getattr(self.after, f"last_{side}_{suffix}")
                    < getattr(self.before, f"last_{side}_{suffix}")
                    for side in ("strategy", "benchmark")
                    for suffix in ("revision", "valuation_sequence")
                )
            ):
                raise ValueError("Comparison progress cannot regress")
        return self


def stable_context(context):
    if not isinstance(context, ComparisonContext):
        raise ValueError("Comparison context required")
    checked = ComparisonContext.model_validate(context.model_dump(mode="python"))
    return {name: getattr(checked, name) for name in STABLE_CONTEXT_FIELDS}


def validate_comparison_source_event(value, *, capture_started_at=None):
    if type(value) is not dict:
        raise ValueError("Comparison source object required")
    raw = dict(value)
    outer = raw.get("captured_at")
    if isinstance(outer, datetime) and outer.utcoffset() is not None:
        raw["captured_at"] = outer.astimezone(UTC)
    result = ComparisonSourceEvent.model_validate(raw)
    if capture_started_at is not None and (
        not isinstance(capture_started_at, datetime)
        or capture_started_at.utcoffset() is None
        or result.captured_at < capture_started_at
    ):
        raise ValueError("Comparison capture cannot precede its installation")
    return result


def source_fingerprint(source):
    if not isinstance(source, ComparisonSourceEvent):
        raise ValueError("Comparison source required")
    checked = ComparisonSourceEvent.model_validate(source.model_dump(mode="python"))
    canonical = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
