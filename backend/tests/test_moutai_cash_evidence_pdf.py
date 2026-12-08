"""Decoder boundaries with fake readers only; no PDF creation, IO or subprocess."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from laicai.market.providers import _moutai_cash_evidence_pdf as pdf


@pytest.fixture
def reader(monkeypatch):
    state = SimpleNamespace(
        count=143,
        encrypted=False,
        calls=[],
        text="bounded source text",
        content=b"content",
        settings=[],
    )

    class Pages:
        def __len__(self):
            return state.count

        def __getitem__(self, index):
            state.calls.append(index + 1)
            return SimpleNamespace(
                get_contents=lambda: SimpleNamespace(get_data=lambda: state.content),
                extract_text=lambda: state.text,
            )

    def load(stream, *, strict):
        assert stream.read() == b"%PDF-synthetic" and strict is True
        return SimpleNamespace(is_encrypted=state.encrypted, pages=Pages())

    @contextmanager
    def settings(**kwargs):
        state.settings.append(kwargs)
        yield

    monkeypatch.setattr(pdf, "PdfReader", load)
    monkeypatch.setattr(pdf, "apply_configuration", settings)
    return state


def test_report_uses_exact143_tree_but_only_selected_three_text_pages(reader):
    assert pdf.extract_pages(b"%PDF-synthetic", kind="annual_report") == {
        1: reader.text,
        32: reader.text,
        33: reader.text,
    }
    assert reader.calls == [1, 32, 33]
    limits = reader.settings[0]
    assert limits["page_tree_maximum_entries"] == 512
    assert limits["page_tree_maximum_depth"] == 8
    assert limits["jbig2dec_binary"] is None
    assert limits["stream_decoding_work_maximum_length"] == 16 * pdf.MIB
    assert all(limits[key] == 4 * pdf.MIB for key in limits if key.endswith("output_length"))


@pytest.mark.parametrize(
    "kind,count", [("interim_notice", 4), ("annual_notice", 4), ("revision", 3)]
)
def test_notices_read_all_and_only_exact_reviewed_pages(reader, kind, count):
    reader.count = count
    assert list(pdf.extract_pages(b"%PDF-synthetic", kind=kind)) == list(range(1, count + 1))
    assert reader.calls == list(range(1, count + 1))


@pytest.mark.parametrize("count", [0, 1, 6, 100, 142, 144, 10000])
def test_report_rejects_other_lengths_without_extracting_any_page(reader, count):
    reader.count = count
    with pytest.raises(pdf.CashPDFRejected, match="^MOUTAI_CASH_EVIDENCE_PDF_REJECTED$"):
        pdf.extract_pages(b"%PDF-synthetic", kind="annual_report")
    assert reader.calls == []


@pytest.mark.parametrize("kind", [False, None, "fund_report", "../report"])
def test_unknown_document_policy_rejects_before_reader(reader, kind):
    with pytest.raises(pdf.CashPDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind=kind)
    assert reader.settings == []


@pytest.mark.parametrize("raw", [b"", b"html", bytearray(b"%PDF-synthetic"), "%PDF-synthetic"])
def test_only_original_bounded_pdf_bytes_are_accepted(reader, raw):
    with pytest.raises(pdf.CashPDFRejected):
        pdf.extract_pages(raw, kind="annual_report")
    assert reader.settings == []


def test_encryption_rejects_without_text_extraction(reader):
    reader.encrypted = True
    with pytest.raises(pdf.CashPDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind="annual_report")
    assert reader.calls == []


@pytest.mark.parametrize("text", [None, "", "text\x00", "a" * 20001])
def test_bad_selected_text_rejects(reader, text):
    reader.text = text
    with pytest.raises(pdf.CashPDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind="annual_report")


def test_decompressed_contents_cap_precedes_extract_text(reader):
    reader.content = b"x" * (4 * pdf.MIB + 1)
    with pytest.raises(pdf.CashPDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind="annual_report")
    assert reader.calls == [1]


def test_reader_error_becomes_one_closed_code_without_original_text(monkeypatch):
    monkeypatch.setattr(
        pdf, "PdfReader", lambda *a, **k: (_ for _ in ()).throw(ValueError("PRIVATE"))
    )
    with pytest.raises(pdf.CashPDFRejected) as caught:
        pdf.extract_pages(b"%PDF-synthetic", kind="annual_report")
    assert str(caught.value) == "MOUTAI_CASH_EVIDENCE_PDF_REJECTED"
    assert caught.value.__cause__ is None
