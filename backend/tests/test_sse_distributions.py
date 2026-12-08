"""Offline source/template boundaries; no network, Worker or database."""

import json
import subprocess
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import ValidationError

from laicai.market.distribution_contract import DistributionBatch
from laicai.market.providers import sse_distributions as source

NOW = datetime(2026, 10, 11, 12, tzinfo=UTC)
URL = (
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-01-12/510300_20260112_TEST.pdf"
)
TEXT = """
华泰柏瑞沪深300交易型开放式指数证券投资基金分红公告
公告送出日期：2026 年1月12日
基金主代码 510300
本次分红方案（单位：元/10 份基金份额）1.2300 有关年度分红次数的说明
基金收益分配采用现金方式。
权益登记日2026年1月16日
除息日2026年1月19日
现金红利发放日2026年1月27日
"""


def record(text=TEXT, **changes):
    return source.parse_document(
        text,
        **{
            "url": URL,
            "document_sha256": "a" * 64,
            "announced_on": date(2026, 1, 12),
            "received_at": NOW,
            **changes,
        },
    )


def batch(**changes):
    return DistributionBatch(
        **{
            "coverage_start": source.START,
            "coverage_end": date(2026, 10, 10),
            "received_at": NOW,
            "listing_sha256": ("b" * 64,),
            "announcement_count": 1,
            "records": (record(),),
            **changes,
        }
    )


def row(number=1, *, distribution=True):
    return {
        "SSEDATE": "2026-01-12",
        "ORG_BULLETIN_TYPE_DESC": "收益分配" if distribution else "基金运作",
        "NUM": str(number),
        "TITLE": source.TITLE,
        "SECURITY_CODE": "510300",
        "URL": URL.removeprefix("https://www.sse.com.cn")
        if distribution
        else f"/ignored-{number}.pdf",
    }


def listing(rows, *, page=1, total=None, **changes):
    total = len(rows) if total is None else total
    value = {
        "sqlId": source.SQL_ID,
        "pageHelp": {
            "pageNo": page,
            "pageSize": source.PAGE_SIZE,
            "pageCount": max(1, (total + source.PAGE_SIZE - 1) // source.PAGE_SIZE),
            "total": total,
            "data": rows,
        },
        "result": rows,
        **changes,
    }
    return json.dumps(value).encode()


def test_cash_amount_normalizes_ten_units_and_keeps_exact_decimal():
    item = record()
    assert str(item.cash_per_unit) == "0.123"
    assert item.record_date == date(2026, 1, 16)
    assert item.ex_date == date(2026, 1, 19)
    assert item.payment_date == date(2026, 1, 27)
    assert item.id == record(received_at=NOW + timedelta(seconds=1)).id
    assert batch().model_dump(mode="json")["records"][0]["cash_per_unit"] == "0.123"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("510300", "510301"),
        ("元/10", "元/1"),
        ("元/10", "美元/10"),
        ("1.2300", "0.0000"),
        ("1.2300", "NaN"),
        ("1.2300", "-1.23"),
        ("1.2300", "1,230.0"),
        ("1.2300", "10001.0000"),
        ("2026年1月16日", "2026年2月30日"),
        ("2026年1月16日", "2026年1月20日"),
        ("2026年1月27日", "2026年1月17日"),
        ("公告送出日期", "公告日期"),
        ("2026 年1月12日", "2026 年1月13日"),
        ("基金收益分配采用现金方式", "基金收益分配采用再投资方式"),
    ],
)
def test_unsupported_or_ambiguous_pdf_template_rejects(before, after):
    with pytest.raises(source.DisclosureRejected):
        record(TEXT.replace(before, after))


@pytest.mark.parametrize("label", ["基金主代码510300", "除息日2026年1月19日"])
def test_duplicate_required_field_rejects(label):
    with pytest.raises(source.DisclosureRejected):
        record(TEXT + label)


@pytest.mark.parametrize(
    "changes",
    [
        {"url": URL.replace("www.sse.com.cn", "evil.test")},
        {"url": URL.replace("510300_", "510301_")},
        {"url": URL + "?redirect=evil"},
        {"url": URL.replace("2026-01-12", "2026-01-13")},
        {"document_sha256": "a" * 63},
        {"received_at": NOW.replace(tzinfo=None)},
        {"received_at": datetime(2026, 1, 11, tzinfo=UTC)},
    ],
)
def test_record_provenance_rejects(changes):
    with pytest.raises(source.DisclosureRejected):
        record(**changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"instrument_id": "XSHG:510301"},
        {"source_id": "client-approved"},
        {"parser_version": "future-version"},
        {"coverage_start": date(2025, 1, 5)},
        {"coverage_end": date(2026, 10, 11)},
        {"coverage_end": date(2027, 1, 1)},
        {"coverage_end": date(2026, 1, 6)},
        {"announcement_count": 0},
        {"announcement_count": True},
        {"records": (record(), record()), "announcement_count": 2},
        {"received_at": NOW - timedelta(seconds=1)},
        {"listing_sha256": ()},
        {"listing_sha256": ("invalid",)},
        {"history_complete": True},
    ],
)
def test_batch_integrity_and_no_approval_fields(changes):
    with pytest.raises(ValidationError):
        batch(**changes)


@pytest.mark.parametrize("change", ["code", "date", "num", "title", "duplicate_view", "sql"])
def test_listing_mismatch_rejects(change):
    value = json.loads(listing([row()]))
    if change == "code":
        value["result"][0]["SECURITY_CODE"] = "510301"
    elif change == "date":
        value["result"][0]["SSEDATE"] = "2026-02-30"
    elif change == "num":
        value["result"][0]["NUM"] = "2"
    elif change == "title":
        value["result"][0]["TITLE"] = ""
    elif change == "duplicate_view":
        value["pageHelp"]["data"] = []
    else:
        value["sqlId"] = "wrong-query"
    with pytest.raises(source.DisclosureRejected):
        source.parse_listing(
            json.dumps(value).encode(), start=source.START, end=date(2026, 10, 10), page=1
        )


def test_collect_traverses_all_pages_rechecks_first_and_only_parses_distribution(monkeypatch):
    monkeypatch.setattr(source, "PAGE_SIZE", 2)
    rows = [row(n, distribution=n == 5) for n in range(1, 7)]
    calls = []

    def fetch(url, **_):
        calls.append(url)
        if url == URL:
            return b"%PDF-test"
        page = int(parse_qs(urlsplit(url).query)["pageHelp.pageNo"][0])
        return listing(rows[(page - 1) * 2 : page * 2], page=page, total=6)

    result = source.collect(clock=lambda: NOW, fetch=fetch, extractor=lambda *_a, **_kw: TEXT)
    assert result.announcement_count == 6
    assert len(result.listing_sha256) == 3
    assert len(result.records) == 1
    assert len(calls) == 5  # three pages, recheck first, one exact PDF
    assert result.records[0].document_sha256 != "a" * 64


def test_changed_listing_does_not_publish_partial_batch(monkeypatch):
    monkeypatch.setattr(source, "PAGE_SIZE", 1)
    calls = []

    def fetch(url, **_):
        page = int(parse_qs(urlsplit(url).query)["pageHelp.pageNo"][0])
        calls.append(page)
        return listing([row(page)], page=page, total=2 if page == 1 else 3)

    with pytest.raises(source.DisclosureRejected, match="LISTING_INVALID"):
        source.collect(clock=lambda: NOW, fetch=fetch)
    assert calls == [1, 2]


@pytest.mark.parametrize("title", [source.TITLE + "更正", "取消分红公告", "基金收益分配公告"])
def test_changed_distribution_template_rejects_before_pdf_download(title):
    entry = row()
    entry["TITLE"] = title
    with pytest.raises(source.DisclosureRejected, match="TEMPLATE_UNSUPPORTED"):
        source.collect(clock=lambda: NOW, fetch=lambda *_a, **_kw: listing([entry]))


@pytest.mark.parametrize(
    "raw",
    [b"<html>Captcha</html>", b"%PDF-" + b"x" * source.MAX_BYTES],
    ids=["html-response", "oversize-pdf"],
)
def test_pdf_type_and_size_gate_runs_before_process(raw):
    with pytest.raises(source.DisclosureRejected, match="PDF_INVALID"):
        source.extract_pdf(raw)


def test_actual_parser_process_rejects_malformed_pdf_without_raw_errors():
    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_PDF_UNSUPPORTED$"):
        source.extract_pdf(b"%PDF-fake")


def test_nonreviewed_year_is_rejected_before_fetch():
    with pytest.raises(source.DisclosureRejected, match="REVIEW_PERIOD_EXPIRED"):
        source.collect(clock=lambda: NOW.replace(year=2027))


def test_arbitrary_network_target_is_rejected_before_open():
    with pytest.raises(source.DisclosureRejected, match="URL_REJECTED"):
        source.download("https://127.0.0.1/private", deadline=0)


def test_hard_collection_timeout_and_clean_child_environment(monkeypatch):
    monkeypatch.setenv("LAICAI_DATABASE_URL", "do-not-copy")
    monkeypatch.setenv("HTTPS_PROXY", "do-not-copy")
    monkeypatch.setenv("PYTHONPATH", "do-not-copy")

    def run(command, **options):
        assert command[1] == "-I"
        assert command[2].endswith("_sse_distributions_child.py")
        assert options["timeout"] == 65
        assert options["stdin"] == subprocess.DEVNULL
        assert not {"LAICAI_DATABASE_URL", "HTTPS_PROXY", "PYTHONPATH"} & set(options["env"])
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.setattr(source.subprocess, "run", run)
    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_TIMEOUT$"):
        source.collect_bounded()


@pytest.mark.parametrize(
    ("stdout", "code"),
    [
        (b"not-json", 0),
        (b"{}", 0),
        (b'{"error":"raw private URL"}', 1),
        (b"traceback", 1),
        (b"x" * 384_001, 0),
        (b'{"error":"DISCLOSURE_NETWORK_UNAVAILABLE"}', 1),
    ],
    ids=["non-json", "bad-batch", "private-error", "raw-trace", "oversize", "safe-error"],
)
def test_bounded_child_failure_is_never_empty_success(monkeypatch, stdout, code):
    monkeypatch.setattr(
        source.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(stdout=stdout, returncode=code)
    )
    with pytest.raises(source.DisclosureRejected) as error:
        source.collect_bounded()
    assert "private" not in str(error.value)
    assert "traceback" not in str(error.value)


def test_bounded_child_returns_only_revalidated_full_batch(monkeypatch):
    expected = batch()
    monkeypatch.setattr(
        source.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(
            stdout=expected.model_dump_json().encode(), returncode=0
        ),
    )
    assert source.collect_bounded() == expected
