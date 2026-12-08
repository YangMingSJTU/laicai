"""Opt-in finite public stock-source validation; no DB, Worker, API or publication."""

import os
from datetime import UTC, datetime

import pytest

from laicai.market.providers.stock_profile_transport import (
    FAILURE_EXIT_CODES,
    StockProfileTransportError,
    collect_bounded,
)
from laicai.market.stock_profile_v3_contract import (
    StockProfileRejected,
    admit,
    evidence_digest,
)


def _record_failure(error, record):
    """Future failures retain closed diagnostics, never SDK text or source data."""
    code = vars(error).get("code")
    if type(code) is not str or code not in {
        "STOCK_PROFILE_SOURCE_UNAVAILABLE",
        "STOCK_PROFILE_TIMEOUT",
        "STOCK_PROFILE_RESPONSE_INVALID",
        "STOCK_PROFILE_PAYLOAD_INVALID",
        "STOCK_PROFILE_CLEANUP_UNCONFIRMED",
    }:
        code = "STOCK_PROFILE_SOURCE_UNAVAILABLE"
    stage = getattr(error, "source_stage", None)
    kind = getattr(error, "failure_kind", None)
    known = type(stage) is str and type(kind) is str and (stage, kind) in FAILURE_EXIT_CODES
    record("stock_profile_failure_code", code)
    record("stock_profile_failure_stage", stage if known else "not_available")
    record("stock_profile_failure_kind", kind if known else "not_available")


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("LAICAI_STOCK_PROFILE_SOURCE_ACCEPTANCE") != "1",
    reason="Explicit public stock-profile source acceptance required",
)
def test_exact_bounded_public_stock_profile(record_testsuite_property):
    try:
        batch = admit(collect_bounded(), now=datetime.now(UTC))
    except (StockProfileTransportError, StockProfileRejected) as error:
        _record_failure(error, record_testsuite_property)
        raise
    assert batch.contract == "stock-profile/v3"
    assert batch.parser_version == "600519-display-profile/v3"
    assert batch.company.full_name == "贵州茅台酒股份有限公司"
    assert batch.company.identity_evidence.source_id == "baostock-stock-basic/v1"
    assert batch.quote.close.value is not None and batch.quote.close.value > 0
    assert batch.quote.trade_date is not None
    assert batch.quote.volume_unit == "shares"
    assert batch.quote.turnover_unit == "percent"
    assert batch.financials.queried_year == 2026 and batch.financials.queried_quarter == 2
    assert batch.shares.precision == "rounded_two_decimal_places"
    assert batch.shares.exact_total_shares is batch.shares.market_cap_cny is None
    assert batch.distributions.coverage == "partial"
    assert batch.distributions.ttm_yield.value is None
    for record in batch.distributions.records:
        assert record.status == "reported"
        assert record.implementation_status == record.payment_status == "unverified"
    record_testsuite_property("stock_profile_source_batch", batch.model_dump_json())
    record_testsuite_property("stock_profile_evidence_digest", evidence_digest(batch))
