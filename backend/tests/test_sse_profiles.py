import json
import subprocess
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.market.profile_contract import FundProfileBatch
from laicai.market.providers import sse_profiles as source

NOW = datetime(2026, 10, 19, 12, tzinfo=UTC)
URL = (
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_2Q86.pdf"
)


def pages():
    return (
        source.TITLE + "送出日期:2026年8月29日",
        "本报告中财务资料未经审计。本报告期自2026年1月1日起至2026年6月30日止。",
        "2.1基金基本情况.....5 2.2基金产品说明.....5 2.3基金管理人和基金托管人.....5",
        "2.1基金基本情况基金名称" + source.FULL_NAME + "基金简称沪深300ETF"
        "基金主代码510300基金合同生效日2012年5月4日基金管理人华泰柏瑞基金管理有限公司"
        "基金托管人中国工商银行股份有限公司报告期末基金份额总额100.00份上市日期2012年5月28日"
        "2.2基金产品说明投资目标跟踪标的指数业绩比较基准沪深300指数风险收益特征股票基金"
        "2.3基金管理人和基金托管人",
        "§3主要财务指标和基金净值表现3.1主要会计数据和财务指标金额单位:人民币元"
        "3.1.2期末数据和指标报告期末(2026年6月30日)期末基金资产净值1,000.00"
        "期末基金份额净值10.0000 3.1.3累计期末指标",
        "管理人报酬按前一日基金资产净值0.15%的年费率计提；"
        "的托管费按前一日基金资产净值0.05%的年费率计提",
    )


def parse(value=None, **kwargs):
    return source.parse_document(
        pages() if value is None else value,
        url=URL,
        document_sha256="a" * 64,
        announced_on=date(2026, 8, 29),
        received_at=NOW,
        **kwargs,
    )


def row(index=1, *, title=source.TITLE, day="2026-08-29", url=None):
    return {
        "NUM": str(index),
        "TITLE": title,
        "SSEDATE": day,
        "SECURITY_CODE": "510300",
        "ORG_BULLETIN_TYPE_DESC": "定期报告",
        "URL": url or URL.removeprefix("https://www.sse.com.cn"),
    }


def listing(rows, *, page=1, total=None):
    total = len(rows) if total is None else total
    return json.dumps(
        {
            "sqlId": "COMMON_PL_JJXX_JJGG_NEW_L",
            "result": rows,
            "pageHelp": {
                "total": total,
                "pageCount": max(1, (total + 24) // 25),
                "pageNo": page,
                "pageSize": 25,
                "data": rows,
            },
        }
    ).encode()


def test_exact_units_dates_report_fees_and_toc_are_not_financial_performance():
    batch = parse()
    assert batch.net_assets_cny == Decimal("1000.00")
    assert batch.total_units == Decimal("100.00")
    assert batch.unit_nav_cny == Decimal("10.0000")
    assert batch.management_fee_annual_rate == Decimal("0.0015")
    assert batch.custody_fee_annual_rate == Decimal("0.0005")
    assert batch.report.evidence_pages == (4, 5, 6)
    assert batch.report.audited is False and batch.fee_effective_from is None


@pytest.mark.parametrize(
    "field",
    [
        "net_assets_cny",
        "total_units",
        "unit_nav_cny",
        "management_fee_annual_rate",
        "custody_fee_annual_rate",
    ],
)
def test_small_supported_decimals_are_plain_strings_not_exponent_notation(field):
    batch = parse().model_copy(update={field: Decimal("0.00000001")})
    assert batch.model_dump(mode="json")[field] == "0.00000001"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("基金主代码510300", "基金主代码510301"),
        ("人民币元", "人民币万元"),
        ("2026年6月30日", "2026年7月1日"),
        ("未经审计", "已经审计"),
        ("0.15%", "15%"),
        ("1,000.00", "1,,000.00"),
        ("1,000.00", "-1,000.00"),
        ("1,000.00", "1,100.00"),
        ("100.00份", "100.00万份"),
        ("期末基金资产净值1,000.00", "期末基金资产净值1,000.00期末基金资产净值1,000.00"),
        ("0.05%的年费率计提", "0.05%的年费率计提的托管费按前一日基金资产净值0.04%的年费率计提"),
    ],
)
def test_changed_ambiguous_or_wrong_unit_template_rejected(old, new):
    with pytest.raises(source.ProfileCollectionRejected, match="PROFILE_TEMPLATE_UNSUPPORTED"):
        parse(tuple(page.replace(old, new) for page in pages()))


def test_unsupported_title_and_mismatched_announcement_are_not_guessed():
    for old, new in (
        ("2026年中期报告", "2026年第3季度报告"),
        ("送出日期:2026年8月29日", "送出日期:2026年8月30日"),
    ):
        with pytest.raises(source.ProfileCollectionRejected):
            parse(tuple(page.replace(old, new) for page in pages()))


def test_collection_rechecks_listing_after_extracting_one_selected_report():
    calls = []

    def fetch(url, *, deadline):
        calls.append(url)
        return b"%PDF-fixture" if url == URL else listing([row()])

    batch = source.collect(clock=lambda: NOW, fetch=fetch, extractor=lambda raw: pages())
    assert batch.full_name == source.FULL_NAME
    assert len(calls) == 3 and calls[0] == calls[2] and calls[1] == URL


def test_collection_reaches_report_beyond_first_directory_page():
    first = [
        row(i, title="其他公告", day="2026-09-01", url=f"/other/{i}.pdf") for i in range(1, 26)
    ]
    last = [row(26)]
    calls = []

    def fetch(url, *, deadline):
        calls.append(url)
        if url == URL:
            return b"%PDF-fixture"
        return (
            listing(last, page=2, total=26)
            if "pageHelp.pageNo=2" in url
            else listing(first, total=26)
        )

    assert source.collect(clock=lambda: NOW, fetch=fetch, extractor=lambda raw: pages())
    assert len(calls) == 4


@pytest.mark.parametrize(
    "case",
    [
        "newer",
        "abbreviated",
        "undated",
        "same-day",
        "revision",
        "duplicate",
        "changed",
        "missing",
        "bad-url",
        "bad-list",
    ],
)
def test_no_newer_or_inconsistent_listing_can_fall_back_to_old_report(case):
    rows = [row()]
    if case in {"newer", "revision"}:
        title = source.FULL_NAME + (
            "2026年第3季度报告" if case == "newer" else "2026年中期报告更正"
        )
        rows = [row(title=title, day="2026-09-01", url="/different.pdf"), row(2)]
    if case in {"abbreviated", "undated", "same-day"}:
        title = "华泰柏瑞沪深300ETF2026年第3季度报告" if case != "undated" else "中期报告更正"
        rows = [
            row(
                title=title,
                day="2026-08-29" if case == "same-day" else "2026-09-01",
                url="/different.pdf",
            ),
            row(2),
        ]
    if case == "duplicate":
        rows.append(row(2))
    if case == "missing":
        rows[0]["TITLE"] = "其他公告"
    if case == "bad-url":
        rows[0]["URL"] = "https://private.invalid/510300.pdf"
    calls = []

    def fetch(url, *, deadline):
        calls.append(url)
        if url == URL:
            return b"%PDF-fixture"
        if case == "bad-list":
            return b"{}"
        value = deepcopy(rows)
        if case == "changed" and len(calls) == 3:
            value[0]["TITLE"] += "更正"
        return listing(value)

    with pytest.raises(source.ProfileCollectionRejected):
        source.collect(clock=lambda: NOW, fetch=fetch, extractor=lambda raw: pages())


@pytest.mark.parametrize(
    "now",
    [datetime(2027, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 9, 1)],
)
def test_review_expiry_or_unavailable_range_never_fetches(now):
    def fetch(*args, **kwargs):
        pytest.fail("Unexpected network call")

    with pytest.raises(source.ProfileCollectionRejected):
        source.collect(clock=lambda: now, fetch=fetch)


def test_bounded_child_has_explicit_utf8_and_does_not_inherit_secrets(monkeypatch):
    seen = []
    monkeypatch.setenv("LAICAI_DATABASE_URL", "private-sentinel")

    def run(command, **kwargs):
        seen.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=parse().model_dump_json().encode())

    monkeypatch.setattr(source.subprocess, "run", run)
    assert isinstance(source.collect_bounded(), FundProfileBatch)
    command, options = seen[0]
    assert command[1:4] == ["-I", "-X", "utf8"]
    assert "LAICAI_DATABASE_URL" not in options["env"]
    assert options["timeout"] == 50
    assert options["stdin"] is subprocess.DEVNULL


@pytest.mark.parametrize("case", ["timeout", "bad-json", "large", "error", "private-error"])
def test_bounded_child_failure_is_static_and_closed(monkeypatch, case):
    def run(*args, **kwargs):
        if case == "timeout":
            raise subprocess.TimeoutExpired("private-sentinel", 50)
        return SimpleNamespace(
            returncode=1 if case.endswith("error") else 0,
            stdout={
                "bad-json": b"private-sentinel",
                "large": b"x" * 32_001,
                "error": b'{"error":"PROFILE_TIMEOUT"}',
                "private-error": b'{"error":"private-sentinel"}',
            }[case],
        )

    monkeypatch.setattr(source.subprocess, "run", run)
    with pytest.raises(source.ProfileCollectionRejected) as rejected:
        source.collect_bounded()
    assert "private-sentinel" not in str(rejected.value)


@pytest.mark.parametrize(
    "raw", [b"not PDF", b"%PDF-" + b"x" * source.MAX_BYTES], ids=["wrong-type", "oversize"]
)
def test_decoder_rejects_wrong_type_and_oversize_before_reader(raw):
    with pytest.raises(source.ProfileCollectionRejected, match="PROFILE_PDF_UNSUPPORTED"):
        source.extract_pdf(raw)
