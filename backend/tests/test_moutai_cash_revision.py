"""Synthetic reviewed-template cases; no PDF artifacts, IO, or live facts."""

import re
from datetime import date
from decimal import Inexact, localcontext
from fractions import Fraction

import pytest

from laicai.market.providers.moutai_cash_revision import parse_revision
from laicai.market.stock_cash_revision_contract import (
    ERROR_CODES,
    MAX_TEXT_CHARACTERS,
    SOURCE_URL,
    StockCashRevisionRejected,
)

RECEIVED = "2026-10-23T14:35:17.8167771Z"


def _round(value, digits):
    scaled = value * 10**digits
    integer = (2 * scaled.numerator + scaled.denominator) // (2 * scaled.denominator)
    whole, fractional = divmod(integer, 10**digits)
    return f"{whole}.{fractional:0{digits}d}"


def _canonical(value):
    return value.rstrip("0").rstrip(".") if "." in value else value


def template(*, original_cash="1.23456", total=1_000_007, excluded=11, cancelled=2_500):
    """Complete legal shape with deliberately non-source amounts/share counts."""
    eligible = total - excluded
    new_total = total - cancelled
    original_amount = _round(Fraction(original_cash) * eligible, 2)
    cash = _round(Fraction(original_amount) / new_total, 5)
    amount = _round(Fraction(cash) * new_total, 2)
    # Format decimal strings without using a mutable Decimal context or floats.
    original_whole, original_cents = original_amount.split(".")
    new_whole, new_cents = amount.split(".")
    original_grouped = f"{int(original_whole):,}.{original_cents}"
    new_grouped = f"{int(new_whole):,}.{new_cents}"
    text = f"""1
证券简称：贵州茅台 证券代码：600519 编号：临2026－022
贵州茅台酒股份有限公司
关于调整2025年年度利润分配方案每股分红金额的公告
本公司董事会及全体董事保证本公告内容不存在任何虚假记载、误导性陈述或者重
大遗漏，并对其内容的真实性、准确性和完整性承担法律责任。
重要内容提示：
●每股拟派发现金红利金额：由{original_cash}元（含税）调整为{cash}元（含税）。
●截至本公告日，公司总股本为{new_total:,}股，回购专用证券账户
内股份数为0股，总股本扣除回购专用证券账户内的股份数为{new_total:,}股。
公司将按照维持分配总额不变的原则，调整后每股派发现金红利{cash}元（含税），
共计派发现金红利{new_grouped}元（含税），与董事会决议金额不一致系每股现金红利的尾数四舍五入所致。
一、由董事会制订的2025年年度利润分配方案
公司于2026年4月15日召开第四届董事会2026年度第六次会议，审议通过了
《关于2025年年度利润分配方案及2026年中期利润分配安排的议案》，公司拟以实施权益分派股权登记日
登记的总股本扣除回购专用账户内的股份为基数，实施2025年年度利润分配，向全体股东每股派发现金红利
{original_cash}元（含税），截至2026年3月31日，公司总股本为{total:,}
2
股，回购专用账户内的股份数为{excluded:,}股，总股本扣除回购专用账户内的股份数为{eligible:,}股，
以此计算合计拟派发现金红利{original_grouped}元（含税）。在实施权益分派的股权登记日前公司总股本
扣除回购专用账户内的股份数如发生变动的，将维持分配总额不变，相应调整每股分配比例，并将在相关公告中披露。
二、本次调整每股分配比例情况
2026年5月28日，公司披露了《关于股份回购实施结果暨股份变动的公告》，公司回购股份实施完成，
实际回购公司股份{cancelled:,}股，并于2026年5月28日在中国证券登记结算有限责任公司上海分公司将全部回购股份
注销。截至本公告披露日，公司总股本为{new_total:,}股，公司按照维持分配总额不变的原则，
对2025年年度利润分配方案的每股分配比例进行调整，调整后每股派发现金红利{cash}元（含税）。具体情况如下：
调整后每股派发现金红利=原定利润分配总额÷（公司总股本－回购专用证券账户内股份数）
={original_grouped}÷（{new_total:,}－0）={cash}元（含税，四舍五入保留小数点后五位）
利润分配总额=调整后每股派发现金红利×（公司总股本－回购专用证券账户内股份数）
={cash}×（{new_total:,}－0）={new_grouped}元（含税，保留小数点后两位）
综上所述，公司2025年年度利润分配以方案实施前总股本扣除回购专用证券账户内的股份数{new_total:,}股为基数，
每股派发现金红利{cash}元（含税），共计派发现金红利{new_grouped}元（含税），与董事会决议金额不一致系每股现金红利的
尾数四舍五入所致。在实施权益分派的股
3
权登记日前公司总股本扣除回购专用账户内的股份数如发生变动的，将维持分配总额不变，相应调整每股分配比例，
并将在相关公告中披露。
特此公告。
贵州茅台酒股份有限公司董事会
2026年6月3日"""
    expected = {
        "original_cash_per_share": _canonical(original_cash),
        "original_total_shares": total,
        "original_excluded_shares": excluded,
        "original_eligible_shares": eligible,
        "original_intended_total_cash": _canonical(original_amount),
        "cancelled_shares": cancelled,
        "adjusted_cash_per_share": _canonical(cash),
        "adjusted_total_shares": new_total,
        "adjusted_excluded_shares": 0,
        "adjusted_eligible_shares": new_total,
        "adjusted_rounded_total_cash": _canonical(amount),
    }
    return text, expected


def metadata(**updates):
    return {
        "url": SOURCE_URL,
        "document_sha256": "b" * 64,
        "document_size": 80_000,
        "received_at": RECEIVED,
        **updates,
    }


def parsed(**updates):
    text, _ = template()
    return parse_revision(text, **metadata(**updates))


def test_full_template_reconciles_every_term_but_never_implementation():
    text, expected = template()
    result = parse_revision(text, **metadata())
    assert {key: getattr(result, key) for key in expected} == expected
    assert result.prior_basis_on == date(2026, 3, 31)
    assert result.board_approved_on == date(2026, 4, 15)
    assert result.cancellation_on == date(2026, 5, 28)
    assert result.published_on == date(2026, 6, 3)
    assert result.notice_id == "临2026-022"
    assert result.fiscal_period == "annual"  # The title of the board motion also names interim.
    assert result.fiscal_year == 2025
    assert result.terms_status == "revision_notice"
    assert result.implementation_status == result.payment_status == "unverified"
    assert result.economic_coverage == "unverified"
    assert result.received_at == RECEIVED
    assert result.document_sha256 == "b" * 64
    assert result.document_size == 80_000
    assert result.document_url == SOURCE_URL
    assert {"available_at", "implemented_at", "unit_coverage", "event_id"}.isdisjoint(
        type(result).model_fields
    )


@pytest.mark.parametrize(
    "options",
    [
        {"original_cash": "2.01713", "total": 310_087, "excluded": 3, "cancelled": 117},
        {"original_cash": "0.12345", "total": 2_007, "excluded": 0, "cancelled": 17},
        {"original_cash": "3.001", "total": 9_001_107, "excluded": 9, "cancelled": 900},
    ],
)
def test_consistent_synthetic_terms_are_not_hardcoded_source_constants(options):
    text, expected = template(**options)
    result = parse_revision(text, **metadata())
    assert {key: getattr(result, key) for key in expected} == expected


def test_calculation_is_independent_of_decimal_context():
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        result = parsed()
    assert result.original_cash_per_share == "1.23456"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("临2026－022", "临2026－023"),
        ("证券代码：600519", "证券代码：600518"),
        ("证券简称：贵州茅台", "证券简称：其他证券"),
        ("贵州茅台酒股份有限公司", "其他股份有限公司"),
        ("2025年年度利润分配方案每股", "2026年中期利润分配方案每股"),
        ("2026年6月3日", "2026年6月5日"),
        ("2026年3月31日", "2026年6月4日"),
        ("2026年4月15日", "2026年3月30日"),
        ("2026年5月28日", "2026年6月4日"),
        ("每股拟派发现金红利金额", "每10股拟派发现金红利金额"),
        ("公司回购股份实施完成", "公司利润分配实施完成"),
        ("注销。截至本公告披露日", "转增。截至本公告披露日"),
        ("含税", "税后"),
        ("元", "美元"),
        ("四舍五入保留小数点后五位", "四舍五入保留小数点后四位"),
        ("保留小数点后两位", "保留小数点后三位"),
        ("重要内容提示：", ""),
        ("二、本次调整每股分配比例情况", ""),
        ("特此公告。", ""),
        ("\n2\n", "\n4\n"),
        ("\n3\n", "\n"),
        ("●", ""),
    ],
)
def test_changed_identity_dates_units_prose_and_missing_sections_fail_closed(old, new):
    text, _ = template()
    assert old in text
    with pytest.raises(StockCashRevisionRejected) as error:
        parse_revision(text.replace(old, new), **metadata())
    assert error.value.code in ERROR_CODES


@pytest.mark.parametrize(
    "value",
    [None, False, 1, b"text", "", "\x00", pytest.param("x" * 120_001, id="too-long")],
)
def test_input_is_a_bounded_text_only(value):
    with pytest.raises(StockCashRevisionRejected) as error:
        parse_revision(value, **metadata())
    assert error.value.code == "STOCK_CASH_REVISION_INPUT_INVALID"
    assert MAX_TEXT_CHARACTERS == 120_000


@pytest.mark.parametrize("suffix", ["?download=1", "#page=1", "/", ".evil"])
def test_exact_source_url_only(suffix):
    with pytest.raises(StockCashRevisionRejected) as error:
        parsed(url=SOURCE_URL + suffix)
    assert error.value.code == "STOCK_CASH_REVISION_SOURCE_INVALID"


@pytest.mark.parametrize(
    "updates",
    [
        {"document_sha256": "B" * 64},
        {"document_size": True},
        {"document_size": 0},
        {"document_size": 2 * 1024 * 1024 + 1},
        {"received_at": "2026-06-02T00:00:00Z"},
        {"received_at": "2026-06-03"},
        {"received_at": "2026-06-03T00:00:00.12345678Z"},
    ],
)
def test_document_receipt_does_not_admit_invalid_metadata(updates):
    with pytest.raises(StockCashRevisionRejected) as error:
        parsed(**updates)
    assert error.value.code in ERROR_CODES


def test_repeated_values_must_reconcile_in_each_location():
    text, expected = template()
    old = f"{expected['adjusted_total_shares']:,}"
    assert text.count(old) >= 4
    for match in re.finditer(re.escape(old), text):
        changed = (
            text[: match.start()]
            + f"{expected['adjusted_total_shares'] + 1:,}"
            + text[match.end() :]
        )
        with pytest.raises(StockCashRevisionRejected):
            parse_revision(changed, **metadata())


def test_consistent_but_false_formula_rejected():
    text, expected = template()
    cash = _round(Fraction(expected["adjusted_cash_per_share"]), 5)
    changed_cash = _round(Fraction(cash) + Fraction(1, 100_000), 5)
    with pytest.raises(StockCashRevisionRejected):
        parse_revision(text.replace(cash, changed_cash), **metadata())


@pytest.mark.parametrize("extra_digits", ["0", "00", "000"])
def test_adjusted_source_amount_really_has_the_disclosed_five_decimal_places(extra_digits):
    text, expected = template()
    cash = _round(Fraction(expected["adjusted_cash_per_share"]), 5)
    with pytest.raises(StockCashRevisionRejected):
        parse_revision(text.replace(cash, cash + extra_digits), **metadata())


@pytest.mark.parametrize(
    "field",
    [
        "original_cash_per_share",
        "original_total_shares",
        "original_excluded_shares",
        "original_eligible_shares",
        "original_intended_total_cash",
        "cancelled_shares",
        "adjusted_cash_per_share",
        "adjusted_rounded_total_cash",
    ],
)
def test_each_numeric_occurrence_is_checked_not_just_the_first(field):
    text, expected = template()
    value = expected[field]
    if "shares" in field:
        rendered = f"{value:,}"
        replacement = f"{value + 1:,}"
    elif "total_cash" in field:
        rendered = _round(Fraction(value), 2)
        whole, cents = rendered.split(".")
        rendered = f"{int(whole):,}.{cents}"
        replacement = "0.00"
    else:
        rendered = str(value)
        replacement = "0.00000" if field == "adjusted_cash_per_share" else "0"
    occurrences = list(re.finditer(re.escape(rendered), text))
    assert occurrences
    for match in occurrences:
        changed = text[: match.start()] + replacement + text[match.end() :]
        with pytest.raises(StockCashRevisionRejected):
            parse_revision(changed, **metadata())


def test_parser_diagnostics_never_echo_untrusted_content():
    text, _ = template()
    secret = "PRIVATE_TEXT_MUST_NOT_ESCAPE"
    with pytest.raises(StockCashRevisionRejected) as error:
        parse_revision(text + secret, **metadata())
    assert str(error.value) in ERROR_CODES
    assert secret not in str(error.value)


@pytest.mark.parametrize("extra", ["分红已实施。", "取消本次分红。", "每股送股1股。", "更正公告"])
def test_unknown_added_clauses_are_not_ignored(extra):
    text, _ = template()
    with pytest.raises(StockCashRevisionRejected):
        parse_revision(text + extra, **metadata())
