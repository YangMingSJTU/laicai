"""Closed host observations, not PG facts, user attribution or download-delivery proof.

Every journal file is canonical UTF-8 JSON without a newline, at most64KiB.
Complete file/identity/close admission belongs to host_journal_files. Hashes are
integrity references, not signatures or authority to retry a business operation.
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, ClassVar, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_serializer,
    model_validator,
)

MAX_FILE_BYTES = 65_536
MAX_CANDIDATE_BYTES = 16 * 1024 * 1024
MAX_PAGE_BYTES = 1_048_576
MAX_OCCURRENCES = 1000
MAX_ENTRIES = 2001
PAGE_LIMIT = 20
MAX_SOURCE_REFS = 16
MAX_SAFE = 2**53 - 1
COVERAGE = "managed_configuration_backup_restore_exports"
DOMAIN_EXPORT_ACTIONS = frozenset(
    {"prediction.prepare_export", "account.prepare_export", "comparison.prepare_export"}
)
WORKER_CONTROL_ACTIONS = frozenset({"worker.control.prepare", "worker.control.stop"})
_ID = re.compile(r"[0-9a-f]{32}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
_CLOCK = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z"
)


class HostJournalRejected(ValueError):
    def __init__(self):
        self.code = "HOST_JOURNAL_INVALID"
        super().__init__(self.code)


def require(value):
    if not value:
        raise HostJournalRejected()


def utc_clock(value):
    try:
        if type(value) is str:
            require(_CLOCK.fullmatch(value) is not None)
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(type(value) is datetime and value.utcoffset() == timedelta(0))
        return value.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        raise HostJournalRejected() from None


def utc_text(value):
    return utc_clock(value).isoformat(timespec="microseconds")


def _true(value):
    require(value is True)
    return value


def _false(value):
    require(value is False)
    return value


Identity = Annotated[
    str, Field(strict=True, min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")
]
Hash = Annotated[str, Field(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
UUID = Annotated[
    str,
    Field(
        strict=True,
        min_length=36,
        max_length=36,
        pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$",
    ),
]
Revision = Annotated[
    str, Field(strict=True, min_length=6, max_length=85, pattern=r"^[0-9]{4}_[a-z][a-z0-9_]{0,80}$")
]
Clock = Annotated[datetime, BeforeValidator(utc_clock)]
ByteCount = Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
TrueFlag = Annotated[Literal[True], BeforeValidator(_true)]
FalseFlag = Annotated[Literal[False], BeforeValidator(_false)]
Action = Literal[
    "config.observed_effective",
    "backup.create",
    "backup.inspect",
    "backup.restore",
    "backup.schedule.plan",
    "backup.schedule.install",
    "backup.schedule.remove",
    "backup.schedule.run",
    "report.prepare_export",
    "prediction.prepare_export",
    "account.prepare_export",
    "comparison.prepare_export",
    "review_candidate.write",
    "worker.control.prepare",
    "worker.control.stop",
]
Outcome = Literal[
    "observed_effective",
    "created",
    "archive_verified",
    "restored_verified",
    "planned",
    "installed",
    "removed",
    "prepared",
    "candidate_only",
    "control_prepared",
    "stop_verified",
    "not_due",
    "disabled",
    "rejected",
    "unconfirmed",
]
Reason = Literal[
    "SOURCE_RESULT_OBSERVED",
    "SOURCE_REJECTED",
    "SOURCE_OUTCOME_UNCONFIRMED",
    "SOURCE_DISABLED",
    "SOURCE_NOT_DUE",
]


def _encoded(value):
    try:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise HostJournalRejected() from None


class _Closed(BaseModel):
    _limit: ClassVar[int] = MAX_FILE_BYTES
    model_config = ConfigDict(
        strict=True,
        frozen=True,
        extra="forbid",
        revalidate_instances="always",
        validate_default=True,
        hide_input_in_errors=True,
    )

    @model_validator(mode="before")
    @classmethod
    def original_attributes(cls, value):
        if isinstance(value, BaseModel):
            require(type(value) is cls and value.__pydantic_private__ is None)
            require(set(value.__dict__) == set(cls.model_fields))
            return {**value.__dict__, **(value.__pydantic_extra__ or {})}
        return value

    @field_serializer("*", when_used="json", check_fields=False)
    def clocks(self, value):
        return utc_text(value) if type(value) is datetime else value

    @model_validator(mode="after")
    def bounded(self):
        require(len(_encoded(self.model_dump(mode="json"))) <= self._limit)
        return self


class RootDescriptor(_Closed):
    contract: Literal["host-journal-root/v1"]
    root_id: Identity
    created_at: Clock


class Actor(_Closed):
    kind: Literal["authenticated_single_user", "unauthenticated_request", "local_program"]
    channel: Literal["http", "cli", "startup"]

    @model_validator(mode="after")
    def actual_channel(self):
        require((self.kind == "local_program") == (self.channel != "http"))
        return self


class Context(_Closed):
    api_instance_id: UUID | None
    schema_revision: Revision | None
    source_fingerprint: Hash | None
    access_policy_fingerprint: Hash | None


class AttemptObject(_Closed):
    kind: Literal["operation_attempt"]
    id: Identity


class ApiObject(_Closed):
    kind: Literal["api_instance"]
    id: UUID


class ArchiveObject(_Closed):
    kind: Literal["backup_archive"]
    id: Identity
    root_id: Identity | None


class RestoreObject(_Closed):
    kind: Literal["restore"]
    id: Identity
    backup_id: Identity
    root_id: Identity


class PlanObject(_Closed):
    kind: Literal["backup_plan"]
    id: Identity


class ScheduleRunObject(_Closed):
    kind: Literal["backup_schedule_run"]
    id: Identity
    plan_id: Identity


class ReportObject(_Closed):
    kind: Literal["backtest_report"]
    id: Hash
    release_id: UUID
    run_id: UUID


class CandidateObject(_Closed):
    kind: Literal["private_review_candidate"]
    id: Hash


class WorkerControlObject(_Closed):
    kind: Literal["worker_control_launch"]
    id: Identity


class PredictionEvaluationRef(_Closed):
    id: Hash
    version: Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]


class PredictionExportObject(_Closed):
    kind: Literal["prediction_export"]
    id: Hash
    release_id: UUID
    config_hash: Hash
    data_mode: Literal["real", "fixture"]
    prediction_kind: Literal["formal", "backfill"]
    context_sha256: Hash
    as_of: Clock
    evaluation: PredictionEvaluationRef | None


class AccountLedgerObject(_Closed):
    kind: Literal["account_ledger"]
    id: Hash
    account_id: UUID
    release_id: UUID
    revision: Annotated[StrictInt, Field(ge=0, le=MAX_SAFE)]
    state_hash: Hash
    binding_hash: Hash
    data_mode: Literal["fixture"]


class ComparisonReportObject(_Closed):
    kind: Literal["comparison_report"]
    id: Hash
    pair_id: Hash
    data_mode: Literal["real", "fixture"]
    start_at: Clock
    end_at: Clock
    known_at: Clock
    published_at: Clock

    @model_validator(mode="after")
    def selected_range(self):
        require(self.start_at <= self.end_at)
        return self


BusinessObject = Annotated[
    ApiObject
    | ArchiveObject
    | RestoreObject
    | PlanObject
    | ScheduleRunObject
    | ReportObject
    | PredictionExportObject
    | AccountLedgerObject
    | ComparisonReportObject
    | CandidateObject
    | WorkerControlObject,
    Field(discriminator="kind"),
]
ReferenceKind = Literal[
    "configuration_summary",
    "archive_manifest",
    "restore_receipt",
    "schedule_safe_projection",
    "schedule_install_receipt",
    "schedule_remove_receipt",
    "schedule_run_started",
    "schedule_run_result",
    "backtest_report",
    "review_candidate_receipt",
]


class VersionRef(_Closed):
    kind: ReferenceKind
    id: Annotated[str, Field(strict=True, min_length=32, max_length=64)]
    sha256: Hash

    @model_validator(mode="after")
    def typed_identifier(self):
        pattern = (
            _UUID
            if self.kind == "configuration_summary"
            else _HASH
            if self.kind in {"backtest_report", "review_candidate_receipt"}
            else _ID
        )
        require(pattern.fullmatch(self.id) is not None)
        require(self.kind != "backtest_report" or self.id == self.sha256)
        return self


class SourceRef(_Closed):
    kind: Literal[
        "archive_manifest",
        "restore_receipt",
        "schedule_install_receipt",
        "schedule_remove_receipt",
        "schedule_run_started",
        "schedule_run_result",
    ]
    id: Identity
    sha256: Hash
    bytes: ByteCount


class CandidateReceiptSourceRef(_Closed):
    kind: Literal["review_candidate_receipt"]
    id: Hash
    sha256: Hash
    bytes: Annotated[StrictInt, Field(ge=1, le=MAX_FILE_BYTES)]


SourceReference = Annotated[SourceRef | CandidateReceiptSourceRef, Field(discriminator="kind")]


class ConfigurationSummary(_Closed):
    market_collection_enabled: StrictBool
    fund_distributions_enabled: StrictBool
    fund_profiles_enabled: StrictBool
    fund_cash_sources_enabled: StrictBool
    stock_profiles_enabled: StrictBool
    stock_daily_display_enabled: StrictBool
    stock_cash_evidence_enabled: StrictBool
    stock_share_evidence_enabled: StrictBool
    incident_monitor_enabled: StrictBool
    auth_enabled: StrictBool
    database_configured: StrictBool
    static_serving_configured: StrictBool
    backup_schedule_configured: StrictBool
    db_connect_timeout: Annotated[StrictInt, Field(ge=1, le=10)]


class ConfigurationDetails(_Closed):
    kind: Literal["configuration_effective"]
    summary: ConfigurationSummary


class ConfigurationSummaryV2(ConfigurationSummary):
    intraday_monitor_enabled: StrictBool
    intraday_source_fingerprint: Hash | None


class ConfigurationDetailsV2(_Closed):
    kind: Literal["configuration_effective_v2"]
    summary: ConfigurationSummaryV2


class BackupCreatedDetails(_Closed):
    kind: Literal["backup_created"]
    archive_verification: Literal["toc_only"]
    retention: Literal["confirmed", "unconfirmed"]
    removed_count: Annotated[StrictInt, Field(ge=0, le=2000)] | None

    @model_validator(mode="after")
    def separate_retention(self):
        require((self.retention == "confirmed") == (self.removed_count is not None))
        return self


class BackupInspectedDetails(_Closed):
    """Original package quality; inspect does not perform a new TOC/native run."""

    kind: Literal["backup_inspected"]
    archive_verification: Literal["toc_only"]


class RestoreVerification(_Closed):
    verified: TrueFlag
    table_count: Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
    protection_count: Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
    sequence_count: Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
    logical_sha256: Hash

    @model_validator(mode="before")
    @classmethod
    def actual_bool(cls, value):
        if type(value) is dict:
            require(value.get("verified") is True)
        return value


class RestoreDetails(_Closed):
    kind: Literal["restore_verified"]
    target_retained: TrueFlag
    services_started: FalseFlag
    verification: RestoreVerification

    @model_validator(mode="before")
    @classmethod
    def actual_bools(cls, value):
        if type(value) is dict:
            require(value.get("target_retained") is True and value.get("services_started") is False)
        return value


class SafePlanProjection(_Closed):
    plan_id: Identity
    backup_root_id: Identity
    schema_revision: Revision
    workspace_fingerprint: Hash
    configured_target_fingerprint: Hash


class PlanDetails(_Closed):
    kind: Literal["schedule_planned"]
    safe_projection: SafePlanProjection


class ReportPreparedDetails(_Closed):
    kind: Literal["report_prepared"]
    format: Literal["json", "csv"]
    bytes: ByteCount
    sha256: Hash


class CandidateFileMeta(_Closed):
    sha256: Hash
    bytes: Annotated[StrictInt, Field(ge=1, le=MAX_CANDIDATE_BYTES)]


class CandidateFiles(_Closed):
    candidate: CandidateFileMeta
    review: CandidateFileMeta
    receipt: CandidateFileMeta

    @model_validator(mode="after")
    def bounded_original_files(self):
        require(self.receipt.bytes <= MAX_FILE_BYTES)
        require(
            self.candidate.bytes + self.review.bytes + self.receipt.bytes <= MAX_CANDIDATE_BYTES
        )
        return self


class CandidateWriteDetails(_Closed):
    kind: Literal["review_candidate_written"]
    scope: Literal["private_engineering_review_only"]
    financial_use: Literal["not_approved_by_packet"]
    derived_business_export: Literal["not_granted_by_packet"]
    read_clock_origin: Literal["caller_supplied_reader_result"]
    read_started_at: Clock
    read_completed_at: Clock
    write_started_at: Clock
    files_verified_at: Clock
    files: CandidateFiles

    @model_validator(mode="after")
    def original_source_clocks(self):
        # This last clock precedes receipt publication, not final writer exit.
        require(
            self.read_started_at
            <= self.read_completed_at
            <= self.write_started_at
            <= self.files_verified_at
        )
        return self


class ScheduleRunArchive(_Closed):
    id: Identity
    completed_at: Clock
    verification: Literal["toc_only"]


class ScheduleRunDetails(_Closed):
    kind: Literal["schedule_run_observed"]
    status: Literal["created", "not_due", "rejected", "unconfirmed"]
    started_at: Clock
    finished_at: Clock
    archive: ScheduleRunArchive | None

    @model_validator(mode="after")
    def original_run_clocks_and_archive(self):
        require(self.started_at <= self.finished_at)
        if self.archive is not None:
            require(self.status in {"created", "unconfirmed"})
            require(self.started_at <= self.archive.completed_at <= self.finished_at)
        if self.status == "created":
            require(self.archive is not None)
        return self


class WorkerPreparedDetails(_Closed):
    kind: Literal["worker_control_prepared"]
    research_only: StrictBool


class WorkerStoppedDetails(_Closed):
    kind: Literal["worker_control_stopped"]
    worker_exit_code: Annotated[StrictInt, Field(ge=0, le=0)]
    launcher_exit_code: Annotated[StrictInt, Field(ge=0, le=0)]


Details = Annotated[
    ConfigurationDetails
    | ConfigurationDetailsV2
    | BackupCreatedDetails
    | BackupInspectedDetails
    | RestoreDetails
    | PlanDetails
    | ReportPreparedDetails
    | ScheduleRunDetails
    | CandidateWriteDetails
    | WorkerPreparedDetails
    | WorkerStoppedDetails,
    Field(discriminator="kind"),
]
_OUTCOMES = {
    "config.observed_effective": {"observed_effective"},
    "backup.create": {"created", "not_due", "disabled"},
    "backup.inspect": {"archive_verified", "disabled"},
    "backup.restore": {"restored_verified", "disabled"},
    "backup.schedule.plan": {"planned", "disabled"},
    "backup.schedule.install": {"installed"},
    "backup.schedule.remove": {"removed"},
    "backup.schedule.run": {"created", "not_due", "rejected", "unconfirmed"},
    "report.prepare_export": {"prepared"},
    "prediction.prepare_export": {"prepared"},
    "account.prepare_export": {"prepared"},
    "comparison.prepare_export": {"prepared"},
    "review_candidate.write": {"candidate_only"},
    "worker.control.prepare": {"control_prepared"},
    "worker.control.stop": {"stop_verified"},
}
_OBJECTS = {
    "config.observed_effective": "api_instance",
    "backup.create": "backup_archive",
    "backup.inspect": "backup_archive",
    "backup.restore": "restore",
    "backup.schedule.plan": "backup_plan",
    "backup.schedule.install": "backup_plan",
    "backup.schedule.remove": "backup_plan",
    "backup.schedule.run": "backup_schedule_run",
    "report.prepare_export": "backtest_report",
    "prediction.prepare_export": "prediction_export",
    "account.prepare_export": "account_ledger",
    "comparison.prepare_export": "comparison_report",
    "review_candidate.write": "private_review_candidate",
    "worker.control.prepare": "worker_control_launch",
    "worker.control.stop": "worker_control_launch",
}
_REFS = {
    "config.observed_effective": {"configuration_summary"},
    "backup.create": {"archive_manifest"},
    "backup.inspect": {"archive_manifest"},
    "backup.restore": {"restore_receipt"},
    "backup.schedule.plan": {"schedule_safe_projection"},
    "backup.schedule.install": {"schedule_safe_projection", "schedule_install_receipt"},
    "backup.schedule.remove": {
        "schedule_safe_projection",
        "schedule_install_receipt",
        "schedule_remove_receipt",
    },
    "backup.schedule.run": {"schedule_run_started", "schedule_run_result"},
    "report.prepare_export": {"backtest_report"},
    "prediction.prepare_export": set(),
    "account.prepare_export": set(),
    "comparison.prepare_export": set(),
    "review_candidate.write": {"review_candidate_receipt"},
    "worker.control.prepare": set(),
    "worker.control.stop": set(),
}
_DETAILS = {
    "observed_effective": (ConfigurationDetails, ConfigurationDetailsV2),
    "created": BackupCreatedDetails,
    "archive_verified": BackupInspectedDetails,
    "restored_verified": RestoreDetails,
    "planned": PlanDetails,
    "prepared": ReportPreparedDetails,
    "candidate_only": CandidateWriteDetails,
    "control_prepared": WorkerPreparedDetails,
    "stop_verified": WorkerStoppedDetails,
}
_AFTER_REFS = _REFS | {
    "backup.schedule.install": {"schedule_install_receipt"},
    "backup.schedule.remove": {"schedule_remove_receipt"},
    "backup.schedule.run": {"schedule_run_result"},
}
_NON_SUCCESS = {"rejected", "unconfirmed", "disabled", "not_due"}


class Started(_Closed):
    contract: Literal["host-journal-started/v1"]
    root_id: Identity
    occurrence_id: Identity
    action: Action
    actor: Actor
    object: AttemptObject
    before_version: VersionRef | None
    context: Context
    occurred_at: Clock
    recorded_at: Clock

    @model_validator(mode="after")
    def attempt_only(self):
        require(self.object.id == self.occurrence_id)
        channel = (
            "startup"
            if self.action == "config.observed_effective"
            else "http"
            if self.action == "report.prepare_export" or self.action in DOMAIN_EXPORT_ACTIONS
            else "cli"
        )
        require(self.actor.channel == channel)
        if (
            self.action
            in {"backup.schedule.run", "review_candidate.write"} | WORKER_CONTROL_ACTIONS
        ):
            require(self.before_version is None)
        if self.before_version is not None:
            require(self.before_version.kind in _REFS[self.action])
        return self


class Finished(_Closed):
    contract: Literal["host-journal-finished/v1"]
    root_id: Identity
    occurrence_id: Identity
    started_sha256: Hash
    object: BusinessObject | None
    after_version: VersionRef | None
    outcome: Outcome
    reason: Reason
    source_refs: Annotated[list[SourceReference], Field(max_length=MAX_SOURCE_REFS)]
    details: Details | None
    occurred_at: Clock
    recorded_at: Clock

    @model_validator(mode="after")
    def observed_result(self):
        reasons = {
            "rejected": "SOURCE_REJECTED",
            "unconfirmed": "SOURCE_OUTCOME_UNCONFIRMED",
            "disabled": "SOURCE_DISABLED",
            "not_due": "SOURCE_NOT_DUE",
        }
        require(self.reason == reasons.get(self.outcome, "SOURCE_RESULT_OBSERVED"))
        require(len({(item.kind, item.id) for item in self.source_refs}) == len(self.source_refs))
        if type(self.object) is ScheduleRunObject:
            require(type(self.details) is ScheduleRunDetails)
            require(self.details.status == self.outcome)
        else:
            detail_class = _DETAILS.get(self.outcome)
            require(
                type(self.details) in detail_class
                if isinstance(detail_class, tuple)
                else type(self.details) is detail_class
                if detail_class
                else self.details is None
            )
        if self.outcome not in _NON_SUCCESS:
            require(self.object is not None)
        return self


def _json_value(value):
    if isinstance(value, _Closed):
        return _json_value(type(value).model_validate(value).model_dump(mode="json"))
    if type(value) is datetime:
        return utc_text(value)
    if value is None or type(value) in (str, bool):
        return value
    if type(value) is int and -MAX_SAFE <= value <= MAX_SAFE:
        return value
    if type(value) in (list, tuple):
        return [_json_value(item) for item in value]
    if type(value) is dict and all(type(key) is str for key in value):
        return {key: _json_value(item) for key, item in value.items()}
    raise HostJournalRejected()


def canonical(value):
    try:
        return _encoded(_json_value(value))
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise HostJournalRejected() from None


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def decode(raw, model):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result)
            result[key] = value
        return result

    def invalid(_value):
        raise HostJournalRejected()

    try:
        require(isinstance(model, type) and issubclass(model, _Closed))
        require(type(raw) is bytes and 0 < len(raw) <= model._limit)
        value = model.model_validate(
            json.loads(
                raw.decode("utf-8", errors="strict"),
                object_pairs_hook=unique,
                parse_float=invalid,
                parse_constant=invalid,
            )
        )
        require(raw == canonical(value))
        return value
    except Exception:
        raise HostJournalRejected() from None


def admit_pair(started, finished, *, started_sha256=None):
    started, finished = Started.model_validate(started), Finished.model_validate(finished)
    actual_sha = digest(started)
    require(
        started_sha256 is None or (type(started_sha256) is str and started_sha256 == actual_sha)
    )
    require(finished.root_id == started.root_id and finished.occurrence_id == started.occurrence_id)
    require(finished.started_sha256 == actual_sha)
    require(finished.outcome in _OUTCOMES[started.action] | {"rejected", "unconfirmed"})
    if started.action in DOMAIN_EXPORT_ACTIONS:
        require(finished.after_version is None and finished.source_refs == [])
    if started.action in WORKER_CONTROL_ACTIONS:
        require(started.before_version is None)
        require(finished.after_version is None and finished.source_refs == [])
        if finished.object is None:
            require(finished.outcome == "unconfirmed" and finished.details is None)
        else:
            require(type(finished.object) is WorkerControlObject)
            require(finished.outcome in _OUTCOMES[started.action])
    if started.action == "review_candidate.write":
        require(started.before_version is None)
        if finished.object is None:
            require(finished.outcome == "unconfirmed" and finished.details is None)
            require(finished.after_version is None and finished.source_refs == [])
        else:
            require(type(finished.object) is CandidateObject)
            require(type(finished.details) is CandidateWriteDetails)
            require(finished.outcome == "candidate_only")
            require(len(finished.source_refs) == 1)
            reference = finished.source_refs[0]
            require(type(reference) is CandidateReceiptSourceRef)
            require(reference.id == finished.object.id == finished.details.files.candidate.sha256)
            require(reference.sha256 == finished.details.files.receipt.sha256)
            require(reference.bytes == finished.details.files.receipt.bytes)
            require(finished.after_version is not None)
            require(
                finished.after_version.model_dump()
                == {"kind": reference.kind, "id": reference.id, "sha256": reference.sha256}
            )
    if started.action == "backup.schedule.run":
        if finished.object is None:
            require(finished.outcome == "unconfirmed" and finished.details is None)
            require(finished.after_version is None and finished.source_refs == [])
        else:
            require(type(finished.object) is ScheduleRunObject)
            require(type(finished.details) is ScheduleRunDetails)
            require(finished.details.status == finished.outcome)
            require(
                [item.kind for item in finished.source_refs]
                == ["schedule_run_started", "schedule_run_result"]
            )
            require(all(item.bytes <= MAX_FILE_BYTES for item in finished.source_refs))
            result = finished.source_refs[1]
            require(finished.after_version is not None)
            require(
                finished.after_version.model_dump()
                == {"kind": result.kind, "id": result.id, "sha256": result.sha256}
            )
    if finished.object is not None:
        require(finished.object.kind == _OBJECTS[started.action])
    for item in finished.source_refs:
        require(item.kind in _REFS[started.action])
        require(finished.object is not None and item.id == finished.object.id)
    if finished.after_version is not None:
        version = finished.after_version
        require(version.kind in _AFTER_REFS[started.action] and finished.object is not None)
        require(version.id == finished.object.id)
        if version.kind == "configuration_summary":
            require(type(finished.details) in (ConfigurationDetails, ConfigurationDetailsV2))
            require(version.sha256 == digest(finished.details.summary))
        elif version.kind == "schedule_safe_projection":
            require(type(finished.details) is PlanDetails)
            require(version.sha256 == digest(finished.details.safe_projection))
        elif version.kind != "backtest_report":
            require(
                any(
                    item.kind == version.kind
                    and item.id == version.id
                    and item.sha256 == version.sha256
                    for item in finished.source_refs
                )
            )
    if type(finished.details) is PlanDetails:
        require(finished.object.id == finished.details.safe_projection.plan_id)
    if started.action == "config.observed_effective" and finished.outcome == "observed_effective":
        require(started.context.api_instance_id is not None)
        require(finished.object.id == started.context.api_instance_id)


class Record(_Closed):
    contract: Literal["host-journal-record/v1"]
    id: Hash
    started: Started
    finished: Finished | None
    journal_status: Literal["recorded", "unconfirmed"]

    @model_validator(mode="after")
    def exact_pair(self):
        require((self.finished is None) == (self.journal_status == "unconfirmed"))
        if self.finished is not None:
            admit_pair(self.started, self.finished)
        require(
            self.id
            == digest(
                {key: value for key, value in self.model_dump(mode="json").items() if key != "id"}
            )
        )
        return self


def make_record(started, finished=None, *, started_sha256=None):
    started = Started.model_validate(started)
    require(started_sha256 is None or started_sha256 == digest(started))
    if finished is not None:
        finished = Finished.model_validate(finished)
        admit_pair(started, finished, started_sha256=started_sha256)
    value = {
        "contract": "host-journal-record/v1",
        "started": started.model_dump(mode="json"),
        "finished": finished.model_dump(mode="json") if finished is not None else None,
        "journal_status": "recorded" if finished is not None else "unconfirmed",
    }
    return Record.model_validate({"id": digest(value), **value})


class Registration(_Closed):
    occurrence_id: Identity | None
    status: Literal["recorded", "unconfirmed", "disabled"]

    @model_validator(mode="after")
    def separate_from_business(self):
        require(self.status != "recorded" or self.occurrence_id is not None)
        require(self.status != "disabled" or self.occurrence_id is None)
        return self


class Page(_Closed):
    _limit: ClassVar[int] = MAX_PAGE_BYTES
    contract: Literal["host-journal/v1"]
    state: Literal["disabled", "available", "unconfirmed"]
    scope: Literal["host"]
    checked_at: Clock
    root_id: Identity | None
    member_count: Annotated[StrictInt, Field(ge=0, le=MAX_OCCURRENCES)] | None
    member_hash: Hash | None
    items: Annotated[list[Record], Field(max_length=PAGE_LIMIT)]
    reason_code: (
        Literal["HOST_JOURNAL_DISABLED", "HOST_JOURNAL_UNCONFIRMED", "HOST_JOURNAL_CAPACITY"] | None
    )
    coverage: Literal["managed_configuration_backup_restore_exports"]
    verification: Literal["full_bounded_root", "not_read"]

    @model_validator(mode="after")
    def full_or_unavailable(self):
        if self.state == "available":
            require(
                self.root_id is not None
                and self.member_count is not None
                and self.member_hash is not None
            )
            require(self.reason_code is None and self.verification == "full_bounded_root")
            require(len(self.items) == min(self.member_count, PAGE_LIMIT))
            require(all(item.started.root_id == self.root_id for item in self.items))
            keys = [(item.started.occurred_at, item.started.occurrence_id) for item in self.items]
            require(len(set(item.started.occurrence_id for item in self.items)) == len(self.items))
            require(keys == sorted(keys, reverse=True))
        else:
            require(self.member_count is self.member_hash is None and self.items == [])
            require(self.verification == "not_read")
            if self.state == "disabled":
                require(self.root_id is None and self.reason_code == "HOST_JOURNAL_DISABLED")
            else:
                require(self.reason_code in {"HOST_JOURNAL_UNCONFIRMED", "HOST_JOURNAL_CAPACITY"})
        return self


def make_page(root, records, *, checked_at):
    root = RootDescriptor.model_validate(root)
    require(type(records) in (list, tuple) and len(records) <= MAX_OCCURRENCES)
    values = [Record.model_validate(item) for item in records]
    require(all(item.started.root_id == root.root_id for item in values))
    require(len({item.started.occurrence_id for item in values}) == len(values))
    members = [
        {"occurrence_id": item.started.occurrence_id, "id": item.id}
        for item in sorted(values, key=lambda item: item.started.occurrence_id)
    ]
    values.sort(
        key=lambda item: (item.started.occurred_at, item.started.occurrence_id), reverse=True
    )
    return Page(
        contract="host-journal/v1",
        state="available",
        scope="host",
        checked_at=checked_at,
        root_id=root.root_id,
        member_count=len(values),
        member_hash=digest(
            {"contract": "host-journal-members/v1", "root": root, "members": members}
        ),
        items=values[:PAGE_LIMIT],
        reason_code=None,
        coverage=COVERAGE,
        verification="full_bounded_root",
    )
