import hashlib
import json
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from laicai.market.providers import stock_profiles as source
from laicai.market.stock_profile_v3_contract import (
    StockProfileBatch,
    StockProfileRejected,
    admit,
    evidence_digest,
)

FIXTURES = Path(__file__).parent / "fixtures" / "stock-profiles"
NOW = datetime(2026, 10, 20, 7, tzinfo=UTC)


def documents():
    result = {}
    for key in source.DOCUMENT_KEYS:
        filename = (
            f"sse-{key if key != 'distributions' else 'dividends'}-20261020.json"
            if key in source.SSE_SQL_IDS
            else f"baostock-{'profit-q2' if key == 'profit' else key}-20261020.json"
        )
        raw = json.loads((FIXTURES / filename).read_text(encoding="utf-8"))
        body = raw["body"]
        if key in source.SSE_SQL_IDS:
            # These public fixtures are explicitly selected-key projections.
            # The resulting digest covers these bytes, never the original
            # HTTP body's separately documented source_raw_sha256.
            body = json.dumps(body, ensure_ascii=False).encode()
        result[key] = {"body": body, "received_at": datetime.fromisoformat(raw["received_at"])}
        if key in source.SSE_SQL_IDS:
            result[key]["request_url"] = raw["source_url"]
    return result


def parse(value=None, **kwargs):
    return source.parse_stock_profile(
        documents() if value is None else value,
        received_at=kwargs.pop("received_at", NOW),
        now=kwargs.pop("now", NOW),
        **kwargs,
    )


def change_sse(value, key, callback):
    body = json.loads(value[key]["body"])
    callback(body)
    value[key]["body"] = json.dumps(body, ensure_ascii=False).encode()


def change_sdk(value, key, field, replacement, *, row=0):
    body = value[key]["body"]
    body["rows"][row][body["fields"].index(field)] = replacement


def test_real_projected_sources_preserve_units_and_independent_dates():
    batch = parse()
    assert batch.instrument_id == "XSHG:600519" and batch.asset_type == "stock"
    assert batch.company.listing_date == date(2001, 8, 27)
    assert batch.company.industry_classification == "中国上市公司协会行业分类"
    assert batch.company.industry_updated_on is None
    assert batch.industry.classification == "证监会行业分类"
    assert batch.industry.updated_on == date(2026, 10, 19)
    assert batch.shares.reported_total.value == Decimal("125008.16")
    assert batch.shares.unit == "ten_thousand_shares"
    assert batch.shares.precision == "rounded_two_decimal_places"
    assert batch.shares.exact_total_shares is None and batch.shares.market_cap_cny is None
    assert batch.quote.trade_date == date(2026, 10, 19)
    assert batch.quote.close.value == Decimal("1324.9700")
    assert batch.quote.pe_ttm.value == Decimal("20.339427")
    assert batch.quote.pb_mrq.value == Decimal("6.592227")
    assert batch.quote.volume.value == Decimal("3972894")
    assert batch.quote.turnover.value == Decimal("0.317800")
    assert batch.quote.volume_unit == "shares" and batch.quote.turnover_unit == "percent"
    assert batch.financials.period_end == date(2026, 6, 30)
    assert batch.financials.published_on == date(2026, 8, 15)
    assert batch.financials.revenue.value == Decimal("92278072083.210000")
    assert batch.financials.revenue_basis == "main_business_revenue"
    assert batch.financials.net_profit.value == Decimal("46033330566.780000")
    assert batch.distributions.records[0].gross_cash_per_share == Decimal("28.02423")
    assert batch.distributions.records[0].payment_date is None
    assert (
        batch.distributions.records[0].net_cash_per_share.unknown_reason == "tax_treatment_varies"
    )
    assert batch.distributions.total_reported == 9 and len(batch.distributions.records) == 5
    assert batch.distributions.coverage == "partial"
    assert batch.distributions.ttm_yield.value is None
    assert batch.distributions.ttm_yield.unknown_reason == "coverage_unverified"


def test_roundtrip_frozen_closed_and_no_derived_fields():
    batch = parse()
    assert StockProfileBatch.model_validate_json(batch.model_dump_json()) == batch
    assert admit(batch, now=NOW) == batch
    assert batch.model_dump(mode="json")["quote"]["close"]["value"] == "1324.9700"
    with pytest.raises(ValueError):
        batch.asset_type = "etf"
    raw = batch.model_dump(mode="json")
    raw["simulation_allowed"] = True
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


def test_actual_evidence_receipts_and_hashes_are_retained():
    value = documents()
    batch = parse(value)
    assert batch.company.evidence.received_at == value["company"]["received_at"]
    assert batch.company.identity_evidence.received_at == value["basic"]["received_at"]
    assert (
        batch.company.evidence.body_sha256 == hashlib.sha256(value["company"]["body"]).hexdigest()
    )
    expected = hashlib.sha256(
        json.dumps(
            value["quote"]["body"], ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    assert batch.quote.evidence.body_sha256 == expected
    assert batch.quote.evidence.received_at != batch.company.evidence.received_at


def test_digest_excludes_all_receipts_but_is_not_an_economic_fact_digest():
    batch = parse()
    raw = batch.model_dump(mode="json")
    raw["received_at"] = (NOW + timedelta(hours=1)).isoformat()
    for section in ("company", "shares", "quote", "financials", "industry", "distributions"):
        raw[section]["evidence"]["received_at"] = NOW.isoformat()
    raw["company"]["identity_evidence"]["received_at"] = NOW.isoformat()
    later = admit(raw, now=NOW + timedelta(hours=1))
    assert evidence_digest(later) == evidence_digest(batch)
    raw["quote"]["evidence"]["body_sha256"] = "f" * 64
    changed = admit(raw, now=NOW + timedelta(hours=1))
    assert changed.quote.close == batch.quote.close
    assert evidence_digest(changed) != evidence_digest(batch)


@pytest.mark.parametrize("key", ["quote", "profit", "industry"])
def test_zero_sdk_rows_are_explicit_unknown_not_zero_or_fallback(key):
    value = documents()
    value[key]["body"]["rows"] = []
    batch = parse(value)
    section = getattr(
        batch, {"quote": "quote", "profit": "financials", "industry": "industry"}[key]
    )
    if key == "quote":
        assert section.trade_date is None
        assert all(
            getattr(section, name).unknown_reason == "no_rows"
            for name in ("close", "pe_ttm", "pb_mrq", "volume", "turnover")
        )
    elif key == "profit":
        assert section.period_end is None and section.published_on is None
        assert section.net_profit.unknown_reason == "no_rows"
        assert section.revenue.unknown_reason == "no_rows"
    else:
        assert section.name is None and section.unknown_reason == "no_rows"


def test_zero_rows_keep_explicit_queried_q2_context_not_a_latest_report_claim():
    value = documents()
    value["profit"]["body"]["rows"] = []
    result = parse(value).financials
    assert result.period_end is None and result.published_on is None
    assert result.queried_year == 2026 and result.queried_quarter == 2


@pytest.mark.parametrize(
    ("key", "field"),
    [
        ("quote", "peTTM"),
        ("quote", "pbMRQ"),
        ("quote", "volume"),
        ("quote", "turn"),
        ("profit", "MBRevenue"),
        ("profit", "netProfit"),
    ],
)
@pytest.mark.parametrize("missing", ["", "-"])
def test_documented_missing_numbers_have_explicit_reason(key, field, missing):
    value = documents()
    change_sdk(value, key, field, missing)
    batch = parse(value)
    section = batch.quote if key == "quote" else batch.financials
    name = {
        "peTTM": "pe_ttm",
        "pbMRQ": "pb_mrq",
        "volume": "volume",
        "turn": "turnover",
        "MBRevenue": "revenue",
        "netProfit": "net_profit",
    }[field]
    assert getattr(section, name).value is None
    assert getattr(section, name).unknown_reason == "not_reported"


@pytest.mark.parametrize("key", list(source.DOCUMENT_KEYS))
def test_seven_closed_documents_required(key):
    value = documents()
    value.pop(key)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_PAYLOAD_INVALID$"):
        parse(value)


@pytest.mark.parametrize("key", list(source.DOCUMENT_KEYS))
def test_document_extra_keys_cannot_smuggle_source_errors_or_authority(key):
    value = documents()
    value[key]["error"] = "password=secret HTTP SDK raw server error"
    with pytest.raises(StockProfileRejected) as error:
        parse(value)
    assert str(error.value) == "STOCK_PROFILE_PAYLOAD_INVALID"


@pytest.mark.parametrize(
    ("key", "field", "bad"),
    [
        ("basic", "code", "sz.600519"),
        ("quote", "code", "sh.510300"),
        ("profit", "code", "TEST:600519"),
        ("industry", "code", "sh.600518"),
        ("basic", "type", "5"),
        ("basic", "status", "0"),
        ("basic", "outDate", "2026-01-01"),
        ("basic", "ipoDate", "2001-08-28"),
        ("basic", "code_name", "冒名"),
        ("industry", "industryClassification", "中国上市公司协会行业分类"),
        ("quote", "adjustflag", "1"),
        ("quote", "tradestatus", "0"),
        ("quote", "volume", "39728.94"),
        ("quote", "turn", "100.0001"),
        ("quote", "close", "0"),
        ("quote", "high", "1"),
        ("profit", "statDate", "2026-07-01"),
        ("profit", "pubDate", "2026-01-01"),
        ("profit", "MBRevenue", "-1"),
    ],
)
def test_bad_sdk_identity_units_dates_and_latest_values_are_rejected(key, field, bad):
    value = documents()
    change_sdk(value, key, field, bad)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_PAYLOAD_INVALID$"):
        parse(value)


@pytest.mark.parametrize(
    "bad", [True, 1, 1.2, None, "NaN", "Infinity", "-Infinity", "1e3", "1,000", " 1", "1%", "一元"]
)
@pytest.mark.parametrize(("key", "field"), [("quote", "peTTM"), ("profit", "netProfit")])
def test_sdk_non_finite_coercions_units_and_unbounded_numbers_rejected(key, field, bad):
    value = documents()
    change_sdk(value, key, field, bad)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_PAYLOAD_INVALID$"):
        parse(value)


@pytest.mark.parametrize(
    ("section", "field", "bad"),
    [
        ("company", "asset_type", "etf"),
        ("shares", "unit", "shares"),
        ("shares", "precision", "exact"),
        ("shares", "exact_total_shares", "1250081600"),
        ("shares", "market_cap_cny", "100000"),
        ("quote", "volume_unit", "lots"),
        ("quote", "turnover_unit", "fraction"),
        ("quote", "price_basis", "adjusted"),
        ("financials", "monetary_unit", "ten_thousand_yuan"),
        ("financials", "revenue_basis", "total_revenue"),
        ("distributions", "coverage", "complete"),
    ],
)
def test_direct_contract_widening_or_units_rejected(section, field, bad):
    raw = parse().model_dump(mode="json")
    raw[section][field] = bad
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


@pytest.mark.parametrize(
    "field", ["instrument_id", "asset_type", "currency", "timezone", "data_mode", "contract"]
)
def test_batch_exact_identity_and_contract(field):
    raw = parse().model_dump(mode="json")
    raw[field] = "invalid"
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


@pytest.mark.parametrize("bad", [True, 1, 1.2, "NaN", "Infinity", "1e3", "1,000", " 1", "1%"])
def test_direct_model_number_cannot_bypass_parser(bad):
    raw = parse().model_dump(mode="json")
    raw["quote"]["pe_ttm"]["value"] = bad
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


def test_negative_profit_or_loss_valuation_is_not_improved_to_zero():
    value = documents()
    change_sdk(value, "profit", "netProfit", "-1.23")
    change_sdk(value, "quote", "peTTM", "-20.0")
    batch = parse(value)
    assert batch.financials.net_profit.value == Decimal("-1.23")
    assert batch.quote.pe_ttm.value == Decimal("-20.0")


def test_compound_tax_value_is_unknown_not_decimal_or_personal_cash():
    value = documents()

    def change(body):
        body["result"][0]["A_AFTR_TAX_DIV"] = "25.22181或28.02423"
        body["pageHelp"]["data"] = deepcopy(body["result"])

    change_sse(value, "distributions", change)
    record = parse(value).distributions.records[0]
    assert record.net_cash_per_share.value is None
    assert record.net_cash_per_share.unknown_reason == "tax_treatment_varies"


@pytest.mark.parametrize(
    ("key", "field", "bad"),
    [
        ("company", "COMPANY_CODE", "600518"),
        ("company", "A_STOCK_CODE", "510300"),
        ("company", "FULL_NAME", "其他公司"),
        ("company", "A_LIST_DATE", "20010828"),
        ("shares", "TOTAL_DOMESTIC_VOL", "125008.1601"),
        ("shares", "TOTAL_DOMESTIC_VOL", "0"),
        ("shares", "TOTAL_DOMESTIC_VOL", "NaN"),
        ("shares", "TRADE_DATE", "20261021"),
        ("distributions", "A_STOCK_CODE", "600518"),
        ("distributions", "A_BEFR_TAX_DIV", "NaN"),
        ("distributions", "A_REG_DATE", "20260627"),
        ("distributions", "A_DIV_DATE", "20261021"),
        ("distributions", "A_AFTR_TAX_DIV", "secret=token"),
    ],
)
def test_bad_sse_latest_is_not_silently_skipped(key, field, bad):
    value = documents()

    def change(body):
        body["result"][0][field] = bad
        if key == "distributions":
            body["pageHelp"]["data"] = deepcopy(body["result"])

    change_sse(value, key, change)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_PAYLOAD_INVALID$"):
        parse(value)


@pytest.mark.parametrize("key", list(source.SSE_SQL_IDS))
@pytest.mark.parametrize(
    "change",
    [
        lambda body: body.update(sqlId="WRONG"),
        lambda body: body.update(actionErrors=["SDK secret error"]),
        lambda body: body.update(actionMessages=["partial"]),
        lambda body: body.update(fieldErrors={"secret": "failure"}),
        lambda body: body.update(result=[]),
    ],
)
def test_invalid_sse_response_envelope_rejected(key, change):
    value = documents()
    change_sse(value, key, change)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_PAYLOAD_INVALID$"):
        parse(value)


@pytest.mark.parametrize("key", list(source.SSE_SQL_IDS))
@pytest.mark.parametrize(
    "bad",
    [
        b"{}",
        b"{",
        b"\xff",
        b'{"sqlId":1,"sqlId":2}',
        b'{"x":NaN}',
        b"x" * (source.MAX_SSE_BYTES + 1),
    ],
    ids=["empty_object", "truncated", "invalid_utf8", "duplicate_key", "nan_constant", "oversize"],
)
def test_sse_bytes_bounded_utf8_json_no_duplicate_keys_or_constants(key, bad):
    value = documents()
    value[key]["body"] = bad
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize("key", list(source.SDK_FIELDS))
def test_sdk_fields_are_exact_ordered_and_closed(key):
    value = documents()
    value[key]["body"]["fields"] = list(reversed(source.SDK_FIELDS[key]))
    with pytest.raises(StockProfileRejected):
        parse(value)
    value = documents()
    value[key]["body"]["error_code"] = "0"
    with pytest.raises(StockProfileRejected):
        parse(value)


def test_latest_bad_quote_does_not_fall_back_to_older_good_row():
    value = documents()
    earlier = deepcopy(value["quote"]["body"]["rows"][0])
    earlier[0] = "2026-10-16"
    value["quote"]["body"]["rows"].insert(0, earlier)
    change_sdk(value, "quote", "close", "NaN", row=1)
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body["rows"].append(deepcopy(body["rows"][0])),
        lambda body: body["rows"].extend([deepcopy(body["rows"][0])] * 32),
        lambda body: body["rows"][0].pop(),
    ],
)
def test_duplicate_unbounded_or_truncated_sdk_rows_rejected(change):
    value = documents()
    change(value["quote"]["body"])
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize("key", list(source.DOCUMENT_KEYS))
@pytest.mark.parametrize("bad", [datetime(2026, 10, 20, 6), NOW + timedelta(seconds=1), 0])
def test_naive_future_or_numeric_document_receipt_rejected(key, bad):
    value = documents()
    value[key]["received_at"] = bad
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize("bad", [datetime(2026, 10, 20, 6), NOW + timedelta(seconds=1), 0])
def test_batch_receipt_must_be_actual_aware_and_admitted(bad):
    with pytest.raises(StockProfileRejected):
        parse(received_at=bad)


def test_source_receipts_cannot_be_after_assembly_receipt():
    with pytest.raises(StockProfileRejected):
        parse(received_at=NOW - timedelta(hours=1))


def test_uncompleted_same_day_close_rejected():
    value = documents()
    change_sdk(value, "quote", "date", "2026-10-20")
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize(
    ("key", "field"), [("quote", "date"), ("profit", "pubDate"), ("industry", "updateDate")]
)
def test_future_source_date_rejected_even_with_admitted_receipt(key, field):
    value = documents()
    change_sdk(value, key, field, "2026-10-21")
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize(
    "bad", [True, 0, datetime(2026, 10, 19), "20261019", "2026-10-19T00:00:00Z"]
)
def test_date_contract_does_not_coerce_numbers_or_datetimes(bad):
    raw = parse().model_dump(mode="json")
    raw["quote"]["trade_date"] = bad
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


def test_admission_revalidates_copy_and_construct_not_only_frozen_instance():
    original = parse()
    bad = original.model_copy(update={"instrument_id": "XSHG:510300"})
    with pytest.raises(StockProfileRejected):
        admit(bad, now=NOW)
    bad = StockProfileBatch.model_construct(**{**original.model_dump(), "currency": "USD"})
    with pytest.raises(StockProfileRejected):
        admit(bad, now=NOW)


def test_parsing_and_admission_do_not_consult_system_clock(monkeypatch):
    class NoClock:
        @staticmethod
        def now(*args, **kwargs):
            raise AssertionError("system clock consulted")

        @staticmethod
        def strptime(*args, **kwargs):
            return datetime.strptime(*args, **kwargs)

    monkeypatch.setattr(source, "datetime", NoClock)
    assert parse().instrument_id == "XSHG:600519"


@pytest.mark.parametrize("key", list(source.SSE_SQL_IDS))
@pytest.mark.parametrize(
    "change",
    [
        lambda url: url.replace("600519", "600518"),
        lambda url: url + "&ignored=1",
        lambda url: url.replace("https://", "http://"),
        lambda url: url.replace("query.sse.com.cn", "evil.example"),
        lambda url: url.replace("COMPANY_CODE=600519", "COMPANY_CODE=600519&COMPANY_CODE=600518"),
    ],
)
def test_sse_exact_request_binding_rejects_wrong_identity_url_and_query(key, change):
    value = documents()
    value[key]["request_url"] = change(value[key]["request_url"])
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize("key", list(source.SSE_SQL_IDS))
def test_sse_request_binding_cannot_be_omitted_or_inferred(key):
    value = documents()
    value[key].pop("request_url")
    with pytest.raises(StockProfileRejected):
        parse(value)


def test_real_shares_without_identity_echo_are_bound_to_fixed_query_not_invented():
    value = documents()
    row = json.loads(value["shares"]["body"])["result"][0]
    assert "COMPANY_CODE" not in row and "A_STOCK_CODE" not in row
    batch = parse(value)
    assert batch.shares.evidence.evidence_url == source.SSE_REQUEST_URLS["shares"]
    for identity in ("COMPANY_CODE", "A_STOCK_CODE"):

        def change(body, identity=identity):
            body["result"][0][identity] = "600518"

        bad = documents()
        change_sse(bad, "shares", change)
        with pytest.raises(StockProfileRejected):
            parse(bad)


@pytest.mark.parametrize(
    ("section", "date_field", "fields"),
    [
        ("quote", "trade_date", ("close", "pe_ttm", "pb_mrq", "volume", "turnover")),
        ("financials", "period_end", ("revenue", "net_profit", "eps_ttm", "roe_average")),
    ],
)
def test_direct_no_rows_and_date_presence_are_bidirectional(section, date_field, fields):
    raw = parse().model_dump(mode="json")
    for field in fields:
        raw[section][field] = {"value": None, "unknown_reason": "no_rows"}
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)
    raw[section][date_field] = None
    if section == "financials":
        raw[section]["published_on"] = None
    assert getattr(admit(raw, now=NOW), section) is not None
    raw[section][fields[0]] = {"value": None, "unknown_reason": "not_reported"}
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


@pytest.mark.parametrize("day", ["1999-01-04", "2026-09-18", "2026-10-20"])
def test_direct_quote_must_be_inside_reviewed_previous_day_30_day_window(day):
    raw = parse().model_dump(mode="json")
    raw["quote"]["trade_date"] = day
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


def test_out_of_window_older_row_is_not_silently_ignored_with_good_latest_quote():
    value = documents()
    old = deepcopy(value["quote"]["body"]["rows"][0])
    old[0] = "2026-09-18"
    value["quote"]["body"]["rows"].insert(0, old)
    with pytest.raises(StockProfileRejected):
        parse(value)


@pytest.mark.parametrize(
    "bad", ["0", "1792479600", "2026-10-20 07:00:00+00:00", "2026-10-20", "2026-10-20T07:00:00"]
)
def test_receipt_string_must_be_explicit_rfc3339_not_epoch_or_local_time(bad):
    raw = parse().model_dump(mode="json")
    raw["received_at"] = bad
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


@pytest.mark.parametrize("key", ["queried_year", "queried_quarter", "period_end"])
def test_financial_contract_cannot_relabel_other_quarter_as_q2(key):
    raw = parse().model_dump(mode="json")
    raw["financials"][key] = {
        "queried_year": 2025,
        "queried_quarter": 3,
        "period_end": "2026-09-30",
    }[key]
    with pytest.raises(StockProfileRejected):
        admit(raw, now=NOW)


def test_quote_row_cap_is_32_not_20():
    assert source.MAX_SDK_ROWS == 32
    value = documents()
    rows = []
    for offset in range(22):
        row = deepcopy(value["quote"]["body"]["rows"][0])
        row[0] = (date(2026, 9, 28) + timedelta(days=offset)).isoformat()
        rows.append(row)
    value["quote"]["body"]["rows"] = rows
    assert parse(value).quote.trade_date == date(2026, 10, 19)
