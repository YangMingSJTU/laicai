"""Read-only adapter boundary for simulation prerequisites, never account activation."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.execution import readiness as gate
from laicai.market.catalog import CatalogIdentityUnavailable, registered_instrument
from laicai.market.schemas import InstrumentSummary
from laicai.platform.health import database_health


class ReadinessProvider(Protocol):
    """Internal, database-only loader; approvals and the clock are not its authority."""

    def __call__(
        self, session: Session, instrument: InstrumentSummary, checked_at: datetime
    ) -> tuple[gate.ReadinessRequest, gate.EvidenceBundle]: ...


# Deliberately no live adapter or approval. No HTTP endpoint can populate these registries.
READINESS_PROVIDERS: Mapping[str, ReadinessProvider] = MappingProxyType({})
TRUSTED_REGISTRY = gate.TrustedRegistry()
LIMITS = (
    "DATA_PREREQUISITES_ONLY_NOT_ACCOUNT_ACTIVATION",
    "SIMULATION_NOT_IMPLEMENTED",
    "RECHECK_BEFORE_EACH_ORDER",
    "FREE_AUTOMATIC_SOURCES_ONLY",
    "SINGLE_CURRENCY_CASH_LONG_ONLY",
)


class ReadinessUnavailable(Exception):
    def __init__(self, code: str, status: int = 503):
        self.code = code
        self.status = status
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def stamp(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def base_result(instrument: InstrumentSummary, checked_at: datetime) -> dict:
    return {
        "instrument_id": instrument.id,
        "venue": instrument.venue,
        "currency": instrument.currency,
        "timezone": instrument.timezone,
        "verification_status": instrument.verification_status,
        "checked_at": stamp(checked_at),
        "simulation_enabled": False,
        "fixture_data_ready": False,
        "execution_code_hash": gate.EXECUTION_CODE_HASH,
        "limits": list(LIMITS),
    }


def unavailable(instrument: InstrumentSummary, checked_at: datetime, code: str) -> dict:
    # There is no request window until a trusted provider actually supplies evidence.
    return {
        **base_result(instrument, checked_at),
        "status": "blocked",
        "data_mode": "unavailable",
        "formal_data_ready": False,
        "valid_until": None,
        "next_session": None,
        "capabilities": [
            {"category": category, "status": "blocked", "evidence_id": None, "valid_until": None}
            for category in gate.CATEGORIES
        ],
        "reasons": [
            {"category": category, "code": code, "evidence_id": None}
            for category in gate.CATEGORIES
        ],
    }


def bound_inputs(
    supplied: object, instrument: InstrumentSummary, checked_at: datetime
) -> tuple[gate.ReadinessRequest, gate.EvidenceBundle]:
    if not isinstance(supplied, tuple) or len(supplied) != 2:
        raise ReadinessUnavailable("READINESS_PROVIDER_INPUT_INVALID")
    request, bundle = supplied
    if not isinstance(request, gate.ReadinessRequest) or not isinstance(
        bundle, gate.EvidenceBundle
    ):
        raise ReadinessUnavailable("READINESS_PROVIDER_INPUT_INVALID")
    expected = (instrument.id, instrument.venue, instrument.currency, instrument.timezone, "real")
    if (
        request.instrument_id,
        request.venue,
        request.currency,
        request.timezone,
        request.data_mode,
    ) != expected or request.test_scope is not False:
        raise ReadinessUnavailable("READINESS_PROVIDER_IDENTITY_MISMATCH")
    for category in gate.CATEGORIES:
        item = getattr(bundle, category)
        if item is None:
            continue
        proof = getattr(item, "proof", None)
        if not isinstance(proof, gate.Evidence):
            raise ReadinessUnavailable("READINESS_PROVIDER_INPUT_INVALID")
        if (proof.instrument_id, proof.venue, proof.currency, proof.data_mode) != (
            instrument.id,
            instrument.venue,
            instrument.currency,
            "real",
        ):
            raise ReadinessUnavailable("READINESS_PROVIDER_IDENTITY_MISMATCH")
        if category == "calendar" and getattr(item, "timezone", None) != instrument.timezone:
            raise ReadinessUnavailable("READINESS_PROVIDER_IDENTITY_MISMATCH")
    # A provider may select a historical window, but cannot backdate the decision clock.
    return replace(request, checked_at=checked_at), bundle


def public_result(instrument: InstrumentSummary, checked_at: datetime, report) -> dict:
    if (
        not isinstance(report, gate.ReadinessReport)
        or report.data_mode != "real"
        or report.fixture_data_ready
        or report.status not in ("blocked", "data_ready")
        or report.formal_data_ready != (report.status == "data_ready")
    ):
        raise ReadinessUnavailable("READINESS_PROVIDER_INPUT_INVALID")
    # Explicit allowlist: no market samples, corporate events, proofs or adapter payloads.
    return {
        **base_result(instrument, checked_at),
        "status": report.status,
        "data_mode": "real",
        "formal_data_ready": report.formal_data_ready,
        "limits": list(dict.fromkeys((*LIMITS, *report.limits))),
        "valid_until": stamp(report.valid_until),
        "next_session": (
            {
                "opens_at": stamp(report.next_session.opens_at),
                "closes_at": stamp(report.next_session.closes_at),
            }
            if report.next_session is not None
            else None
        ),
        "capabilities": [
            {
                "category": item.category,
                "status": item.status,
                "evidence_id": item.evidence_id,
                "valid_until": stamp(item.valid_until),
            }
            for item in report.capabilities
        ],
        "reasons": [
            {"category": item.category, "code": item.code, "evidence_id": item.evidence_id}
            for item in report.reasons
        ],
    }


def get_readiness(instrument: InstrumentSummary, engine: Engine | None) -> dict:
    checked_at = utc_now()
    if instrument.id.startswith("TEST:") or instrument.verification_status == "fixture":
        raise ReadinessUnavailable("FIXTURE_NOT_ALLOWED", 403)
    if engine is None:
        if READINESS_PROVIDERS.get(instrument.id) is None:
            return unavailable(instrument, checked_at, "EVIDENCE_MISSING")
        raise ReadinessUnavailable("READINESS_STORAGE_UNAVAILABLE")
    try:
        if database_health(engine).status != "ready":
            raise ReadinessUnavailable("READINESS_STORAGE_UNAVAILABLE")
        with Session(engine) as session, session.begin():
            # Adapters cannot accidentally persist ingestion or create an account during GET.
            session.execute(text("SET TRANSACTION READ ONLY"))
            # Match /instruments: the configured candidate is not the registered
            # identity. Resolve it even with no provider, using this same read-only
            # transaction, so verified identity does not become false UI failure.
            instrument = registered_instrument(session, instrument)
            if instrument.id.startswith("TEST:") or instrument.verification_status == "fixture":
                raise ReadinessUnavailable("FIXTURE_NOT_ALLOWED", 403)
            provider = READINESS_PROVIDERS.get(instrument.id)
            if provider is None:
                return unavailable(instrument, checked_at, "EVIDENCE_MISSING")
            if instrument.verification_status != "verified":
                return unavailable(instrument, checked_at, "IDENTITY_NOT_VERIFIED")
            request, bundle = bound_inputs(
                provider(session, instrument.model_copy(deep=True), checked_at),
                instrument,
                checked_at,
            )
            report = gate.check_readiness(request, bundle, TRUSTED_REGISTRY)
            return public_result(instrument, checked_at, report)
    except ReadinessUnavailable:
        raise
    except CatalogIdentityUnavailable:
        raise ReadinessUnavailable("READINESS_IDENTITY_UNAVAILABLE") from None
    except SQLAlchemyError:
        raise ReadinessUnavailable("READINESS_STORAGE_UNAVAILABLE") from None
    except Exception:
        # Adapter details may contain credentials or licensed input. Never echo exceptions.
        raise ReadinessUnavailable("READINESS_PROVIDER_UNAVAILABLE") from None
