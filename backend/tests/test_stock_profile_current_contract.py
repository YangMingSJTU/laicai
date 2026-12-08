"""Current collection semantics and exact immutable historical fact routing."""

import hashlib
from datetime import date

import pytest
from test_stock_profile_contract import NOW, change_sse, documents, parse

from laicai.market import stock_profile_contract as frozen
from laicai.market import stock_profile_facts as facts
from laicai.market import stock_profile_v3_contract as current
from laicai.market.distribution_contract import digest

PATHS = (
    ("company", "evidence"),
    ("company", "identity_evidence"),
    ("shares", "evidence"),
    ("quote", "evidence"),
    ("financials", "evidence"),
    ("industry", "evidence"),
    ("distributions", "evidence"),
)


def synthetic_legacy_batch():
    """Independent v1 validator input, NOT a relabelled v2 or source receipt."""
    urls = {
        "sse-stock-company/v1": frozen.SSE_REQUEST_URLS["company"],
        "sse-stock-shares/v1": frozen.SSE_REQUEST_URLS["shares"],
        "sse-stock-distributions/v1": frozen.SSE_REQUEST_URLS["distributions"],
        "baostock-stock-basic/v1": "https://www.baostock.com/mainContent?file=stockBasic.md",
        "baostock-stock-quote/v1": "https://www.baostock.com/mainContent?file=stockKData.md",
        "baostock-stock-profit/v1": "https://www.baostock.com/mainContent?file=pythonAPI.md",
        "baostock-stock-industry/v1": "https://www.baostock.com/mainContent?file=stockIndustry.md",
    }

    def evidence(source):
        return frozen.StockEvidence(
            source_id=source,
            evidence_url=urls[source],
            body_sha256=hashlib.sha256(f"TEST:synthetic-legacy:{source}".encode()).hexdigest(),
            received_at=NOW,
        )

    def absent(reason="no_rows"):
        return frozen.StockNumber(value=None, unknown_reason=reason)

    return frozen.admit(
        frozen.StockProfileBatch(
            received_at=NOW,
            company=frozen.StockCompany(
                full_name="贵州茅台酒股份有限公司",
                short_name="贵州茅台",
                listing_date=date(2001, 8, 27),
                market_board="主板A",
                region="TEST 合成区域",
                industry="TEST 合成行业",
                industry_classification="中国上市公司协会行业分类",
                evidence=evidence("sse-stock-company/v1"),
                identity_evidence=evidence("baostock-stock-basic/v1"),
            ),
            shares=frozen.StockShares(
                as_of=date(2026, 10, 19),
                reported_total=absent("not_reported"),
                evidence=evidence("sse-stock-shares/v1"),
            ),
            quote=frozen.StockQuote(
                trade_date=None,
                close=absent(),
                pe_ttm=absent(),
                pb_mrq=absent(),
                volume=absent(),
                turnover=absent(),
                evidence=evidence("baostock-stock-quote/v1"),
            ),
            financials=frozen.StockFinancials(
                period_end=None,
                published_on=None,
                revenue=absent(),
                net_profit=absent(),
                evidence=evidence("baostock-stock-profit/v1"),
            ),
            industry=frozen.StockIndustry(
                name=None,
                code=None,
                updated_on=None,
                classification="证监会行业分类",
                unknown_reason="no_rows",
                evidence=evidence("baostock-stock-industry/v1"),
            ),
            distributions=frozen.StockDistributions(
                records=(
                    frozen.StockDistribution(
                        record_date=date(2026, 10, 17),
                        ex_date=date(2026, 10, 18),
                        gross_cash_per_share="1.00",
                        net_cash_per_share=absent("tax_treatment_varies"),
                    ),
                ),
                total_reported=1,
                ttm_yield=absent("coverage_unverified"),
                evidence=evidence("sse-stock-distributions/v1"),
            ),
        ),
        now=NOW,
    )


def test_current_new_parser_has_only_reported_unverified_rows_and_seven_v3_evidences():
    batch = parse()
    assert type(batch) is current.StockProfileBatch
    assert batch.contract == "stock-profile/v3"
    assert batch.parser_version == "600519-display-profile/v3"
    payload = batch.model_dump(mode="json")
    assert len(PATHS) == 7
    for section, key in PATHS:
        evidence = payload[section][key]
        assert evidence["parser_version"] == "600519-display-profile/v3"
        assert evidence["source_id"].endswith("/v1")
    for record in payload["distributions"]["records"]:
        assert record["status"] == "reported"
        assert record["implementation_status"] == record["payment_status"] == "unverified"
        assert record["payment_date"] is record["announced_on"] is None
        assert record["net_cash_per_share"]["unknown_reason"] == "tax_treatment_varies"
        assert record["cash_unit"] == "yuan_per_share"


def test_current_parser_preserves_same_day_same_cash_rows_without_deduplication():
    value = documents()

    def same_day(body):
        first, second = body["result"][:2]
        for key in ("A_REG_DATE", "A_DIV_DATE", "A_BEFR_TAX_DIV"):
            second[key] = first[key]
        body["pageHelp"]["data"] = body["result"]

    change_sse(value, "distributions", same_day)
    batch = parse(value)
    rows = batch.distributions.records
    assert len(rows) == 5 and batch.distributions.total_reported == 9
    assert rows[0] == rows[1]
    assert batch.distributions.coverage == "partial"
    assert current.admit(batch, now=NOW) == batch


def test_non_increasing_order_does_not_allow_unsorted_rows():
    raw = parse().model_dump(mode="json")
    rows = raw["distributions"]["records"]
    rows[0], rows[1] = rows[1], rows[0]
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "implemented"),
        ("status", "paid"),
        ("status", None),
        ("implementation_status", "implemented"),
        ("implementation_status", True),
        ("implementation_status", None),
        ("payment_status", "paid"),
        ("payment_status", "unpaid"),
        ("payment_status", None),
    ],
)
def test_current_contract_cannot_promote_source_rows_to_actions_or_payments(field, value):
    raw = parse().model_dump(mode="json")
    raw["distributions"]["records"][0][field] = value
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)
    with pytest.raises(current.StockProfileRejected):
        facts.admit(raw, now=NOW)


@pytest.mark.parametrize("path", [None, *PATHS])
def test_current_contract_rejects_any_one_legacy_parser_in_nested_evidence(path):
    raw = parse().model_dump(mode="json")
    target = raw if path is None else raw[path[0]][path[1]]
    target["parser_version"] = frozen.PARSER_VERSION
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)
    with pytest.raises(current.StockProfileRejected):
        facts.admit(raw, now=NOW)
    for function in (facts.evidence_digest, facts.semantic_digest, facts.receipt_id):
        with pytest.raises(current.StockProfileRejected):
            function(raw)


def test_current_hashes_include_v3_receipt_contract_and_keep_source_times():
    batch = parse()
    expected = digest(
        {
            "contract": "stock-profile-receipt/v3",
            "snapshot_id": current.semantic_digest(batch),
            "payload": batch.model_dump(mode="json"),
        }
    )
    assert current.receipt_id(batch) == expected
    assert facts.receipt_id(batch) == expected
    assert facts.evidence_digest(batch) == current.evidence_digest(batch)
    assert facts.semantic_digest(batch) == current.semantic_digest(batch)
    original = batch.model_dump(mode="json")
    assert facts.admit(original, now=NOW).model_dump(mode="json") == original


def test_independent_synthetic_legacy_facts_keep_original_semantics_ids_and_receipts():
    batch = synthetic_legacy_batch()
    original = batch.model_dump(mode="json")
    admitted = facts.admit(original, now=NOW)
    assert type(admitted) is frozen.StockProfileBatch
    assert admitted.contract == "stock-profile/v1"
    assert admitted.distributions.records[0].status == "implemented"
    assert admitted.received_at == batch.received_at
    assert admitted.model_dump(mode="json") == original
    assert "implementation_status" not in original["distributions"]["records"][0]
    assert "payment_status" not in original["distributions"]["records"][0]
    for name in ("evidence_digest", "semantic_digest", "receipt_id"):
        assert getattr(facts, name)(original) == getattr(frozen, name)(batch)
    with pytest.raises(current.StockProfileRejected):
        current.admit(batch, now=NOW)
    for function in (current.evidence_digest, current.semantic_digest, current.receipt_id):
        with pytest.raises(current.StockProfileRejected):
            function(batch)


def test_frozen_legacy_synthetic_hash_golden_values_do_not_change():
    batch = synthetic_legacy_batch()
    expected = {
        "evidence_digest": "c08249e0af4394766f835f18002ceaf87e802763466f4d3faee162d560c1747e",
        "semantic_digest": "949e6cd43a3d83d9cad6932f5f22a701f965fb9299f025bf7676cfaf983acd47",
        "receipt_id": "289392f82b2d15c867c64d70a967a27b3f0fd10e1c3c6f81b2b66431f7fb3157",
    }
    for name, wanted in expected.items():
        assert getattr(frozen, name)(batch) == wanted
        assert getattr(facts, name)(batch) == wanted


@pytest.mark.parametrize("contract", [None, "stock-profile/v0", "stock-profile/v4", 1, True])
def test_history_dispatch_has_no_missing_version_alias_or_default(contract):
    raw = parse().model_dump(mode="json")
    raw["contract"] = contract
    with pytest.raises(current.StockProfileRejected):
        facts.admit(raw, now=NOW)
    for function in (facts.evidence_digest, facts.semantic_digest, facts.receipt_id):
        with pytest.raises(current.StockProfileRejected):
            function(raw)


def test_missing_contract_does_not_select_legacy_default():
    raw = synthetic_legacy_batch().model_dump(mode="json")
    raw.pop("contract")
    with pytest.raises(current.StockProfileRejected):
        facts.admit(raw, now=NOW)


@pytest.mark.parametrize("factory", [parse, synthetic_legacy_batch])
def test_top_level_version_swaps_cannot_relabel_existing_payloads(factory):
    raw = factory().model_dump(mode="json")
    raw["contract"] = frozen.CONTRACT if raw["contract"] == current.CONTRACT else current.CONTRACT
    with pytest.raises(current.StockProfileRejected):
        facts.admit(raw, now=NOW)


@pytest.mark.parametrize("factory", [parse, synthetic_legacy_batch])
def test_history_model_copy_cannot_bypass_identity_or_nested_version_revalidation(factory):
    batch = factory()
    invalid = batch.model_copy(update={"instrument_id": "XSHG:510300"})
    with pytest.raises(current.StockProfileRejected):
        facts.admit(invalid, now=NOW)
    for function in (facts.evidence_digest, facts.semantic_digest, facts.receipt_id):
        with pytest.raises(current.StockProfileRejected):
            function(invalid)


@pytest.mark.parametrize("section", ["root", "financials", "eps_ttm"])
@pytest.mark.parametrize(
    "function", [facts.admit, facts.evidence_digest, facts.semantic_digest, facts.receipt_id]
)
def test_current_fact_dispatch_preserves_unknown_copied_fields_for_rejection(section, function):
    batch = parse()
    if section == "root":
        batch = batch.model_copy(update={"simulation_enabled": True})
    else:
        financials = batch.financials
        if section == "financials":
            financials = financials.model_copy(update={"derived_pe": "20"})
        else:
            metric = financials.eps_ttm.model_copy(update={"permission": True})
            financials = financials.model_copy(update={"eps_ttm": metric})
        batch = batch.model_copy(update={"financials": financials})
    with pytest.raises(current.StockProfileRejected):
        function(batch, **({"now": NOW} if function is facts.admit else {}))


def test_new_writer_admission_does_not_accept_legacy_validator_instance():
    batch = synthetic_legacy_batch()
    # The actual old payload is valid for historical reads; new collection
    # entry points must not select it by class or silently fill v2 defaults.
    assert facts.admit(batch, now=NOW) == batch
    with pytest.raises(current.StockProfileRejected):
        current.admit(batch, now=NOW)
    with pytest.raises(ValueError):
        current.StockProfileBatch.model_validate(batch.model_dump(mode="json"))


def test_parent_source_transport_rejects_a_valid_frozen_v1_child_output(monkeypatch):
    from laicai.market.providers import stock_profile_transport as transport

    batch = synthetic_legacy_batch()
    monkeypatch.setattr(transport, "_run_child", lambda: batch.model_dump_json().encode())
    with pytest.raises(
        transport.StockProfileTransportError, match="^STOCK_PROFILE_RESPONSE_INVALID$"
    ):
        transport.collect_bounded()


def test_probe_cannot_report_old_immutable_payload_as_a_new_collection(monkeypatch, capsys):
    import json

    from laicai.market import stock_profile_probe as probe
    from laicai.market.providers import stock_profile_transport as transport

    monkeypatch.setattr(transport, "collect_bounded", synthetic_legacy_batch)
    assert probe.main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_PROBE_UNAVAILABLE",
    }
