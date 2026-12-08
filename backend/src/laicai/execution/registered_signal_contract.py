"""Read one published registered decision and freeze its complete consumption proof.

Research intent is checked when a fact is published, not when an independently
running account consumes it. No task, instance, clock, or approval is mutated here.
Replay validates the frozen copy without consulting mutable research job rows.
"""

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Context, Decimal, DecimalException, localcontext
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from laicai.execution import subjects
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.pipeline import digest, utc_string
from laicai.research.strategies import observation_contract, registry
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

JOB_TYPE = "registered_strategy_observation/v1"
FROZEN_CONTRACT = "registered-signal/v1"
REQUEST_FIELDS = frozenset(
    (
        "job_type",
        "release_id",
        "strategy_version_id",
        "config_hash",
        "code_hash",
        "instance_revision",
        "instrument_id",
        "data_mode",
        "snapshot_id",
        "source_observation_id",
        "calendar_snapshot_id",
        "calendar_id",
        "calendar_evidence_hash",
        "source_id",
        "source_evidence_hash",
        "decision_date",
        "session_close",
        "window_start",
        "window_end",
        "kind",
        "request_key",
    )
)
REF_FIELDS = frozenset(
    (
        "snapshot_id",
        "source_observation_id",
        "calendar_snapshot_id",
        "calendar_id",
        "calendar_evidence_hash",
        "cutoff",
        "sample_count",
        "bar_ids",
        "sources",
    )
)
FROZEN_FIELDS = frozenset(
    (
        "contract",
        "id",
        "run_id",
        "attempt",
        "instance_revision",
        "release_id",
        "strategy_version_id",
        "snapshot_id",
        "source_observation_id",
        "decision_date",
        "kind",
        "data_mode",
        "status",
        "direction",
        "target_weight",
        "cash_weight",
        "reason_code",
        "explanation",
        "metrics",
        "limitations",
        "input_refs",
        "input_hash",
        "config_hash",
        "code_hash",
        "contract_hash",
        "generated_at",
        "recorded_at",
        "valid_until",
        "release_published_at",
        "account_created_at",
        "resumed_at",
        "source_observed_at",
        "source_input_hash",
        "decision_close_at",
        "timezone",
        "publication",
        "result_hash",
    )
)
PUBLICATION_FIELDS = frozenset(
    (
        "request",
        "request_hash",
        "idempotency_key",
        "status",
        "reason_code",
        "created_at",
        "updated_at",
        "window_start",
        "window_end",
        "snapshot_id",
        "receipt",
    )
)
RECEIPT_FIELDS = frozenset(
    (
        "number",
        "token",
        "queue_job_id",
        "queued_at",
        "started_at",
        "finished_at",
        "status",
        "reason_code",
    )
)


class SignalContractRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class RegisteredSignal:
    fact: StrategyObservation
    snapshot: DataSnapshot
    source: Observation
    calendar: CalendarSnapshot
    bars: tuple[BarRevision, ...]
    provenance: dict

    @property
    def target_weight(self) -> Decimal:
        return self.fact.target_weight

    @property
    def cash_weight(self) -> Decimal:
        return self.fact.cash_weight

    @property
    def direction(self) -> str:
        return self.fact.direction


def _reject(code="REGISTERED_SIGNAL_INVALID"):
    raise SignalContractRejected(code)


def _aware(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        _reject("REGISTERED_SIGNAL_TIME_INVALID")
    return value


def _stamp(value):
    return _aware(value).astimezone(UTC).isoformat(timespec="microseconds")


def _moment(value):
    if not isinstance(value, str):
        _reject()
    parsed = _aware(datetime.fromisoformat(value))
    if value != _stamp(parsed):
        _reject()
    return parsed


def _sealed_moment(value):
    # Input refs are already hashed by the registered-observation contract, whose
    # canonical UTC string omits a zero fractional part. Never rewrite that seal.
    if not isinstance(value, str):
        _reject()
    parsed = _aware(datetime.fromisoformat(value))
    if value != utc_string(parsed):
        _reject()
    return parsed


def _hash(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        _reject()
    return value


def _uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        _reject()
    return value


def _integer(value, minimum=1):
    if type(value) is not int or value < minimum:
        _reject()
    return value


def _object(value, fields):
    if type(value) is not dict or set(value) != fields:
        _reject()
    return value


def _weight(value):
    if not isinstance(value, str) or re.fullmatch(r"(?:0(?:\.\d{1,10})?|1)", value) is None:
        _reject()
    parsed = Decimal(value)
    if not 0 <= parsed <= 1:
        _reject()
    return parsed


def _weight_string(value):
    if not isinstance(value, Decimal) or not value.is_finite():
        _reject()
    value = format(value, "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def _request_identity(request):
    return digest(
        [
            request[name]
            for name in (
                "job_type",
                "release_id",
                "strategy_version_id",
                "instrument_id",
                "data_mode",
                "decision_date",
                "kind",
                "request_key",
                "instance_revision",
            )
        ]
    )


def _normalized_request(value):
    request = deepcopy(_object(value, REQUEST_FIELDS))
    for key in ("session_close", "window_start", "window_end"):
        if not isinstance(request[key], str):
            _reject()
        request[key] = _stamp(datetime.fromisoformat(request[key]))
    return request


def _validate_refs(refs, proof):
    _object(refs, REF_FIELDS)
    for key in ("snapshot_id", "source_observation_id"):
        if refs[key] != proof[key]:
            _reject()
    for key in ("calendar_snapshot_id", "calendar_evidence_hash"):
        _hash(refs[key])
    if not isinstance(refs["calendar_id"], str) or not 1 <= len(refs["calendar_id"]) <= 128:
        _reject()
    _sealed_moment(refs["cutoff"])
    count = _integer(refs["sample_count"])
    ids = refs["bar_ids"]
    if type(ids) is not list or not 1 <= count <= 5000 or len(ids) != count:
        _reject()
    for identifier in ids:
        _hash(identifier)
    if len(set(ids)) != count:
        _reject()
    sources = refs["sources"]
    if type(sources) is not list or not sources:
        _reject()
    keys = []
    for source in sources:
        _object(source, {"source_id", "evidence_hash", "evidence_refs"})
        if not isinstance(source["source_id"], str) or not 1 <= len(source["source_id"]) <= 128:
            _reject()
        _hash(source["evidence_hash"])
        evidence = source["evidence_refs"]
        if (
            type(evidence) is not list
            or not evidence
            or any(not isinstance(item, str) or not item for item in evidence)
        ):
            _reject()
        keys.append((source["source_id"], source["evidence_hash"]))
    if keys != sorted(set(keys)):
        _reject()


def _validate_frozen(
    proof,
    *,
    release_id,
    snapshot_id,
    source_observation_id,
    decision_close_at,
    submitted_at,
    expected_mode="fixture",
    expected_instrument_id=None,
):
    _object(proof, FROZEN_FIELDS)
    for key in (
        "id",
        "snapshot_id",
        "source_observation_id",
        "input_hash",
        "config_hash",
        "code_hash",
        "contract_hash",
        "source_input_hash",
        "result_hash",
    ):
        _hash(proof[key])
    _uuid(proof["release_id"])
    _uuid(proof["run_id"])
    _integer(proof["attempt"])
    _integer(proof["instance_revision"])
    if (
        proof["contract"] != FROZEN_CONTRACT
        or proof["release_id"] != release_id
        or proof["snapshot_id"] != snapshot_id
        or proof["source_observation_id"] != source_observation_id
        or proof["kind"] != "formal"
        or proof["status"] != "valid"
        or proof["data_mode"] != expected_mode
        or proof["reason_code"] is not None
        or proof["code_hash"] != registry.CODE_HASH
        or proof["contract_hash"] != observation_contract.CONTRACT_HASH
        or proof["direction"] not in ("bullish", "bearish", "neutral")
        or not isinstance(proof["strategy_version_id"], str)
        or not 1 <= len(proof["strategy_version_id"]) <= 64
        or not isinstance(proof["explanation"], str)
        or not proof["explanation"]
    ):
        _reject()
    target, cash = _weight(proof["target_weight"]), _weight(proof["cash_weight"])
    if target + cash != 1 or (proof["direction"] != "bullish" and target != 0):
        _reject()
    if type(proof["metrics"]) is not list or type(proof["limitations"]) is not list:
        _reject()
    for metric in proof["metrics"]:
        _object(metric, {"key", "label", "value", "unit"})
        if any(not isinstance(item, str) or not item for item in metric.values()):
            _reject()
        if metric["unit"] not in ("price", "ratio") or not Decimal(metric["value"]).is_finite():
            _reject()
    if any(not isinstance(item, str) or not item for item in proof["limitations"]):
        _reject()
    day = date.fromisoformat(proof["decision_date"])
    if day.isoformat() != proof["decision_date"]:
        _reject()
    refs = proof["input_refs"]
    _validate_refs(refs, proof)
    if proof["input_hash"] != digest(
        {
            "contract": observation_contract.CONTRACT,
            "release": release_id,
            "config": proof["config_hash"],
            "code": proof["code_hash"],
            "inputs": refs,
        }
    ) or proof["id"] != digest({"run": proof["run_id"], "input": proof["input_hash"]}):
        _reject()
    times = {
        key: _moment(proof[key])
        for key in (
            "generated_at",
            "recorded_at",
            "valid_until",
            "release_published_at",
            "account_created_at",
            "source_observed_at",
            "decision_close_at",
        )
    }
    close = _aware(decision_close_at)
    at = _aware(submitted_at)
    cutoff = _sealed_moment(refs["cutoff"])
    if (
        times["decision_close_at"] != close
        or close.astimezone(ZoneInfo(proof["timezone"])).date() != day
        or not times["release_published_at"] <= times["account_created_at"] < close
        or not close <= cutoff <= times["source_observed_at"] <= times["generated_at"]
        or not times["account_created_at"] < times["generated_at"]
        or not times["generated_at"] <= times["recorded_at"] <= at < times["valid_until"]
    ):
        _reject()
    if proof["resumed_at"] is not None:
        resumed = _moment(proof["resumed_at"])
        if resumed < times["account_created_at"] or any(
            value <= resumed
            for value in (
                close,
                cutoff,
                times["source_observed_at"],
                times["generated_at"],
                times["recorded_at"],
            )
        ):
            _reject()
    publication = _object(proof["publication"], PUBLICATION_FIELDS)
    request = _object(publication["request"], REQUEST_FIELDS)
    receipt = _object(publication["receipt"], RECEIPT_FIELDS)
    if (
        request["job_type"] != JOB_TYPE
        or request["request_key"] != "scheduled"
        or any(
            request[key] != proof[key]
            for key in (
                "release_id",
                "strategy_version_id",
                "config_hash",
                "code_hash",
                "instance_revision",
                "snapshot_id",
                "source_observation_id",
                "decision_date",
                "kind",
                "data_mode",
            )
        )
        or not isinstance(request["instrument_id"], str)
        or subjects.mode_for(request["instrument_id"]) != expected_mode
        or (
            expected_instrument_id is not None
            and request["instrument_id"] != expected_instrument_id
        )
        or (expected_mode == "real" and expected_instrument_id is None)
        or any(
            request[key] != refs[key]
            for key in (
                "calendar_snapshot_id",
                "calendar_id",
                "calendar_evidence_hash",
            )
        )
        or [(item["source_id"], item["evidence_hash"]) for item in refs["sources"]]
        != [(request["source_id"], request["source_evidence_hash"])]
        or publication["request_hash"] != digest(request)
        or publication["idempotency_key"] != _request_identity(request)
        or publication["status"] != "succeeded"
        or publication["reason_code"] is not None
        or publication["snapshot_id"] != snapshot_id
        or receipt["number"] != proof["attempt"]
        or receipt["status"] != "succeeded"
        or receipt["reason_code"] is not None
    ):
        _reject()
    _integer(request["instance_revision"])
    _integer(receipt["number"])
    _integer(receipt["queue_job_id"])
    _uuid(receipt["token"])
    source_id = digest(
        {
            "input_hash": proof["source_input_hash"],
            "instrument": request["instrument_id"],
            "kind": "formal",
        }
    )
    if source_id != source_observation_id:
        _reject()
    start, end = _moment(request["window_start"]), _moment(request["window_end"])
    created = _moment(publication["created_at"])
    updated = _moment(publication["updated_at"])
    queued, started, finished = (
        _moment(receipt[key]) for key in ("queued_at", "started_at", "finished_at")
    )
    if (
        _moment(request["session_close"]) != close
        or _moment(publication["window_start"]) != start
        or _moment(publication["window_end"]) != end
        or not close < start <= times["generated_at"] <= times["recorded_at"] <= at < end
        or not created <= queued <= started <= times["generated_at"]
        or finished != times["recorded_at"]
        or updated != finished
    ):
        _reject()
    if proof["result_hash"] != digest(
        {key: value for key, value in proof.items() if key != "result_hash"}
    ):
        _reject()


def validate_frozen_registered_signal(
    provenance: dict,
    *,
    release_id: str,
    snapshot_id: str,
    source_observation_id: str,
    decision_close_at: datetime,
    submitted_at: datetime,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> None:
    """Validate the registered_observation value, never a live job or instance."""
    try:
        with localcontext(Context(prec=50, rounding=ROUND_HALF_UP)):
            _validate_frozen(
                provenance,
                release_id=release_id,
                snapshot_id=snapshot_id,
                source_observation_id=source_observation_id,
                decision_close_at=decision_close_at,
                submitted_at=submitted_at,
                expected_mode=expected_mode,
                expected_instrument_id=expected_instrument_id,
            )
    except (TypeError, ValueError, AttributeError, KeyError, DecimalException, OverflowError):
        raise SignalContractRejected("FROZEN_REGISTERED_SIGNAL_INVALID") from None


def load_registered_signal(
    session: Session,
    *,
    release: StrategyRelease,
    observation_id: str,
    account_created_at: datetime,
    resumed_at: datetime | None,
    submitted_at: datetime,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> RegisteredSignal:
    """Resolve one exact fact; no latest-input fallback and no current-intent dependency."""
    try:
        # A read contract must not flush unrelated pending ORM changes merely
        # because Session.get/select would normally trigger autoflush.
        with session.no_autoflush:
            return _load_registered_signal(
                session,
                release=release,
                observation_id=observation_id,
                account_created_at=account_created_at,
                resumed_at=resumed_at,
                submitted_at=submitted_at,
                expected_mode=expected_mode,
                expected_instrument_id=expected_instrument_id,
            )
    except SignalContractRejected:
        raise
    except (TypeError, ValueError, AttributeError, KeyError, DecimalException, OverflowError):
        raise SignalContractRejected("REGISTERED_SIGNAL_INVALID") from None


def _load_registered_signal(
    session,
    *,
    release,
    observation_id,
    account_created_at,
    resumed_at,
    submitted_at,
    expected_mode="fixture",
    expected_instrument_id=None,
):
    _hash(observation_id)
    _aware(account_created_at)
    _aware(submitted_at)
    if resumed_at is not None:
        _aware(resumed_at)
    try:
        subjects.require_database(session, expected_mode)
    except subjects.SubjectRejected as error:
        _reject(error.code)
    fact = session.get(StrategyObservation, observation_id)
    if fact is None:
        _reject("REGISTERED_FORMAL_OBSERVATION_REQUIRED")
    if fact.id != observation_id or fact.kind != "formal" or fact.status != "valid":
        _reject("REGISTERED_FORMAL_OBSERVATION_REQUIRED")
    config = StrategyConfig.model_validate(release.config)
    version = session.get(StrategyVersion, release.strategy_version_id)
    if (
        fact.release_id != release.id
        or fact.strategy_version_id != release.strategy_version_id
        or fact.config_hash != release.config_hash
        or digest(release.config) != release.config_hash
        or fact.code_hash != release.code_hash
        or release.code_hash != registry.CODE_HASH
        or version is None
        or version.code_hash != release.code_hash
        or version.parameters != config.parameters
        or version.output_type != config.output_type
        or type(release.version) is not int
        or release.version < 1
    ):
        _reject("REGISTERED_RELEASE_MISMATCH")
    snapshot = session.get(DataSnapshot, fact.snapshot_id)
    source = session.get(Observation, fact.source_observation_id)
    calendar = session.get(CalendarSnapshot, snapshot.calendar_id) if snapshot is not None else None
    if snapshot is None or source is None or calendar is None:
        _reject("REGISTERED_SEALED_INPUT_MISSING")
    if (
        fact.data_mode != expected_mode
        or snapshot.data_mode != expected_mode
        or subjects.mode_for(snapshot.instrument_id) != expected_mode
        or (expected_instrument_id is not None and snapshot.instrument_id != expected_instrument_id)
        or (expected_mode == "real" and expected_instrument_id is None)
    ):
        _reject("FIXTURE_TEST_DATABASE_REQUIRED")
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(BarRevision, BarRevision.id == SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    bars = tuple(item[1] for item in members)
    if (
        not bars
        or len(bars) > 5000
        or any(type(item[0]) is not int for item in members)
        or [item[0] for item in members] != list(range(len(bars)))
        or len({bar.id for bar in bars}) != len(bars)
        or type(snapshot.quality.get("sample_count")) is not int
        or snapshot.quality["sample_count"] != len(bars)
    ):
        _reject("REGISTERED_SNAPSHOT_MEMBERSHIP_MISMATCH")
    with localcontext(Context(prec=50, rounding=ROUND_HALF_UP)):
        try:
            prepared = observation_contract.prepare_observation(
                release,
                snapshot,
                source,
                calendar,
                bars,
                kind="formal",
                generated_at=fact.generated_at,
            ).values()
        except observation_contract.ObservationRejected as error:
            raise SignalContractRejected(error.code) from None
    if any(getattr(fact, key) != value for key, value in prepared.items()):
        _reject("REGISTERED_RESULT_MISMATCH")
    run = session.get(ResearchRun, fact.run_id)
    receipt = session.get(ResearchAttempt, (fact.run_id, fact.attempt))
    if run is None or receipt is None:
        _reject("REGISTERED_PUBLICATION_REQUIRED")
    _integer(run.attempt)
    request = _normalized_request(run.request)
    if (
        run.id != fact.run_id
        or run.attempt != fact.attempt
        or receipt.run_id != run.id
        or receipt.number != fact.attempt
        or receipt.token != run.attempt_token
        or run.instrument_id != snapshot.instrument_id
        or run.source_id != request["source_id"]
        or run.decision_date != fact.decision_date
        or run.kind != fact.kind
        or run.data_mode != fact.data_mode
        or run.snapshot_id != snapshot.id
        or request["instrument_id"] != snapshot.instrument_id
    ):
        _reject("REGISTERED_PUBLICATION_MISMATCH")
    close = next(
        item for item in calendar.sessions if item["trading_date"] == fact.decision_date.isoformat()
    )["close_at"]
    close = datetime.fromisoformat(close)
    if datetime.fromisoformat(request["window_start"]) != close + timedelta(
        minutes=config.timing.delay_minutes
    ) or datetime.fromisoformat(request["window_end"]) != close + timedelta(
        minutes=config.timing.deadline_minutes
    ):
        _reject("REGISTERED_PUBLICATION_MISMATCH")
    proof = {
        "contract": FROZEN_CONTRACT,
        "id": fact.id,
        "run_id": fact.run_id,
        "attempt": fact.attempt,
        "instance_revision": fact.instance_revision,
        **{
            key: deepcopy(getattr(fact, key))
            for key in (
                "release_id",
                "strategy_version_id",
                "snapshot_id",
                "source_observation_id",
                "kind",
                "data_mode",
                "status",
                "direction",
                "reason_code",
                "explanation",
                "metrics",
                "limitations",
                "input_refs",
                "input_hash",
                "config_hash",
                "code_hash",
                "contract_hash",
            )
        },
        "decision_date": fact.decision_date.isoformat(),
        "target_weight": _weight_string(fact.target_weight),
        "cash_weight": _weight_string(fact.cash_weight),
        **{
            key: _stamp(getattr(fact, key))
            for key in ("generated_at", "recorded_at", "valid_until")
        },
        "release_published_at": _stamp(release.published_at),
        "account_created_at": _stamp(account_created_at),
        "resumed_at": _stamp(resumed_at) if resumed_at is not None else None,
        "source_observed_at": _stamp(source.observed_at),
        "source_input_hash": source.input_hash,
        "decision_close_at": _stamp(close),
        "timezone": calendar.timezone,
        "publication": {
            "request": request,
            "request_hash": digest(request),
            "idempotency_key": run.idempotency_key,
            "status": run.status,
            "reason_code": run.reason_code,
            "snapshot_id": run.snapshot_id,
            **{
                key: _stamp(getattr(run, key))
                for key in ("created_at", "updated_at", "window_start", "window_end")
            },
            "receipt": {
                "number": receipt.number,
                "token": receipt.token,
                "queue_job_id": receipt.queue_job_id,
                "status": receipt.status,
                "reason_code": receipt.reason_code,
                **{
                    key: _stamp(getattr(receipt, key))
                    for key in ("queued_at", "started_at", "finished_at")
                },
            },
        },
    }
    proof["result_hash"] = digest(proof)
    try:
        validate_frozen_registered_signal(
            proof,
            release_id=release.id,
            snapshot_id=snapshot.id,
            source_observation_id=source.id,
            decision_close_at=close,
            submitted_at=submitted_at,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
    except SignalContractRejected:
        _reject("REGISTERED_PUBLICATION_OR_TIME_MISMATCH")
    return RegisteredSignal(
        fact, snapshot, source, calendar, bars, {"registered_observation": proof}
    )
