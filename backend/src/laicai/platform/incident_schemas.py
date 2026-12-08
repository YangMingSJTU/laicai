"""Append-only platform observations; acknowledgement is never recovery."""

from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    TypeAdapter,
    field_validator,
    model_validator,
)

from laicai.platform.alert_schemas import AlertItem, Identifier, InstrumentId, RunId, Scope
from laicai.platform.comparison_transition_contract import ComparisonTransitionSnapshot
from laicai.platform.confirmation_transition_contract import ConfirmationTransitionSnapshot
from laicai.platform.corporate_transition_contract import CorporateTransitionSnapshot
from laicai.platform.decision_transition_contract import DecisionTransitionSnapshot
from laicai.platform.scan_schemas import ScanItem
from laicai.platform.task_transition_contract import TaskTransitionSnapshot
from laicai.platform.valuation_transition_contract import ValuationTransitionSnapshot

MAX_SAFE = 9007199254740991
Count = Annotated[StrictInt, Field(ge=0, le=MAX_SAFE)]
Version = Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
SourceScope = Literal["real", "fixture", "shared"]
SourceType = Literal["task", "scan", "monitor"]
IncidentState = Literal["open", "waiting", "recovered", "closed", "unverified"]
EventType = Literal["observed", "not_reported", "acknowledged"]
HistoryFilter = Literal["unacknowledged", "all"]


class PublicModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    @field_validator("*", mode="after")
    @classmethod
    def utc_clocks(cls, value):
        def verify(item):
            if isinstance(item, datetime) and item.utcoffset() != timedelta(0):
                raise ValueError("Incident clocks must be UTC")
            if isinstance(item, BaseModel):
                verify(item.model_dump(mode="python"))
            elif isinstance(item, dict):
                for child in item.values():
                    verify(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    verify(child)

        verify(value)
        return value


class ScanEvidence(PublicModel):
    item: ScanItem
    record_fingerprint: Identifier | None = None
    worker_mode: Literal["full", "research_only"] | None
    configuration_match: Literal["matched", "mismatch", "unrecorded"]
    cycle_started_at: AwareDatetime | None

    @model_validator(mode="after")
    def cycle_reference(self):
        known = self.worker_mode is not None
        if known != (self.cycle_started_at is not None) or known == (
            self.configuration_match == "unrecorded"
        ):
            raise ValueError("Observed worker policy needs its actual cycle")
        return self


class MonitorEvidence(PublicModel):
    reason_code: Literal["INCIDENT_SOURCE_UNAVAILABLE"]


class IncidentSnapshot(PublicModel):
    task: AlertItem | None
    scan: ScanEvidence | None
    monitor: MonitorEvidence | None

    @model_validator(mode="after")
    def one_source(self):
        if sum(value is not None for value in (self.task, self.scan, self.monitor)) != 1:
            raise ValueError("An incident preserves exactly one controlled source")
        return self


class ValuationReportReference(PublicModel):
    report_id: Identifier
    account_revision: Count
    last_fact_id: Identifier | None
    state_hash: Identifier
    binding_hash: Identifier
    input_hash: Identifier
    manifest_hash: Identifier
    payload_hash: Identifier
    as_of: AwareDatetime
    known_at: AwareDatetime
    recorded_at: AwareDatetime
    verification: Literal["hash_and_anchor"]

    @model_validator(mode="after")
    def sealed_reference(self):
        if (self.account_revision == 0) != (
            self.last_fact_id is None
        ) or not self.as_of <= self.known_at <= self.recorded_at:
            raise ValueError("A report reference must preserve its actual prefix and clocks")
        return self


class ValuationCheckEvidence(PublicModel):
    basis_event_id: Identifier
    object_id: RunId
    account_role: Literal["strategy", "benchmark"]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3,8}$")]
    reference_kind: Literal["source_check", "platform_observation"]
    reference_at: AwareDatetime
    record_fingerprint: Identifier
    verification: Literal["verified", "unverified"]
    reason_code: Literal["VALUATION_REPORT_VERIFIED", "VALUATION_RECOVERY_UNVERIFIED"]
    source_checked_at: AwareDatetime | None
    next_check_at: AwareDatetime | None
    checked_revision: Count | None
    report: ValuationReportReference | None

    @model_validator(mode="after")
    def positive_reference(self):
        if self.verification == "verified":
            if (
                self.reason_code != "VALUATION_REPORT_VERIFIED"
                or self.source_checked_at is None
                or self.next_check_at is None
                or self.checked_revision is None
                or self.report is None
                or not self.reference_at < self.source_checked_at < self.next_check_at
                or self.report.recorded_at > self.source_checked_at
                or self.report.account_revision > self.checked_revision
            ):
                raise ValueError("Recovery needs a later checked head and sealed complete report")
        elif (
            self.reason_code != "VALUATION_RECOVERY_UNVERIFIED"
            or self.reference_kind != "platform_observation"
            or any(
                value is not None
                for value in (
                    self.source_checked_at,
                    self.next_check_at,
                    self.checked_revision,
                    self.report,
                )
            )
        ):
            raise ValueError("Unverified candidates expose no untrusted source clocks or report")
        return self


class ValuationSnapshot(PublicModel):
    contract: Literal["platform-valuation-check/v1"]
    valuation: ValuationCheckEvidence

    # Existing task/scan observations retain their exact three-key shape. These
    # properties are not model fields and never add null keys to stored bytes.
    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None


class CorporateReceiptReference(PublicModel):
    receipt_id: Identifier
    input_hash: Identifier
    covered_from: AwareDatetime
    covered_through: AwareDatetime
    available_at: AwareDatetime
    recorded_at: AwareDatetime
    valid_until: AwareDatetime
    verification: Literal["hash_and_metadata"]

    @model_validator(mode="after")
    def original_reference(self):
        if (
            self.covered_from > self.covered_through
            or self.available_at > self.recorded_at
            or self.valid_until > self.covered_through
        ):
            raise ValueError("Receipt coverage and source clocks must remain ordered")
        return self


class CorporateCheckEvidence(PublicModel):
    basis_event_id: Identifier
    object_id: RunId
    account_role: Literal["strategy", "benchmark"]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3,8}$")]
    reference_kind: Literal["source_check", "platform_observation"]
    reference_at: AwareDatetime
    record_fingerprint: Identifier
    verification: Literal["verified", "unverified"]
    reason_code: Literal["CORPORATE_RECEIPT_VERIFIED", "CORPORATE_RECOVERY_UNVERIFIED"]
    source_checked_at: AwareDatetime | None
    next_check_at: AwareDatetime | None
    checked_revision: Count | None
    receipt: CorporateReceiptReference | None

    @model_validator(mode="after")
    def checked_reference(self):
        if self.verification == "verified":
            if (
                self.reason_code != "CORPORATE_RECEIPT_VERIFIED"
                or self.source_checked_at is None
                or self.next_check_at is None
                or self.checked_revision is None
                or self.receipt is None
                or not self.reference_at < self.source_checked_at < self.next_check_at
                or self.receipt.recorded_at > self.source_checked_at
                or not self.receipt.covered_from
                <= self.source_checked_at
                <= self.receipt.covered_through
                or self.source_checked_at >= self.receipt.valid_until
            ):
                raise ValueError("A later ready check needs its original sealed receipt")
        elif (
            self.reason_code != "CORPORATE_RECOVERY_UNVERIFIED"
            or self.reference_kind != "platform_observation"
            or any(
                value is not None
                for value in (
                    self.source_checked_at,
                    self.next_check_at,
                    self.checked_revision,
                    self.receipt,
                )
            )
        ):
            raise ValueError("Rejected candidates expose no untrusted receipt or source fields")
        return self


class ComparisonReportReference(PublicModel):
    report_id: Identifier
    strategy_revision: Count
    benchmark_revision: Count
    strategy_state_hash: Identifier
    benchmark_state_hash: Identifier
    strategy_watermark: Count
    benchmark_watermark: Count
    input_hash: Identifier
    manifest_hash: Identifier
    payload_hash: Identifier
    start_at: AwareDatetime
    end_at: AwareDatetime
    known_at: AwareDatetime
    recorded_at: AwareDatetime
    verification: Literal["hash_and_heads"]

    @model_validator(mode="after")
    def original_interval(self):
        if not self.start_at <= self.end_at <= self.known_at <= self.recorded_at:
            raise ValueError("A comparison reference must preserve its original interval")
        return self


class ComparisonCheckEvidence(PublicModel):
    basis_event_id: Identifier
    object_id: RunId
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3,8}$")]
    reference_kind: Literal["source_check", "platform_observation"]
    reference_at: AwareDatetime
    record_fingerprint: Identifier
    verification: Literal["verified", "unverified"]
    reason_code: Literal["COMPARISON_REFERENCE_VERIFIED", "COMPARISON_RECOVERY_UNVERIFIED"]
    source_checked_at: AwareDatetime | None
    next_check_at: AwareDatetime | None
    checked_strategy_revision: Count | None
    checked_benchmark_revision: Count | None
    checked_strategy_valuation_sequence: Count | None
    checked_benchmark_valuation_sequence: Count | None
    report: ComparisonReportReference | None

    @model_validator(mode="after")
    def checked_reference(self):
        source_fields = (
            self.source_checked_at,
            self.next_check_at,
            self.checked_strategy_revision,
            self.checked_benchmark_revision,
            self.checked_strategy_valuation_sequence,
            self.checked_benchmark_valuation_sequence,
            self.report,
        )
        if self.verification == "verified":
            if (
                self.reason_code != "COMPARISON_REFERENCE_VERIFIED"
                or any(value is None for value in source_fields)
                or not self.reference_at < self.source_checked_at < self.next_check_at
                or self.report.recorded_at > self.source_checked_at
                or self.report.strategy_revision != self.checked_strategy_revision
                or self.report.benchmark_revision != self.checked_benchmark_revision
                or self.report.strategy_watermark != self.checked_strategy_valuation_sequence
                or self.report.benchmark_watermark != self.checked_benchmark_valuation_sequence
            ):
                raise ValueError(
                    "Comparison readiness needs the exact checked heads and watermarks"
                )
        elif (
            self.reason_code != "COMPARISON_RECOVERY_UNVERIFIED"
            or self.reference_kind != "platform_observation"
            or any(value is not None for value in source_fields)
        ):
            raise ValueError("Rejected candidates expose no untrusted report or source fields")
        return self


class _CheckSnapshot(PublicModel):
    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None


class CorporateSnapshot(_CheckSnapshot):
    contract: Literal["platform-corporate-check/v1"]
    corporate: CorporateCheckEvidence


class ComparisonSnapshot(_CheckSnapshot):
    contract: Literal["platform-comparison-check/v1"]
    comparison: ComparisonCheckEvidence


ObservationSnapshot = (
    IncidentSnapshot
    | ValuationSnapshot
    | CorporateSnapshot
    | ComparisonSnapshot
    | TaskTransitionSnapshot
    | ConfirmationTransitionSnapshot
    | ValuationTransitionSnapshot
    | CorporateTransitionSnapshot
    | ComparisonTransitionSnapshot
    | DecisionTransitionSnapshot
)

# Cache only schema machinery. Every call still validates the supplied snapshot;
# no payload, event ID or previous admission result is retained here.
_SNAPSHOT_ADAPTER = TypeAdapter(ObservationSnapshot)


def parse_snapshot(value):
    return _SNAPSHOT_ADAPTER.validate_python(value)


class IncidentBinding(PublicModel):
    source_scope: SourceScope
    source_type: SourceType
    source_key: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z_]+$")]
    source_id: Identifier
    instrument_id: InstrumentId | None


class Finding(PublicModel):
    binding: IncidentBinding
    state: IncidentState
    source_occurred_at: AwareDatetime | None
    snapshot: ObservationSnapshot


class Acknowledgement(PublicModel):
    event_id: Identifier
    request_id: RunId
    acknowledged_event_id: Identifier
    acknowledged_at: AwareDatetime


class IncidentRow(PublicModel):
    incident_id: Identifier
    binding: IncidentBinding
    first_detected_at: AwareDatetime
    version: Version
    event_id: Identifier
    state: IncidentState
    snapshot: ObservationSnapshot
    source_occurred_at: AwareDatetime | None
    detected_at: AwareDatetime
    recorded_at: AwareDatetime
    acknowledgement: Acknowledgement | None
    history_terminal: StrictBool

    @model_validator(mode="after")
    def chronology(self):
        if not self.first_detected_at <= self.detected_at <= self.recorded_at:
            raise ValueError("Detection and recording clocks must remain ordered")
        if self.source_occurred_at is not None and self.source_occurred_at > self.detected_at:
            raise ValueError("Future plans cannot become an incident occurrence")
        return self


class IncidentCounts(PublicModel):
    total: Count
    unacknowledged: Count
    acknowledged: Count
    open: Count
    waiting: Count
    recovered: Count
    closed: Count
    unverified: Count
    historical: Count

    @model_validator(mode="after")
    def orthogonal_counts(self):
        if (
            self.total != self.unacknowledged + self.acknowledged
            or self.total
            != sum((self.open, self.waiting, self.recovered, self.closed, self.unverified))
            or self.historical > self.total
        ):
            raise ValueError("Review and source status are independent count dimensions")
        return self


class IncidentPage(PublicModel):
    scope: Scope
    checked_at: AwareDatetime
    history_complete: Literal[False]
    watermark: Count
    counts: IncidentCounts
    filtered_count: Count
    items: Annotated[list[IncidentRow], Field(max_length=20)]
    next_cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None

    @field_validator("history_complete", mode="before")
    @classmethod
    def sampled_history(cls, value):
        if value is not False:
            raise ValueError("Sampled observations cannot claim complete prior history")
        return value


class AcknowledgeCommand(PublicModel):
    scope: Scope
    expected_event_id: Identifier
    request_id: RunId


class AcknowledgeReceipt(PublicModel):
    scope: Scope
    incident_id: Identifier
    source_scope: SourceScope
    version: Version
    event_id: Identifier
    acknowledged_event_id: Identifier
    request_id: RunId
    acknowledged_at: AwareDatetime
