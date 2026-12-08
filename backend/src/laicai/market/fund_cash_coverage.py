"""510300-only reviewed-source coverage; never personal cash/payment permission.

The policy trusts the official index's classifications and the fund's separate
event-disclosure process, not arbitrary PDFs, calendar passage or net unit flows.
Unreviewed event classes fail closed. It is not absolute external-source assurance.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from laicai.market.cash_yield_math import (
    CashDistribution,
    CashYieldMath,
    calculate_cash_yield,
)
from laicai.market.fund_cash_report_contract import (
    FULL_NAME,
    FundCashReport,
    number,
)
from laicai.market.providers.sse_fund_cash_listing import (
    ListingEnumeration,
    ListingRejected,
    validate_two_rounds,
)

POLICY_ID = "sse-510300-cash-coverage-policy/2026-10-23"
START = date(2025, 10, 1)
EARLIEST_PRICE = date(2026, 10, 1)
LAST_PRICE = date(2026, 12, 31)
_ZONE = ZoneInfo("Asia/Shanghai")
_CASH_DECLARATIONS = {
    date(2025, 6, 11): (
        "https://www.sse.com.cn/disclosure/fund/announcement/c/new/"
        "2025-06-11/510300_20250611_ZAU4.pdf"
    ),
    date(2026, 1, 12): (
        "https://www.sse.com.cn/disclosure/fund/announcement/c/new/"
        "2026-01-12/510300_20260112_VTCZ.pdf"
    ),
}
_UNDERWRITING = "华泰柏瑞基金管理有限公司关于旗下基金投资关联方承销期内承销证券的公告"
_PRODUCT = "更新招募类/产品资料概要公告及文件"
_NON_EVENT = frozenset(
    {
        (_UNDERWRITING, "重大关联交易事项", "临时报告(基金)"),
        (
            "华泰柏瑞基金管理有限公司关于旗下基金投资关联方承销可转换公司债券的关联交易公告",
            "重大关联交易事项",
            "临时报告(基金)",
        ),
        (
            "华泰柏瑞基金管理有限公司关于旗下基金获配拓荆科技（688072）非公开发行A股的公告",
            "重大关联交易事项",
            "临时报告(基金)",
        ),
    }
)
# Regular, already reviewed report identities only. Same-title later reissues
# must be reviewed rather than silently classified as the original document.
_REGULAR_REPORTS = {
    ("2025-01-22", "TVL5"): ("2024年第4季度报告", "季度报告"),
    ("2025-04-22", "Y2W8"): ("2025年第1季度报告", "季度报告"),
    ("2025-07-21", "P6RU"): ("2025年第2季度报告", "季度报告"),
    ("2025-10-28", "LQSR"): ("2025年第3季度报告", "季度报告"),
    ("2026-01-22", "ZDUH"): ("2025年第4季度报告", "季度报告"),
    ("2026-04-22", "XODY"): ("2026年第1季度报告", "季度报告"),
    ("2026-07-21", "IQ8D"): ("2026年第2季度报告", "季度报告"),
    ("2025-03-31", "07Z1"): ("2024年年度报告", "年度报告"),
    ("2025-08-30", "9SZQ"): ("2025年中期报告", "中期报告"),
}
_VERSIONED_DOCUMENTS = {
    ("2025-11-24", "9WR7"): (FULL_NAME + "基金产品资料概要更新", _PRODUCT, "基金运作(基金)"),
    ("2025-03-25", "W5NO"): (FULL_NAME + "基金产品资料概要更新", _PRODUCT, "基金运作(基金)"),
    ("2025-11-24", "ZZ6T"): (
        FULL_NAME + "更新的招募说明书2025年第3号（申购赎回清单版本更新）",
        _PRODUCT,
        "基金运作(基金)",
    ),
    ("2025-08-13", "CVXN"): (
        FULL_NAME + "更新的招募说明书2025年第2号",
        _PRODUCT,
        "基金运作(基金)",
    ),
    ("2025-03-22", "BA5J"): (
        FULL_NAME + "更新的招募说明书2025年第1号（基金合同和托管协议变更）",
        _PRODUCT,
        "基金运作(基金)",
    ),
    ("2026-08-13", "FPSL"): (
        FULL_NAME + "更新的招募说明书2026年第1号",
        _PRODUCT,
        "基金运作(基金)",
    ),
    ("2025-03-20", "YV4V"): (
        FULL_NAME + "基金合同",
        "修订基金合同/协议公告及文件",
        "基金运作(基金)",
    ),
    ("2025-03-20", "WVT3"): (
        FULL_NAME + "托管协议",
        "修订基金合同/协议公告及文件",
        "基金运作(基金)",
    ),
    ("2025-03-20", "3OBB"): (
        "关于华泰柏瑞基金管理有限公司旗下部分指数基金指数使用费调整为基金管理人承担"
        "并修订基金合同的公告",
        "其他事项",
        "临时报告(基金)",
    ),
    ("2025-11-22", "GI3V"): (
        "华泰柏瑞基金管理有限公司关于旗下部分上交所ETF申购赎回清单版本更新的公告",
        _PRODUCT,
        "基金运作(基金)",
    ),
    ("2026-01-08", "0DLV"): (
        "华泰柏瑞基金管理有限公司关于" + FULL_NAME + "变更扩位证券简称的公告",
        "基金名称、简称变更",
        "临时报告(基金)",
    ),
}


class FundCashCoverageRejected(ValueError):
    """Closed diagnostics only; no source title or body in errors."""


def _reject(reason):
    raise FundCashCoverageRejected("FUND_CASH_COVERAGE_" + reason)


@dataclass(frozen=True)
class ReviewedFundCashYield:
    coverage_start: date
    coverage_end: date
    cash_events: tuple[CashDistribution, ...]
    report_receipts: tuple[str, ...]
    math: CashYieldMath
    policy_id: str = POLICY_ID
    contract: Literal["sse-510300-cash-coverage/v1"] = "sse-510300-cash-coverage/v1"
    payment_status: Literal["unverified"] = "unverified"


def _non_event(fields):
    triple = tuple(fields[key] for key in ("TITLE", "ORG_BULLETIN_TYPE_DESC", "BULLETIN_TYPE_DESC"))
    if triple in _NON_EVENT:
        return True
    known_documents = {
        key: (FULL_NAME + title, category, "定期报告(基金)")
        for key, (title, category) in _REGULAR_REPORTS.items()
    } | _VERSIONED_DOCUMENTS
    for (day, suffix), expected in known_documents.items():
        path = (
            "/disclosure/fund/announcement/c/new/"
            + day
            + "/510300_"
            + day.replace("-", "")
            + "_"
            + suffix
            + ".pdf"
        )
        if fields["URL"] == path:
            return triple == expected
    return False


def _reports(values):
    if type(values) not in (list, tuple) or len(values) != 2:
        _reject("REPORTS_INVALID")
    try:
        result = tuple(FundCashReport.model_validate(value) for value in values)
    except (ValidationError, TypeError, ValueError):
        _reject("REPORTS_INVALID")
    kinds = tuple((r.report_kind, r.report_year) for r in result)
    if kinds != (("annual", 2025), ("interim", 2026)):
        _reject("REPORTS_INVALID")
    if number(result[0].unit_movement.closing_units) != number(
        result[1].unit_movement.opening_units
    ):
        _reject("UNIT_BASE_CONFLICT")
    return result


def _enumeration(value):
    if type(value) is not ListingEnumeration:
        _reject("ENUMERATION_INVALID")
    try:
        checked = validate_two_rounds(value.round_one, value.round_two)
    except (ListingRejected, TypeError, ValueError):
        _reject("ENUMERATION_INVALID")
    if value != checked:
        _reject("ENUMERATION_INVALID")
    return checked


def _upper_bound(published):
    """End-of-publication-day bound, not an asserted exact release timestamp."""
    return datetime.combine(published + timedelta(days=1), time(), tzinfo=_ZONE).astimezone(UTC)


def _per_unit(per_ten):
    # Exact base-ten exponent shift, independent of the ambient Decimal context.
    parts = Decimal(per_ten.replace(",", "")).as_tuple()
    return Decimal((parts.sign, parts.digits, parts.exponent - 1))


def calculate_reviewed_fund_cash_yield(
    *,
    enumeration,
    reports,
    price,
    price_date,
    price_cutoff,
    currency="CNY",
    price_basis="unadjusted",
):
    """Derive eligibility and exact arithmetic from the full reviewed evidence.

    Scope: 2026 Q4 prices, a complete 2025/2026 index through that price day,
    the two reviewed full reports, no unreviewed notices or unit events in either
    enumerated year. An announcement before the window can take effect within it.
    Historical financial ex-date rows confirm market ex-distribution, not payment.
    Their own date-only public bound must precede the requested price cutoff.
    Report unit dashes are cross-checks only: no-conversion admission additionally
    requires classification of the whole in-window official event index.
    """
    index, admitted_reports = _enumeration(enumeration), _reports(reports)
    end = index.round_one[-1].end
    if type(price_date) is not date or not EARLIEST_PRICE <= price_date <= min(end, LAST_PRICE):
        _reject("PRICE_RANGE_INVALID")
    # The math layer independently checks UTC, Beijing day, raw-price basis and
    # bounded positive prices even when no event is eventually selected.
    events = tuple(
        CashDistribution(
            event_id=event.event_id,
            instrument_id="XSHG:510300",
            scope="real",
            ex_date=event.ex_date,
            cash_per_unit=_per_unit(event.cash_per_ten_units),
            available_at=_upper_bound(report.published_on),
            implemented_at=None,
            implemented_on=event.ex_date,
            kind="ordinary",
        )
        for report in admitted_reports
        for event in report.events
    )
    calculated = calculate_cash_yield(
        instrument_id="XSHG:510300",
        scope="real",
        currency=currency,
        price=price,
        price_date=price_date,
        price_cutoff=price_cutoff,
        price_basis=price_basis,
        distributions=events,
        conversions=(),
    )
    if any(_upper_bound(report.published_on) > price_cutoff for report in admitted_reports):
        _reject("PUBLIC_EVIDENCE_UNAVAILABLE")

    by_url = {row.document_url: row for row in index.rows}
    cash_dates = {event.declared_on for report in admitted_reports for event in report.events}
    matched_notices = set()
    for report in admitted_reports:
        entry = by_url.get(report.document_url)
        if entry is None:
            _reject("REPORT_ANCHOR_MISSING")
        fields = dict(entry.raw_fields)
        expected_kind = "年度报告" if report.report_kind == "annual" else "中期报告"
        if (
            entry.published_on != report.published_on
            or fields["TITLE"] != FULL_NAME + f"{report.report_year}年" + expected_kind
            or fields["ORG_BULLETIN_TYPE_DESC"] != expected_kind
            or fields["BULLETIN_TYPE_DESC"] != "定期报告(基金)"
        ):
            _reject("REPORT_ANCHOR_CONFLICT")
    for entry in index.rows:
        fields = dict(entry.raw_fields)
        is_cash = (
            entry.title == FULL_NAME + "分红公告"
            and fields["ORG_BULLETIN_TYPE_DESC"] == "收益分配"
            and fields["BULLETIN_TYPE_DESC"] == "基金运作(基金)"
        )
        if is_cash:
            if (
                entry.published_on not in cash_dates
                or entry.published_on in matched_notices
                or entry.document_url != _CASH_DECLARATIONS.get(entry.published_on)
            ):
                _reject("UNREVIEWED_CASH_NOTICE")
            matched_notices.add(entry.published_on)
            continue
        if entry.document_url in {report.document_url for report in admitted_reports}:
            continue
        if not _non_event(fields):
            _reject("UNREVIEWED_ANNOUNCEMENT")
    if matched_notices != cash_dates:
        _reject("CASH_NOTICE_MISSING")
    if any(item.reason != "outside_window" for item in calculated.excluded):
        _reject("EVENT_UNRESOLVED")
    return ReviewedFundCashYield(
        START, end, events, tuple(report.received_at for report in admitted_reports), calculated
    )
