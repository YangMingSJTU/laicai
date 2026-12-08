"""Bounded public task-alert contract, never raw task requests or exceptions."""

from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

Scope = Literal["real", "fixture"]
Status = Literal["active", "all"]
Kind = Literal[
    "market_research",
    "registered_observation",
    "backtest",
    "order_confirmation",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "prediction_maturity",
    "decision_window",
]
State = Literal["active", "recovered", "closed", "waiting"]
Reason = Literal[
    "WINDOW_EXPIRED",
    "ATTEMPTS_EXHAUSTED",
    "LEASE_EXPIRED",
    "SOURCE_TEMPORARILY_UNAVAILABLE",
    "SOURCE_NOT_VERIFIED",
    "INPUT_NOT_READY",
    "INVALID_FROZEN_INPUT",
    "RESEARCH_DISABLED",
    "INSTANCE_REVISION_CHANGED",
    "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "COMPUTE_TIME_LIMIT",
    "PROCESSING_FAILED",
    "TASK_FAILURE_UNKNOWN",
    "CONFIRMATION_WAITING_EVIDENCE",
    "ACCOUNT_JOB_WAITING_INPUT",
    "ACCOUNT_JOB_BLOCKED",
    "COMPARISON_WAITING_INPUT",
    "COMPARISON_CHECK_BLOCKED",
    "PREDICTION_EVALUATION_PENDING",
    "PREDICTION_EVIDENCE_MISSING",
    "PREDICTION_EVALUATION_ANOMALOUS",
    "DECISION_WAITING_INPUT",
    "DECISION_CHECK_BLOCKED",
    "DECISION_WINDOW_MISSED",
    "DECISION_WINDOW_OVERDUE",
    "DECISION_NEXT_COVERAGE_MISSING",
]
SourceStatus = Literal[
    "queued",
    "running",
    "retry_wait",
    "succeeded",
    "failed",
    "missed",
    "blocked",
    "cancelled",
    "unknown",
    "waiting",
    "waiting_evidence",
    "incomplete",
    "awaiting_evaluation",
    "missing",
    "anomalous",
    "evaluated",
    "waiting_input",
    "submitted",
    "no_trade",
]
Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
RunId = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]
InstrumentId = Annotated[
    str,
    Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$"),
]
Message = Annotated[str, Field(min_length=1, max_length=300)]
Attempt = Annotated[StrictInt, Field(ge=1)]


class PublicModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Recovery(PublicModel):
    occurred_at: AwareDatetime
    attempt: Attempt
    message: Message


class ConfirmationSubject(PublicModel):
    account_id: RunId
    account_role: Literal["strategy", "benchmark"]
    order_id: Identifier
    due_at: AwareDatetime
    next_attempt_at: AwareDatetime | None


class AccountJobSubject(PublicModel):
    account_id: RunId
    account_role: Literal["strategy", "benchmark"]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3,8}$")]
    current_revision: Annotated[StrictInt, Field(ge=0, le=9007199254740991)]
    last_seen_revision: Annotated[StrictInt, Field(ge=0, le=9007199254740991)]
    next_check_at: AwareDatetime


SafeCount = Annotated[StrictInt, Field(ge=0, le=9007199254740991)]
Version = Annotated[StrictInt, Field(ge=1, le=9007199254740991)]


class ComparisonSide(PublicModel):
    current_revision: SafeCount
    last_seen_revision: SafeCount
    current_valuation_sequence: SafeCount
    last_seen_valuation_sequence: SafeCount
    valuation_checked_at: AwareDatetime | None

    @model_validator(mode="after")
    def coherent_heads(self):
        if (
            self.last_seen_revision > self.current_revision
            or self.last_seen_valuation_sequence > self.current_valuation_sequence
        ):
            raise ValueError("A checked head cannot exceed its own current side")
        return self


class ComparisonSubject(PublicModel):
    account_id: RunId
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3,8}$")]
    strategy: ComparisonSide
    benchmark: ComparisonSide
    next_check_at: AwareDatetime


class EvaluationRef(PublicModel):
    evaluation_id: Identifier
    version: Version
    recorded_at: AwareDatetime


class CurrentEvaluation(EvaluationRef):
    status: Literal["pending", "missing", "anomalous", "evaluated"]
    evaluated_at: AwareDatetime


class PredictionIssue(EvaluationRef):
    status: Literal["missing", "anomalous"]


class PredictionSubject(PublicModel):
    prediction_id: Identifier
    release_id: RunId
    prediction_kind: Literal["formal", "backfill"]
    matures_at: AwareDatetime
    evaluation: CurrentEvaluation | None
    issue: PredictionIssue | None
    revision_recovery: EvaluationRef | None


class DecisionWindowSubject(PublicModel):
    account_id: RunId
    window_id: Identifier
    resume_fact_id: Identifier
    release_id: RunId
    decision_close: AwareDatetime
    window_start: AwareDatetime
    window_end: AwareDatetime
    opens_at: AwareDatetime
    execution_closes_at: AwareDatetime
    last_checked_at: AwareDatetime | None
    next_check_at: AwareDatetime | None
    successor_missing: StrictBool

    @model_validator(mode="after")
    def coherent_opportunity(self):
        if (
            not self.decision_close
            <= self.window_start
            < self.window_end
            <= self.opens_at
            < self.execution_closes_at
        ):
            raise ValueError("A decision keeps its original exclusive window and execution session")
        return self


class AlertItem(PublicModel):
    id: Identifier
    kind: Kind
    object_id: RunId
    instrument_id: InstrumentId | None
    occurred_at: AwareDatetime
    severity: Literal["info", "warning", "error"]
    state: State
    reason_code: Reason
    message: Message
    suggested_action: Message
    attempt: Attempt | None
    source_status: SourceStatus
    recovery: Recovery | None
    confirmation: ConfirmationSubject | None = None
    account_job: AccountJobSubject | None = None
    comparison_job: ComparisonSubject | None = None
    prediction: PredictionSubject | None = None
    decision_window: DecisionWindowSubject | None = None

    @model_validator(mode="after")
    def coherent_recovery(self):
        warnings = {
            "LEASE_EXPIRED",
            "SOURCE_TEMPORARILY_UNAVAILABLE",
            "INPUT_NOT_READY",
            "RESEARCH_DISABLED",
            "INSTANCE_REVISION_CHANGED",
            "DECISION_WINDOW_OVERDUE",
            "DECISION_NEXT_COVERAGE_MISSING",
        }
        expected_severity = (
            "info"
            if self.reason_code
            in {
                "CONFIRMATION_WAITING_EVIDENCE",
                "ACCOUNT_JOB_WAITING_INPUT",
                "COMPARISON_WAITING_INPUT",
                "PREDICTION_EVALUATION_PENDING",
                "PREDICTION_EVIDENCE_MISSING",
                "DECISION_WAITING_INPUT",
            }
            else "warning"
            if self.reason_code in warnings
            else "error"
        )
        if self.severity != expected_severity:
            raise ValueError("Severity must match the controlled reason")
        is_confirmation = self.kind == "order_confirmation"
        is_account_job = self.kind in {"corporate_action", "account_valuation"}
        is_comparison = self.kind == "account_comparison"
        is_prediction = self.kind == "prediction_maturity"
        is_decision = self.kind == "decision_window"
        if is_confirmation != (self.confirmation is not None):
            raise ValueError("Confirmation subjects must match the task kind")
        if is_account_job != (self.account_job is not None):
            raise ValueError("Account check subjects must match their diagnostic kind")
        if is_comparison != (self.comparison_job is not None) or is_prediction != (
            self.prediction is not None
        ):
            raise ValueError("Comparison and prediction subjects must match their kinds")
        if is_decision != (self.decision_window is not None):
            raise ValueError("Decision windows require their own registered subject")
        if is_confirmation:
            if (
                self.source_status
                not in {
                    "waiting",
                    "queued",
                    "running",
                    "retry_wait",
                    "waiting_evidence",
                    "succeeded",
                    "failed",
                }
                or self.state == "closed"
            ):
                raise ValueError("Confirmation status cannot imply order cancellation")
            subject = self.confirmation
            assert subject is not None
            if subject.due_at > self.occurred_at:
                raise ValueError("Confirmation events must follow the original due time")
            planned = self.source_status in {"waiting", "retry_wait", "waiting_evidence"}
            if planned != (subject.next_attempt_at is not None) or (
                subject.next_attempt_at is not None and subject.next_attempt_at < self.occurred_at
            ):
                raise ValueError("A confirmation retry time is a separate coherent plan")
            if (self.state == "waiting") != (
                self.reason_code == "CONFIRMATION_WAITING_EVIDENCE"
            ) or (
                self.state == "waiting"
                and (self.source_status != "waiting_evidence" or self.attempt is None)
            ):
                raise ValueError("Normal evidence waiting is not a task failure")
        elif not (is_account_job or is_comparison or is_prediction or is_decision) and (
            self.state == "waiting"
            or self.source_status in {"waiting", "waiting_evidence"}
            or (self.reason_code == "CONFIRMATION_WAITING_EVIDENCE")
        ):
            raise ValueError("Confirmation waiting cannot be assigned to a research task")
        if is_account_job:
            subject = self.account_job
            assert subject is not None
            if (
                self.source_status
                not in (
                    {"blocked", "incomplete"} if self.kind == "account_valuation" else {"blocked"}
                )
                or self.state not in {"active", "waiting"}
                or self.attempt is not None
                or self.recovery is not None
                or self.object_id != subject.account_id
                or subject.last_seen_revision > subject.current_revision
                or subject.next_check_at <= self.occurred_at
            ):
                raise ValueError(
                    "Account diagnostics are current checks, not run or recovery history"
                )
            expected_reason = (
                "ACCOUNT_JOB_WAITING_INPUT" if self.state == "waiting" else "ACCOUNT_JOB_BLOCKED"
            )
            if self.reason_code != expected_reason:
                raise ValueError("Account check waiting must not be reported as task failure")
        elif self.reason_code in {"ACCOUNT_JOB_WAITING_INPUT", "ACCOUNT_JOB_BLOCKED"} or (
            self.source_status == "incomplete" and not is_comparison
        ):
            raise ValueError("Account check states cannot be assigned to other task kinds")
        if is_comparison:
            subject = self.comparison_job
            assert subject is not None
            if (
                self.source_status not in {"blocked", "incomplete"}
                or (self.source_status == "incomplete" and self.state != "active")
                or self.state not in {"active", "waiting"}
                or self.attempt is not None
                or self.recovery is not None
                or self.object_id != subject.account_id
                or subject.next_check_at <= self.occurred_at
                or self.reason_code
                != (
                    "COMPARISON_WAITING_INPUT"
                    if self.state == "waiting"
                    else "COMPARISON_CHECK_BLOCKED"
                )
            ):
                raise ValueError("Comparison checks have two heads but no attempt history")
        elif self.reason_code in {"COMPARISON_WAITING_INPUT", "COMPARISON_CHECK_BLOCKED"}:
            raise ValueError("Comparison reasons require a comparison subject")
        if is_prediction:
            self._coherent_prediction()
        elif self.reason_code in {
            "PREDICTION_EVALUATION_PENDING",
            "PREDICTION_EVIDENCE_MISSING",
            "PREDICTION_EVALUATION_ANOMALOUS",
        } or self.source_status in {"awaiting_evaluation", "missing", "anomalous", "evaluated"}:
            raise ValueError("Prediction evaluation states cannot be assigned to other tasks")
        if is_decision:
            self._coherent_decision()
        elif self.reason_code in {
            "DECISION_WAITING_INPUT",
            "DECISION_CHECK_BLOCKED",
            "DECISION_WINDOW_MISSED",
            "DECISION_WINDOW_OVERDUE",
            "DECISION_NEXT_COVERAGE_MISSING",
        } or self.source_status in {"waiting_input", "submitted", "no_trade"}:
            raise ValueError("Decision diagnostics cannot be assigned to another task")
        if self.instrument_id is None and self.kind != "backtest":
            raise ValueError("Research alerts require a canonical instrument")
        if (self.state == "closed") != (self.source_status == "cancelled"):
            raise ValueError("Only cancelled tasks may be marked closed")
        if not is_prediction and (self.state == "recovered") != (self.recovery is not None):
            raise ValueError("Recovery must match the current alert state")
        if self.recovery is not None and (
            self.recovery.occurred_at <= self.occurred_at
            or self.source_status != "succeeded"
            or (self.attempt is not None and self.recovery.attempt <= self.attempt)
        ):
            raise ValueError("Recovery must be an explicitly later successful attempt")
        return self

    def _coherent_decision(self):
        subject = self.decision_window
        assert subject is not None
        source, checked, planned = (
            self.source_status,
            subject.last_checked_at,
            subject.next_check_at,
        )
        active = source in {"waiting", "waiting_input", "blocked"}
        if (
            source not in {"waiting", "waiting_input", "blocked", "missed", "submitted", "no_trade"}
            or self.state not in {"active", "waiting"}
            or self.object_id != subject.account_id
            or self.attempt is not None
            or self.recovery is not None
            or active != (planned is not None)
            or (planned is not None and planned > subject.window_end)
            or (checked is not None and checked > self.occurred_at)
        ):
            raise ValueError(
                "Registered window diagnostics are not execution attempts or recoveries"
            )
        if source == "waiting":
            if checked is not None or planned != subject.window_start:
                raise ValueError("An unscanned window retains its original initial check plan")
        elif checked is None:
            raise ValueError("A persisted diagnostic needs its actual last check")
        if active and checked is not None and (planned is None or planned <= checked):
            raise ValueError("An active window has a later plan bounded by the original end")
        if self.reason_code == "DECISION_WINDOW_OVERDUE":
            if (
                not active
                or self.state != "active"
                or self.occurred_at != subject.window_end
                or (checked is not None and checked >= subject.window_end)
            ):
                raise ValueError(
                    "A derived overdue notice does not change the stored window status"
                )
        elif checked != self.occurred_at:
            raise ValueError("Window diagnostics retain their actual check as reference time")
        if source in {"waiting_input", "blocked"} and self.reason_code != "DECISION_WINDOW_OVERDUE":
            if (
                checked is None
                or checked >= subject.window_end
                or self.reason_code
                != (
                    "DECISION_WAITING_INPUT"
                    if self.state == "waiting"
                    else "DECISION_CHECK_BLOCKED"
                )
            ):
                raise ValueError(
                    "Normal prerequisite waiting and current integrity blocks remain separate"
                )
        elif source == "waiting" and self.reason_code != "DECISION_WINDOW_OVERDUE":
            raise ValueError("A normal future plan is not an alert")
        elif source == "missed":
            if (
                checked is None
                or checked < subject.window_start
                or self.state != "active"
                or self.reason_code != "DECISION_WINDOW_MISSED"
            ):
                raise ValueError(
                    "A historical missed result is not closed or recovered by another window"
                )
        elif source in {"submitted", "no_trade"}:
            if (
                checked is None
                or not subject.window_start <= checked < subject.window_end
                or not subject.successor_missing
                or self.state != "active"
                or self.reason_code != "DECISION_NEXT_COVERAGE_MISSING"
            ):
                raise ValueError("A successor coverage gap does not rewrite the preceding outcome")
        if subject.successor_missing and source not in {"missed", "submitted", "no_trade"}:
            raise ValueError("Only a finished window can have a successor coverage diagnostic")

    def _coherent_prediction(self):
        subject = self.prediction
        assert subject is not None
        evaluation, issue, recovery = subject.evaluation, subject.issue, subject.revision_recovery
        if (
            self.object_id != subject.release_id
            or self.attempt is not None
            or self.recovery is not None
            or subject.matures_at > self.occurred_at
        ):
            raise ValueError("Prediction notices are evaluations, not execution attempts")
        if evaluation is not None and (
            evaluation.evaluated_at > evaluation.recorded_at
            or ((evaluation.evaluated_at < subject.matures_at) != (evaluation.status == "pending"))
        ):
            raise ValueError("Evaluation time must match its actual maturity status")
        if (self.state == "recovered") != (recovery is not None):
            raise ValueError("Prediction recovery requires a later evaluation revision")
        if self.source_status == "awaiting_evaluation":
            if (
                self.state != "waiting"
                or self.reason_code != "PREDICTION_EVALUATION_PENDING"
                or issue is not None
                or recovery is not None
                or (
                    evaluation is not None
                    and (
                        evaluation.status != "pending" or evaluation.recorded_at > self.occurred_at
                    )
                )
            ):
                raise ValueError("Due but unevaluated is a derived wait, never a stored failure")
            return
        if evaluation is None or self.source_status != evaluation.status or issue is None:
            raise ValueError("Stored evaluation notices require an explicit issue reference")
        expected_reason = (
            "PREDICTION_EVIDENCE_MISSING"
            if issue.status == "missing"
            else "PREDICTION_EVALUATION_ANOMALOUS"
        )
        if self.reason_code != expected_reason or self.occurred_at != issue.recorded_at:
            raise ValueError("A prediction notice must retain its actual issue version and time")
        if self.state == "recovered":
            assert recovery is not None
            if (
                evaluation.status != "evaluated"
                or recovery.evaluation_id != evaluation.evaluation_id
                or recovery.version != evaluation.version
                or recovery.recorded_at != evaluation.recorded_at
                or recovery.evaluation_id == issue.evaluation_id
                or recovery.version <= issue.version
                or recovery.recorded_at < issue.recorded_at
            ):
                raise ValueError(
                    "Ordinal evaluation revisions can recover at equal real timestamps"
                )
        elif (
            evaluation.status not in {"missing", "anomalous"}
            or self.state != ("waiting" if evaluation.status == "missing" else "active")
            or issue.evaluation_id != evaluation.evaluation_id
            or issue.version != evaluation.version
            or issue.recorded_at != evaluation.recorded_at
            or issue.status != evaluation.status
        ):
            raise ValueError("Current missing/anomalous notices must reference that exact version")


class Counts(PublicModel):
    active: Annotated[StrictInt, Field(ge=0)]
    recovered: Annotated[StrictInt, Field(ge=0)]
    closed: Annotated[StrictInt, Field(ge=0)]
    waiting: Annotated[StrictInt, Field(ge=0)] = 0


AttentionCount = Annotated[StrictInt, Field(ge=0, le=9007199254740991)]
AttentionReason = Literal[
    "SOURCE_ACTIVE",
    "SOURCE_WAITING",
    "SOURCE_TERMINAL",
    "HISTORICAL_MISSED",
    "CURRENT_WINDOW_ACTIVE",
    "CURRENT_WINDOW_WAITING",
    "CURRENT_WINDOW_OVERDUE",
    "CURRENT_SUCCESSOR_GAP",
    "ACCOUNT_INACTIVE",
    "OLD_RESUME_EPOCH",
    "SUCCESSOR_REGISTERED",
    "HISTORICAL_WINDOW",
]


class AttentionModel(PublicModel):
    @field_validator("*", mode="after")
    @classmethod
    def utc_clocks(cls, value):
        if isinstance(value, datetime) and value.utcoffset() != timedelta(0):
            raise ValueError("Attention clocks must be UTC")
        return value


class AttentionWindow(AttentionModel):
    window_id: Identifier
    resume_fact_id: Identifier
    created_at: AwareDatetime
    decision_close: AwareDatetime
    window_start: AwareDatetime
    window_end: AwareDatetime
    status: Literal[
        "waiting", "waiting_input", "blocked", "submitted", "no_trade", "missed", "superseded"
    ]
    next_check_at: AwareDatetime | None

    @model_validator(mode="after")
    def registered_opportunity(self):
        if not self.created_at < self.decision_close <= self.window_start < self.window_end:
            raise ValueError("A referenced window preserves its original opportunity")
        active = self.status in {"waiting", "waiting_input", "blocked"}
        if active != (self.next_check_at is not None) or (
            self.next_check_at is not None and self.next_check_at > self.window_end
        ):
            raise ValueError("Only an active window has a bounded recheck plan")
        return self


class DecisionAttentionEvidence(AttentionModel):
    account_id: RunId
    account_revision: AttentionCount
    head_fact_id: Identifier | None
    head_state_hash: Identifier
    control_fact_id: Identifier | None
    control_processed_at: AwareDatetime | None
    desired_state: Literal["running", "paused", "stopped"]
    archived: StrictBool
    current_resume_fact_id: Identifier | None
    original_window_id: Identifier
    original_resume_fact_id: Identifier
    frontier: AttentionWindow | None
    successor: AttentionWindow | None
    context_fingerprint: Identifier

    @model_validator(mode="after")
    def current_references(self):
        if (
            (self.account_revision == 0) != (self.head_fact_id is None)
            or (self.control_fact_id is None) != (self.control_processed_at is None)
            or self.account_revision == 0
            or self.control_fact_id is None
            or self.current_resume_fact_id is None
            or self.frontier is None
            or self.frontier.resume_fact_id != self.current_resume_fact_id
            or (
                self.successor is not None
                and (
                    self.successor.resume_fact_id != self.original_resume_fact_id
                    or self.successor.window_id == self.original_window_id
                    or self.successor.status == "superseded"
                )
            )
        ):
            raise ValueError("Current control and registered references must be coherent")
        return self


class AttentionItem(AttentionModel):
    alert_id: Identifier
    state: Literal["active", "waiting"] | None
    historical_missed: StrictBool
    reason_code: AttentionReason
    evidence: DecisionAttentionEvidence | None

    @model_validator(mode="after")
    def category(self):
        if (
            (
                self.reason_code
                in {
                    "SOURCE_ACTIVE",
                    "CURRENT_WINDOW_ACTIVE",
                    "CURRENT_WINDOW_OVERDUE",
                    "CURRENT_SUCCESSOR_GAP",
                }
                and self.state != "active"
            )
            or (
                self.reason_code in {"SOURCE_WAITING", "CURRENT_WINDOW_WAITING"}
                and self.state != "waiting"
            )
            or (
                self.reason_code
                in {
                    "SOURCE_TERMINAL",
                    "HISTORICAL_MISSED",
                    "ACCOUNT_INACTIVE",
                    "OLD_RESUME_EPOCH",
                    "SUCCESSOR_REGISTERED",
                    "HISTORICAL_WINDOW",
                }
                and self.state is not None
            )
            or (
                (self.reason_code.startswith("SOURCE_") or self.reason_code == "HISTORICAL_MISSED")
                != (self.evidence is None)
            )
            or (self.reason_code == "HISTORICAL_MISSED" and not self.historical_missed)
        ):
            raise ValueError("Attention categories are independent of source outcome")
        return self


class AttentionCounts(AttentionModel):
    active: AttentionCount
    waiting: AttentionCount
    historical_missed: AttentionCount


class AlertAttention(AttentionModel):
    contract: Literal["platform-alert-attention/v1"]
    counts: AttentionCounts
    items: Annotated[list[AttentionItem], Field(max_length=20)]


class AlertPage(PublicModel):
    scope: Scope
    checked_at: AwareDatetime
    coverage: tuple[
        Literal["market_research"],
        Literal["registered_observation"],
        Literal["backtest"],
        Literal["order_confirmation"],
        Literal["corporate_action"],
        Literal["account_valuation"],
        Literal["account_comparison"],
        Literal["prediction_maturity"],
        Literal["decision_window"],
    ]
    counts: Counts
    attention: AlertAttention
    filtered_count: Annotated[StrictInt, Field(ge=0)]
    items: Annotated[list[AlertItem], Field(max_length=20)]
    next_cursor: Annotated[str, Field(max_length=2048)] | None
