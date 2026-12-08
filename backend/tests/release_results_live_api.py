"""Owned8048 normal API lifecycle for the finite exact-release result acceptance.

Importing this module does not bind sockets, connect PostgreSQL or start threads.
The caller owns the TEST database and independently verifies its actual identity.
"""

import ctypes
import logging
import math
import re
import socket
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import current_api_monitor_process as files
from sqlalchemy import event
from sqlalchemy.engine import make_url

PORT = 8048
ORIGIN = "http://127.0.0.1:8048"
UNKNOWN = "RELEASE_RESULTS_API_OUTCOME_UNCONFIRMED"
GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "stock_cash_evidence_enabled",
    "incident_monitor_enabled",
    "auth_enabled",
)
MAX_LIFECYCLE_BYTES = 32 * 1024
PREFLIGHT_CODES = {
    "receipt": "RELEASE_RESULTS_API_RECEIPT_INVALID",
    "deadline": "RELEASE_RESULTS_API_DEADLINE_INVALID",
    "config": "RELEASE_RESULTS_API_CONFIG_INVALID",
    "path": "RELEASE_RESULTS_API_PATH_INVALID",
    "port": "RELEASE_RESULTS_API_PORT_INVALID",
    "exclusive": "RELEASE_RESULTS_API_EXCLUSIVE_INVALID",
}
REJECTION_CODES = frozenset({"RELEASE_RESULTS_API_INVALID", *PREFLIGHT_CODES.values()})


class Rejected(ValueError):
    code = "RELEASE_RESULTS_API_INVALID"

    def __init__(self, code="RELEASE_RESULTS_API_INVALID"):
        self.code = code if type(code) is str and code in REJECTION_CODES else type(self).code
        super().__init__(self.code)


class Unconfirmed(Rejected):
    code = UNKNOWN

    def __init__(self):
        self.code = UNKNOWN
        super().__init__(self.code)


def require(condition, code=Rejected.code):
    if not condition:
        raise Rejected(code)


def now():
    return datetime.now(UTC).isoformat()


def _tcp_rows(family):
    """Read all local Windows TCP states, not only listeners or one interface."""
    require(sys.platform == "win32" and family in (socket.AF_INET, socket.AF_INET6))
    from ctypes import wintypes

    function = ctypes.WinDLL("iphlpapi", use_last_error=True).GetExtendedTcpTable
    function.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.ULONG),
        wintypes.BOOL,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
    ]
    function.restype = wintypes.DWORD
    size = wintypes.ULONG()
    require(function(None, ctypes.byref(size), False, family, 5, 0) == 122)
    require(4 <= size.value <= 1024 * 1024)
    buffer = ctypes.create_string_buffer(size.value)
    require(function(buffer, ctypes.byref(size), False, family, 5, 0) == 0)
    raw = buffer.raw[: size.value]
    count = int.from_bytes(raw[:4], "little")
    width, local = (24, 8) if family == socket.AF_INET else (56, 20)
    require(4 + count * width <= len(raw))
    return [
        socket.ntohs(
            int.from_bytes(raw[4 + index * width + local : 8 + index * width + local], "little")
            & 65535
        )
        for index in range(count)
    ]


def empty_port():
    require(all(PORT not in _tcp_rows(family) for family in (socket.AF_INET, socket.AF_INET6)))


class _Witness(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.failed = False

    def emit(self, _record):
        # Do not retain a message, arguments, exception object or connection URL.
        self.failed = True


def _configuration(configuration):
    require(all(getattr(configuration, key, None) is False for key in GATES))
    require(configuration.database_url is not None)
    url = make_url(configuration.require_database_url())
    require(
        url.drivername == "postgresql+psycopg"
        and (url.host, url.port, url.username) == ("127.0.0.1", 15432, "laicai")
        and type(url.database) is str
        and re.fullmatch(r"[a-z][a-z0-9_]{0,62}", url.database)
        and "test" in url.database.split("_")
        and bool(url.password)
        and not url.query
    )


def _checked(stage, action):
    try:
        return action()
    except Exception:
        # Preconditions have not created a resource. Reveal only the closed
        # failed stage, never a settings/URL/path/native exception message.
        raise Rejected(PREFLIGHT_CODES[stage]) from None


def preflight(configuration, output, deadline, receipt):
    """Validate six closed stages before allocating a socket or server thread."""
    require(type(receipt) is dict and "api" not in receipt, PREFLIGHT_CODES["receipt"])
    require(type(deadline) in (int, float) and math.isfinite(deadline), PREFLIGHT_CODES["deadline"])
    require(deadline - time.monotonic() > 15, PREFLIGHT_CODES["deadline"])
    _checked("config", lambda: _configuration(configuration))

    def output_path():
        directory = Path(output)
        path = files.local_path(directory / "api-lifecycle.json")
        require(directory.is_dir() and not path.exists())
        return path

    path = _checked("path", output_path)
    _checked("port", empty_port)
    require(hasattr(socket, "SO_EXCLUSIVEADDRUSE"), PREFLIGHT_CODES["exclusive"])
    return path


@contextmanager
def owned_api(configuration, output, deadline, receipt):
    """Yield8048 only after normal startup; retain original failures on cleanup unknown.

    ``deadline`` is the caller's original monotonic deadline. The original15s
    readiness,10s thread join and5s uvicorn graceful-shutdown limits are unchanged.
    No caller may use this helper to adopt an existing listener or daily database.
    """
    import uvicorn

    from laicai.main import create_app

    path = preflight(configuration, output, deadline, receipt)

    sock = server = thread = application = engine = logger = witness = None
    primary, failures, cleanup, checked_out, listeners = None, [], [], set(), []
    disposed = threading.Event()
    proof = {
        "normal_create_app": False,
        "same_process_thread": False,
        "port": PORT,
        "thread_exit_confirmed": False,
        "socket_closed": False,
        "lifespan_shutdown_confirmed": False,
        "engine_dispose_confirmed": False,
        "sessions_returned": False,
    }
    receipt["api"] = proof

    def checkout(_connection, record, _proxy):
        checked_out.add(id(record))

    def checkin(_connection, record):
        checked_out.discard(id(record))

    def engine_disposed(_engine):
        disposed.set()

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", PORT))
        application = create_app(configuration)
        proof["normal_create_app"] = True
        server = uvicorn.Server(
            uvicorn.Config(
                application,
                host="127.0.0.1",
                port=PORT,
                lifespan="on",
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=5,
            )
        )

        def serve():
            try:
                server.run(sockets=[sock])
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=serve, name="owned-release-results-api", daemon=True)
        thread.start()
        proof["same_process_thread"] = True
        bound = min(deadline - 15, time.monotonic() + 15)
        while not server.started:
            require(thread.is_alive() and not failures and time.monotonic() < bound)
            time.sleep(0.01)
        engine = application.state.engine
        require(engine is not None and application.state.local_runtime_identity is not None)
        witness = _Witness()
        logger = getattr(engine.pool.logger, "logger", engine.pool.logger)
        require(isinstance(logger, logging.Logger))
        logger.addHandler(witness)
        for name, callback in (
            ("checkout", checkout),
            ("checkin", checkin),
            ("engine_disposed", engine_disposed),
        ):
            event.listen(engine, name, callback)
            listeners.append((name, callback))
        require(not checked_out and engine.pool.checkedout() == 0)
        proof["started_at"] = now()
        yield PORT
    except BaseException as error:
        primary = error
    finally:
        if server is not None:
            try:
                server.should_exit = True
            except BaseException as error:
                cleanup.append(error)
        if thread is not None:
            try:
                thread.join(max(0, min(10, deadline - time.monotonic())))
                require(not thread.is_alive())
                proof["thread_exit_confirmed"] = True
            except BaseException as error:
                cleanup.append(error)
            cleanup.extend(failures)
            try:
                require(
                    proof["thread_exit_confirmed"]
                    and server.started
                    and not server.force_exit
                    and application.state.local_runtime_identity is None
                    and all(
                        getattr(server.lifespan, key, None) is False
                        for key in ("startup_failed", "shutdown_failed", "error_occurred")
                    )
                )
                proof["lifespan_shutdown_confirmed"] = True
                require(engine is not None and application.state.engine is engine)
                require(not checked_out and engine.pool.checkedout() == 0)
                proof["sessions_returned"] = True
                require(disposed.is_set() and witness is not None and not witness.failed)
                proof["engine_dispose_confirmed"] = True
            except BaseException as error:
                cleanup.append(error)
        if sock is not None:
            try:
                sock.close()
                require(sock.fileno() == -1)
                proof["socket_closed"] = True
            except BaseException as error:
                cleanup.append(error)
        for name, callback in listeners:
            try:
                event.remove(engine, name, callback)
            except BaseException as error:
                cleanup.append(error)
        if logger is not None and witness is not None:
            try:
                logger.removeHandler(witness)
            except BaseException as error:
                cleanup.append(error)
        if witness is not None:
            try:
                witness.close()
            except BaseException as error:
                cleanup.append(error)
        try:
            proof["finished_at"] = now()
            files.write_new(path, proof, cap=MAX_LIFECYCLE_BYTES)
        except BaseException as error:
            cleanup.append(error)
        if cleanup:
            raise Unconfirmed() from BaseExceptionGroup(
                "Owned API outcome and cleanup",
                ([primary] if primary is not None else []) + cleanup,
            )
        if primary is not None:
            raise primary
