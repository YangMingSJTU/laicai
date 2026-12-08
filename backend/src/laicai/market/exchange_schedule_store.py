"""Session-only source reference storage; callers own transactions and permissions.

The independently supplied source contract admits the four original documents.
The database supplies registration time. Reads never collect, repair, flush or
fall back from a bad newest row; repeated IDs retain their original timestamp.
"""

import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from laicai.market import exchange_schedule_contract as contract
from laicai.market.exchange_schedule_models import MarketExchangeScheduleReceipt as Receipt

_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)


class ExchangeScheduleStorageRejected(ValueError):
    def __init__(self):
        self.code = "EXCHANGE_SCHEDULE_STORAGE_INVALID"
        super().__init__(self.code)


def utc_now():
    return datetime.now(UTC)


def _time(value):
    if type(value) is not datetime or value.utcoffset() is None:
        raise ExchangeScheduleStorageRejected()
    return value.astimezone(UTC)


def _payload(value):
    try:
        validated = contract.validate_payload(value)
        identity = contract.payload_id(validated)
        if (
            type(validated) is not dict
            or type(identity) is not str
            or not _HASH.fullmatch(identity)
        ):
            raise ValueError
        return validated, identity
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise ExchangeScheduleStorageRejected() from None


def _reference(row, checked_at):
    try:
        payload, identity = _payload(row.payload)
        recorded_at = _time(row.recorded_at)
        if row.id != identity or row.payload != payload:
            raise ValueError
        return contract.public_reference(payload, recorded_at, _time(checked_at))
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise ExchangeScheduleStorageRejected() from None


def store_schedule_reference(session, payload) -> str:
    """Append once without commit; returned ID alone does not prove publication."""
    validated, identity = _payload(payload)
    try:
        # Source clocks must already be in the past before the first write. The
        # persisted registration clock still comes only from PostgreSQL.
        before_insert = _time(utc_now())
        contract.public_reference(validated, before_insert, before_insert)
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise ExchangeScheduleStorageRejected() from None
    with session.no_autoflush:
        session.execute(
            insert(Receipt)
            .values(id=identity, payload=validated)
            .on_conflict_do_nothing(index_elements=[Receipt.id])
        )
        row = session.scalar(
            select(Receipt).where(Receipt.id == identity).execution_options(populate_existing=True)
        )
        if row is None or row.payload != validated:
            raise ExchangeScheduleStorageRejected()
        _reference(row, row.recorded_at)
        return identity


def get_schedule_reference(session, checked_at) -> dict | None:
    """Read exactly the physical latest receipt in the caller's read-only snapshot."""
    checked = _time(checked_at)
    with session.no_autoflush:
        row = session.scalar(
            select(Receipt)
            .order_by(Receipt.recorded_at.desc(), Receipt.id.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _reference(row, checked)
