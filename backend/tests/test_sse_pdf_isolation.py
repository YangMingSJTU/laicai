"""Offline regression for one production child and shared PDF resource gates."""

import io
import json
import subprocess
from contextlib import redirect_stdout
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pypdf import get_configuration

from laicai.market.providers import _sse_distributions_child as child
from laicai.market.providers import _sse_pdf_child as pdf
from laicai.market.providers import sse_distributions as source

NOW = datetime(2026, 10, 11, 12, tzinfo=UTC)
RAW = b"%PDF-offline-isolation-fixture"
URL = (
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/"
    "2026-01-12/510300_20260112_isolation.pdf"
)
TEXT = """
华泰柏瑞沪深300交易型开放式指数证券投资基金分红公告
公告送出日期：2026年1月12日
基金主代码510300
本次分红方案（单位：元/10份基金份额）1.2300有关年度
基金收益分配采用现金方式
权益登记日2026年1月16日
除息日2026年1月19日
现金红利发放日2026年1月27日
"""
LIMITS = {
    "maximum_declared_stream_length": 4 * 1024 * 1024,
    "array_based_stream_maximum_output_length": 4 * 1024 * 1024,
    "zlib_maximum_output_length": 4 * 1024 * 1024,
    "lzw_maximum_output_length": 4 * 1024 * 1024,
    "run_length_maximum_output_length": 4 * 1024 * 1024,
    "brotli_maximum_output_length": 4 * 1024 * 1024,
    "stream_decoding_work_maximum_length": 16 * 1024 * 1024,
    "page_tree_maximum_entries": 32,
    "page_tree_maximum_depth": 8,
    "jbig2dec_binary": None,
}


def unexpected(*_args, **_kwargs):
    pytest.fail("Unexpected process, parser or network call")


def page(text=TEXT, *, content=None):
    contents = None if content is None else SimpleNamespace(get_data=lambda: content)
    return SimpleNamespace(get_contents=lambda: contents, extract_text=lambda: text)


def listing(*, populated=True):
    rows = (
        [
            {
                "SSEDATE": "2026-01-12",
                "ORG_BULLETIN_TYPE_DESC": "收益分配",
                "NUM": "1",
                "TITLE": source.TITLE,
                "SECURITY_CODE": "510300",
                "URL": URL.removeprefix("https://www.sse.com.cn"),
            }
        ]
        if populated
        else []
    )
    return json.dumps(
        {
            "sqlId": source.SQL_ID,
            "pageHelp": {
                "pageNo": 1,
                "pageSize": source.PAGE_SIZE,
                "pageCount": 1,
                "total": len(rows),
                "data": rows,
            },
            "result": rows,
        }
    ).encode()


def fetch(url, **_kwargs):
    if url == URL:
        return RAW
    assert url.startswith(source.LIST_URL + "?")
    return listing()


def assert_limits():
    configured = get_configuration()
    for name, value in LIMITS.items():
        assert getattr(configured, name) == value


def test_production_parent_spawns_one_child_and_inline_pdf_has_no_descendants(monkeypatch):
    reader_calls, process_calls = [], []
    monkeypatch.setenv("LAICAI_DATABASE_URL", "private-database")
    monkeypatch.setenv("HTTPS_PROXY", "private-proxy")
    monkeypatch.setenv("PYTHONPATH", "private-pythonpath")

    def reader(stream, *, strict):
        assert strict is True
        assert stream.read() == RAW
        assert_limits()
        reader_calls.append(True)
        return SimpleNamespace(is_encrypted=False, pages=[page()])

    def offline_collect(*, extractor):
        assert extractor is child.extract_inline
        return source.collect(clock=lambda: NOW, fetch=fetch, extractor=extractor)

    def run(command, **options):
        process_calls.append(command)
        assert len(process_calls) == 1, "Production must never spawn a PDF grandchild"
        assert command == [source.sys.executable, "-I", str(source.Path(child.__file__))]
        assert options["timeout"] == 65
        assert options["stdin"] == subprocess.DEVNULL
        assert options["stderr"] == subprocess.DEVNULL
        assert not {"LAICAI_DATABASE_URL", "HTTPS_PROXY", "PYTHONPATH"} & set(options["env"])
        output = io.StringIO()
        with redirect_stdout(output):
            child.main()
        return SimpleNamespace(returncode=0, stdout=output.getvalue().encode())

    monkeypatch.setattr(pdf, "PdfReader", reader)
    monkeypatch.setattr(child, "collect", offline_collect)
    monkeypatch.setattr(source.subprocess, "Popen", unexpected)
    monkeypatch.setattr(source.subprocess, "run", run)
    result = source.collect_bounded()
    assert len(process_calls) == len(reader_calls) == 1
    assert str(result.records[0].cash_per_unit) == "0.123"
    assert result.records[0].document_url == URL


@pytest.mark.parametrize(
    "raw",
    [b"", b"<html>private captcha</html>", b"%PDF-" + b"x" * source.MAX_BYTES],
    ids=["empty", "html-response", "oversize-pdf"],
)
def test_inline_input_gate_rejects_before_reader_or_process(monkeypatch, raw):
    monkeypatch.setattr(pdf, "PdfReader", unexpected)
    monkeypatch.setattr(source.subprocess, "run", unexpected)
    monkeypatch.setattr(source.subprocess, "Popen", unexpected)
    with pytest.raises(ValueError, match="^PDF_SIZE_OR_TYPE$"):
        pdf.extract(raw)
    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_PDF_UNSUPPORTED$"):
        child.extract_inline(raw, timeout=1)


def test_actual_malformed_pdf_is_rejected_inline_without_subprocess(monkeypatch):
    monkeypatch.setattr(source.subprocess, "run", unexpected)
    monkeypatch.setattr(source.subprocess, "Popen", unexpected)
    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_PDF_UNSUPPORTED$"):
        child.extract_inline(b"%PDF-malformed-offline-fixture", timeout=1)


@pytest.mark.parametrize("fails", [False, True], ids=["success", "parser-failure"])
def test_all_limits_apply_before_reader_and_are_restored(monkeypatch, fails):
    previous = get_configuration()

    def reader(stream, *, strict):
        assert strict is True
        assert stream.read() == RAW
        assert_limits()
        if fails:
            raise RuntimeError("private-parser-diagnostics")
        return SimpleNamespace(is_encrypted=False, pages=[page()])

    monkeypatch.setattr(pdf, "PdfReader", reader)
    if fails:
        with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_PDF_UNSUPPORTED$"):
            child.extract_inline(RAW, timeout=1)
    else:
        assert child.extract_inline(RAW, timeout=1) == TEXT
    assert get_configuration() == previous


@pytest.mark.parametrize(
    ("encrypted", "pages", "code"),
    [
        (True, [page()], "PDF_UNSUPPORTED"),
        (False, [], "PDF_UNSUPPORTED"),
        (False, [page()] * 7, "PDF_UNSUPPORTED"),
        (False, [page(content=b"x" * (4 * 1024 * 1024 + 1))], "PDF_CONTENT_TOO_LARGE"),
        (False, [page("")], "PDF_TEXT_UNSUPPORTED"),
        (False, [page("x" * 20_001)], "PDF_TEXT_UNSUPPORTED"),
    ],
    ids=["encrypted", "zero-pages", "seven-pages", "expanded-stream", "empty-text", "long-text"],
)
def test_shared_decoder_resource_boundaries(monkeypatch, encrypted, pages, code):
    monkeypatch.setattr(
        pdf, "PdfReader", lambda *_a, **_kw: SimpleNamespace(is_encrypted=encrypted, pages=pages)
    )
    with pytest.raises(ValueError, match=f"^{code}$"):
        pdf.extract(RAW)


def test_expanded_stream_rejects_before_text_extraction(monkeypatch):
    oversized = page(content=b"x" * (4 * 1024 * 1024 + 1))
    oversized.extract_text = unexpected
    monkeypatch.setattr(
        pdf, "PdfReader", lambda *_a, **_kw: SimpleNamespace(is_encrypted=False, pages=[oversized])
    )
    with pytest.raises(ValueError, match="^PDF_CONTENT_TOO_LARGE$"):
        pdf.extract(RAW)


def test_ascii_serialized_output_cap_is_checked_even_for_inline_decode(monkeypatch):
    monkeypatch.setattr(
        pdf,
        "PdfReader",
        lambda *_a, **_kw: SimpleNamespace(is_encrypted=False, pages=[page("中" * 20_000)] * 6),
    )
    with pytest.raises(ValueError, match="^PDF_TEXT_TOO_LARGE$"):
        pdf.extract(RAW)


def test_six_pages_and_exact_stream_text_limits_are_allowed(monkeypatch):
    bounded = page("x" * 20_000, content=b"x" * (4 * 1024 * 1024))
    monkeypatch.setattr(
        pdf,
        "PdfReader",
        lambda *_a, **_kw: SimpleNamespace(is_encrypted=False, pages=[bounded] * 6),
    )
    assert pdf.extract(RAW) == "\n".join(["x" * 20_000] * 6)


def test_standalone_entry_uses_the_same_resource_bounded_decoder(monkeypatch, capsys):
    monkeypatch.setattr(pdf.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(RAW)))

    def reader(*_args, **_kwargs):
        assert_limits()
        return SimpleNamespace(is_encrypted=False, pages=[page()])

    monkeypatch.setattr(pdf, "PdfReader", reader)
    pdf.main()
    assert json.loads(capsys.readouterr().out) == {"text": TEXT}


def test_parent_total_timeout_is_finite_single_attempt_and_sanitized(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append(command)
        assert options["timeout"] == source.TOTAL_SECONDS + 5 == 65
        raise subprocess.TimeoutExpired(
            command, options["timeout"], output=b"private-output", stderr=b"private-stderr"
        )

    monkeypatch.setattr(source.subprocess, "run", run)
    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_TIMEOUT$"):
        source.collect_bounded()
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (source.DisclosureRejected("DISCLOSURE_TIMEOUT"), "DISCLOSURE_TIMEOUT"),
        (source.DisclosureRejected("private URL/password"), "DISCLOSURE_COLLECTION_FAILED"),
        (RuntimeError("private parser traceback"), "DISCLOSURE_COLLECTION_FAILED"),
    ],
)
def test_production_child_failure_output_contains_only_safe_code(
    monkeypatch, capsys, failure, code
):
    def fail(**_kwargs):
        raise failure

    monkeypatch.setattr(child, "collect", fail)
    with pytest.raises(SystemExit) as error:
        child.main()
    assert error.value.code == 1
    output = capsys.readouterr()
    assert json.loads(output.out) == {"error": code}
    assert output.err == ""


@pytest.mark.parametrize("finished_at", [60, 61])
def test_inline_decode_reaching_deadline_rejects_before_document_parse(monkeypatch, finished_at):
    elapsed = [0]
    monkeypatch.setattr(source.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(source, "parse_document", unexpected)

    def extractor(*_args, **_kwargs):
        elapsed[0] = finished_at
        return TEXT

    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_TIMEOUT$"):
        source.collect(clock=lambda: NOW, fetch=fetch, extractor=extractor)


def test_empty_listing_cannot_publish_after_final_deadline(monkeypatch):
    elapsed, clock_calls = [0], []
    monkeypatch.setattr(source.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(source, "DistributionBatch", unexpected)

    def clock():
        clock_calls.append(True)
        if len(clock_calls) == 2:
            elapsed[0] = 60
        return NOW

    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_TIMEOUT$"):
        source.collect(
            clock=clock,
            fetch=lambda *_a, **_kw: listing(populated=False),
            extractor=unexpected,
        )


def test_last_document_parse_cannot_publish_after_final_deadline(monkeypatch):
    elapsed = [0]
    parse_document = source.parse_document
    monkeypatch.setattr(source.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(source, "DistributionBatch", unexpected)

    def parse(*args, **kwargs):
        record = parse_document(*args, **kwargs)
        elapsed[0] = 61
        return record

    monkeypatch.setattr(source, "parse_document", parse)
    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_TIMEOUT$"):
        source.collect(clock=lambda: NOW, fetch=fetch, extractor=lambda *_a, **_kw: TEXT)


def test_decode_finishing_before_deadline_can_return_validated_batch(monkeypatch):
    elapsed = [0]
    monkeypatch.setattr(source.time, "monotonic", lambda: elapsed[0])

    def extractor(*_args, **_kwargs):
        elapsed[0] = 59.999
        return TEXT

    result = source.collect(clock=lambda: NOW, fetch=fetch, extractor=extractor)
    assert len(result.records) == 1
    assert str(result.records[0].cash_per_unit) == "0.123"


def test_offline_single_pdf_entry_retains_its_own_timeout(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append(command)
        assert command[1] == "-I"
        assert command[2].endswith("_sse_pdf_child.py")
        assert options["timeout"] == 2
        assert options["input"] == RAW
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.setattr(source.subprocess, "run", run)
    with pytest.raises(source.DisclosureRejected, match="^DISCLOSURE_PDF_UNSUPPORTED$"):
        source.extract_pdf(RAW, timeout=2)
    assert len(calls) == 1
