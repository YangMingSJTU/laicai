"""Synthetic reviewed-source admission, independent of artifacts and HTTP."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

import pytest

from laicai.market.fund_cash_coverage import calculate_reviewed_fund_cash_yield
from laicai.market.fund_cash_report_contract import (
    ANNUAL_URL,
    FULL_NAME,
    INTERIM_URL,
    FundCashReport,
    FundCashReportEvent,
    FundUnitMovement,
)
from laicai.market.providers.sse_fund_cash_listing import (
    parse_listing_page,
    validate_two_rounds,
)

ORIGIN = "https://www.sse.com.cn"
RECEIPT = "2026-10-23T03:30:00.1234567Z"


def row(day, suffix, title, category, parent):
    compact = day.replace("-", "")
    return {
        "SSEDATE": day,
        "ORG_BULLETIN_TYPE_DESC": category,
        "BULLETIN_TYPE_DESC": parent,
        "NUM": "1",
        "TITLE": title,
        "FUND_EXPANSION_ABBR": "合成简称",
        "SECURITY_CODE": "510300",
        "URL": f"/disclosure/fund/announcement/c/new/{day}/510300_{compact}_{suffix}.pdf",
    }


def rows():
    return [
        row("2025-06-11", "ZAU4", FULL_NAME + "分红公告", "收益分配", "基金运作(基金)"),
    ], [
        row("2026-08-29", "2Q86", FULL_NAME + "2026年中期报告", "中期报告", "定期报告(基金)"),
        row("2026-03-31", "W6CZ", FULL_NAME + "2025年年度报告", "年度报告", "定期报告(基金)"),
        row("2026-01-12", "VTCZ", FULL_NAME + "分红公告", "收益分配", "基金运作(基金)"),
    ]


def listing(older=None, newer=None, end=date(2026, 10, 22)):
    default_old, default_new = rows()
    selected = (default_old if older is None else older, default_new if newer is None else newer)
    rounds = []
    for stamp in ("03:00:00", "04:00:00"):
        pages = []
        for year, items in zip((2025, 2026), selected, strict=True):
            items = sorted(items, key=lambda item: item["SSEDATE"], reverse=True)
            numbered = [item | {"NUM": str(i)} for i, item in enumerate(items, start=1)]
            meta = {
                "beginPage": 1,
                "cacheSize": 1,
                "data": numbered,
                "endDate": None,
                "endPage": 1,
                "objectResult": None,
                "pageCount": 1,
                "pageNo": 1,
                "pageSize": 25,
                "pageSizeWithOutLimit": 25,
                "searchDate": None,
                "sort": None,
                "startDate": None,
                "total": len(numbered),
            }
            payload = {
                "actionErrors": [],
                "actionMessages": [],
                "fieldErrors": {},
                "isPagination": "true",
                "jsonCallBack": None,
                "locale": "en_CN",
                "pageHelp": meta,
                "pageNo": None,
                "pageSize": None,
                "queryDate": "",
                "result": numbered,
                "securityCode": "",
                "sqlId": "COMMON_PL_JJXX_JJGG_NEW_L",
                "texts": None,
                "type": "inParams",
                "validateCode": "",
            }
            pages.append(
                parse_listing_page(
                    json.dumps(payload).encode(),
                    start=date(year, 1, 1),
                    end=date(2025, 12, 31) if year == 2025 else end,
                    page=1,
                    received_at=f"2026-10-23T{stamp}.1234567Z",
                )
            )
        rounds.append(tuple(pages))
    return validate_two_rounds(*rounds)


def report(kind="interim", **updates):
    annual = kind == "annual"
    year, month, day, ex = (2025, 6, 11, 18) if annual else (2026, 1, 12, 19)
    terms = {
        "report_kind": kind,
        "report_year": year,
        "period_start": date(year, 1, 1),
        "period_end": date(2025, 12, 31) if annual else date(2026, 6, 30),
        "published_on": date(2026, 3, 31) if annual else date(2026, 8, 29),
        "events": (
            FundCashReportEvent(
                event_id=f"XSHG:510300:{year}:distribution:1",
                declaration_year=year,
                distribution_number=1,
                declared_on=date(year, month, day),
                record_date=date(year, month, 17 if annual else 16),
                ex_date=date(year, month, ex),
                cash_per_ten_units="0.8800" if annual else "1.2300",
                cash_total_cny="100.00",
                distribution_total_cny="100.00",
            ),
        ),
        "unit_movement": FundUnitMovement(
            reported_split_marker="-",
            opening_units="100.00",
            subscriptions="10.00",
            redemptions="10.00",
            closing_units="100.00",
        ),
        "document_url": ANNUAL_URL if annual else INTERIM_URL,
        "document_sha256": ("a" if annual else "b") * 64,
        "document_size": 1000,
        "page_count": 83 if annual else 67,
        "received_at": RECEIPT,
    }
    return FundCashReport(**(terms | updates))


def calculate(**changes):
    return calculate_reviewed_fund_cash_yield(
        **(
            {
                "enumeration": listing(),
                "reports": (report("annual"), report()),
                "price": Decimal("5"),
                "price_date": date(2026, 10, 22),
                "price_cutoff": datetime(2026, 10, 22, 7, tzinfo=UTC),
                "currency": "CNY",
                "price_basis": "unadjusted",
            }
            | changes
        )
    )


def test_full_reviewed_sources_admit_exact_cash_not_a_caller_complete_flag():
    result = calculate()
    assert result.contract == "sse-510300-cash-coverage/v1"
    assert result.math.cash_sum == Fraction(123, 1000)
    assert result.math.yield_ratio == Fraction(123, 5000)
    assert result.math.included_ids == ("XSHG:510300:2026:distribution:1",)
    assert result.coverage_start == date(2025, 10, 1)
    assert result.coverage_end == date(2026, 10, 22)
    assert result.payment_status == "unverified"
    assert result.policy_id == "sse-510300-cash-coverage-policy/2026-10-23"


def test_receipt_is_not_publication_or_a_fake_historical_implementation_timestamp():
    result = calculate()
    event = result.cash_events[1]
    assert event.implemented_at is None
    assert event.implemented_on == date(2026, 1, 19)
    assert event.available_at == datetime(2026, 8, 29, 16, tzinfo=UTC)
    assert result.report_receipts == (RECEIPT, RECEIPT)
    assert result.math.cash_sum > 0  # Real receipt may legitimately follow the price date.


def test_cash_per_ten_conversion_is_exact_under_hostile_decimal_context():
    with localcontext() as context:
        context.prec = 1
        context.traps[Inexact] = True
        assert calculate().math.cash_sum == Fraction(123, 1000)


@pytest.mark.parametrize("edit", ["missing", "duplicate", "forged_complete", "forged_paid"])
def test_report_anchor_instances_are_revalidated_and_complete_flags_not_accepted(edit):
    annual, interim = report("annual"), report()
    if edit == "missing":
        reports = (interim,)
    elif edit == "duplicate":
        reports = (annual, annual)
    elif edit == "forged_complete":
        reports = (annual, interim.model_copy(update={"economic_coverage": "complete"}))
    else:
        event = interim.events[0].model_copy(update={"status": "paid"})
        reports = (annual, interim.model_copy(update={"events": (event,)}))
    with pytest.raises(ValueError):
        calculate(reports=reports)


def test_reports_must_join_the_same_unit_base_without_inferring_from_net_flows():
    interim = report(
        unit_movement=FundUnitMovement(
            reported_split_marker="-",
            opening_units="200",
            subscriptions="10",
            redemptions="10",
            closing_units="200",
        )
    )
    with pytest.raises(ValueError, match="UNIT_BASE"):
        calculate(reports=(report("annual"), interim))


@pytest.mark.parametrize("edit", ["missing_report", "missing_notice", "bad_title", "bad_category"])
def test_every_anchor_and_cash_declaration_must_match_the_full_index(edit):
    older, newer = rows()
    if edit == "missing_report":
        newer.pop(0)
    elif edit == "missing_notice":
        older.clear()
    elif edit == "bad_title":
        newer[0]["TITLE"] += "（更正）"
    else:
        newer[0]["ORG_BULLETIN_TYPE_DESC"] = "其他事项"
    with pytest.raises(ValueError):
        calculate(enumeration=listing(older, newer))


@pytest.mark.parametrize(
    "title,category,parent",
    [
        (FULL_NAME + "分红公告", "收益分配", "基金运作(基金)"),
        (FULL_NAME + "基金份额折算结果公告", "其他事项", "临时报告(基金)"),
        (FULL_NAME + "2026年中期报告（更正）", "中期报告", "定期报告(基金)"),
        (FULL_NAME + "招募说明书更正公告", "更新招募类/产品资料概要公告及文件", "基金运作(基金)"),
        ("未知事项公告", "其他事项", "临时报告(基金)"),
    ],
)
def test_unreviewed_economic_notices_block_not_silent_zero(title, category, parent):
    older, newer = rows()
    newer.append(row("2026-10-01", "TEST", title, category, parent))
    with pytest.raises(ValueError, match="UNREVIEWED"):
        calculate(enumeration=listing(older, newer))


def test_known_non_economic_underwriting_preserves_two_same_day_rows():
    older, newer = rows()
    title = "华泰柏瑞基金管理有限公司关于旗下基金投资关联方承销期内承销证券的公告"
    for suffix in ("TES1", "TES2"):
        newer.append(row("2026-10-01", suffix, title, "重大关联交易事项", "临时报告(基金)"))
    assert calculate(enumeration=listing(older, newer)).math.cash_sum == Fraction(123, 1000)


@pytest.mark.parametrize("day", ["2026-03-02", "2026-03-31"])
def test_quarterly_classification_cannot_precede_its_actual_period_end(day):
    older, newer = rows()
    newer.append(row(day, "TEST", FULL_NAME + "2026年第1季度报告", "季度报告", "定期报告(基金)"))
    with pytest.raises(ValueError, match="UNREVIEWED"):
        calculate(enumeration=listing(older, newer))


def test_non_economic_title_does_not_override_wrong_source_category():
    older, newer = rows()
    title = "华泰柏瑞基金管理有限公司关于旗下基金投资关联方承销期内承销证券的公告"
    newer.append(row("2026-10-01", "TEST", title, "收益分配", "基金运作(基金)"))
    with pytest.raises(ValueError, match="UNREVIEWED"):
        calculate(enumeration=listing(older, newer))


def test_pre_window_announcement_can_still_describe_a_later_unit_change():
    older, newer = rows()
    older.append(
        row("2025-09-30", "TEST", FULL_NAME + "基金份额折算公告", "其他事项", "临时报告(基金)")
    )
    with pytest.raises(ValueError, match="UNREVIEWED"):
        calculate(enumeration=listing(older, newer))


def test_same_quarterly_title_republished_later_is_not_a_reviewed_regular_report():
    older, newer = rows()
    newer.append(
        row("2026-10-01", "TEST", FULL_NAME + "2025年第1季度报告", "季度报告", "定期报告(基金)")
    )
    with pytest.raises(ValueError, match="UNREVIEWED"):
        calculate(enumeration=listing(older, newer))


def test_exact_reviewed_quarterly_identity_is_non_economic():
    older, newer = rows()
    newer.append(
        row("2026-04-22", "XODY", FULL_NAME + "2026年第1季度报告", "季度报告", "定期报告(基金)")
    )
    assert calculate(enumeration=listing(older, newer)).math.cash_sum == Fraction(123, 1000)


@pytest.mark.parametrize(
    "title,category",
    [
        (FULL_NAME + "基金合同", "修订基金合同/协议公告及文件"),
        (FULL_NAME + "托管协议", "修订基金合同/协议公告及文件"),
        (FULL_NAME + "更新的招募说明书2026年第1号", "更新招募类/产品资料概要公告及文件"),
        (FULL_NAME + "基金产品资料概要更新", "更新招募类/产品资料概要公告及文件"),
    ],
)
def test_same_title_new_contract_or_versioned_document_requires_review(title, category):
    older, newer = rows()
    newer.append(row("2026-10-01", "NEWC", title, category, "基金运作(基金)"))
    with pytest.raises(ValueError, match="UNREVIEWED"):
        calculate(enumeration=listing(older, newer))


@pytest.mark.parametrize("year", [2025, 2026])
def test_cash_declaration_identity_is_not_only_its_published_day(year):
    older, newer = rows()
    notice = older[0] if year == 2025 else newer[-1]
    notice["URL"] = notice["URL"].replace("ZAU4", "NEWC").replace("VTCZ", "NEWC")
    with pytest.raises(ValueError, match="UNREVIEWED"):
        calculate(enumeration=listing(older, newer))


@pytest.mark.parametrize("day", [date(2026, 9, 30), date(2026, 10, 23), date(2027, 1, 1)])
def test_price_window_is_inside_reviewed_epoch_and_original_index_end(day):
    with pytest.raises(ValueError, match="PRICE_RANGE"):
        calculate(
            price_date=day, price_cutoff=datetime(day.year, day.month, day.day, 7, tzinfo=UTC)
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"currency": "USD"},
        {"price_basis": "adjusted"},
        {"price": Decimal("0")},
        {"price_cutoff": datetime(2026, 10, 23, 7, tzinfo=UTC)},
    ],
)
def test_raw_same_day_price_contract_is_mandatory(changes):
    with pytest.raises(ValueError):
        calculate(**changes)
