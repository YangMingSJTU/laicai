"""One finite HTML-only source child, with no database or descendants."""

import sys
from contextlib import redirect_stderr, redirect_stdout


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
    import json

    from laicai.market.providers.moutai_announcement_collection import (
        ERROR_CODES,
        MAX_PROTOCOL_BYTES,
        CollectionBundle,
        CollectionRejected,
        collect,
    )


def main(*, deadline):
    with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
        try:
            payload = CollectionBundle.model_validate(collect(deadline=deadline)).model_dump_json()
            if len(payload.encode("utf-8")) > MAX_PROTOCOL_BYTES:
                raise CollectionRejected("MOUTAI_ANNOUNCEMENT_COLLECTION_PROTOCOL_INVALID")
            status = 0
        except Exception as error:
            code = "MOUTAI_ANNOUNCEMENT_COLLECTION_FAILED"
            if (
                isinstance(error, CollectionRejected)
                and type(error.code) is str
                and error.code in ERROR_CODES
            ):
                code = error.code
            payload, status = json.dumps({"error": code}), 1
    sys.stdout.write(payload)
    sys.stdout.flush()
    return status


if __name__ == "__main__":
    # Only the isolated bootstrap is a supported executable entry point.
    raise SystemExit(1)
