"""Bounded public stock-profile child, never a DB/API or trading integration."""

import os
import subprocess
import sys
import sysconfig
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

TOTAL_SECONDS = 50
CLEANUP_SECONDS = 5
PARENT_SECONDS = TOTAL_SECONDS + CLEANUP_SECONDS
MAX_OUTPUT_BYTES = 64 * 1024
_ENV_KEYS = frozenset({"systemroot", "windir", "temp", "tmp", "lang", "lc_all"})
SDK_STAGES = ("login", "basic", "industry", "quote", "profit")
SDK_FAILURE_KINDS = (
    "client_transport_rejected",
    "service_rejected",
    "fields_mismatch",
    "rows_invalid",
    "call_failed",
)
SDK_EXIT_CODES = {
    (stage, kind): 10 + stage_index * len(SDK_FAILURE_KINDS) + kind_index
    for stage_index, stage in enumerate(SDK_STAGES)
    for kind_index, kind in enumerate(SDK_FAILURE_KINDS)
}
SOURCE_EXIT_CODES = {
    (stage, kind): 40 + stage_index * 4 + kind_index
    for stage_index, stage in enumerate(("company", "shares", "distributions"))
    for kind_index, kind in enumerate(
        ("network_unavailable", "response_rejected", "response_too_large", "call_failed")
    )
}
SOURCE_EXIT_CODES.update(
    {
        ("parse", "payload_invalid"): 60,
        ("bootstrap", "import_failed"): 61,
        ("lock", "busy"): 62,
        ("runtime", "timeout"): 63,
    }
)
FAILURE_EXIT_CODES = {**SDK_EXIT_CODES, **SOURCE_EXIT_CODES}
_FAILURES = {code: pair for pair, code in FAILURE_EXIT_CODES.items()}
ERROR_CODES = frozenset(
    "STOCK_PROFILE_" + suffix
    for suffix in ("SOURCE_UNAVAILABLE", "TIMEOUT", "RESPONSE_INVALID", "CLEANUP_UNCONFIRMED")
)
_QUARANTINE = None


class StockProfileTransportError(ConnectionError):
    """Only locally generated static codes leave this boundary."""

    def __init__(
        self,
        code,
        *,
        source_stage=None,
        failure_kind=None,
        child_pid=None,
        child_started_at=None,
    ):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "STOCK_PROFILE_RESPONSE_INVALID"
        )
        super().__init__(self.code)
        pair = (source_stage, failure_kind)
        known = (
            type(source_stage) is str and type(failure_kind) is str and pair in FAILURE_EXIT_CODES
        )
        self.source_stage, self.failure_kind = pair if known else (None, None)
        self.child_pid = child_pid if type(child_pid) is int and child_pid > 0 else None
        self.child_started_at = child_started_at if isinstance(child_started_at, datetime) else None


def _child_environment():
    result = {name: value for name, value in os.environ.items() if name.lower() in _ENV_KEYS}
    result["PYTHONIOENCODING"] = "utf-8"
    return result


def utc_now():
    return datetime.now(UTC)


def _remaining(deadline, *, reserve=0):
    budget = deadline - monotonic() - reserve
    if budget <= 0:
        raise StockProfileTransportError("STOCK_PROFILE_TIMEOUT")
    return budget


def _reap(process, *, deadline, started_at):
    global _QUARANTINE
    try:
        if type(process.poll()) is int:
            return
    except BaseException:
        pass
    try:
        try:
            process.kill()
        except OSError:
            pass
        budget = min(CLEANUP_SECONDS, deadline - monotonic())
        if budget > 0 and type(process.wait(timeout=budget)) is int:
            return
    except BaseException:
        pass
    try:
        if type(process.poll()) is int:
            return
    except BaseException:
        pass
    error = StockProfileTransportError(
        "STOCK_PROFILE_CLEANUP_UNCONFIRMED",
        child_pid=process.pid,
        child_started_at=started_at,
    )
    # Keep the direct socket-owning handle and the SAME exception. No later
    # collection in this parent may adopt its PID or start another SDK session.
    _QUARANTINE = (process, started_at, error)
    raise error from None


def _run_child(*, deadline=None, started_at=None):
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    started_at = utc_now() if started_at is None else started_at
    deadline = monotonic() + PARENT_SECONDS if deadline is None else deadline
    command = [
        sys._base_executable,
        "-I",
        "-S",
        "-X",
        "utf8",
        str(Path(__file__).with_name("_stock_profiles_bootstrap.py")),
        str(Path(sysconfig.get_path("purelib")).resolve()),
    ]
    try:
        # The direct base interpreter owns both SDK socket and shared lock.
        # Tempfile IPC has no pipe reader or inherited-write-handle join.
        with tempfile.TemporaryFile(mode="w+b") as output:
            _remaining(deadline, reserve=CLEANUP_SECONDS)
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_child_environment(),
                close_fds=True,
                shell=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            try:
                process.wait(timeout=_remaining(deadline, reserve=CLEANUP_SECONDS))
            except subprocess.TimeoutExpired:
                raise StockProfileTransportError("STOCK_PROFILE_TIMEOUT") from None
            finally:
                # Popen.__exit__ waits without a timeout; never use its context.
                _reap(process, deadline=deadline, started_at=started_at)
            _remaining(deadline)
            if process.returncode != 0:
                stage, kind = _FAILURES.get(process.returncode, (None, None))
                raise StockProfileTransportError(
                    "STOCK_PROFILE_TIMEOUT"
                    if (stage, kind) == ("runtime", "timeout")
                    else "STOCK_PROFILE_SOURCE_UNAVAILABLE",
                    source_stage=stage,
                    failure_kind=kind,
                )
            if not 0 < os.fstat(output.fileno()).st_size <= MAX_OUTPUT_BYTES:
                raise StockProfileTransportError("STOCK_PROFILE_RESPONSE_INVALID")
            output.seek(0)
            raw = output.read(MAX_OUTPUT_BYTES + 1)
            if not 0 < len(raw) <= MAX_OUTPUT_BYTES:
                raise StockProfileTransportError("STOCK_PROFILE_RESPONSE_INVALID")
            _remaining(deadline)
            return raw
    except BaseException as error:
        # Tempfile.__exit__ can itself fail while an unknown child still owns
        # its inherited handle. Never let a secondary IPC error erase the
        # quarantined original outcome, including during cancellation.
        if _QUARANTINE is not None:
            raise _QUARANTINE[2] from None
        if isinstance(error, StockProfileTransportError):
            raise
        if isinstance(error, Exception):
            raise StockProfileTransportError("STOCK_PROFILE_SOURCE_UNAVAILABLE") from None
        raise


def collect_bounded():
    """One explicit finite public read; cannot select identity, source URL or dates."""
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    deadline, started_at = monotonic() + PARENT_SECONDS, utc_now()
    try:
        # Imports have no source IO and count against the same parent budget.
        from laicai.market.stock_profile_v3_contract import StockProfileBatch, admit

        raw = _run_child(deadline=deadline, started_at=started_at)
        _remaining(deadline)
        batch = StockProfileBatch.model_validate_json(raw)
        result = admit(batch, now=utc_now())
        _remaining(deadline)
        return result
    except StockProfileTransportError:
        raise
    except Exception:
        raise StockProfileTransportError("STOCK_PROFILE_RESPONSE_INVALID") from None
