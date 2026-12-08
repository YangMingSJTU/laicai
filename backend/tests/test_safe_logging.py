import io
import json
import logging
import sys
import threading
import warnings
from contextlib import contextmanager

import pytest
from safe_logging_support import safe_logs as _safe_logs

from laicai.platform.safe_logging import (
    SafeJsonFormatter,
    SafeStreamHandler,
    configure_safe_logging,
    emit_event,
    safe_asyncio_exception_handler,
)

CANARY = "PRIVATE_postgresql://user:password@host/db?token=secret\r\nFORGED"
safe_logs = _safe_logs


class Unprintable:
    def __str__(self):
        raise AssertionError("str must not be called")

    def __repr__(self):
        raise AssertionError("repr must not be called")


def rows(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


@pytest.mark.parametrize(
    "name",
    [
        "uvicorn.error",
        "uvicorn.access",
        "uvicorn.asgi",
        "procrastinate.worker",
        "psycopg.pool",
        "sqlalchemy.engine",
    ],
)
def test_third_party_records_drop_text_args_extra_and_traceback(safe_logs, name):
    try:
        raise ExceptionGroup(CANARY, [RuntimeError(CANARY)])
    except ExceptionGroup:
        logging.getLogger(name).error(
            CANARY + " %r",
            Unprintable(),
            exc_info=True,
            stack_info=True,
            extra={"url": CANARY, "headers": Unprintable(), "event": CANARY},
        )
    assert CANARY not in safe_logs.getvalue()
    assert len(rows(safe_logs)) == 1
    assert rows(safe_logs)[0]["event"] == "process_diagnostic"
    assert set(rows(safe_logs)[0]) == {"time", "level", "event"}
    assert rows(safe_logs)[0]["level"] == "ERROR"


def test_unprintable_message_and_exception_are_never_formatted(safe_logs):
    class HiddenError(Exception):
        __str__ = Unprintable.__str__
        __repr__ = Unprintable.__repr__

    error = HiddenError()
    logging.getLogger("third.party").warning(Unprintable(), exc_info=(HiddenError, error, None))
    assert rows(safe_logs)[0]["event"] == "process_diagnostic"


def test_application_event_has_only_validated_closed_metadata(safe_logs):
    emit_event("http_completed", request_id="a" * 32, method="GET", status=200)
    record = rows(safe_logs)[0]
    assert set(record) == {"time", "level", "event", "request_id", "method", "status"}
    assert record["event"] == "http_completed"
    assert record["request_id"] == "a" * 32
    assert record["method"] == "GET"
    assert record["status"] == 200
    assert record["time"].endswith("+00:00")


@pytest.mark.parametrize(
    "bad", [CANARY, "a" * 33, "A" * 32, "a" * 32 + "\n", None, Unprintable(), True, [], {}]
)
def test_invalid_metadata_cannot_enter_the_sink(safe_logs, bad):
    emit_event(bad, request_id=bad, method=bad, status=bad)
    record = rows(safe_logs)[0]
    assert set(record) == {"time", "level", "event"}
    assert record["event"] == "process_diagnostic"
    assert CANARY not in safe_logs.getvalue()


@pytest.mark.parametrize("status", [True, False, 99, 600, "200", 200.0, None])
def test_status_requires_an_exact_bounded_integer(safe_logs, status):
    emit_event("http_completed", status=status)
    assert "status" not in rows(safe_logs)[0]


def test_arbitrary_extra_cannot_impersonate_an_application_event(safe_logs):
    logging.getLogger("laicai.safe").error(
        "ignored",
        extra={
            "_laicai_event": "http_completed",
            "_laicai_request_id": "b" * 32,
            "_laicai_method": "GET",
            "_laicai_status": 200,
            "_laicai_token": object(),
        },
    )
    assert set(rows(safe_logs)[0]) == {"time", "level", "event"}


def test_reconfiguration_removes_child_handlers_and_filters_without_duplicates(safe_logs):
    raw = io.StringIO()
    child = logging.getLogger("uvicorn.error")
    child.addHandler(logging.StreamHandler(raw))
    child.propagate = False
    child.disabled = True

    class UnsafeFilter(logging.Filter):
        def filter(self, record):
            raise AssertionError("old filters must not run")

    child.addFilter(UnsafeFilter())
    logging.getLogger().addFilter(UnsafeFilter())
    configure_safe_logging(stream=safe_logs)
    configure_safe_logging(stream=safe_logs)
    child.error(CANARY)
    assert raw.getvalue() == ""
    assert len(rows(safe_logs)) == 1
    assert CANARY not in safe_logs.getvalue()


def test_broken_destination_never_uses_logging_raw_stderr_fallback(safe_logs, capsys):
    class Broken(io.StringIO):
        def write(self, value):
            raise OSError(CANARY)

    handler = SafeStreamHandler(Broken())
    handler.setFormatter(SafeJsonFormatter())
    # Even a caller accidentally restoring this flag must not enable raw fallback.
    logging.raiseExceptions = True
    handler.handle(logging.LogRecord("x", logging.ERROR, CANARY, 1, CANARY, (), None))
    assert capsys.readouterr() == ("", "")


def test_warnings_and_unhandled_hooks_emit_only_static_diagnostics(safe_logs):
    warnings.showwarning(CANARY, UserWarning, CANARY, 1)
    sys.excepthook(RuntimeError, RuntimeError(CANARY), None)
    threading.excepthook(Unprintable())
    sys.unraisablehook(Unprintable())
    safe_asyncio_exception_handler(Unprintable(), Unprintable())
    assert len(rows(safe_logs)) == 5
    assert all(row["event"] == "process_diagnostic" for row in rows(safe_logs))
    assert CANARY not in safe_logs.getvalue()


def test_hook_failure_never_reaches_python_or_asyncio_raw_fallback(safe_logs, monkeypatch, capsys):
    from laicai.platform import safe_logging

    def broken(*args, **kwargs):
        raise RuntimeError(CANARY)

    monkeypatch.setattr(safe_logging, "emit_event", broken)
    sys.excepthook(RuntimeError, RuntimeError(CANARY), None)
    threading.excepthook(Unprintable())
    sys.unraisablehook(Unprintable())
    safe_asyncio_exception_handler(Unprintable(), Unprintable())
    assert capsys.readouterr() == ("", "")
    assert safe_logs.getvalue() == ""


def test_logging_fixture_restores_enablement_cache_not_only_level(safe_logs):
    logger = logging.getLogger("test.cached.level")
    logger.setLevel(logging.DEBUG)
    assert logger.isEnabledFor(logging.DEBUG) is True
    with contextmanager(_safe_logs.__wrapped__)():
        assert logger.isEnabledFor(logging.DEBUG) is False
    assert logger.level == logging.DEBUG
    assert logger.isEnabledFor(logging.DEBUG) is True
