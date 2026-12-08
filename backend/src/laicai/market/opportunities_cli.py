"""Explicit local files in, immutable stock screens out. No source collection.

init --root DIR [--test]
review --root DIR --input REVIEW.json --documents DIR [--operator-reviewed-use]
import --root DIR --input SNAPSHOT.json --request-id UUID
read/history/export --root DIR
watch --root DIR [--once]: only reads already-saved local monitor results every60s.

Review metadata and hashes record an operator's decision; they do not prove a
provider licence. No real stock universe is approved or bundled by this module.
"""

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from laicai.market import opportunities_service as service
from laicai.market import opportunities_store as store
from laicai.market.opportunities_contract import InputSnapshot, UseReview, decode

MONITOR_URL = "http://127.0.0.1:8062/api/v1/monitor"
POLL_SECONDS = 60


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_monitor():
    """Fixed loopback GET. No proxy, redirect, arbitrary URL, SDK or collector."""
    opener = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(
        MONITOR_URL,
        headers={"Accept": "application/json", "Cache-Control": "no-store", "Connection": "close"},
    )
    start = time.monotonic()
    try:
        with opener.open(request, timeout=3) as response:
            if (
                response.status != 200
                or response.geturl() != MONITOR_URL
                or response.headers.get_content_type() != "application/json"
            ):
                raise ValueError("Local monitor unavailable")
            raw = bytearray()
            while True:
                if time.monotonic() - start > 3:
                    raise ValueError("Local monitor deadline")
                part = response.read1(min(8192, 1024 * 1024 + 1 - len(raw)))
                if not part:
                    break
                raw.extend(part)
                if len(raw) > 1024 * 1024:
                    raise ValueError("Local monitor body cap")
            if time.monotonic() - start > 3:
                raise ValueError("Local monitor deadline")
        return decode(bytes(raw)), bytes(raw)
    except HTTPError as error:
        error.close()
        raise ValueError("Local monitor unavailable") from None


def watch(root, *, once=False, reader=None, sleeper=None):
    reader, sleeper = reader or read_monitor, sleeper or time.sleep
    while True:
        try:
            value, raw = reader()
        except Exception:
            value, raw = None, b"null"
        receipt = service.record_monitor(root, value, original_bytes=raw)
        print(
            json.dumps({"contract": "opportunities-watch/v1", **receipt}, sort_keys=True),
            flush=True,
        )
        if once:
            return 0
        sleeper(POLL_SECONDS)


def _file(path, limit=8 * 1024 * 1024):
    path = store.regular(Path(path))
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Input cap exceeded")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="operation", required=True)
    for operation in (
        "init",
        "review",
        "import",
        "observe",
        "read",
        "history",
        "export",
        "watch",
        "schema",
    ):
        command = sub.add_parser(operation, allow_abbrev=False)
        if operation != "schema":
            command.add_argument("--root", type=Path, required=True)
        if operation in {"review", "import", "observe"}:
            command.add_argument("--input", type=Path, required=True)
        if operation == "init":
            command.add_argument("--test", action="store_true")
        if operation == "review":
            command.add_argument("--documents", type=Path, required=True)
            command.add_argument("--operator-reviewed-use", action="store_true")
        if operation == "import":
            command.add_argument("--request-id", required=True)
        if operation == "watch":
            command.add_argument("--once", action="store_true")
        if operation == "export":
            command.add_argument("--analysis-id", required=True)
    args = parser.parse_args(argv)
    try:
        if args.operation == "schema":
            result = {
                "input": InputSnapshot.model_json_schema(),
                "use_review": UseReview.model_json_schema(),
            }
        elif args.operation == "init":
            store.initialize(args.root, test=args.test)
            result = {"status": "initialized", "test": args.test}
        elif args.operation == "review":
            value = UseReview.model_validate(decode(_file(args.input)))
            files = {
                x.name: _file(args.documents / x.name, 2 * 1024 * 1024) for x in value.documents
            }
            result = service.register_review(
                args.root,
                value.model_dump(mode="json"),
                files,
                operator_approved=args.operator_reviewed_use,
            )
        elif args.operation == "import":
            result = service.import_snapshot(
                args.root, _file(args.input, 2 * 1024 * 1024), request_id=args.request_id
            )
        elif args.operation == "read":
            result = service.read_snapshot(args.root)
        elif args.operation == "observe":
            raw = _file(args.input, 1024 * 1024)
            result = service.record_monitor(args.root, decode(raw), original_bytes=raw)
        elif args.operation == "history":
            result = service.read_history(args.root)
        elif args.operation == "watch":
            return watch(args.root, once=args.once)
        else:
            with service.transaction(args.root) as conn:
                row = conn.execute(
                    "SELECT * FROM analyses WHERE id=?", (args.analysis_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("Unknown immutable analysis")
                result = service._record(conn, row)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, sort_keys=True), flush=True)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        print(
            '{"status":"unconfirmed","reason_code":"OPPORTUNITIES_OPERATION_UNCONFIRMED"}',
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
