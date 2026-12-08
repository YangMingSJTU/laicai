"""Resource-bounded PDF decoder, also usable as a finite standalone child."""

import io
import json
import sys

from pypdf import PdfReader, apply_configuration


def _extract_pages(raw):
    reader = PdfReader(io.BytesIO(raw), strict=True)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= 6:
        raise ValueError("PDF_UNSUPPORTED")
    texts = []
    for page in reader.pages:
        contents = page.get_contents()
        if contents is not None and len(contents.get_data()) > 4 * 1024 * 1024:
            raise ValueError("PDF_CONTENT_TOO_LARGE")
        text = page.extract_text()
        if not text or len(text) > 20_000:
            raise ValueError("PDF_TEXT_UNSUPPORTED")
        texts.append(text)
    return "\n".join(texts)


def extract(raw):
    """Apply all limits in both standalone and in-collector production paths."""
    if not raw.startswith(b"%PDF-") or len(raw) > 2 * 1024 * 1024:
        raise ValueError("PDF_SIZE_OR_TYPE")
    # Set limits before PdfReader: a post-decompression length check is too late.
    with apply_configuration(
        maximum_declared_stream_length=4 * 1024 * 1024,
        array_based_stream_maximum_output_length=4 * 1024 * 1024,
        zlib_maximum_output_length=4 * 1024 * 1024,
        lzw_maximum_output_length=4 * 1024 * 1024,
        run_length_maximum_output_length=4 * 1024 * 1024,
        brotli_maximum_output_length=4 * 1024 * 1024,
        stream_decoding_work_maximum_length=16 * 1024 * 1024,
        page_tree_maximum_entries=32,
        page_tree_maximum_depth=8,
        jbig2dec_binary=None,
    ):
        text = _extract_pages(raw)
    value = json.dumps({"text": text}, ensure_ascii=True)
    if len(value) > 384_000:
        raise ValueError("PDF_TEXT_TOO_LARGE")
    return text


def main():
    raw = sys.stdin.buffer.read(2 * 1024 * 1024 + 1)
    sys.stdout.write(json.dumps({"text": extract(raw)}, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)  # Never expose PDF/parser text, local paths or exceptions.
