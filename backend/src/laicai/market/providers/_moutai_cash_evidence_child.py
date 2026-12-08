"""The only PDF source child; stdout is one closed JSON protocol."""

import sys
from contextlib import redirect_stderr, redirect_stdout


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
    import json

    from laicai.market.providers.moutai_cash_evidence_collection import (
        ERROR_CODES,
        MAX_PROTOCOL_BYTES,
        CollectionRejected,
        collect,
        validate_bundle,
    )


def main(*, deadline):
    with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
        try:
            payload = validate_bundle(collect(deadline=deadline)).model_dump_json()
            if len(payload.encode("utf-8")) > MAX_PROTOCOL_BYTES:
                raise CollectionRejected("MOUTAI_CASH_EVIDENCE_COLLECTION_PROTOCOL_INVALID")
            status = 0
        except Exception as error:
            code = "MOUTAI_CASH_EVIDENCE_COLLECTION_FAILED"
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
    raise SystemExit(1)
