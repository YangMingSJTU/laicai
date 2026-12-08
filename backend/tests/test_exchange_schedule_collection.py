import asyncio
import base64
from datetime import timedelta
from types import SimpleNamespace

import pytest
from exchange_schedule_test_support import NOW, synthetic_payload

from laicai.market import exchange_schedule_collection as collection
from laicai.market.exchange_schedule_contract import ScheduleRejected


def test_collect_actual_receipt_after_each_complete_document(monkeypatch):
    expected = synthetic_payload(monkeypatch)
    bodies = {item["kind"]: base64.b64decode(item["body_base64"]) for item in expected["documents"]}
    seen, clock = [], iter(NOW + timedelta(seconds=i) for i in range(8))
    monkeypatch.setattr(collection, "utc_now", lambda: next(clock))
    monkeypatch.setattr(
        collection,
        "fetch_document",
        lambda source: (seen.append(source.kind), bodies[source.kind])[1],
    )
    payload = collection.collect_reference()
    assert seen == [source.kind for source in collection.SOURCES]
    assert [item["received_at"] for item in payload["documents"]] == [
        (NOW + timedelta(seconds=i)).isoformat() for i in (1, 3, 5, 7)
    ]


def test_backward_clock_fails_instead_of_inventing_receipt(monkeypatch):
    expected = synthetic_payload(monkeypatch)
    clock = iter((NOW, NOW - timedelta(seconds=1)))
    monkeypatch.setattr(collection, "utc_now", lambda: next(clock))
    monkeypatch.setattr(
        collection,
        "fetch_document",
        lambda _: base64.b64decode(expected["documents"][0]["body_base64"]),
    )
    with pytest.raises(ScheduleRejected):
        collection.collect_reference()


@pytest.mark.parametrize("change", ["status", "redirect", "encoding", "short", "long", "timeout"])
def test_fetch_rejects_unreviewed_transport(monkeypatch, change):
    expected = synthetic_payload(monkeypatch)
    source = collection.SOURCES[0]
    body = base64.b64decode(expected["documents"][0]["body_base64"])
    parts = iter((body + (b"X" if change == "long" else b""), b""))
    seen = []

    class Response:
        status = 503 if change == "status" else 200
        headers = {"Content-Encoding": "gzip"} if change == "encoding" else {}

        def geturl(self):
            return "https://evil.invalid/" if change == "redirect" else source.url

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, size):
            return next(parts)[:-1] if change == "short" else next(parts)

    def opener(*handlers):
        seen.extend(handlers)
        return SimpleNamespace(open=lambda request, timeout: Response())

    monkeypatch.setattr(collection, "build_opener", opener)
    ticks = iter((0, 20)) if change == "timeout" else None
    monkeypatch.setattr(collection.time, "monotonic", lambda: next(ticks) if ticks else 0)
    with pytest.raises(ScheduleRejected):
        collection.fetch_document(source)
    assert len(seen) == 2
    assert seen[0].proxies == {}
    assert isinstance(seen[1], collection._NoRedirect)


def test_fetch_normal_only_code_owned_url_and_no_redirect(monkeypatch):
    expected = synthetic_payload(monkeypatch)
    source = collection.SOURCES[0]
    body = base64.b64decode(expected["documents"][0]["body_base64"])
    parts = iter((body, b""))
    calls = []

    class Response:
        status = 200
        headers = {}

        def geturl(self):
            return source.url

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, _):
            return next(parts)

    def open_response(request, timeout):
        calls.append((request.full_url, request.headers, timeout))
        return Response()

    monkeypatch.setattr(
        collection, "build_opener", lambda *args: SimpleNamespace(open=open_response)
    )
    assert collection.fetch_document(source) == body
    assert calls[0][0] == source.url and calls[0][2] == 5
    assert calls[0][1]["Accept-encoding"] == "identity"
    assert (
        collection._NoRedirect().redirect_request(None, None, 302, None, None, "http://evil")
        is None
    )


@pytest.mark.parametrize("kind", [KeyboardInterrupt, SystemExit, asyncio.CancelledError])
@pytest.mark.parametrize("exit_behavior", ["raise", "suppress"])
def test_original_read_interruption_survives_response_exit(monkeypatch, kind, exit_behavior):
    synthetic_payload(monkeypatch)
    source = collection.SOURCES[0]
    original = kind("PRIVATE_ORIGINAL_CANCELLATION")
    seen = []

    class Response:
        status = 200
        headers = {}

        def geturl(self):
            return source.url

        def __enter__(self):
            return self

        def __exit__(self, *_):
            seen.append("close")
            if exit_behavior == "raise":
                raise RuntimeError("PRIVATE_SECONDARY_CLOSE")
            return True

        def read(self, _):
            raise original

    monkeypatch.setattr(collection.time, "monotonic", lambda: 0)
    monkeypatch.setattr(
        collection, "build_opener", lambda *_: SimpleNamespace(open=lambda *a, **k: Response())
    )
    with pytest.raises(kind) as caught:
        collection.fetch_document(source)
    assert caught.value is original and seen == ["close"]


def test_transport_and_close_failures_stay_closed_without_private_text(monkeypatch):
    synthetic_payload(monkeypatch)
    source = collection.SOURCES[0]

    class Response:
        status = 200
        headers = {}

        def geturl(self):
            return source.url

        def __enter__(self):
            return self

        def __exit__(self, *_):
            raise RuntimeError("PRIVATE_SECONDARY_CLOSE")

        def read(self, _):
            raise OSError("PRIVATE_FIRST_TRANSPORT_ERROR")

    monkeypatch.setattr(collection.time, "monotonic", lambda: 0)
    monkeypatch.setattr(
        collection, "build_opener", lambda *_: SimpleNamespace(open=lambda *a, **k: Response())
    )
    with pytest.raises(ScheduleRejected) as caught:
        collection.fetch_document(source)
    assert str(caught.value) == "EXCHANGE_SESSION_REFERENCE_INVALID"
