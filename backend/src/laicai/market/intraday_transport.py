"""Bounded local HTTP relay reader. No implicit source, proxies or redirection."""

import json
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from laicai.market.intraday_contract import (
    MAX_BODY_BYTES,
    IntradayRejected,
    SourceBatch,
    source_url,
    utc_now,
)
from laicai.market.intraday_time import clock_admitted


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON key")
        value[key] = item
    return value


def decode(raw):
    try:
        if type(raw) is not bytes or not 1 <= len(raw) <= MAX_BODY_BYTES:
            raise ValueError
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_object,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        return SourceBatch.model_validate(payload)
    except Exception:
        raise IntradayRejected("INTRADAY_SOURCE_INVALID") from None


_RELAY_FAILURES = frozenset(
    {
        "INTRADAY_SOURCE_UNAVAILABLE",
        "INTRADAY_SOURCE_INVALID",
        "INTRADAY_SOURCE_CLOCK_INVALID",
        "INTRADAY_SOURCE_STALE",
        "INTRADAY_SOURCE_DENIED",
        "INTRADAY_SOURCE_RATE_LIMITED",
    }
)


def _read(response, started, limit):
    raw = bytearray()
    while True:
        if time.monotonic() - started > 3:
            raise ValueError
        part = response.read1(min(8192, limit + 1 - len(raw)))
        if not part:
            break
        raw.extend(part)
        if len(raw) > limit:
            raise ValueError
    if time.monotonic() - started > 3:
        raise ValueError
    return bytes(raw)


def _failure(error, url, started):
    """Admit only a small, closed local-relay error; never expose upstream text."""
    try:
        if error.geturl() != url:
            return "INTRADAY_SOURCE_UNAVAILABLE"
        if error.code in {401, 403, 407, 451}:
            return "INTRADAY_SOURCE_DENIED"
        if error.code == 429:
            return "INTRADAY_SOURCE_RATE_LIMITED"
        if error.code != 503 or error.headers.get_content_type() != "application/json":
            return "INTRADAY_SOURCE_UNAVAILABLE"
        payload = json.loads(
            _read(error, started, 16384).decode("utf-8"), object_pairs_hook=_object
        )
        if (
            type(payload) is dict
            and set(payload) == {"detail"}
            and type(payload["detail"]) is dict
            and set(payload["detail"]) == {"code"}
            and type(payload["detail"]["code"]) is str
            and payload["detail"]["code"] in _RELAY_FAILURES
        ):
            return payload["detail"]["code"]
    except Exception:
        pass
    return "INTRADAY_SOURCE_UNAVAILABLE"


def fetch(url, *, clock=utc_now):
    """Return complete validated source facts and our actual completed-receipt time."""
    try:
        url = source_url(url)
        opener = build_opener(ProxyHandler({}), NoRedirect())
        request = Request(url, headers={"Accept": "application/json", "Cache-Control": "no-store"})
        started = time.monotonic()
        with opener.open(request, timeout=3) as response:
            if (
                response.status != 200
                or response.geturl() != url
                or response.headers.get_content_type() != "application/json"
            ):
                raise ValueError
            # read1 never waits to fill a requested body and permits a total-time check.
            raw = _read(response, started, MAX_BODY_BYTES)
            received_at = clock()
        batch = decode(bytes(raw))
        if any(
            not clock_admitted(q.quote_at, received_at, batch.clock_policy) for q in batch.quotes
        ):
            raise IntradayRejected("INTRADAY_SOURCE_CLOCK_INVALID")
        return batch, received_at
    except IntradayRejected:
        raise
    except HTTPError as error:
        try:
            code = _failure(error, url, started)
        finally:
            error.close()
        raise IntradayRejected(code) from None
    except Exception:
        raise IntradayRejected("INTRADAY_SOURCE_UNAVAILABLE") from None
