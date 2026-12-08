"""Synthetic, source-free inputs for the independent query read family."""

from copy import deepcopy
from datetime import timedelta

from stock_distribution_query_support import query_documents

from laicai.market.providers.stock_distribution_query import parse_query


def loaded_query(total=9, *, later=False):
    parts = query_documents(total)
    original = parse_query(**parts)
    recorded = original.completed_at + timedelta(seconds=1)
    current = original
    if later:
        later_parts = deepcopy(parts)
        for key in ("started_at", "completed_at", "now"):
            later_parts[key] += timedelta(seconds=60)
        for document in later_parts["documents"]:
            document["received_at"] += timedelta(seconds=60)
        current = parse_query(**later_parts)
    return {
        "snapshot": {
            "id": original.semantic_digest,
            "instrument_id": original.instrument_id,
            "started_at": original.started_at,
            "completed_at": original.completed_at,
            "recorded_at": recorded,
        },
        "receipt": {
            "id": current.receipt_digest,
            "instrument_id": current.instrument_id,
            "snapshot_id": current.semantic_digest,
            "ordinal": 2 if later else 1,
            "started_at": current.started_at,
            "completed_at": current.completed_at,
            "recorded_at": current.completed_at + timedelta(seconds=1),
        },
        "batch": current,
        "original_batch": original,
    }
