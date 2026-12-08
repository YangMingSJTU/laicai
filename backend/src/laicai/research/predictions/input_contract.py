"""Read-only verification of sealed market inputs; no I/O, clock or signal calculation.

Canonical hashes intentionally match the existing market publication contract. A
hash binds its documented fields; it is not a signature of the raw source response.
Live issuance policy and historical maturity policy belong to their callers.
"""

import hashlib
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from laicai.market import source_policy
from laicai.market.baostock_review import CALENDAR_EVIDENCE_HASH, CALENDAR_ID
from laicai.market.calendars import calendar_from_rows
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    BarInput,
    CalendarInput,
    SourceEvidence,
    digest,
    utc_string,
)


class InputRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _guard(code):
    def decorate(function):
        @wraps(function)
        def checked(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except InputRejected:
                raise
            except (ValidationError, ValueError, TypeError, AttributeError, KeyError):
                raise InputRejected(code) from None

        return checked

    return decorate


def _aware(*values):
    if any(not isinstance(value, datetime) or value.utcoffset() is None for value in values):
        raise InputRejected("NAIVE_TIME")


def _identity(identity, mode):
    if (
        mode not in ("real", "fixture")
        or not isinstance(identity.id, str)
        or (mode == "fixture") != identity.id.startswith("TEST:")
        or identity.id.partition(":")[0] != identity.venue
        or (mode == "fixture" and identity.venue != "TEST")
    ):
        raise InputRejected("INPUT_MODE_MISMATCH")
    if mode == "real" and identity.verification_status != "verified":
        raise InputRejected("IDENTITY_NOT_VERIFIED")


@_guard("CALENDAR_INVALID")
def validate_calendar_seal(stored, *, identity, mode: str, evidence_cutoff: datetime):
    _aware(evidence_cutoff, stored.as_of)
    _identity(identity, mode)
    if not isinstance(stored.evidence, dict) or stored.evidence.get("verified") is not True:
        raise InputRejected("CALENDAR_UNVERIFIED")
    calendar = CalendarInput.model_validate({**stored.evidence, "sessions": stored.sessions})
    if (
        stored.data_mode != mode
        or stored.verified is not True
        or any(
            getattr(stored, key) != getattr(calendar, key)
            for key in ("venue", "timezone", "covered_start", "covered_end", "as_of", "verified")
        )
        or identity.venue != calendar.venue
        or identity.timezone != calendar.timezone
        or stored.id != digest({"mode": mode, **calendar.model_dump(mode="json")})
    ):
        raise InputRejected("CALENDAR_BINDING_MISMATCH")
    if calendar.as_of > evidence_cutoff:
        raise InputRejected("EVIDENCE_NOT_YET_AVAILABLE")
    if calendar.covered_start > calendar.covered_end:
        raise InputRejected("CALENDAR_COVERAGE_INCOMPLETE")
    zone = ZoneInfo(calendar.timezone)
    days = [item.trading_date for item in calendar.sessions]
    closes = [item.close_at for item in calendar.sessions]
    if not 1 <= len(days) <= 10000 or days != sorted(set(days)) or closes != sorted(set(closes)):
        raise InputRejected("CALENDAR_ORDER_INVALID")
    if any(
        not calendar.covered_start <= item.trading_date <= calendar.covered_end
        or item.close_at.astimezone(zone).date() != item.trading_date
        for item in calendar.sessions
    ) or any(not isinstance(ref, str) or not ref.strip() for ref in calendar.evidence_refs):
        raise InputRejected("CALENDAR_INVALID")
    if mode == "real":
        if (
            source_policy.REAL_CALENDAR_APPROVALS.get(calendar.calendar_id)
            != calendar.evidence_hash
        ):
            raise InputRejected("CALENDAR_NOT_APPROVED")
        # The approved hash names reviewed evidence, not arbitrary self-consistent
        # sessions. Recheck the sole currently reviewed calendar without networking.
        if (calendar.calendar_id, calendar.evidence_hash) != (CALENDAR_ID, CALENDAR_EVIDENCE_HASH):
            raise InputRejected("CALENDAR_REVIEW_UNAVAILABLE")
        if (calendar.covered_start, calendar.covered_end) != (date(2026, 1, 1), date(2026, 12, 31)):
            raise InputRejected("CALENDAR_COVERAGE_INCOMPLETE")
        days_set = set(days)
        year = calendar.covered_start.year
        start = calendar.covered_start
        checked = calendar_from_rows(
            [
                {
                    "calendar_date": (start + timedelta(days=offset)).isoformat(),
                    "is_trading_day": "1" if start + timedelta(days=offset) in days_set else "0",
                }
                for offset in range((calendar.covered_end - start).days + 1)
            ],
            now=calendar.as_of,
            year=year,
            evidence_hash=calendar.evidence_hash,
            evidence_refs=calendar.evidence_refs,
        )
        if checked != calendar:
            raise InputRejected("CALENDAR_REVIEW_MISMATCH")
    return calendar


@_guard("BAR_INVALID")
def validate_bar_seal(
    bar, *, identity, calendar: CalendarInput, mode: str, receipt_cutoff: datetime
):
    _aware(receipt_cutoff, bar.completed_at, bar.received_at)
    _identity(identity, mode)
    calendar = CalendarInput.model_validate(calendar.model_dump())
    if bar.instrument_id != identity.id or bar.data_mode != mode:
        raise InputRejected("INPUT_MODE_MISMATCH")
    if not isinstance(bar.source_evidence, dict):
        raise InputRejected("SOURCE_EVIDENCE_INVALID")
    evidence = SourceEvidence.model_validate(bar.source_evidence)
    if (
        evidence.source_id != bar.source_id
        or evidence.normalization_version != bar.normalization_version
        or evidence.price_basis != bar.price_basis
        or evidence.currency != bar.currency
        or evidence.volume_unit != bar.volume_unit
        or evidence.currency != identity.currency
    ):
        raise InputRejected("SOURCE_BINDING_MISMATCH")
    flags = ("identity_verified", "usage_verified", "units_verified", "completion_verified")
    if any(type(bar.source_evidence.get(key)) is not bool for key in flags):
        raise InputRejected("SOURCE_EVIDENCE_INVALID")
    if mode == "real" and (
        any(bar.source_evidence[key] is not True for key in flags)
        or source_policy.REAL_SOURCE_APPROVALS.get(evidence.source_id) != evidence.evidence_hash
    ):
        raise InputRejected("SOURCE_NOT_VERIFIED")
    if evidence.reviewed_at > receipt_cutoff:
        raise InputRejected("EVIDENCE_NOT_YET_AVAILABLE")
    if not evidence.covered_start <= bar.trading_date <= evidence.covered_end:
        raise InputRejected("SOURCE_COVERAGE_INCOMPLETE")
    if any(not isinstance(ref, str) or not ref.strip() for ref in evidence.evidence_refs):
        raise InputRejected("SOURCE_EVIDENCE_INVALID")
    BarInput.model_validate(
        {
            "trading_date": bar.trading_date,
            **{
                key: getattr(bar, key)
                for key in ("open", "high", "low", "close", "volume", "turnover")
            },
            "completed_at": bar.completed_at,
            "received_at": bar.received_at,
            "source_published_at": bar.source_published_at,
            "raw_hash": bar.raw_hash,
        }
    )
    closes = {item.trading_date: item.close_at for item in calendar.sessions}
    close_at = closes.get(bar.trading_date)
    if (
        close_at is None
        or not calendar.covered_start <= bar.trading_date <= calendar.covered_end
        or not close_at <= bar.completed_at <= bar.received_at <= receipt_cutoff
    ):
        raise InputRejected("INVALID_PRICE_EVIDENCE")
    if bar.source_published_at is not None:
        _aware(bar.source_published_at)
        if not bar.completed_at <= bar.source_published_at <= bar.received_at:
            raise InputRejected("PUBLICATION_TIME_INVALID")
    if not (
        0 < bar.low <= bar.open <= bar.high
        and bar.low <= bar.close <= bar.high
        and bar.volume >= 0
        and bar.turnover >= 0
    ):
        raise InputRejected("BAR_INVALID")
    content_hash = digest(
        {
            "instrument_id": identity.id,
            "data_mode": mode,
            "source_id": evidence.source_id,
            "evidence_hash": evidence.evidence_hash,
            "normalization_version": evidence.normalization_version,
            "currency": evidence.currency,
            "volume_unit": evidence.volume_unit,
            "price_basis": evidence.price_basis,
            "trading_date": bar.trading_date.isoformat(),
            **{
                key: str(getattr(bar, key).normalize())
                for key in ("open", "high", "low", "close", "volume", "turnover")
            },
            "completed_at": utc_string(bar.completed_at),
        }
    )
    if bar.content_hash != content_hash or bar.id != digest(
        {"instrument": identity.id, "bar": content_hash}
    ):
        raise InputRejected("BAR_HASH_MISMATCH")
    return evidence


@_guard("SEALED_INPUT_MISMATCH")
def validate_snapshot_seal(
    snapshot,
    source_observation,
    members: Sequence,
    *,
    identity,
    calendar: CalendarInput,
    known_at: datetime,
):
    _aware(known_at, snapshot.cutoff, source_observation.observed_at)
    mode = snapshot.data_mode
    _identity(identity, mode)
    if (
        snapshot.instrument_id != identity.id
        or snapshot.calendar_id != digest({"mode": mode, **calendar.model_dump(mode="json")})
        or source_observation.instrument_id != snapshot.instrument_id
        or source_observation.strategy_version_id != STRATEGY_ID
        or source_observation.snapshot_id != snapshot.id
        or source_observation.decision_date != snapshot.decision_date
        or source_observation.input_hash != snapshot.input_hash
        or source_observation.status not in ("bullish", "neutral")
        or source_observation.kind not in ("formal", "initialization", "backfill", "revision")
        or snapshot.quality.get("status") != "valid"
        or snapshot.quality.get("price_basis") != "unadjusted"
    ):
        raise InputRejected("SEALED_INPUT_MISMATCH")
    if not snapshot.cutoff <= source_observation.observed_at <= known_at:
        raise InputRejected("FUTURE_INPUT")
    bars = tuple(row[1] for row in members)
    if (
        not 1 <= len(bars) <= 5000
        or type(snapshot.quality.get("sample_count")) is not int
        or snapshot.quality["sample_count"] != len(bars)
        or any(type(row[0]) is not int for row in members)
        or [row[0] for row in members] != list(range(len(bars)))
        or len({bar.id for bar in bars}) != len(bars)
    ):
        raise InputRejected("SNAPSHOT_MEMBERSHIP_MISMATCH")
    dates = [bar.trading_date for bar in bars]
    sessions = {item.trading_date: item.close_at for item in calendar.sessions}
    if (
        dates != sorted(set(dates))
        or dates[-1] != snapshot.decision_date
        or dates != [day for day in sessions if dates[0] <= day <= snapshot.decision_date]
        or snapshot.decision_date not in sessions
        or snapshot.cutoff < sessions[snapshot.decision_date]
    ):
        raise InputRejected("TRADING_DAY_GAP")
    for bar in bars:
        validate_bar_seal(
            bar, identity=identity, calendar=calendar, mode=mode, receipt_cutoff=snapshot.cutoff
        )
    original_hash = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": snapshot.calendar_id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": snapshot.decision_date.isoformat(),
        }
    )
    if (
        snapshot.input_hash != original_hash
        or snapshot.id
        != digest({"input_hash": original_hash, "cutoff": utc_string(snapshot.cutoff)})
        or source_observation.id
        != digest(
            {
                "input_hash": original_hash,
                "instrument": identity.id,
                "kind": source_observation.kind,
            }
        )
    ):
        raise InputRejected("SNAPSHOT_HASH_MISMATCH")
    return bars


CODE_HASH = hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest()
