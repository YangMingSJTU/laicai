"""Opt-in finite official-document collection; no database, Worker or service."""

import os

import pytest

from laicai.market.profile_contract import FundProfileBatch
from laicai.market.providers.sse_profiles import collect_bounded


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("LAICAI_FUND_PROFILE_SOURCE_ACCEPTANCE") != "1",
    reason="Explicit official fund-profile source acceptance required",
)
def test_bounded_official_report_collection(record_testsuite_property):
    batch = collect_bounded()
    assert FundProfileBatch.model_validate_json(batch.model_dump_json()) == batch
    assert batch.report.evidence_pages == (5, 6, 30)
    assert batch.full_name == "华泰柏瑞沪深300交易型开放式指数证券投资基金"
    assert batch.benchmark == "沪深300指数"
    assert batch.fee_effective_from is None
    assert batch.report.audited is False
    record_testsuite_property("fund_profile_source_batch", batch.model_dump_json())
