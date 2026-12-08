"""One reviewed annual-report confirmation; no complete coverage or PDF admission."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

from laicai.market.stock_cash_notice_contract import (
    ZONE,
    Day,
    Hash,
    Received,
    StockCashNotice,
    received_instant,
)

REPORT_URL = (
    "https://www.moutaichina.com/mtgf/articleFileDir/2026-04/17/"
    "07cf01cc11a14ea18cfadf9ebe2a4eb3.pdf"
)
MAX_REPORT_BYTES = 4 * 1024 * 1024
MAX_PAGE_CHARACTERS = 20_000
_HEADER = "贵州茅台酒股份有限公司2025年年度报告"
_AMOUNT = r"(?:0|[1-9][0-9]{0,4})(?:\.[0-9]{1,8})?"
_DAY = r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日"
_SHARES = r"(?:[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3})\.[0-9]{1,4}"
_NUMBER = r"(?:0|[1-9][0-9]{0,14}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4})(?:\.[0-9]{1,8})?"
_MIDDLE = (
    "(二)现金分红政策的专项说明√适用□不适用"
    "是否符合公司章程的规定或股东会决议的要求√是□否"
    "分红标准和比例是否明确和清晰√是□否相关的决策程序和机制是否完备√是□否"
    "独立董事是否履职尽责并发挥了应有的作用√是□否"
    "中小股东是否有充分表达意见和诉求的机会,其合法权益是否得到了充分保护√是□否"
    "(三)报告期内盈利且母公司可供股东分配利润为正,但未提出现金利润分配方案预案的,"
    "公司应当详细披露原因以及未分配利润的用途和使用计划□适用√不适用"
    "(四)本报告期利润分配及资本公积金转增股本预案√适用□不适用单位:元币种:人民币"
    "每10股派息数(元)(含税)#现金分红金额(含税)#"
    "合并报表中归属于上市公司普通股股东的净利润#"
    "现金分红金额占合并报表中归属于上市公司普通股股东的净利润的比率(%)#"
    "以现金方式回购股份计入现金分红的金额#合计分红金额(含税)#"
    "合计分红金额占合并报表中归属于上市公司普通股股东的净利润的比率(%)#"
)
_TAIL = (
    "(五)最近三个会计年度现金分红情况√适用□不适用单位:元币种:人民币"
    "最近三个会计年度累计现金分红金额(含税)(1)#最近三个会计年度累计回购并注销金额(2)#"
    "最近三个会计年度现金分红和回购并注销累计金额(3)=(1)+(2)#"
    "最近三个会计年度年均净利润金额(4)#"
)


class CashConfirmationRejected(ValueError):
    def __init__(self):
        super().__init__("MOUTAI_CASH_CONFIRMATION_REJECTED")


def _amount(value):
    if (
        type(value) is not str
        or re.fullmatch(_AMOUNT, value) is None
        or not Decimal(0) < Decimal(value) <= Decimal(10_000)
        or "." in value
        and value.endswith("0")
    ):
        raise ValueError("MOUTAI_CASH_CONFIRMATION_REJECTED")
    return value


class ReportedCashConfirmation(BaseModel):
    """Reported actual day, not public timestamp, payment or financial permission."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, validate_default=True)

    contract: Literal["600519-cash-report-confirmation/v1"] = "600519-cash-report-confirmation/v1"
    instrument_id: Literal["XSHG:600519"] = "XSHG:600519"
    report_year: Annotated[StrictInt, Field(ge=2025, le=2025)] = 2025
    fiscal_year: Annotated[StrictInt, Field(ge=2025, le=2025)] = 2025
    fiscal_period: Literal["interim"] = "interim"
    reported_cash_per_10_shares: Annotated[StrictStr, BeforeValidator(_amount)]
    implemented_on: Day
    implementation_status: Literal["reported_completed"] = "reported_completed"
    implementation_precision: Literal["day"] = "day"
    payment_status: Literal["unverified"] = "unverified"
    economic_coverage: Literal["unverified"] = "unverified"
    document_published_on: Literal[None] = None
    document_url: Literal[REPORT_URL]
    document_sha256: Hash
    document_size: Annotated[StrictInt, Field(ge=1, le=MAX_REPORT_BYTES)]
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        received_day = received_instant(self.received_at).astimezone(ZONE).date()
        if (
            self.implemented_on.year != self.fiscal_year
            or self.implemented_on > received_day
            or received_day <= date(self.report_year, 12, 31)
        ):
            raise ValueError("MOUTAI_CASH_CONFIRMATION_REJECTED")
        return self


def _page(value, number):
    if type(value) is not str or not 0 < len(value) <= MAX_PAGE_CHARACTERS:
        raise ValueError
    if any(ord(char) < 32 and char not in "\n\r\t\f" for char in value):
        raise ValueError
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))
    prefix = f"{_HEADER}{number}/143"
    if not compact.startswith(prefix) or compact.count(_HEADER) != (2 if number == 1 else 1):
        raise ValueError
    return compact[len(prefix) :]


def _section(text, before, after):
    if text.count(before) != 1 or text.count(after) != 1:
        raise ValueError
    return text.split(before)[1].split(after)[0]


def parse_confirmation(pages, *, url, document_sha256, document_size, received_at):
    """Parse reviewed pages 1/32/33; callers must independently bind original bytes.

    Annual proposals and buybacks on the same page are not cash candidates. The
    report supplies an actual implementation day, not its public release clock.
    URL upload paths and board approval dates never manufacture available_at.
    """
    try:
        if (
            type(pages) is not dict
            or set(pages) != {1, 32, 33}
            or any(type(key) is not int for key in pages)
        ):
            raise ValueError
        cover = _page(pages[1], 1)
        if cover != f"公司代码:600519公司简称:贵州茅台{_HEADER}":
            raise ValueError
        previous, current = _page(pages[32], 32), _page(pages[33], 33)
        if any(word in previous + current for word in ("更正", "修订", "撤销", "取消", "补充公告")):
            raise ValueError
        if previous.count("八、利润分配或资本公积金转增预案") != 1 or not previous.endswith(
            "该利润分配已于2025年6月实施完毕。"
        ):
            raise ValueError
        prefix, prior = previous.split("八、利润分配或资本公积金转增预案")
        if "2025年中期" in prefix:
            raise ValueError
        prior_match = re.fullmatch(
            r"\(一\)现金分红政策的制定、执行或调整情况√适用□不适用"
            r"1\.根据公司2024年度股东大会审议通过的《2024年度利润分配方案》,公司以实施权益分派"
            r"股权登记日登记的总股本扣除回购专用证券账户内的股份为基数,实施2024年年度利润分配,"
            rf"向公司全体股东每10股派发现金红利({_AMOUNT})元\(含税\)。"
            r"该利润分配方案经公司董事会审议通过之后,提交公司股东大会审议通过。"
            r"股东大会审议该议案时,对中小股东进行了单独计票。该利润分配已于2025年6月实施完毕。",
            prior,
        )
        if prior_match is None:
            raise ValueError
        _amount(prior_match[1])
        if any(
            current.count(marker) != 1
            for marker in (
                "(二)现金分红政策的专项说明",
                "(四)本报告期利润分配及资本公积金转增股本预案",
                "(五)最近三个会计年度现金分红情况",
            )
        ):
            raise ValueError
        first = current.split("(二)现金分红政策的专项说明")[0]
        match = re.fullmatch(
            r"2\.根据公司2025年第一次临时股东大会审议通过的《2025年中期利润分配方案》,公司以"
            rf"实施权益分派股权登记日总股本({_SHARES})万股为基数,向公司全体股东每10股派发现金红利"
            rf"({_AMOUNT})元\(含税\)。该利润分配方案经公司董事会审议通过之后,提交公司股东大会审议通过。"
            r"股东大会审议议案时,对中小股东进行了单独计票。该利润分配已于([0-9]{4})年([0-9]{1,2})月"
            r"实施完毕。报告期内,公司利润分配符合公司《章程》的规定。",
            first,
        )
        if match is None:
            raise ValueError
        shares_wan = Fraction(Decimal(match[1].replace(",", "")))
        if not 0 < shares_wan <= 10**9:
            raise ValueError
        amount = _amount(match[2])
        middle = current[len(first) :].split("说明:合并分红金额包含2025年中期利润分配。")[0]
        tail = (
            "(五)最近三个会计年度现金分红情况"
            + current.split("(五)最近三个会计年度现金分红情况")[1]
        )
        for value, template in ((middle, _MIDDLE), (tail, _TAIL)):
            if re.fullmatch(re.escape(template).replace(r"\#", _NUMBER), value) is None:
                raise ValueError
        note = _section(
            current, "说明:合并分红金额包含2025年中期利润分配。", "(五)最近三个会计年度现金分红情况"
        )
        repeated = re.fullmatch(
            r"公司于2025年11月28日召开2025年第一次临时股东大会,审议通过了《2025年中期利润分配方案》,"
            r"以实施权益分派股权登记日登记的总股本为基数,对公司全体股东每10股派发现金红利"
            rf"({_AMOUNT})元\(含税\),合计派发现金红利({_NUMBER})亿元\(含税\),"
            rf"该方案已于{_DAY}实施完毕。",
            note,
        )
        if repeated is None or _amount(repeated[1]) != amount:
            raise ValueError
        total_yi = Fraction(Decimal(repeated[2].replace(",", "")))
        expected_yi = shares_wan * Fraction(Decimal(amount)) / 100_000
        scaled = expected_yi * 100
        rounded = Fraction(
            (scaled.numerator * 2 + scaled.denominator) // (2 * scaled.denominator), 100
        )
        if not 0 < total_yi <= 10**8 or total_yi != rounded:
            raise ValueError
        implemented = date(*(int(part) for part in repeated.groups()[2:]))
        if (implemented.year, implemented.month) != (int(match[3]), int(match[4])):
            raise ValueError
        return ReportedCashConfirmation(
            reported_cash_per_10_shares=amount,
            implemented_on=implemented,
            document_url=url,
            document_sha256=document_sha256,
            document_size=document_size,
            received_at=received_at,
        )
    except (ValueError, TypeError, ArithmeticError, OverflowError):
        raise CashConfirmationRejected() from None


@dataclass(frozen=True)
class MatchedCashConfirmation:
    notice: StockCashNotice
    confirmation: ReportedCashConfirmation


def match_confirmation(notice, confirmation) -> MatchedCashConfirmation:
    """Match two parsed facts only; no public-clock, unit-window or TTM admission."""
    try:
        if (
            type(notice) is not StockCashNotice
            or type(confirmation) is not ReportedCashConfirmation
        ):
            raise ValueError
        # Frozen models can still be constructed/copied without validation.
        StockCashNotice.model_validate(notice.model_dump(mode="python"))
        ReportedCashConfirmation.model_validate(confirmation.model_dump(mode="python"))
        if (
            (notice.instrument_id, notice.fiscal_year, notice.fiscal_period)
            != (confirmation.instrument_id, confirmation.fiscal_year, confirmation.fiscal_period)
            or notice.scheduled_ex_date != confirmation.implemented_on
            or Fraction(Decimal(notice.gross_cash_per_ex_date_share))
            != Fraction(Decimal(confirmation.reported_cash_per_10_shares)) / 10
        ):
            raise ValueError
        return MatchedCashConfirmation(notice, confirmation)
    except (ValueError, TypeError, ArithmeticError):
        raise CashConfirmationRejected() from None
