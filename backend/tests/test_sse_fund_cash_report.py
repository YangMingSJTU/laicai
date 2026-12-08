"""Synthetic complete page arrays; no ignored reports, PDF decoding or network."""

from datetime import date
from decimal import Inexact, localcontext

import pytest
from pydantic import ValidationError

from laicai.market.fund_cash_report_contract import (
    ANNUAL_URL,
    CUSTODIAN,
    FULL_NAME,
    INTERIM_URL,
    MANAGER,
    MAX_DOCUMENT_BYTES,
    MAX_PAGE_CHARACTERS,
    FundCashReport,
    FundCashReportRejected,
)
from laicai.market.providers.sse_fund_cash_report import parse_report

RECEIVED = "2026-10-23T05:12:34.1234567Z"
TABLE_HEADER = (
    "单位：人民币元 序号 权益登记日 除息日 每10份基金份额分红数 现金形式发放总额 "
    "再投资形式发放总额 本期利润分配合计 备注 场内 场外"
)


def pages(kind="interim", *, cash=None, ex_day=None):
    annual = kind == "annual"
    year, count = (2025, 83) if annual else (2026, 67)
    label = f"{year}年" + ("年度报告" if annual else "中期报告")
    end = "2025年12月31日" if annual else "2026年6月30日"
    publication = "2026年3月31日" if annual else "2026年8月29日"
    gross = cash or ("0.8800" if annual else "1.2300")
    declared = "2025年6月11日" if annual else "2026年1月12日"
    record = "2025年6月17日" if annual else "2026年1月16日"
    ex = ex_day or ("2025年6月18日" if annual else "2026年1月19日")
    opening, sub, redemption, closing = (
        ("100,000.00", "10,000.00", "5,000.00", "105,000.00")
        if annual
        else ("105,000.00", "5,000.00", "10,000.00", "100,000.00")
    )
    contents = ["其他报告内容。" for _ in range(count)]
    contents[0] = (
        f"{FULL_NAME} {label} {end} 基金管理人：{MANAGER} "
        f"基金托管人：{CUSTODIAN} 送出日期：{publication}"
    )
    contents[1] = f"本报告期自{year}年1月1日起至{end}止。"
    contents[4] = (
        f"§2 基金简介 2.1 基金基本情况 基金名称 {FULL_NAME} 基金简称 华泰柏瑞沪深300ETF "
        "场内简称 300ETF(扩位证券简称：沪深300ETF华泰柏瑞) 基金主代码 510300 "
        "基金运作方式 交易型开放式 基金合同生效日 2012年5月4日 "
        f"基金管理人 {MANAGER} 基金托管人 {CUSTODIAN} 报告期末基金份额总额 {closing}份 "
        "基金合同存续期 不定期 基金份额上市的证券交易所 上海证券交易所 上市日期 2012年5月28日 "
        "2.2 基金产品说明 其他产品说明。"
    )
    manager_heading = "4.8" if annual else "4.7"
    contents[2] = (
        "1.2 目录\n§1 重要提示及目录 ........ 2\n1.1 重要提示 ........ 2\n1.2 目录 ........ 3\n"
        "§2 基金简介 ........ 5\n2.1 基金基本情况 ........ 5\n"
        f"§4 管理人报告 ........ {'9' if annual else '7'}\n"
        f"{manager_heading} 管理人对报告期内基金利润分配情况的说明 ........ "
        f"{'14' if annual else '11'}\n"
        + (
            "§8 投资组合报告 ........ 61\n8.2 报告期末按行业分类的股票投资组合 ........ 61"
            if annual
            else "§7 投资组合报告 ........ 46\n"
            "7.8 报告期末按公允价值占基金资产净值比例大小排序的前五名贵金属投资明细 ........ 58"
        )
    )
    contents[3] = (
        "8.3 报告期末按公允价值占基金资产净值比例大小排序的所有股票投资明细 ........ 63\n"
        "§9 基金份额持有人信息 ........ 75\n§10 开放式基金份额变动 ........ 76\n"
        "§11 重大事件揭示 ........ 76\n13.3 查阅方式 ........ 83"
        if annual
        else "7.9 报告期末按公允价值占基金资产净值比例大小排序的前五名权证投资明细 ........ 58\n"
        "§8 基金份额持有人信息 ........ 59\n§9 开放式基金份额变动 ........ 60\n"
        "§10 重大事件揭示 ........ 60\n12.3 查阅方式 ........ 67"
    )
    contents[13 if annual else 10] = (
        f"{manager_heading} 管理人对报告期内基金利润分配情况的说明 "
        "根据基金合同的规定，基金收益评价日核定的基金累计报酬率超过标的指数同期累计报酬率"
        f"达到1%以上，方可进行收益分配。本报告期内，本基金符合分红条件：于{declared}宣告"
    )
    contents[14 if annual else 11] = (
        f"{year}年度第1次分红，向截至{record}止在本基金注册登记机构登记在册的本基金全体"
        f"基金份额持有人，按每10份基金份额派发红利{gross}元。 "
        f"{'4.9' if annual else '4.8'} 报告期内管理人对本基金持有人数或基金资产净值预警情形的说明 "
        "其他风险提示。"
    )
    cash_heading = "7.4.11" if annual else "6.4.11"
    row = f"1 {record} {ex} - {gross} 1,234,567.89 - 1,234,567.89 - "
    total = f"合计 - - - {gross} 1,234,567.89 - 1,234,567.89 - "
    end_cash = ("7.4.12" if annual else "6.4.12") + f" 期末（{end}）本基金持有的流通受限证券"
    if annual:
        contents[44] = f"{cash_heading} 利润分配情况 {TABLE_HEADER}"
        contents[45] = row + total + end_cash
    else:
        contents[31] = f"{cash_heading} 利润分配情况 {TABLE_HEADER} " + row + total + end_cash
    contents[75 if annual else 59] = (
        f"§{'10' if annual else '9'} 开放式基金份额变动 单位：份 "
        "基金合同生效日（2012年5月4日）基金份额总额 32,968,633,875.00 "
        f"本报告期期初基金份额总额 {opening} 本报告期基金总申购份额 {sub} "
        f"减：本报告期基金总赎回份额 {redemption} 本报告期基金拆分变动份额 - "
        f"本报告期期末基金份额总额 {closing} §{'11' if annual else '10'} 重大事件揭示"
    )
    return [
        body if index == 0 else f"华泰柏瑞沪深300ETF{label}\n第{index + 1}页 共{count}页\n{body}"
        for index, body in enumerate(contents)
    ]


def metadata(kind="interim", **updates):
    return (
        dict(
            url=ANNUAL_URL if kind == "annual" else INTERIM_URL,
            document_sha256="a" * 64,
            document_size=2_000_000,
            received_at=RECEIVED,
        )
        | updates
    )


def parse(kind="interim", **updates):
    return parse_report(pages(kind), **metadata(kind, **updates))


@pytest.mark.parametrize("kind", ["annual", "interim"])
def test_report_confirms_only_its_original_market_ex_event_and_raw_units(kind):
    result = parse(kind)
    year = 2025 if kind == "annual" else 2026
    event = result.events[0]
    assert isinstance(result, FundCashReport)
    assert result.report_kind == kind and result.report_year == year
    assert result.period_start == date(year, 1, 1)
    assert result.period_end == (date(year, 12, 31) if kind == "annual" else date(year, 6, 30))
    assert result.published_on == (date(2026, 3, 31) if kind == "annual" else date(2026, 8, 29))
    assert event.event_id == f"XSHG:510300:{year}:distribution:1"
    assert event.declaration_year == year and event.distribution_number == event.row_number == 1
    assert event.declared_on == (date(2025, 6, 11) if kind == "annual" else date(2026, 1, 12))
    assert event.record_date == (date(2025, 6, 17) if kind == "annual" else date(2026, 1, 16))
    assert event.ex_date == (date(2025, 6, 18) if kind == "annual" else date(2026, 1, 19))
    assert event.cash_per_ten_units == ("0.8800" if kind == "annual" else "1.2300")
    assert event.cash_total_cny == event.distribution_total_cny == "1,234,567.89"
    assert event.status == "reported_ex_dividend"
    assert event.payment_date is None and event.payment_status == "unverified"
    assert result.economic_coverage == result.conversion_coverage == "unverified"
    assert result.unit_movement.reported_split_marker == "-"
    assert result.unit_movement.closing_units == (
        "105,000.00" if kind == "annual" else "100,000.00"
    )
    assert result.received_at == RECEIVED and result.document_sha256 == "a" * 64
    assert "implemented_on" not in type(event).model_fields


@pytest.mark.parametrize("kind", ["annual", "interim"])
def test_cash_and_ex_date_are_parsed_not_constants_and_key_is_not_an_ex_date(kind):
    ex = "2025年6月19日" if kind == "annual" else "2026年1月20日"
    result = parse_report(pages(kind, cash="2.5000", ex_day=ex), **metadata(kind))
    assert result.events[0].cash_per_ten_units == "2.5000"
    assert result.events[0].ex_date.day == (19 if kind == "annual" else 20)
    assert result.events[0].event_id == parse(kind).events[0].event_id


@pytest.mark.parametrize("kind", ["annual", "interim"])
@pytest.mark.parametrize("edit", ["declaration_order", "impossible_date", "future_ex", "ordinal"])
def test_agreeing_terms_still_require_real_in_period_ordered_dates_and_reviewed_ordinal(kind, edit):
    value = pages(kind)
    annual = kind == "annual"
    if edit == "declaration_order":
        value[13 if annual else 10] = value[13 if annual else 10].replace(
            "6月11日" if annual else "1月12日", "6月18日" if annual else "1月17日"
        )
    elif edit == "impossible_date":
        value = [part.replace("6月17日" if annual else "1月16日", "2月30日") for part in value]
    elif edit == "future_ex":
        index = 45 if annual else 31
        value[index] = value[index].replace(
            "2025年6月18日" if annual else "2026年1月19日", "2026年12月31日"
        )
    else:
        value[14 if annual else 11] = value[14 if annual else 11].replace("年度第1次", "年度第2次")
    with pytest.raises(FundCashReportRejected):
        parse_report(value, **metadata(kind))


@pytest.mark.parametrize("kind", ["annual", "interim"])
@pytest.mark.parametrize(
    "edit",
    [
        "cover_name",
        "basic_name",
        "code",
        "title",
        "publication",
        "period",
        "cash_unit",
        "manager_cash",
        "record",
        "table_total",
        "zero_cash",
        "cash_currency",
        "extra_row",
        "unknown_clause",
        "split",
        "unit_balance",
        "closing_identity",
        "duplicate",
    ],
)
def test_wrong_identity_terms_units_and_ambiguous_critical_sections_reject(kind, edit):
    value = pages(kind)
    annual = kind == "annual"
    cash_page = 45 if annual else 31
    unit_page = 75 if annual else 59
    if edit == "cover_name":
        value[0] = value[0].replace(FULL_NAME, "其他交易型基金")
    elif edit == "basic_name":
        value[4] = value[4].replace(FULL_NAME, "其他交易型基金")
    elif edit == "code":
        value[4] = value[4].replace("510300", "510301")
    elif edit == "title":
        value[0] += "更正报告"
    elif edit == "publication":
        value[0] = value[0].replace("送出日期：2026年", "送出日期：2025年")
    elif edit == "period":
        value[1] = value[1].replace("年1月1日起", "年1月2日起")
    elif edit == "cash_unit":
        value[cash_page - 1 if annual else cash_page] = value[
            cash_page - 1 if annual else cash_page
        ].replace("每10份", "每份")
    elif edit == "manager_cash":
        index = 14 if annual else 11
        value[index] = value[index].replace("派发红利", "派发红利9")
    elif edit == "record":
        value[cash_page] = value[cash_page].replace(
            "6月17日" if annual else "1月16日", "6月16日" if annual else "1月15日", 1
        )
    elif edit == "table_total":
        value[cash_page] = value[cash_page].replace("合计 - - -", "合计 - - - 1", 1)
    elif edit == "zero_cash":
        value = [part.replace("0.8800" if annual else "1.2300", "0.0000") for part in value]
    elif edit == "cash_currency":
        index = cash_page - 1 if annual else cash_page
        value[index] = value[index].replace("人民币元", "美元")
    elif edit == "extra_row":
        value[cash_page] = value[cash_page].replace("合计", "2 另一个分配事件 合计")
    elif edit == "unknown_clause":
        index = 14 if annual else 11
        value[index] = value[index].replace("元。", "元。另有未知分配方案。")
    elif edit == "split":
        value[unit_page] = value[unit_page].replace("拆分变动份额 -", "拆分变动份额 0.00")
    elif edit == "unit_balance":
        value[unit_page] = value[unit_page].replace("总申购份额 ", "总申购份额 9")
    elif edit == "closing_identity":
        value[4] = value[4].replace("报告期末基金份额总额 ", "报告期末基金份额总额 9")
    else:
        value[6] += value[13 if annual else 10].split("\n", 2)[2]
    with pytest.raises(FundCashReportRejected):
        parse_report(value, **metadata(kind))


@pytest.mark.parametrize(
    "updates",
    [
        {"url": ANNUAL_URL},
        {"url": INTERIM_URL + "?download=1"},
        {"url": INTERIM_URL + "#page=1"},
        {"url": INTERIM_URL.replace("www.sse.com.cn", "sse.com.cn.evil")},
        {"url": None},
        {"document_sha256": "A" * 64},
        {"document_sha256": "a" * 63},
        {"document_sha256": 12},
        {"document_size": 0},
        {"document_size": MAX_DOCUMENT_BYTES + 1},
        {"document_size": True},
        {"received_at": "2026-08-28T15:59:59Z"},
        {"received_at": "2026-10-23T05:12:34"},
        {"received_at": "2026-10-23T05:12:34.12345678Z"},
    ],
)
def test_bad_source_metadata_fails_with_only_a_static_reason(updates):
    with pytest.raises(FundCashReportRejected) as rejected:
        parse(**updates)
    assert str(rejected.value) == rejected.value.code
    assert str(rejected.value).startswith("FUND_CASH_REPORT_")
    assert "evil" not in str(rejected.value)


@pytest.mark.parametrize(
    "edit",
    [
        "none",
        "string",
        "few",
        "many",
        "non_string",
        "empty",
        "page_size",
        "total_size",
        "swap",
        "counter",
        "header",
        "control",
    ],
)
def test_complete_bounded_ordered_page_input_is_required(edit):
    value = pages()
    if edit == "none":
        value = None
    elif edit == "string":
        value = "not pages"
    elif edit == "few":
        value.pop()
    elif edit == "many":
        value += [value[-1]]
    elif edit == "non_string":
        value[20] = 20
    elif edit == "empty":
        value[20] = ""
    elif edit == "page_size":
        value[20] = "x" * (MAX_PAGE_CHARACTERS + 1)
    elif edit == "total_size":
        value = [part + "x" * 5000 for part in value]
    elif edit == "swap":
        value[20], value[21] = value[21], value[20]
    elif edit == "counter":
        value[20] = value[20].replace("第21页", "第22页")
    elif edit == "header":
        value[20] = value[20].replace("300ETF2026", "300ETF2025")
    else:
        value[20] += "\x00secret"
    with pytest.raises(FundCashReportRejected):
        parse_report(value, **metadata())


def test_frozen_nested_contract_rejects_coercion_and_authority_inflation():
    result = parse()
    with pytest.raises(ValidationError):
        result.events[0].status = "paid"
    payload = result.model_dump(mode="python")
    for updates in [
        {"report_year": 2026.0},
        {"report_year": True},
        {"page_count": 67.0},
        {"extra": 1},
        {"conversion_coverage": "complete"},
        {"economic_coverage": "complete"},
    ]:
        with pytest.raises(ValidationError):
            FundCashReport.model_validate(payload | updates)
    for updates in [
        {"declaration_year": 2026.0},
        {"distribution_number": 1.0},
        {"row_number": True},
        {"payment_date": date(2026, 1, 27)},
        {"cash_per_ten_units": "0"},
        {"cash_per_ten_units": "10000.0001"},
        {"cash_per_ten_units": 1.23},
        {"cash_total_cny": "0"},
        {"cash_total_cny": "NaN"},
        {"cash_total_cny": "1" * 1000},
        {"cash_total_cny": "-1"},
        {"cash_total_cny": "1000000000000001"},
    ]:
        with pytest.raises(ValidationError):
            type(result.events[0]).model_validate(result.events[0].model_dump() | updates)


def test_original_receipt_precision_and_decimal_context_do_not_change_source_values():
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        result = parse(received_at="2026-08-28T16:00:00.1234567Z", document_size=MAX_DOCUMENT_BYTES)
    assert result.received_at == "2026-08-28T16:00:00.1234567Z"
    assert result.events[0].cash_per_ten_units == "1.2300"


def test_exact_page_size_boundary_and_tuple_pages_remain_supported():
    value = pages()
    value[20] += "字" * (MAX_PAGE_CHARACTERS - len(value[20]))
    result = parse_report(tuple(value), **metadata(received_at="2026-10-23T05:12:34.123456+00:00"))
    assert result.page_count == 67
    assert result.received_at == "2026-10-23T05:12:34.123456+00:00"


@pytest.mark.parametrize("method", ["copy", "construct"])
@pytest.mark.parametrize("target", ["report", "event_status", "event_payment", "unit"])
def test_instances_are_revalidated_including_nested_copy_and_construct_bypasses(method, target):
    result = parse()
    if target == "report":
        original, updates = result, {"economic_coverage": "complete"}
    elif target == "event_status":
        original, updates = result.events[0], {"status": "paid"}
    elif target == "event_payment":
        original, updates = result.events[0], {"payment_status": "paid"}
    else:
        original, updates = result.unit_movement, {"reported_split_marker": "0"}
    forged = (
        original.model_copy(update=updates)
        if method == "copy"
        else type(original).model_construct(**(original.__dict__ | updates))
    )
    with pytest.raises(ValidationError):
        type(original).model_validate(forged)
    if target != "report":
        update = {"unit_movement": forged} if target == "unit" else {"events": (forged,)}
        with pytest.raises(ValidationError):
            FundCashReport.model_validate(result.__dict__ | update)
        with pytest.raises(ValidationError):
            FundCashReport.model_validate(result.model_copy(update=update))
    assert type(original).model_validate(original) == original


@pytest.mark.parametrize("kind", ["annual", "interim"])
@pytest.mark.parametrize("toc_page", [3, 4])
def test_directory_pages_cannot_hide_a_second_complete_conflicting_distribution_body(
    kind, toc_page
):
    value = pages(kind)
    first, last = (13, 14) if kind == "annual" else (10, 11)
    extra = value[first].split("\n", 2)[2] + value[last].split("\n", 2)[2]
    extra = extra.replace("派发红利", "派发红利9")
    value[toc_page - 1] += "\n" + extra
    with pytest.raises(FundCashReportRejected):
        parse_report(value, **metadata(kind))


def test_directory_entries_require_order_leaders_and_bounded_destinations():
    for before, after in [
        ("1.1 重要提示 ........ 2", "1.1 重要提示 2"),
        ("1.1 重要提示 ........ 2", "1.1 重要提示 ........ 99"),
        ("1.1 重要提示 ........ 2", "1.3 重要提示 ........ 2"),
        ("1.2 目录\n", ""),
    ]:
        value = pages()
        assert before in value[2]
        value[2] = value[2].replace(before, after, 1)
        with pytest.raises(FundCashReportRejected):
            parse_report(value, **metadata())
    value = pages()
    value[2] = value[2].replace("........", ". . . . . . . .")
    assert parse_report(value, **metadata()).report_year == 2026
