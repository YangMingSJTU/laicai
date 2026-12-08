"""Read-only, independently approved mode-bound benchmark inputs."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import fields, is_dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from types import MappingProxyType, UnionType
from typing import Literal, Union, get_args, get_origin, get_type_hints
from zoneinfo import ZoneInfo

from sqlalchemy import select

from laicai.execution import kernel, readiness, replay, resume_gate, subjects
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    SnapshotBar,
)

PROVIDERS: Mapping[str, object] = MappingProxyType({})
TRUSTED_REGISTRY = readiness.TrustedRegistry()


def evidence_payload(value):
    # The frozen readiness contract hashes Decimal scale, unlike account money.
    # Preserve that evidence representation when retaining its approved payload.
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, timedelta):
        return {"microseconds": (value.days * 86400 + value.seconds) * 1000000 + value.microseconds}
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: evidence_payload(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        return {key: evidence_payload(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [evidence_payload(item) for item in value]
    return replay.encode(value)


class SourceRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _decode(kind, value):
    """Decode only the explicit readiness dataclasses, with no permissive extra fields."""
    origin, arguments = get_origin(kind), get_args(kind)
    if origin in (Union, UnionType):
        for choice in arguments:
            try:
                return _decode(choice, value)
            except (ValueError, TypeError, KeyError, OverflowError):
                pass
        raise ValueError("union shape invalid")
    if origin is Literal:
        if type(value) is not str or value not in arguments:
            raise ValueError("literal invalid")
        return value
    if origin is tuple:
        if type(value) is not list or len(arguments) != 2 or arguments[1] is not Ellipsis:
            raise ValueError("tuple invalid")
        return tuple(_decode(arguments[0], item) for item in value)
    if kind is datetime:
        return replay._timestamp(value)
    if kind is Decimal:
        return replay._decimal(value)
    if kind is timedelta:
        if (
            type(value) is not dict
            or set(value) != {"microseconds"}
            or type(value["microseconds"]) is not int
        ):
            raise ValueError("duration invalid")
        return timedelta(microseconds=value["microseconds"])
    if is_dataclass(kind):
        if type(value) is not dict or set(value) != {field.name for field in fields(kind)}:
            raise ValueError("dataclass fields invalid")
        types = get_type_hints(kind)
        return kind(**{name: _decode(types[name], item) for name, item in value.items()})
    if kind in (str, bool, int, type(None)) and type(value) is kind:
        return value
    raise ValueError("unsupported field type")


def _action_window(request, bundle):
    opening = kernel.next_legal_session(request.checked_at, bundle.calendar.calendar)
    for action in bundle.actions.events:
        effective = action.record_at if isinstance(action, kernel.Dividend) else action.effective_at
        if isinstance(action, readiness.UnsupportedAction):
            raise SourceRejected("ACTION_UNSUPPORTED")
        if (
            isinstance(action, readiness.SplitEvent)
            and effective <= opening.opens_at
            and any(sample.closes_at < effective for sample in bundle.market.samples)
        ):
            raise SourceRejected("ACTION_PRICE_UNIT_MISMATCH")
        if request.checked_at <= effective <= opening.opens_at:
            raise SourceRejected("BENCHMARK_ACTION_WINDOW_UNSETTLED")


def verify_prepared(prepared, *, expected_mode="fixture", expected_instrument_id=None):
    """Replay frozen authority and input timestamps without consulting current policy."""
    try:
        if type(prepared) is not dict or set(prepared) != {"calendar", "reference", "proof"}:
            raise ValueError("prepared fields invalid")
        proof = prepared["proof"]
        names = {
            "contract",
            "instrument_id",
            "currency",
            "data_mode",
            "checked_at",
            "valid_until",
            "snapshot_id",
            "snapshot_hash",
            "observation_id",
            "calendar_id",
            "evidence_hashes",
            "registry_hash",
            "execution_code_hash",
            "inputs",
        }
        if (
            type(proof) is not dict
            or set(proof) != names
            or proof["contract"] != "benchmark-readiness/v1"
        ):
            raise ValueError("proof fields invalid")
        inputs = proof["inputs"]
        if type(inputs) is not dict or set(inputs) != {"request", "bundle", "registry"}:
            raise ValueError("input fields invalid")
        request = _decode(readiness.ReadinessRequest, inputs["request"])
        subjects.require_mode(request.instrument_id, expected_mode)
        if (
            request.data_mode != expected_mode
            or (
                expected_instrument_id is not None
                and request.instrument_id != expected_instrument_id
            )
            or (expected_mode == "real" and expected_instrument_id is None)
        ):
            raise ValueError("prepared mode is not the admitted account mode")
        bundle = _decode(readiness.EvidenceBundle, inputs["bundle"])
        registry = _decode(readiness.TrustedRegistry, inputs["registry"])
        if evidence_payload({"request": request, "bundle": bundle, "registry": registry}) != inputs:
            raise ValueError("input encoding invalid")
        report = readiness.check_readiness(request, bundle, registry)
        if (
            not subjects.ready_report(report, request.data_mode)
            or report.reasons
            or report.valid_until is None
            or request.test_scope is not (request.data_mode == "fixture")
            or subjects.mode_for(request.instrument_id) != request.data_mode
            or request.venue != request.instrument_id.split(":", 1)[0]
            or proof["data_mode"] != request.data_mode
            or proof["instrument_id"] != request.instrument_id
            or proof["currency"] != request.currency
            or replay._timestamp(proof["checked_at"]) != request.checked_at
            or replay._timestamp(proof["valid_until"]) != report.valid_until
            or not request.checked_at < report.valid_until
            or proof["execution_code_hash"] != readiness.EXECUTION_CODE_HASH
            or proof["registry_hash"] != replay.digest(inputs["registry"])
            or proof["evidence_hashes"]
            != {
                category: readiness.evidence_digest(getattr(bundle, category))
                for category in readiness.CATEGORIES
            }
            or prepared["calendar"] != replay.encode(bundle.calendar.calendar)
        ):
            raise ValueError("readiness no longer reproduces")
        for name in (
            "snapshot_id",
            "snapshot_hash",
            "observation_id",
            "calendar_id",
            "registry_hash",
            "execution_code_hash",
        ):
            if type(proof[name]) is not str or replay._HASH.fullmatch(proof[name]) is None:
                raise ValueError("proof hash invalid")
        reference, sample = prepared["reference"], bundle.market.samples[-1]
        if (
            any(
                reference[name] != replay.encode(value)
                for name, value in {
                    "close": sample.close,
                    "volume": sample.volume,
                    "closes_at": sample.closes_at,
                    "available_at": sample.available_at,
                    "recorded_at": sample.recorded_at,
                }.items()
            )
            or reference["snapshot_id"] != proof["snapshot_id"]
            or reference["input_hash"] != proof["snapshot_hash"]
        ):
            raise ValueError("reference differs from approved last sample")
        _action_window(request, bundle)
        return request, bundle, registry
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, OverflowError):
        raise SourceRejected("BENCHMARK_FROZEN_PROOF_INVALID") from None


def _snapshot(session, row, identity, request, bundle, snapshot_id, now):
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise SourceRejected("BENCHMARK_SNAPSHOT_REQUIRED")
    snapshot = session.get(DataSnapshot, snapshot_id)
    if snapshot is None or (
        snapshot.instrument_id != row.instrument_id
        or snapshot.data_mode != row.data_mode
        or not request.history_end <= snapshot.cutoff <= now
        or snapshot.decision_date
        != request.history_end.astimezone(ZoneInfo(identity.timezone)).date()
        or not isinstance(snapshot.quality, dict)
        or snapshot.quality.get("status") != "valid"
    ):
        raise SourceRejected("BENCHMARK_SNAPSHOT_MISMATCH")
    publication = session.scalar(
        select(Observation)
        .where(
            Observation.snapshot_id == snapshot.id,
            Observation.instrument_id == row.instrument_id,
            Observation.input_hash == snapshot.input_hash,
            Observation.observed_at <= now,
        )
        .order_by(Observation.observed_at, Observation.id)
        .limit(1)
    )
    if publication is None or publication.observed_at < snapshot.cutoff:
        raise SourceRejected("BENCHMARK_SNAPSHOT_UNPUBLISHED")
    supplied = bundle.calendar.calendar
    calendar = session.get(CalendarSnapshot, snapshot.calendar_id)
    if calendar is None or (
        calendar.venue != identity.venue
        or calendar.timezone != identity.timezone
        or calendar.data_mode != row.data_mode
        or not calendar.verified
        or calendar.as_of != supplied.available_at
        or calendar.as_of > now
        or calendar.covered_start
        != supplied.covers_from.astimezone(ZoneInfo(identity.timezone)).date()
        or calendar.covered_end
        != supplied.covers_through.astimezone(ZoneInfo(identity.timezone)).date()
    ):
        raise SourceRejected("BENCHMARK_CALENDAR_SNAPSHOT_MISMATCH")
    try:
        closes = [replay._timestamp(item["close_at"]) for item in calendar.sessions]
        dates = [item["trading_date"] for item in calendar.sessions]
        if closes != [item.closes_at for item in supplied.sessions] or dates != [
            item.closes_at.astimezone(ZoneInfo(identity.timezone)).date().isoformat()
            for item in supplied.sessions
        ]:
            raise ValueError("calendar differs")
    except (ValueError, KeyError, TypeError):
        raise SourceRejected("BENCHMARK_CALENDAR_SNAPSHOT_MISMATCH") from None
    bars = session.execute(
        select(SnapshotBar.position, BarRevision)
        .join(BarRevision, SnapshotBar.bar_id == BarRevision.id)
        .where(SnapshotBar.snapshot_id == snapshot.id)
        .order_by(SnapshotBar.position)
    ).all()
    samples = bundle.market.samples
    if len(bars) != len(samples) or not bars or [p for p, _ in bars] != list(range(len(bars))):
        raise SourceRejected("BENCHMARK_SNAPSHOT_MARKET_MISMATCH")
    for (_, bar), sample in zip(bars, samples, strict=True):
        if (
            bar.instrument_id != row.instrument_id
            or bar.data_mode != row.data_mode
            or bar.currency != row.currency
            or bar.price_basis != "unadjusted"
            or bar.volume_unit != "share"
            or bar.completed_at != sample.closes_at
            or bar.trading_date != sample.closes_at.astimezone(ZoneInfo(identity.timezone)).date()
            or bar.received_at != sample.recorded_at
            or (bar.source_published_at or bar.received_at) != sample.available_at
            or (bar.open, bar.close, bar.volume) != (sample.open, sample.close, sample.volume)
            or bar.received_at > snapshot.cutoff
        ):
            raise SourceRejected("BENCHMARK_SNAPSHOT_MARKET_MISMATCH")
    return snapshot, publication, bars[-1][1]


def load(session, row, *, now, rules):
    """Providers cannot approve themselves, write SQL, or control the server clock."""
    try:
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise SourceRejected("BENCHMARK_TIME_INVALID")
        identity = resume_gate._fixture_gate(session, row)
        subjects.require_execution(identity, row.data_mode)
        registry = deepcopy(TRUSTED_REGISTRY)
        provider = PROVIDERS.get(row.instrument_id)
        if provider is None:
            raise SourceRejected("BENCHMARK_EVIDENCE_MISSING")
        supplied = resume_gate._load_provider(session, row, now, provider)
        if not isinstance(supplied, tuple) or len(supplied) != 3:
            raise SourceRejected("BENCHMARK_PROVIDER_INPUT_INVALID")
        request, bundle = resume_gate._bound_inputs(supplied[:2], identity, now)
        request = replace(request, checked_at=now)
        report = readiness.check_readiness(request, bundle, registry)
        if (
            not subjects.ready_report(report, row.data_mode)
            or report.checked_at != now
            or report.reasons
            or len(report.capabilities) != 4
            or {item.category for item in report.capabilities} != set(readiness.CATEGORIES)
            or any(item.status != "ready" for item in report.capabilities)
            or report.execution_code_hash != readiness.EXECUTION_CODE_HASH
        ):
            raise SourceRejected("BENCHMARK_READINESS_BLOCKED")
        if report.valid_until is None or now >= report.valid_until:
            raise SourceRejected("BENCHMARK_EVIDENCE_EXPIRED")
        if replay.encode(bundle.rules.rules) != replay.encode(rules):
            raise SourceRejected("BENCHMARK_RULES_CHANGED")
        calendar = replay.decode_calendar(replay.encode(bundle.calendar.calendar))
        opening = kernel.next_legal_session(now, calendar)
        if request.execution_end < opening.closes_at:
            raise SourceRejected("BENCHMARK_EXECUTION_COVERAGE_INCOMPLETE")
        _action_window(request, bundle)
        snapshot, publication, bar = _snapshot(
            session, row, identity, request, bundle, supplied[2], now
        )
        proof = {
            "contract": "benchmark-readiness/v1",
            "instrument_id": row.instrument_id,
            "currency": row.currency,
            "data_mode": row.data_mode,
            "checked_at": now,
            "valid_until": report.valid_until,
            "snapshot_id": snapshot.id,
            "snapshot_hash": snapshot.input_hash,
            "observation_id": publication.id,
            "calendar_id": snapshot.calendar_id,
            "evidence_hashes": {
                category: readiness.evidence_digest(getattr(bundle, category))
                for category in readiness.CATEGORIES
            },
            "registry_hash": replay.digest(resume_gate.registry_payload(registry)),
            "execution_code_hash": readiness.EXECUTION_CODE_HASH,
            "inputs": evidence_payload(
                {"request": request, "bundle": bundle, "registry": registry}
            ),
        }
        return replay.encode(
            {
                "calendar": calendar,
                "proof": proof,
                "reference": {
                    "snapshot_id": snapshot.id,
                    "input_hash": snapshot.input_hash,
                    "bar_id": bar.id,
                    "source_id": bar.source_id,
                    "close": bar.close,
                    "closes_at": bar.completed_at,
                    "available_at": bar.source_published_at or bar.received_at,
                    "recorded_at": bar.received_at,
                    "volume": bar.volume,
                },
            }
        )
    except SourceRejected:
        raise
    except subjects.SubjectRejected as error:
        raise SourceRejected(error.code) from None
    except resume_gate.ResumeRejected as error:
        raise SourceRejected(error.code.replace("RESUME_", "BENCHMARK_")) from None
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise SourceRejected("BENCHMARK_INPUT_INVALID") from None
