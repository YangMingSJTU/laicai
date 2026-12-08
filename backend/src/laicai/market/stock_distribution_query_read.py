"""SELECT-only fixed snapshot/receipt reads, with no source imports or jobs."""

from datetime import UTC, datetime

from laicai.market import stock_distribution_queries as storage
from laicai.market.stock_distribution_query_read_contract import (
    StockDistributionQueryReadRejected,
    decode_cursor,
    empty_query,
    project_query,
)


def utc_now():
    return datetime.now(UTC)


def load_page(session, instrument_id, *, limit=5, cursor=None, now=None):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise StockDistributionQueryReadRejected("STOCK_DISTRIBUTION_QUERY_LIMIT_INVALID", 422)
    context = decode_cursor(cursor, limit=limit) if cursor is not None else None
    checked_at = now if now is not None else utc_now()
    with session.no_autoflush:
        loaded = storage.load_query(
            session,
            instrument_id,
            snapshot_id=context["snapshot_id"] if context else None,
            receipt_id=context["receipt_id"] if context else None,
            now=checked_at,
        )
        if loaded is None:
            if context is not None:
                raise StockDistributionQueryReadRejected(
                    "STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH", 409
                )
            return empty_query(checked_at=checked_at)
        return project_query(
            loaded, checked_at=checked_at, limit=limit, offset=context["offset"] if context else 0
        )
