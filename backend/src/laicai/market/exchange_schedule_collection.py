"""Explicit bounded collection of four reviewed public reference documents.

No scheduler, financial approval, database mutation or logging configuration.
"""

import base64
import time
from datetime import UTC, datetime
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from laicai.market.exchange_schedule_contract import (
    CONTRACT,
    SOURCES,
    ScheduleRejected,
    SourceSpec,
    validate_payload,
)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def utc_now() -> datetime:
    return datetime.now(UTC)


def fetch_document(source: SourceSpec) -> bytes:
    # Sources come from code, never a user URL or server redirect/proxy setting.
    if source not in SOURCES:
        raise ScheduleRejected()
    request = Request(
        source.url,
        headers={"User-Agent": "laicai-local-reference/1", "Accept-Encoding": "identity"},
    )
    deadline = time.monotonic() + 15
    primary = None
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=5) as response:
            try:
                if (
                    response.status != 200
                    or response.geturl() != source.url
                    or response.headers.get("Content-Encoding", "identity") != "identity"
                ):
                    raise ScheduleRejected()
                chunks, length = [], 0
                while True:
                    if time.monotonic() >= deadline:
                        raise ScheduleRejected()
                    chunk = response.read(16384)
                    if not chunk:
                        break
                    length += len(chunk)
                    if length > source.byte_length:
                        raise ScheduleRejected()
                    chunks.append(chunk)
            except BaseException as error:
                # Remember cancellation before response.close/__exit__ can
                # replace it with a secondary transport cleanup exception.
                primary = error
                raise
        if primary is not None:
            raise primary from None
        if time.monotonic() >= deadline or length != source.byte_length:
            raise ScheduleRejected()
        return b"".join(chunks)
    except BaseException as error:
        original = primary if primary is not None else error
        if not isinstance(original, Exception):
            raise original from None
        raise ScheduleRejected() from None


def collect_reference() -> dict:
    documents = []
    for source in SOURCES:
        started = utc_now()
        body = fetch_document(source)
        received = utc_now()
        if received < started:
            raise ScheduleRejected()
        documents.append(
            {
                "kind": source.kind,
                "url": source.url,
                "sha256": source.sha256,
                "byte_length": len(body),
                "received_at": received.isoformat(),
                "body_base64": base64.b64encode(body).decode("ascii"),
            }
        )
    # Validate all originals before the caller opens a write transaction.
    return validate_payload({"contract": CONTRACT, "documents": documents})
