"""One finite public-source child, without database credentials or descendants."""

import sys
from contextlib import redirect_stdout


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


# Runtime imports share the same discard-only boundary as business execution.
# Never retain arbitrary runtime prints in a buffer or mix them into JSON IPC.
with redirect_stdout(_Discard()):
    import json

    from laicai.market.providers.sse_fund_cash_collection import (
        ERROR_CODES,
        MAX_PROTOCOL_BYTES,
        CollectionBundle,
        CollectionRejected,
        collect,
    )


def main():
    with redirect_stdout(_Discard()):
        try:
            payload = CollectionBundle.model_validate(collect()).model_dump_json()
            if len(payload.encode("utf-8")) > MAX_PROTOCOL_BYTES:
                raise CollectionRejected("FUND_CASH_COLLECTION_PROTOCOL_INVALID")
            status = 0
        except Exception as error:
            code = "FUND_CASH_COLLECTION_FAILED"
            if (
                isinstance(error, CollectionRejected)
                and type(error.code) is str
                and error.code in ERROR_CODES
            ):
                code = error.code
            payload, status = json.dumps({"error": code}), 1
    sys.stdout.write(payload)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
