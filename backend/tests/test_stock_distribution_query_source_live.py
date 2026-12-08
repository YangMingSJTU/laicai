"""Opt-in finite official HTTP query, never a DB/Worker or product publication."""

import os
from datetime import UTC, datetime

import pytest

from laicai.market.providers.stock_distribution_query_transport import collect_bounded
from laicai.market.stock_distribution_query_contract import (
    admit,
    receipt_digest,
    semantic_digest,
)


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("LAICAI_STOCK_DISTRIBUTION_QUERY_SOURCE_ACCEPTANCE") != "1",
    reason="Explicit finite public stock distribution query acceptance required",
)
def test_exact_bounded_official_distribution_query(record_testsuite_property):
    batch = admit(collect_bounded(), now=datetime.now(UTC))
    assert batch.instrument_id == "XSHG:600519"
    assert batch.contract == "sse-stock-distribution-query/v1"
    assert 1 <= len(batch.records) <= 40
    assert batch.semantic_digest == semantic_digest(batch)
    assert batch.receipt_digest == receipt_digest(batch)
    assert tuple(turn.number for turn in batch.rounds) == (1, 2)
    assert all(
        sum(len(page.records) for page in turn.pages) == len(batch.records) for turn in batch.rounds
    )
    assert all(
        record.currency == "CNY" and record.cash_unit == "yuan_per_share"
        for record in batch.records
    )
    assert batch.listing_complete_for_query is True
    assert batch.economic_history_complete == batch.ttm_coverage == "unverified"
    assert batch.server_snapshot_atomicity == "unverified"
    assert batch.ttm_cash_per_share is batch.ttm_yield is None
    record_testsuite_property("stock_distribution_query_batch", batch.model_dump_json())
