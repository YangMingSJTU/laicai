"""Append-only mode-bound opening receipts, separate from public ingestion.

The caller owns commit/rollback. Missing receipts never synthesize a zero price or
move an order to another session. Explicit corrections are new immutable receipts;
they cannot overwrite a previous terminal order's frozen execution evidence.
"""

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import kernel, replay, subjects
from laicai.execution.models import SimulationOpenEvidence

SOURCE_ID = "fixture-open/v1"
REAL_WRAPPER = "simulation-open-evidence/v2"
REAL_RECEIPT = "simulation-open-receipt/v2"


@dataclass(frozen=True)
class OpenApproval:
    source_id: str
    instrument_id: str
    data_mode: str
    input_hash: str
    approved_at: datetime
    valid_from: datetime
    valid_through: datetime
    max_age: timedelta


TRUSTED_REGISTRY: tuple[OpenApproval, ...] = ()
_POLICY_FIELDS = {
    "source_id",
    "instrument_id",
    "data_mode",
    "input_hash",
    "approved_at",
    "valid_from",
    "valid_through",
    "max_age_microseconds",
}


class EvidenceRejected(ValueError):
    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _time(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise EvidenceRejected("EVIDENCE_TIME_INVALID", 422)
    return value


def _fixture_gate(session: Session, instrument_id: str, mode="fixture") -> None:
    try:
        subjects.require_subject(session, instrument_id, mode)
    except subjects.SubjectRejected as error:
        raise EvidenceRejected(error.code, 403) from None


def _policy(value, evidence, source_id, recorded_at):
    raw = replay._object(value, _POLICY_FIELDS, "opening policy")
    subjects.require_mode(evidence.instrument_id, "real")
    if (
        raw["data_mode"] != "real"
        or raw["instrument_id"] != evidence.instrument_id
        or raw["source_id"] != source_id
        or source_id == SOURCE_ID
        or type(source_id) is not str
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{1,127}", source_id) is None
        or raw["input_hash"] != replay.digest(replay.encode(evidence))
        or type(raw["max_age_microseconds"]) is not int
        or raw["max_age_microseconds"] <= 0
    ):
        raise EvidenceRejected("OPEN_EVIDENCE_NOT_APPROVED", 403)
    approved, start, end = (
        replay._timestamp(raw[key]) for key in ("approved_at", "valid_from", "valid_through")
    )
    if any(
        raw[key] != replay.encode(moment)
        for key, moment in zip(
            ("approved_at", "valid_from", "valid_through"), (approved, start, end), strict=True
        )
    ):
        raise EvidenceRejected("OPEN_EVIDENCE_NOT_APPROVED", 403)
    if not (
        approved <= recorded_at < end
        and start <= evidence.opens_at < end
        and evidence.available_at
        <= recorded_at
        < evidence.available_at + timedelta(microseconds=raw["max_age_microseconds"])
    ):
        raise EvidenceRejected("OPEN_EVIDENCE_APPROVAL_EXPIRED", 403)
    return raw


def _approved(registry, evidence, source_id, now):
    matching = [
        item
        for item in registry
        if type(item) is OpenApproval
        and (item.source_id, item.instrument_id, item.data_mode, item.input_hash)
        == (source_id, evidence.instrument_id, "real", replay.digest(replay.encode(evidence)))
    ]
    if len(matching) != 1:
        raise EvidenceRejected("OPEN_EVIDENCE_NOT_APPROVED", 403)
    item = matching[0]
    if type(item.max_age) is not timedelta:
        raise EvidenceRejected("OPEN_EVIDENCE_NOT_APPROVED", 403)
    raw = {
        "source_id": item.source_id,
        "instrument_id": item.instrument_id,
        "data_mode": item.data_mode,
        "input_hash": item.input_hash,
        "approved_at": replay.encode(item.approved_at),
        "valid_from": replay.encode(item.valid_from),
        "valid_through": replay.encode(item.valid_through),
        "max_age_microseconds": (item.max_age.days * 86400 + item.max_age.seconds) * 1000000
        + item.max_age.microseconds,
    }
    return _policy(raw, evidence, source_id, now)


def _material(evidence, mode, source_id, approval):
    encoded = replay.encode(evidence)
    if mode == "fixture":
        if source_id != SOURCE_ID or approval is not None:
            raise EvidenceRejected("EVIDENCE_INTEGRITY_INVALID")
        return encoded, replay.digest({"source_id": SOURCE_ID, "evidence": encoded})
    wrapper = {
        "contract": REAL_WRAPPER,
        "data_mode": "real",
        "evidence": encoded,
        "approval": approval,
    }
    return wrapper, replay.digest(
        {"contract": REAL_RECEIPT, "source_id": source_id, "data_mode": "real", "payload": wrapper}
    )


def verify_receipt(evidence, receipt, *, expected_mode="fixture", expected_instrument_id=None):
    """Recheck frozen receipt authority, never today's mutable approval registry."""
    try:
        evidence = replay.decode_open_evidence(replay.encode(evidence))
        subjects.require_mode(evidence.instrument_id, expected_mode)
        if (
            expected_instrument_id is not None and evidence.instrument_id != expected_instrument_id
        ) or (expected_mode == "real" and expected_instrument_id is None):
            raise ValueError
        fields = {"id", "source_id", "recorded_at", "input_hash"}
        if expected_mode == "real":
            fields |= {"contract", "data_mode", "approval"}
        receipt = replay._object(receipt, fields, "opening receipt")
        recorded = replay._timestamp(receipt["recorded_at"])
        if recorded < evidence.available_at:
            raise ValueError
        approval = None
        if expected_mode == "real":
            if receipt["contract"] != REAL_RECEIPT or receipt["data_mode"] != expected_mode:
                raise ValueError
            approval = _policy(receipt["approval"], evidence, receipt["source_id"], recorded)
        material, identifier = _material(evidence, expected_mode, receipt["source_id"], approval)
        if receipt["id"] != identifier or receipt["input_hash"] != replay.digest(material):
            raise ValueError
        return receipt
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise EvidenceRejected("EVIDENCE_INTEGRITY_INVALID") from None


def verify_payload(value, *, expected_mode="fixture", expected_instrument_id=None):
    value = replay._object(value, {"evidence", "receipt"}, "opening evidence payload")
    evidence = replay.decode_open_evidence(value["evidence"])
    verify_receipt(
        evidence,
        value["receipt"],
        expected_mode=expected_mode,
        expected_instrument_id=expected_instrument_id,
    )
    return evidence


def _validate(record: SimulationOpenEvidence) -> kernel.OpenEvidence:
    try:
        subjects.require_mode(record.instrument_id, record.data_mode)
        raw = record.payload
        if record.data_mode == "real":
            replay._object(
                raw, {"contract", "data_mode", "evidence", "approval"}, "opening wrapper"
            )
            if raw["contract"] != REAL_WRAPPER or raw["data_mode"] != "real":
                raise ValueError
        evidence = replay.decode_open_evidence(
            raw["evidence"] if record.data_mode == "real" else raw
        )
        approval = (
            _policy(raw["approval"], evidence, record.source_id, record.recorded_at)
            if record.data_mode == "real"
            else None
        )
        material, identifier = _material(evidence, record.data_mode, record.source_id, approval)
        if (
            record.instrument_id != evidence.instrument_id
            or record.opens_at != evidence.opens_at
            or record.available_at != evidence.available_at
            or not evidence.available_at <= _time(record.recorded_at)
            or record.payload != material
            or record.input_hash != replay.digest(material)
            or record.id != identifier
        ):
            raise EvidenceRejected("EVIDENCE_INTEGRITY_INVALID")
        return evidence
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as error:
        if isinstance(error, EvidenceRejected):
            raise
        raise EvidenceRejected("EVIDENCE_INTEGRITY_INVALID") from error


def payload_for(record: SimulationOpenEvidence) -> dict:
    evidence = _validate(record)
    return {
        "evidence": replay.encode(evidence),
        "receipt": {
            "id": record.id,
            "source_id": record.source_id,
            "recorded_at": replay.encode(record.recorded_at),
            "input_hash": record.input_hash,
            **(
                {
                    "contract": REAL_RECEIPT,
                    "data_mode": "real",
                    "approval": record.payload["approval"],
                }
                if record.data_mode == "real"
                else {}
            ),
        },
    }


def register_evidence(
    session: Session,
    evidence: kernel.OpenEvidence,
    *,
    test_scope: bool = False,
    data_mode="fixture",
    source_id=None,
) -> SimulationOpenEvidence:
    if data_mode == "fixture" and test_scope is not True:
        raise EvidenceRejected("FIXTURE_TEST_DATABASE_REQUIRED", 403)
    if data_mode == "real" and test_scope is not False:
        raise EvidenceRejected("EVIDENCE_MODE_INVALID", 403)
    try:
        if not isinstance(evidence, kernel.OpenEvidence):
            raise replay.ReplayError("opening evidence required")
        normalized = replay.decode_open_evidence(replay.encode(evidence))
    except ValueError as error:
        raise EvidenceRejected("EVIDENCE_INPUT_INVALID", 422) from error
    _fixture_gate(session, normalized.instrument_id, data_mode)
    recorded_at = _time(utc_now())
    source_id = SOURCE_ID if source_id is None and data_mode == "fixture" else source_id
    registry = deepcopy(TRUSTED_REGISTRY)
    approval = (
        _approved(registry, normalized, source_id, recorded_at) if data_mode == "real" else None
    )
    encoded, identifier = _material(normalized, data_mode, source_id, approval)
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 91817))"),
        {"key": identifier},
    )
    old = session.get(SimulationOpenEvidence, identifier)
    if old is not None:
        _validate(old)
        if old.payload != encoded:
            raise EvidenceRejected("EVIDENCE_ID_CONFLICT")
        return old
    if normalized.available_at > recorded_at:
        raise EvidenceRejected("EVIDENCE_NOT_YET_AVAILABLE")
    record = SimulationOpenEvidence(
        id=identifier,
        instrument_id=normalized.instrument_id,
        data_mode=data_mode,
        source_id=source_id,
        opens_at=normalized.opens_at,
        available_at=normalized.available_at,
        recorded_at=recorded_at,
        input_hash=replay.digest(encoded),
        payload=encoded,
    )
    session.add(record)
    session.flush()
    return record


def latest_evidence(
    session: Session,
    *,
    instrument_id: str,
    opens_at: datetime,
    now: datetime,
    expected_mode="fixture",
) -> SimulationOpenEvidence | None:
    _time(opens_at)
    _time(now)
    _fixture_gate(session, instrument_id, expected_mode)
    record = session.scalar(
        select(SimulationOpenEvidence)
        .where(
            SimulationOpenEvidence.instrument_id == instrument_id,
            SimulationOpenEvidence.opens_at == opens_at,
            SimulationOpenEvidence.data_mode == expected_mode,
            SimulationOpenEvidence.available_at <= now,
            SimulationOpenEvidence.recorded_at <= now,
        )
        .order_by(SimulationOpenEvidence.recorded_at.desc(), SimulationOpenEvidence.id.desc())
        .limit(1)
    )
    if record is not None:
        evidence = _validate(record)
        if (
            expected_mode == "real"
            and _approved(deepcopy(TRUSTED_REGISTRY), evidence, record.source_id, now)
            != record.payload["approval"]
        ):
            raise EvidenceRejected("OPEN_EVIDENCE_NOT_APPROVED", 403)
        # Recheck the returned row as well as the SQL predicate: do not trust a
        # stale ORM identity-map copy or an adapter supplying another opening.
        if (
            record.instrument_id != instrument_id
            or record.data_mode != expected_mode
            or record.opens_at != opens_at
            or record.available_at > now
            or record.recorded_at > now
        ):
            raise EvidenceRejected("EVIDENCE_QUERY_MISMATCH")
    return record
