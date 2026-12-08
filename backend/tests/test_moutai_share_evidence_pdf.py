"""Dedicated PDF boundary checks; fake readers never require ignored originals."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from laicai.market.providers import _moutai_share_evidence_pdf as pdf


@pytest.fixture
def reader(monkeypatch):
    state = SimpleNamespace(
        count=110,
        encrypted=False,
        calls=[],
        text="selected text",
        content=b"content",
        settings=[],
        extracted=[],
    )

    class Pages:
        def __len__(self):
            return state.count

        def __getitem__(self, index):
            state.calls.append(index + 1)

            def text():
                state.extracted.append(index + 1)
                return state.text

            return SimpleNamespace(
                get_contents=lambda: SimpleNamespace(get_data=lambda: state.content),
                extract_text=text,
            )

    def load(stream, *, strict):
        assert stream.read().startswith(b"%PDF-") and strict is True
        return SimpleNamespace(is_encrypted=state.encrypted, pages=Pages())

    @contextmanager
    def settings(**kwargs):
        state.settings.append(kwargs)
        yield

    monkeypatch.setattr(pdf, "PdfReader", load)
    monkeypatch.setattr(pdf, "apply_configuration", settings)
    return state


def test_half_report_touches_only_selected_five_pages_in_the_original110_tree(reader):
    assert pdf.extract_pages(b"%PDF-synthetic", kind="interim") == {
        number: "selected text" for number in (1, 4, 5, 22, 23)
    }
    assert reader.calls == reader.extracted == [1, 4, 5, 22, 23]
    limits = reader.settings[0]
    assert limits["page_tree_maximum_entries"] == 512
    assert limits["page_tree_maximum_depth"] == 8
    assert limits["jbig2dec_binary"] is None
    assert limits["stream_decoding_work_maximum_length"] == 16 * pdf.MIB
    assert all(limits[key] == 4 * pdf.MIB for key in limits if key.endswith("output_length"))


def test_board_requires_exact5_and_reads_every_original_page(reader):
    reader.count = 5
    assert list(pdf.extract_pages(b"%PDF-synthetic", kind="board")) == [1, 2, 3, 4, 5]
    assert reader.calls == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    "kind,count",
    [
        ("board", 4),
        ("board", 6),
        ("board", 110),
        ("interim", 5),
        ("interim", 100),
        ("interim", 109),
        ("interim", 111),
    ],
)
def test_wrong_page_count_rejects_before_any_page_text(reader, kind, count):
    reader.count = count
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind=kind)
    assert reader.calls == []


@pytest.mark.parametrize("kind", [None, True, "annual_report", "revision", "../board"])
def test_no_old_cash_policy_or_arbitrary_kind_is_accepted(reader, kind):
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind=kind)
    assert reader.settings == []


@pytest.mark.parametrize("raw", [b"", b"HTML", "%PDF-text", bytearray(b"%PDF-text")])
def test_decoder_only_accepts_original_pdf_bytes(reader, raw):
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(raw, kind="interim")
    assert reader.settings == []


@pytest.mark.parametrize("kind,maximum", [("board", pdf.MIB), ("interim", 2 * pdf.MIB)])
def test_original_byte_caps_precede_reader_creation(reader, kind, maximum):
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(b"%PDF-" + b"x" * maximum, kind=kind)
    assert reader.settings == []


def test_encrypted_original_is_not_decompressed(reader):
    reader.encrypted = True
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind="interim")
    assert reader.calls == []


@pytest.mark.parametrize("text", [None, "", "bad\x00", "x" * 20001])
def test_selected_text_bounds_and_controls_reject(reader, text):
    reader.text = text
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind="interim")


@pytest.mark.parametrize("codepoint", [0, 31, 127, 128, 133, 159])
def test_decoder_rejects_c0_del_and_c1_before_returning_selected_text(reader, codepoint):
    reader.text += chr(codepoint)
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind="interim")


def test_decoder_retains_whitelisted_layout_controls_and_printable_c1_upper_boundary(reader):
    reader.text = "selected text\r\n\t\f\u00a0"
    result = pdf.extract_pages(b"%PDF-synthetic", kind="interim")
    assert all(value == reader.text for value in result.values())


def test_stream_cap_rejects_before_the_text_extractor(reader):
    reader.content = b"x" * (4 * pdf.MIB + 1)
    with pytest.raises(pdf.SharePDFRejected):
        pdf.extract_pages(b"%PDF-synthetic", kind="interim")
    assert reader.extracted == []


def test_reader_failures_return_one_static_error_without_source_content(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("private document body")

    monkeypatch.setattr(pdf, "PdfReader", fail)
    with pytest.raises(pdf.SharePDFRejected) as caught:
        pdf.extract_pages(b"%PDF-synthetic", kind="interim")
    assert str(caught.value) == "MOUTAI_SHARE_EVIDENCE_PDF_REJECTED"
    assert caught.value.__cause__ is None
