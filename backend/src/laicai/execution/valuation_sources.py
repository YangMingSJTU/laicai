"""Independent, server-only authorization of point-in-time valuation inputs.

An adapter can load data but cannot approve itself. Nothing is enabled by
default. Account mode and exact identity remain separate from source approval.
"""

import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from types import MappingProxyType
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.execution import kernel, replay, subjects, valuation
from laicai.execution.resume_gate import AccountContext, registry_payload
from laicai.market.models import BarRevision, DataSnapshot, Observation, SnapshotBar


class SourceRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class CalendarReceipt:
    source_id: str
    input_hash: str
    calendar: kernel.Calendar
    recorded_at: datetime
    timezone: str


@dataclass(frozen=True)
class ValuationInput:
    as_of: datetime
    calendar: CalendarReceipt
    prices: tuple[valuation.PriceReceipt, ...] = ()
    actions: valuation.ActionCoverage | None = None


@dataclass(frozen=True)
class Approval:
    category: str
    source_id: str
    normalized_hash: str
    instrument_id: str
    currency: str
    timezone: str
    data_mode: str
    approved_at: datetime
    valid_from: datetime
    valid_through: datetime
    max_age: timedelta


PROVIDERS: Mapping[str, object] = MappingProxyType({})
TRUSTED_REGISTRY: tuple[Approval, ...] = ()


def input_digest(value):
    return replay.digest(registry_payload(value))


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise SourceRejected("VALUATION_INPUT_TIME_INVALID")
    return value


def _load(session, row, now, provider):
    context = AccountContext(
        **{field.name: deepcopy(getattr(row, field.name)) for field in fields(AccountContext)}
    )
    try:
        with session.get_bind().engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(bind=connection, join_transaction_mode="rollback_only") as loader:
                return deepcopy(provider(loader, context, now))
    except SQLAlchemyError:
        raise SourceRejected("VALUATION_PROVIDER_STORAGE_UNAVAILABLE") from None
    except Exception:
        raise SourceRejected("VALUATION_PROVIDER_UNAVAILABLE") from None


def _approved(registry, category, receipt, identity, as_of, now):
    matches = [
        item
        for item in registry
        if isinstance(item, Approval)
        and (item.category, item.source_id, item.normalized_hash)
        == (category, receipt.source_id, input_digest(receipt))
        and (item.instrument_id, item.currency, item.timezone, item.data_mode)
        == (identity.id, identity.currency, identity.timezone, subjects.mode_for(identity.id))
    ]
    # Multiple matching policies are ambiguous, not an opportunity to choose
    # the most permissive freshness period.
    if len(matches) != 1:
        return False
    item = matches[0]
    return (
        (item.instrument_id, item.currency, item.timezone, item.data_mode)
        == (identity.id, identity.currency, identity.timezone, subjects.mode_for(identity.id))
        and _time(item.approved_at) <= now
        and _time(item.valid_from) <= as_of < _time(item.valid_through)
        and now < item.valid_through
        and isinstance(item.max_age, timedelta)
        and item.max_age > timedelta(0)
        and _time(receipt.recorded_at) <= now < receipt.recorded_at + item.max_age
    )


def _bar_matches(session, row, receipt, as_of, now, timezone):
    snapshot = session.get(DataSnapshot, receipt.snapshot_id)
    bar = session.get(BarRevision, receipt.bar_id)
    price = receipt.price
    if snapshot is None or bar is None:
        return False
    member = session.scalar(
        select(SnapshotBar.bar_id).where(
            SnapshotBar.snapshot_id == snapshot.id, SnapshotBar.bar_id == bar.id
        )
    )
    publication = session.scalar(
        select(Observation.id)
        .where(
            Observation.snapshot_id == snapshot.id,
            Observation.instrument_id == row.instrument_id,
            Observation.input_hash == snapshot.input_hash,
            Observation.observed_at <= now,
        )
        .limit(1)
    )
    return (
        member == bar.id
        and publication is not None
        and snapshot.instrument_id == bar.instrument_id == price.instrument_id == row.instrument_id
        and snapshot.data_mode == bar.data_mode == row.data_mode
        and bar.currency == price.currency == row.currency
        and snapshot.input_hash == receipt.input_hash
        and snapshot.quality.get("status") == "valid"
        and as_of <= snapshot.cutoff <= now
        and snapshot.decision_date
        == bar.trading_date
        == as_of.astimezone(ZoneInfo(timezone)).date()
        and bar.completed_at == price.as_of == as_of
        and bar.close == price.amount
        and bar.source_id == receipt.source_id
        and bar.price_basis == "unadjusted"
        and price.basis == "raw"
        and (bar.source_published_at or bar.received_at) == price.available_at
        and bar.received_at == receipt.recorded_at
        and price.available_at <= receipt.recorded_at <= snapshot.cutoff
    )


def load(session, row, *, now):
    """Return accepted inputs and reproducible gate provenance, without writes."""
    _time(now)
    try:
        identity = subjects.source_subject(session, row)
    except subjects.SubjectRejected as error:
        raise SourceRejected(error.code) from None
    registry = deepcopy(TRUSTED_REGISTRY)
    provider = PROVIDERS.get(row.instrument_id)
    if provider is None:
        raise SourceRejected("VALUATION_EVIDENCE_MISSING")
    supplied = _load(session, row, now, provider)
    if not isinstance(supplied, ValuationInput) or not isinstance(
        supplied.calendar, CalendarReceipt
    ):
        raise SourceRejected("VALUATION_INPUT_INVALID")
    as_of, receipt = _time(supplied.as_of), supplied.calendar
    if (
        not isinstance(receipt.source_id, str)
        or not receipt.source_id.strip()
        or not isinstance(receipt.input_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", receipt.input_hash) is None
    ):
        raise SourceRejected("VALUATION_CALENDAR_INPUT_INVALID")
    calendar = replay.decode_calendar(replay.encode(receipt.calendar))
    if (
        receipt.timezone != identity.timezone
        or not _approved(registry, "calendar", receipt, identity, as_of, now)
        or receipt.recorded_at < calendar.available_at
        or not row.created_at <= as_of <= now <= calendar.covers_through
        or not calendar.covers_from <= as_of
    ):
        raise SourceRejected("VALUATION_CALENDAR_UNAPPROVED")
    completed = [item.closes_at for item in calendar.sessions if item.closes_at <= now]
    if not completed or as_of != max(completed):
        raise SourceRejected("VALUATION_CLOSE_MISMATCH")
    if not isinstance(supplied.prices, tuple) or any(
        not isinstance(item, valuation.PriceReceipt) for item in supplied.prices
    ):
        raise SourceRejected("VALUATION_PRICE_INPUT_INVALID")
    if len({item.price.instrument_id for item in supplied.prices}) != len(supplied.prices):
        raise SourceRejected("VALUATION_DUPLICATE_PRICE")
    accepted, reasons = [], []
    for price in supplied.prices:
        if not _bar_matches(session, row, price, as_of, now, identity.timezone):
            raise SourceRejected("VALUATION_SNAPSHOT_PRICE_MISMATCH")
        if _approved(registry, "market", price, identity, as_of, now):
            accepted.append(price)
        else:
            reasons.append("VALUATION_MARKET_UNAPPROVED")
    actions = supplied.actions
    if actions is not None:
        if not isinstance(actions, valuation.ActionCoverage):
            raise SourceRejected("VALUATION_ACTION_INPUT_INVALID")
        if not _approved(registry, "actions", actions, identity, as_of, now):
            actions = None
            reasons.append("VALUATION_ACTIONS_UNAPPROVED")
    inputs = {
        "contract": "valuation-input/v1",
        "supplied": replay.encode(supplied),
        "registry": registry_payload(registry),
        "accepted_prices": replay.encode(tuple(accepted)),
        "accepted_actions": replay.encode(actions),
        "reasons": list(dict.fromkeys(reasons)),
    }
    return supplied.as_of, tuple(accepted), actions, tuple(inputs["reasons"]), inputs
