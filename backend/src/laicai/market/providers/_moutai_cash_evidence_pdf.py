"""Exact reviewed cash-document PDF shapes; no IO or generic limit expansion.

Only the isolated source child calls this decoder on original response bytes.
The annual report is exactly143 pages, but only1/32/33 are decompressed as text.
Existing six-page notices and hundred-page fund decoders remain unchanged.
"""

import io

from pypdf import PdfReader, apply_configuration

MIB = 1024 * 1024
MAX_PAGE_CHARACTERS = 20_000
DOCUMENT_SHAPES = {
    "interim_notice": (4, (1, 2, 3, 4), 2 * MIB),
    "annual_notice": (4, (1, 2, 3, 4), 2 * MIB),
    "revision": (3, (1, 2, 3), 2 * MIB),
    "annual_report": (143, (1, 32, 33), 4 * MIB),
}


class CashPDFRejected(ValueError):
    def __init__(self):
        super().__init__("MOUTAI_CASH_EVIDENCE_PDF_REJECTED")


def extract_pages(raw, *, kind):
    """Return only the fixed printed-page candidates; never infer document facts.

    The semantic parsers separately validate the actual printed page markers,
    instrument, title, amounts and period. A matching PDF shape is not admission.
    """
    try:
        if type(kind) is not str or kind not in DOCUMENT_SHAPES:
            raise ValueError
        count, selected, maximum = DOCUMENT_SHAPES[kind]
        if type(raw) is not bytes or not raw.startswith(b"%PDF-") or not 0 < len(raw) <= maximum:
            raise ValueError
        with apply_configuration(
            maximum_declared_stream_length=4 * MIB,
            array_based_stream_maximum_output_length=4 * MIB,
            zlib_maximum_output_length=4 * MIB,
            lzw_maximum_output_length=4 * MIB,
            run_length_maximum_output_length=4 * MIB,
            brotli_maximum_output_length=4 * MIB,
            stream_decoding_work_maximum_length=16 * MIB,
            page_tree_maximum_entries=512,
            page_tree_maximum_depth=8,
            jbig2dec_binary=None,
        ):
            reader = PdfReader(io.BytesIO(raw), strict=True)
            if reader.is_encrypted or len(reader.pages) != count:
                raise ValueError
            pages = {}
            for number in selected:
                page = reader.pages[number - 1]
                contents = page.get_contents()
                if contents is not None and len(contents.get_data()) > 4 * MIB:
                    raise ValueError
                text = page.extract_text()
                if (
                    type(text) is not str
                    or not 0 < len(text) <= MAX_PAGE_CHARACTERS
                    or any(ord(char) < 32 and char not in "\r\n\t\f" for char in text)
                ):
                    raise ValueError
                pages[number] = text
            return pages
    except Exception:
        raise CashPDFRejected() from None
