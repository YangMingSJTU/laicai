"""One hard-time-bounded public collection; never receives database credentials."""

import json
import re
import sys

from laicai.market.providers._sse_pdf_child import extract
from laicai.market.providers.sse_distributions import DisclosureRejected, collect


def extract_inline(raw, *, timeout):
    # The outer parent owns the entire collection deadline. No PDF grandchildren:
    # terminating this process also terminates decoding, even during C extensions.
    try:
        return extract(raw)
    except Exception:
        raise DisclosureRejected("DISCLOSURE_PDF_UNSUPPORTED") from None


def main():
    try:
        sys.stdout.write(collect(extractor=extract_inline).model_dump_json())
    except DisclosureRejected as error:
        code = str(error)
        if re.fullmatch(r"DISCLOSURE_[A-Z_]{1,80}", code) is None:
            code = "DISCLOSURE_COLLECTION_FAILED"
        sys.stdout.write(json.dumps({"error": code}))
        sys.exit(1)
    except Exception:
        sys.stdout.write('{"error":"DISCLOSURE_COLLECTION_FAILED"}')
        sys.exit(1)


if __name__ == "__main__":
    main()
