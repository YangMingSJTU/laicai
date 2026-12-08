"""Read-only provenance and capability hints, never an issuance/readiness check.

Only the caller's context-selected evaluation may supply maturity provenance.
Missing or malformed proof denies export without hiding immutable history.
"""

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence, Set
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select, text

from laicai.market import source_policy
from laicai.market.capabilities import research_disabled
from laicai.market.models import BarRevision, DataSnapshot, Instrument, SnapshotBar
from laicai.research.pipeline import SourceEvidence, utc_string
from laicai.research.strategies.models import StrategyInstance

DENIED = {"allowed": False, "reason_code": "DERIVED_EXPORT_NOT_ALLOWED"}
VERIFICATIONS = (
    "identity_verified",
    "usage_verified",
    "units_verified",
    "completion_verified",
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def issuance_dict(release, identity, instance, *, mode: str, scope: str, checked_at: datetime):
    """State only known blockers; absence of a blocker never establishes readiness."""
    reason = None
    if not release.config.get("prediction_target"):
        reason = "PREDICTION_TARGET_REQUIRED"
    elif research_disabled(identity):
        reason = "RESEARCH_DISABLED"
    elif mode == "real" and not source_policy.REAL_PREDICTION_APPROVALS:
        reason = "REAL_PREDICTION_NOT_APPROVED"
    elif scope == "formal" and (instance is None or instance.desired_state != "running"):
        reason = "STRATEGY_NOT_RUNNING"
    return {
        "status": "blocked" if reason else "not_checked",
        "reason_code": reason or "SEALED_INPUT_NOT_CHECKED",
        "checked_at": utc_string(checked_at),
    }


def issuance_projection(session, release, *, mode: str, scope: str) -> dict:
    with session.no_autoflush:
        identity = session.get(
            Instrument, release.config["instrument_ids"][0], populate_existing=True
        )
        instance = (
            session.get(StrategyInstance, release.id, populate_existing=True)
            if scope == "formal"
            else None
        )
    # The hint describes current capability, not the frozen statistics' as_of.
    return issuance_dict(release, identity, instance, mode=mode, scope=scope, checked_at=utc_now())


def _aware(value) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _source_ref(bar, record, role: str, cutoff: datetime) -> dict | None:
    try:
        raw = bar.source_evidence
        if (
            not isinstance(raw, dict)
            or any(type(raw.get(key)) is not bool for key in VERIFICATIONS)
            or not isinstance(raw.get("evidence_refs"), list)
        ):
            return None
        evidence = SourceEvidence.model_validate(raw)
        if (
            bar.instrument_id != record.instrument_id
            or bar.data_mode != record.data_mode
            or bar.source_id != evidence.source_id
            or bar.normalization_version != evidence.normalization_version
            or bar.currency != evidence.currency
            or bar.price_basis != evidence.price_basis
            or bar.volume_unit != evidence.volume_unit
            or not evidence.covered_start <= bar.trading_date <= evidence.covered_end
            or evidence.reviewed_at > cutoff
            or not _aware(bar.received_at)
            or bar.received_at > cutoff
            or any(
                not isinstance(ref, str) or not ref.strip() for ref in raw.get("evidence_refs", ())
            )
            or (record.data_mode == "real" and not all(raw[key] for key in VERIFICATIONS))
        ):
            return None
        return {
            "source_id": evidence.source_id,
            "evidence_hash": evidence.evidence_hash,
            "reviewed_at": utc_string(evidence.reviewed_at),
            "covered_start": evidence.covered_start.isoformat(),
            "covered_end": evidence.covered_end.isoformat(),
            "evidence_refs": list(evidence.evidence_refs),
            "role": role,
        }
    except (ValidationError, TypeError, ValueError, AttributeError, KeyError):
        return None


def _maturity_id(record, latest, as_of: datetime) -> tuple[str | None, bool]:
    if latest is None:
        return None, True
    payload = getattr(latest, "payload", None)
    if (
        getattr(latest, "prediction_id", None) != record.id
        or not isinstance(payload, dict)
        or payload.get("prediction_id") != record.id
        or "end_price_evidence_id" not in payload
        or getattr(latest, "status", None) not in ("pending", "missing", "evaluated", "anomalous")
        or not _aware(getattr(latest, "evaluated_at", None))
        or not _aware(getattr(latest, "recorded_at", None))
        or latest.evaluated_at > latest.recorded_at
        or latest.recorded_at > as_of
    ):
        return None, False
    identifier = payload.get("end_price_evidence_id")
    if identifier is None:
        return None, latest.status in ("pending", "missing")
    if not isinstance(identifier, str) or re.fullmatch(r"[0-9a-f]{64}", identifier) is None:
        return None, False
    return identifier, True


def _deduplicate(refs: Sequence[dict]) -> list[dict]:
    seen, result = set(), []
    for ref in refs:
        key = tuple(
            tuple(ref[name]) if name == "evidence_refs" else ref[name]
            for name in (
                "source_id",
                "evidence_hash",
                "reviewed_at",
                "covered_start",
                "covered_end",
                "evidence_refs",
                "role",
            )
        )
        if key not in seen:
            seen.add(key)
            result.append(ref)
    return result


def row_projections(
    session,
    records: Sequence,
    latest_by_id: Mapping,
    *,
    as_of: datetime,
    derived_approvals: Set[str],
) -> dict[str, dict]:
    """Batch-load a visible page's input and maturity metadata, with no N+1 bars."""
    if not records:
        return {}
    if not _aware(as_of):
        raise ValueError("An aware report context is required")
    by_snapshot = defaultdict(list)
    snapshots = {}
    maturity = {
        record.id: _maturity_id(record, latest_by_id.get(record.id), as_of) for record in records
    }
    maturity_ids = {identifier for identifier, valid in maturity.values() if valid and identifier}
    with session.no_autoflush:
        for snapshot, position, bar in session.execute(
            select(DataSnapshot, SnapshotBar.position, BarRevision)
            .select_from(DataSnapshot)
            .join(SnapshotBar, SnapshotBar.snapshot_id == DataSnapshot.id)
            .join(BarRevision, BarRevision.id == SnapshotBar.bar_id)
            .where(DataSnapshot.id.in_({record.snapshot_id for record in records}))
            .order_by(DataSnapshot.id, SnapshotBar.position)
        ):
            snapshots[snapshot.id] = snapshot
            by_snapshot[snapshot.id].append((position, bar))
        end_prices = (
            {
                bar.id: bar
                for bar in session.scalars(
                    select(BarRevision).where(BarRevision.id.in_(maturity_ids))
                )
            }
            if maturity_ids
            else {}
        )
        database = (
            session.scalar(text("SELECT current_database()"))
            if any(record.data_mode == "fixture" for record in records)
            else None
        )
    projected = {}
    for record in records:
        refs = []
        snapshot = snapshots.get(record.snapshot_id)
        members = by_snapshot[record.snapshot_id]
        valid = (
            record.data_mode in ("real", "fixture")
            and isinstance(record.instrument_id, str)
            and (record.data_mode == "fixture") == record.instrument_id.startswith("TEST:")
            and snapshot is not None
            and snapshot.instrument_id == record.instrument_id
            and snapshot.data_mode == record.data_mode
            and _aware(snapshot.cutoff)
            and snapshot.cutoff <= as_of
            and isinstance(snapshot.quality, dict)
            and snapshot.quality.get("status") == "valid"
            and type(snapshot.quality.get("sample_count")) is int
            and snapshot.quality["sample_count"] == len(members)
            and bool(members)
            and all(type(position) is int for position, _ in members)
            and [position for position, _ in members] == list(range(len(members)))
            and len({bar.id for _, bar in members}) == len(members)
        )
        for _, bar in members:
            ref = _source_ref(bar, record, "input", snapshot.cutoff)
            valid &= ref is not None
            if ref is not None:
                refs.append(ref)
        end_id, end_valid = maturity[record.id]
        valid &= end_valid
        if end_id:
            end_price = end_prices.get(end_id)
            evaluation = latest_by_id[record.id]
            ref = _source_ref(end_price, record, "maturity", evaluation.evaluated_at)
            valid &= ref is not None
            if ref is not None:
                refs.append(ref)
        refs = _deduplicate(refs)
        if record.data_mode == "fixture":
            valid &= isinstance(database, str) and "test" in database.lower().split("_")
        else:
            valid &= bool(refs) and all(ref["evidence_hash"] in derived_approvals for ref in refs)
        projected[record.id] = {
            "source_refs": refs,
            "export_permission": {"allowed": True, "reason_code": None} if valid else dict(DENIED),
        }
    return projected
