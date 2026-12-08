"""Synthetic default tests: no ignored artifacts, source IO or coverage admission."""

from datetime import date

import pytest

from laicai.market.providers.moutai_cash_confirmation import (
    REPORT_URL,
    CashConfirmationRejected,
    ReportedCashConfirmation,
    match_confirmation,
    parse_confirmation,
)
from laicai.market.stock_cash_notice_contract import INTERIM_SOURCE_URL, StockCashNotice

HEADER = "贵州茅台酒股份有限公司2025 年年度报告"
FIRST = (
    "2.根据公司2025年第一次临时股东大会审议通过的《2025年中期利润分配方案》，公司以"
    "实施权益分派股权登记日总股本125227.02万股为基数，向公司全体股东每10股派发现金红利"
    "239.57元（含税）。该利润分配方案经公司董事会审议通过之后，提交公司股东大会审议通过。"
    "股东大会审议议案时，对中小股东进行了单独计票。该利润分配已于2025年12月实施完毕。"
    "报告期内，公司利润分配符合公司《章程》的规定。"
)
PRIOR = (
    "(一)现金分红政策的制定、执行或调整情况√适用□不适用"
    "1.根据公司2024年度股东大会审议通过的《2024年度利润分配方案》，公司以实施权益分派"
    "股权登记日登记的总股本扣除回购专用证券账户内的股份为基数，实施2024年年度利润分配，"
    "向公司全体股东每10股派发现金红利276.24元（含税）。该利润分配方案经公司董事会审议通过之后，"
    "提交公司股东大会审议通过。股东大会审议该议案时，对中小股东进行了单独计票。"
    "该利润分配已于2025年6月实施完毕。"
)
NOTE = (
    "说明：合并分红金额包含2025年中期利润分配。"
    "公司于2025年11月28日召开2025年第一次临时股东大会，审议通过了《2025年中期利润分配方案》，"
    "以实施权益分派股权登记日登记的总股本为基数，对公司全体股东每10股派发现金红利"
    "239.57元（含税），合计派发现金红利300.01亿元（含税），该方案已于2025年12月19日实施完毕。"
)
MIDDLE = (
    "(二)现金分红政策的专项说明√适用□不适用"
    "是否符合公司章程的规定或股东会决议的要求√是□否"
    "分红标准和比例是否明确和清晰√是□否相关的决策程序和机制是否完备√是□否"
    "独立董事是否履职尽责并发挥了应有的作用√是□否"
    "中小股东是否有充分表达意见和诉求的机会，其合法权益是否得到了充分保护√是□否"
    "(三)报告期内盈利且母公司可供股东分配利润为正，但未提出现金利润分配方案预案的，"
    "公司应当详细披露原因以及未分配利润的用途和使用计划□适用√不适用"
    "(四)本报告期利润分配及资本公积金转增股本预案√适用□不适用单位：元币种：人民币"
    "每10股派息数（元）（含税）279.93现金分红金额（含税）1.00"
    "合并报表中归属于上市公司普通股股东的净利润2.00"
    "现金分红金额占合并报表中归属于上市公司普通股股东的净利润的比率（%）3.00"
    "以现金方式回购股份计入现金分红的金额4.00合计分红金额（含税）5.00"
    "合计分红金额占合并报表中归属于上市公司普通股股东的净利润的比率（%）6.00"
)
TAIL = (
    "(五)最近三个会计年度现金分红情况√适用□不适用单位：元币种：人民币"
    "最近三个会计年度累计现金分红金额（含税）(1)1.00最近三个会计年度累计回购并注销金额(2)2.00"
    "最近三个会计年度现金分红和回购并注销累计金额(3)=(1)+(2)3.00"
    "最近三个会计年度年均净利润金额(4)4.00"
)


@pytest.fixture
def pages():
    return {
        1: f"{HEADER}\n1 / 143\n公司代码：600519 公司简称：贵州茅台\n{HEADER}",
        32: f"{HEADER}\n32 / 143\n八、利润分配或资本公积金转增预案\n{PRIOR}",
        33: f"{HEADER}\n33 / 143\n{FIRST}{MIDDLE}{NOTE}{TAIL}",
    }


def parse(pages, **updates):
    metadata = {
        "url": REPORT_URL,
        "document_sha256": "a" * 64,
        "document_size": 1082847,
        "received_at": "2026-10-23T03:47:32.5618772Z",
    }
    return parse_confirmation(pages, **(metadata | updates))


def notice(**updates):
    return StockCashNotice(
        **(
            {
                "notice_id": "临2025-053",
                "published_on": date(2025, 12, 11),
                "fiscal_year": 2025,
                "fiscal_period": "interim",
                "scheduled_record_date": date(2025, 12, 18),
                "scheduled_ex_date": date(2025, 12, 19),
                "scheduled_payment_date": date(2025, 12, 19),
                "gross_cash_per_ex_date_share": "23.957",
                "differential_distribution": False,
                "document_url": INTERIM_SOURCE_URL,
                "document_sha256": "b" * 64,
                "document_size": 119946,
                "received_at": "2026-10-23T03:32:32.0276731Z",
            }
            | updates
        )
    )


def test_report_day_and_per_ten_cash_not_annual_proposal(pages):
    result = parse(pages)
    assert result.reported_cash_per_10_shares == "239.57"
    assert result.implemented_on == date(2025, 12, 19)
    assert result.implementation_precision == "day"
    assert result.payment_status == result.economic_coverage == "unverified"
    assert result.document_published_on is None
    assert result.received_at == "2026-10-23T03:47:32.5618772Z"
    assert result.document_sha256 == "a" * 64
    assert not hasattr(result, "available_at")
    assert not hasattr(result, "yield_ratio")


def test_amount_is_parsed_not_pinned(pages):
    pages[33] = (
        pages[33]
        .replace("239.57", "300.01")
        .replace("合计派发现金红利300.01亿元", "合计派发现金红利375.69亿元")
    )
    assert parse(pages).reported_cash_per_10_shares == "300.01"


def test_reviewed_grouped_share_base(pages):
    pages[33] = pages[33].replace("125227.02万股", "125,227.02万股")
    assert parse(pages).reported_cash_per_10_shares == "239.57"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("239.57元", "238.57元"),
        ("2025年12月实施完毕", "2025年11月实施完毕"),
        ("2025年12月19日", "2025年12月32日"),
        ("2025年12月19日", "2024年12月19日"),
        ("2025年12月19日", "2025年12月"),
        ("该方案已于", "该方案计划于"),
        ("每10股派发", "每股派发"),
        ("中期利润分配方案", "年度利润分配方案"),
        ("（含税）", "（税后）"),
        ("(五)", "(五)更正公告"),
        ("125227.02万股", "0.00万股"),
        ("125227.02万股", "125,22.02万股"),
        ("300.01亿元", "0亿元"),
        ("300.01亿元", "300.02亿元"),
    ],
)
def test_malformed_or_conflicting_evidence_rejects(pages, old, new):
    pages[33] = pages[33].replace(old, new, 1)
    with pytest.raises(CashConfirmationRejected, match="^MOUTAI_CASH_CONFIRMATION_REJECTED$"):
        parse(pages)


@pytest.mark.parametrize("key,value", [(1, None), (32, "x"), (33, "x" * 20001)])
def test_wrong_pages_reject(pages, key, value):
    pages[key] = value
    with pytest.raises(CashConfirmationRejected):
        parse(pages)


def test_duplicate_note_reject(pages):
    pages[33] += NOTE
    with pytest.raises(CashConfirmationRejected):
        parse(pages)


def test_missing_page_reject(pages):
    del pages[1]
    with pytest.raises(CashConfirmationRejected):
        parse(pages)


@pytest.mark.parametrize(
    "extra",
    ["公司2025年中期现金分红尚未实际完成。", "(二)现金分红政策的专项说明", "其他追加条款。"],
)
def test_unknown_tail_and_duplicate_heading_reject(pages, extra):
    pages[33] += extra
    with pytest.raises(CashConfirmationRejected):
        parse(pages)


@pytest.mark.parametrize(
    "extra",
    ["公司2025年中期现金分红尚未实际完成。", "2025年中期利润分配方案未获通过。", "新增其他条款。"],
)
def test_unknown_or_conflicting_previous_section_reject(pages, extra):
    pages[32] = pages[32].replace(
        "八、利润分配或资本公积金转增预案", "八、利润分配或资本公积金转增预案" + extra
    )
    with pytest.raises(CashConfirmationRejected):
        parse(pages)


@pytest.mark.parametrize(
    "updates",
    [
        {"url": REPORT_URL + "?x=1"},
        {"url": REPORT_URL.replace("https://", "http://")},
        {"document_sha256": "A" * 64},
        {"document_size": True},
        {"document_size": 4194305},
        {"received_at": "2025-12-18T16:00:00Z"},
        {"received_at": "2026-10-23T03:47:32+08:00"},
    ],
)
def test_metadata_rejects(pages, updates):
    with pytest.raises(CashConfirmationRejected):
        parse(pages, **updates)


def test_join_matches_without_changing_receipts_or_giving_coverage(pages):
    confirmation, terms = parse(pages), notice()
    joined = match_confirmation(terms, confirmation)
    assert joined.notice is terms and joined.confirmation is confirmation
    assert terms.implementation_status == "unverified"
    assert joined.confirmation.economic_coverage == "unverified"
    assert joined.notice.received_at != joined.confirmation.received_at
    assert not hasattr(joined, "available_at")


@pytest.mark.parametrize(
    "updates",
    [
        {"gross_cash_per_ex_date_share": "23.958"},
        {"scheduled_ex_date": date(2025, 12, 20), "scheduled_payment_date": date(2025, 12, 20)},
    ],
)
def test_join_mismatching_terms_reject(pages, updates):
    with pytest.raises(CashConfirmationRejected):
        match_confirmation(notice(**updates), parse(pages))


def test_join_revalidates_bypassed_models(pages):
    forged = notice().model_copy(update={"economic_coverage": "complete"})
    with pytest.raises(CashConfirmationRejected):
        match_confirmation(forged, parse(pages))
    with pytest.raises(CashConfirmationRejected):
        match_confirmation(notice(), parse(pages).model_copy(update={"document_size": True}))


def test_closed_model(pages):
    result = parse(pages)
    with pytest.raises(ValueError):
        ReportedCashConfirmation.model_validate(result.model_dump() | {"yield_ratio": "0.1"})
    with pytest.raises(ValueError):
        result.implemented_on = date(2025, 12, 20)


@pytest.mark.parametrize("field", ["report_year", "fiscal_year"])
def test_years_are_strict_integer(pages, field):
    with pytest.raises(ValueError):
        ReportedCashConfirmation.model_validate(parse(pages).model_dump() | {field: 2025.0})
