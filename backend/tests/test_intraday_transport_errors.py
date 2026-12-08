"""Relay diagnostics remain bounded and closed across the HTTP boundary."""

import io
import json
from email.message import Message
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from laicai.market import intraday_transport as transport
from laicai.market.intraday_contract import IntradayRejected

URL = "http://127.0.0.1:8063/api/v1/quotes"


def reject(monkeypatch, body, *, status=503, content_type="application/json", url=URL):
    headers = Message()
    headers["Content-Type"] = content_type
    stream = io.BytesIO(body)
    error = HTTPError(url, status, "closed failure", headers, stream)

    def open_request(*args, **kwargs):
        assert kwargs == {"timeout": 3}
        raise error

    monkeypatch.setattr(transport, "build_opener", lambda *args: SimpleNamespace(open=open_request))
    with pytest.raises(IntradayRejected) as caught:
        transport.fetch(URL)
    assert stream.closed
    return caught.value.code


@pytest.mark.parametrize("code", sorted(transport._RELAY_FAILURES))
def test_recognized_relay_failure_survives_http_boundary(monkeypatch, code):
    body = json.dumps({"detail": {"code": code}}).encode()
    assert reject(monkeypatch, body) == code


@pytest.mark.parametrize(
    "body",
    [
        b'{"detail":{"code":"secret upstream exception"}}',
        b'{"detail":{"code":"INTRADAY_SOURCE_INVALID","raw":"secret"}}',
        b'{"detail":{"code":"INTRADAY_SOURCE_INVALID"},"extra":true}',
        b'{"detail":{"code":"INTRADAY_SOURCE_INVALID","code":"INTRADAY_SOURCE_STALE"}}',
        b'{"detail":{"code":[]}}',
        b"[]",
        b"not json",
        b"\xff",
        b" " * 16385,
    ],
)
def test_unknown_malformed_or_oversized_errors_fail_closed(monkeypatch, body):
    assert reject(monkeypatch, body) == "INTRADAY_SOURCE_UNAVAILABLE"


@pytest.mark.parametrize(
    "status,expected",
    [
        (401, "DENIED"),
        (403, "DENIED"),
        (407, "DENIED"),
        (451, "DENIED"),
        (429, "RATE_LIMITED"),
        (302, "UNAVAILABLE"),
        (500, "UNAVAILABLE"),
    ],
)
def test_direct_http_status_has_static_diagnostic(monkeypatch, status, expected):
    assert reject(monkeypatch, b"private text", status=status) == "INTRADAY_SOURCE_" + expected


@pytest.mark.parametrize("changes", [{"content_type": "text/html"}, {"url": URL + "/other"}])
def test_wrong_response_identity_or_type_cannot_supply_diagnostic(monkeypatch, changes):
    body = b'{"detail":{"code":"INTRADAY_SOURCE_INVALID"}}'
    assert reject(monkeypatch, body, **changes) == "INTRADAY_SOURCE_UNAVAILABLE"


def test_error_body_deadline_remains_original_three_seconds(monkeypatch):
    ticks = iter([10, 13.001])
    monkeypatch.setattr(transport.time, "monotonic", lambda: next(ticks))
    body = b'{"detail":{"code":"INTRADAY_SOURCE_INVALID"}}'
    assert reject(monkeypatch, body) == "INTRADAY_SOURCE_UNAVAILABLE"
