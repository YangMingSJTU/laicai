"""Closed operational log records, never redacted versions of arbitrary messages.

Only ``emit_event`` can supply application metadata. Third-party records retain
their severity, but not their text, arguments, extras or exception information.
This is an operational sink, not a durable security-event ledger.
"""

import json
import logging
import re
import sys
import threading
from datetime import UTC, datetime
from typing import TextIO

_TOKEN = object()
_EVENT_LEVELS = {
    "http_completed": logging.INFO,
    "http_failed": logging.ERROR,
    "http_aborted": logging.ERROR,
    "lifespan_failed": logging.ERROR,
    "server_started": logging.INFO,
    "server_stopped": logging.INFO,
    "server_failed": logging.ERROR,
    "worker_started": logging.INFO,
    "worker_stopped": logging.INFO,
    "worker_failed": logging.ERROR,
    "process_diagnostic": logging.WARNING,
}
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "OTHER"})
_REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)


def _severity(value: object) -> str:
    if type(value) is not int:
        return "WARNING"
    for threshold, label in (
        (50, "CRITICAL"),
        (40, "ERROR"),
        (30, "WARNING"),
        (20, "INFO"),
        (0, "DEBUG"),
    ):
        if value >= threshold:
            return label
    return "DEBUG"


class SafeJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Do not call getMessage(), formatException(), or even str(record.msg).
        fields = record.__dict__
        payload = {
            "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": _severity(fields.get("levelno")),
            "event": "process_diagnostic",
        }
        if fields.get("_laicai_token") is _TOKEN:
            event = fields.get("_laicai_event")
            if type(event) is str and event in _EVENT_LEVELS:
                payload["event"] = event
            request_id = fields.get("_laicai_request_id")
            if type(request_id) is str and _REQUEST_ID.fullmatch(request_id):
                payload["request_id"] = request_id
            method = fields.get("_laicai_method")
            if type(method) is str and method in _METHODS:
                payload["method"] = method
            status = fields.get("_laicai_status")
            if type(status) is int and 100 <= status <= 599:
                payload["status"] = status
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


class SafeStreamHandler(logging.StreamHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        # logging's default fallback prints the original msg/args to stderr.
        # A broken log destination must not reveal what this sink discarded.
        pass


def emit_event(
    event: str,
    *,
    request_id: str | None = None,
    method: str | None = None,
    status: int | None = None,
) -> None:
    allowed = type(event) is str and event in _EVENT_LEVELS
    logging.getLogger("laicai.safe").log(
        _EVENT_LEVELS[event] if allowed else logging.WARNING,
        "",
        extra={
            "_laicai_token": _TOKEN,
            "_laicai_event": event if allowed else "process_diagnostic",
            "_laicai_request_id": request_id,
            "_laicai_method": method,
            "_laicai_status": status,
        },
    )


def safe_asyncio_exception_handler(loop, context) -> None:
    """Do not ask asyncio to repr a task, exception, transport or callback."""
    _unhandled_exception()


def _unhandled_exception(*args) -> None:
    try:
        emit_event("process_diagnostic")
    except BaseException:
        # A failing hook otherwise makes Python/asyncio print the original
        # exception/context through their own unsafe fallback diagnostics.
        pass


def configure_safe_logging(*, stream: TextIO | None = None) -> None:
    """Install before importing runtime dependencies; repeat calls do not stack.

    Existing logger-local handlers/filters are removed, including Uvicorn's.
    New libraries must propagate into this sink and must not install their own
    output handlers. Direct print/subprocess output is not a logging boundary.
    """
    handler = SafeStreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(SafeJsonFormatter())
    handler.setLevel(logging.INFO)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    # Uvicorn disables access propagation after configuration. Other isolated
    # loggers may do the same; Python's default lastResort would print raw text.
    logging.lastResort = handler
    root.filters.clear()
    root.setLevel(logging.INFO)
    for logger in list(logging.root.manager.loggerDict.values()):
        if isinstance(logger, logging.Logger):
            logger.handlers.clear()
            logger.filters.clear()
            logger.setLevel(logging.NOTSET)
            logger.propagate = True
            logger.disabled = False
    logging.raiseExceptions = False
    logging.captureWarnings(True)
    sys.excepthook = _unhandled_exception
    threading.excepthook = _unhandled_exception
    sys.unraisablehook = _unhandled_exception
