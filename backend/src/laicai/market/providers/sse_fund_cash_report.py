"""Pure reviewed-report parser; no PDF extraction, IO, coverage or payment inference."""

import re
import unicodedata
from datetime import date

from pydantic import ValidationError

from laicai.market.fund_cash_report_contract import (
    CUSTODIAN,
    FULL_NAME,
    MANAGER,
    MAX_PAGE_CHARACTERS,
    MAX_TEXT_CHARACTERS,
    FundCashReport,
    FundCashReportEvent,
    FundCashReportRejected,
    FundUnitMovement,
    number,
    reviewed_report,
)

_DATE = r"[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日"
_INTEGER = r"(?:0|[1-9][0-9]{0,14}|[1-9][0-9]{0,2}(?:,[0-9]{3})+)"
_MONEY = _INTEGER + r"\.[0-9]{2}"
_PER_TEN = r"(?:0|[1-9][0-9]{0,4})\.[0-9]{4}"
_TABLE_HEADER = (
    "单位:人民币元序号权益登记日除息日每10份基金份额分红数现金形式发放总额"
    "再投资形式发放总额本期利润分配合计备注场内场外"
)
_POLICY = (
    "根据基金合同的规定,基金收益评价日核定的基金累计报酬率超过标的指数同期累计报酬率"
    "达到1%以上,方可进行收益分配。本报告期内,本基金符合分红条件:于"
)


def _match(pattern, text):
    result = re.fullmatch(pattern, text)
    if result is None:
        raise ValueError
    return result


def _day(text):
    return date(
        *(
            int(value)
            for value in _match(r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日", text).groups()
        )
    )


def _span(text, start, end):
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError
    before, rest = text.split(start)
    body, after = rest.split(end)
    return body


def _toc_pages(values, report):
    """The two reviewed directory pages contain entries, never financial bodies."""
    previous_section, previous_page = (), 0
    annual = report.kind == "annual"
    boundaries = (("§1", "8.2"), ("8.3", "13.3")) if annual else (("§1", "7.8"), ("7.9", "12.3"))
    for index, (first, last) in zip((2, 3), boundaries, strict=True):
        lines = [
            re.sub(r"\s+", "", line)
            for line in unicodedata.normalize("NFKC", values[index]).splitlines()
            if line.strip()
        ]
        expected = [f"华泰柏瑞沪深300ETF{report.label}", f"第{index + 1}页共{report.page_count}页"]
        if index == 2:
            expected.append("1.2目录")
        if lines[: len(expected)] != expected or len(lines) <= len(expected):
            raise ValueError
        entries = []
        for line in lines[len(expected) :]:
            entry = _match(
                r"(§[1-9][0-9]?|[1-9][0-9]?(?:\.[0-9]{1,2}){1,3})"
                r"[\u3400-\u9fff][^.]+?\.{3,}([1-9][0-9]?)",
                line,
            )
            section = tuple(int(part) for part in entry[1].removeprefix("§").split("."))
            destination = int(entry[2])
            if (
                not previous_section < section
                or not previous_page <= destination <= report.page_count
            ):
                raise ValueError
            previous_section, previous_page = section, destination
            entries.append(entry[1])
        if entries[0] != first or entries[-1] != last:
            raise ValueError


def _pages(values, report):
    if type(values) not in (list, tuple) or len(values) != report.page_count:
        raise FundCashReportRejected("FUND_CASH_REPORT_INPUT_INVALID")
    if any(type(value) is not str or not 0 < len(value) <= MAX_PAGE_CHARACTERS for value in values):
        raise FundCashReportRejected("FUND_CASH_REPORT_INPUT_INVALID")
    if sum(len(value) for value in values) > MAX_TEXT_CHARACTERS:
        raise FundCashReportRejected("FUND_CASH_REPORT_INPUT_INVALID")
    _toc_pages(values, report)
    result = []
    for index, value in enumerate(values):
        if any(ord(char) < 32 and char not in "\n\r\t\f" for char in value):
            raise ValueError
        value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))
        if index:
            prefix = f"华泰柏瑞沪深300ETF{report.label}第{index + 1}页共{report.page_count}页"
            if not value.startswith(prefix) or len(re.findall(r"第[0-9]+页共[0-9]+页", value)) != 1:
                raise ValueError
            value = value[len(prefix) :]
        if not value:
            raise ValueError
        result.append(value)
    if sum(len(value) for value in result) > MAX_TEXT_CHARACTERS:
        raise ValueError
    return result


def parse_report(pages, *, url, document_sha256, document_size, received_at) -> FundCashReport:
    """Read only the reviewed report's identity and three complete critical sections."""
    try:
        report = reviewed_report(url)
        normalized = _pages(pages, report)
        cover = _match(
            re.escape(FULL_NAME + report.label)
            + rf"({_DATE})"
            + re.escape(f"基金管理人:{MANAGER}基金托管人:{CUSTODIAN}送出日期:")
            + rf"({_DATE})",
            normalized[0],
        )
        if _day(cover[1]) != report.end or _day(cover[2]) != report.published:
            raise ValueError
        period = re.findall(rf"本报告期自({_DATE})起至({_DATE})止。", normalized[1])
        if len(period) != 1 or tuple(map(_day, period[0])) != (date(report.year, 1, 1), report.end):
            raise ValueError
        basic = _span(normalized[4], "2.1基金基本情况", "2.2基金产品说明")
        basic_match = _match(
            re.escape(
                f"基金名称{FULL_NAME}基金简称华泰柏瑞沪深300ETF"
                "场内简称300ETF(扩位证券简称:沪深300ETF华泰柏瑞)基金主代码510300"
                "基金运作方式交易型开放式基金合同生效日2012年5月4日"
                f"基金管理人{MANAGER}基金托管人{CUSTODIAN}报告期末基金份额总额"
            )
            + rf"({_MONEY})份"
            + re.escape(
                "基金合同存续期不定期基金份额上市的证券交易所上海证券交易所上市日期2012年5月28日"
            ),
            basic,
        )
        annual = report.kind == "annual"
        manager_start = ("4.8" if annual else "4.7") + "管理人对报告期内基金利润分配情况的说明"
        manager_end = ("4.9" if annual else "4.8") + (
            "报告期内管理人对本基金持有人数或基金资产净值预警情形的说明"
        )
        cash_start = ("7.4.11" if annual else "6.4.11") + "利润分配情况"
        end_date = f"{report.end.year}年{report.end.month}月{report.end.day}日"
        cash_end = ("7.4.12" if annual else "6.4.12") + (
            f"期末({end_date})本基金持有的流通受限证券"
        )
        unit_start = ("§10" if annual else "§9") + "开放式基金份额变动"
        unit_end = ("§11" if annual else "§10") + "重大事件揭示"
        # Pages 3/4 are the reviewed table of contents, not duplicate bodies.
        body = "".join(normalized[4:])
        if any(
            body.count(marker) != 1
            for marker in (manager_start, manager_end, cash_start, cash_end, unit_start, unit_end)
        ):
            raise ValueError
        manager = _span(
            "".join(normalized[index - 1] for index in report.manager_pages),
            manager_start,
            manager_end,
        )
        declaration = _match(
            re.escape(_POLICY)
            + rf"({_DATE})宣告([0-9]{{4}})年度第1次分红,向截至({_DATE})"
            + re.escape(
                "止在本基金注册登记机构登记在册的本基金全体基金份额持有人,按每10份基金份额派发红利"
            )
            + r"((?:0|[1-9][0-9]{0,4})(?:\.[0-9]{1,8})?)元。",
            manager,
        )
        cash = _span(
            "".join(normalized[index - 1] for index in report.cash_pages), cash_start, cash_end
        )
        financial = _match(
            re.escape(_TABLE_HEADER)
            + rf"1({_DATE})({_DATE})-({_PER_TEN})({_MONEY})-({_MONEY})-"
            + rf"合计---({_PER_TEN})({_MONEY})-({_MONEY})-",
            cash,
        )
        if (
            _day(declaration[3]) != _day(financial[1])
            or number(declaration[4]) != number(financial[3])
            or financial.groups()[2:5] != financial.groups()[5:8]
        ):
            raise ValueError
        movement = _span(normalized[report.unit_page - 1], unit_start, unit_end)
        units = _match(
            re.escape("单位:份基金合同生效日(2012年5月4日)基金份额总额")
            + rf"({_MONEY})"
            + rf"本报告期期初基金份额总额({_MONEY})本报告期基金总申购份额({_MONEY})"
            + rf"减:本报告期基金总赎回份额({_MONEY})本报告期基金拆分变动份额-"
            + rf"本报告期期末基金份额总额({_MONEY})",
            movement,
        )
        if not number(units[1]) or units[5] != basic_match[1]:
            raise ValueError
        declaration_year = int(declaration[2])
        return FundCashReport(
            report_kind=report.kind,
            report_year=report.year,
            period_start=date(report.year, 1, 1),
            period_end=report.end,
            published_on=report.published,
            events=(
                FundCashReportEvent(
                    event_id=f"XSHG:510300:{declaration_year}:distribution:1",
                    declaration_year=declaration_year,
                    distribution_number=1,
                    declared_on=_day(declaration[1]),
                    record_date=_day(financial[1]),
                    ex_date=_day(financial[2]),
                    cash_per_ten_units=financial[3],
                    cash_total_cny=financial[4],
                    distribution_total_cny=financial[5],
                ),
            ),
            unit_movement=FundUnitMovement(
                reported_split_marker="-",
                opening_units=units[2],
                subscriptions=units[3],
                redemptions=units[4],
                closing_units=units[5],
            ),
            document_url=url,
            document_sha256=document_sha256,
            document_size=document_size,
            page_count=report.page_count,
            received_at=received_at,
        )
    except FundCashReportRejected:
        raise
    except (ValueError, TypeError, ArithmeticError, ValidationError, UnicodeError):
        raise FundCashReportRejected("FUND_CASH_REPORT_TEMPLATE_UNSUPPORTED") from None
