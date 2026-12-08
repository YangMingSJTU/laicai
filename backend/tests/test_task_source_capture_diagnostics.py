"""The opt-in PG harness must not render a driver's private exception chain."""

import asyncio
import traceback

import psycopg
import pytest
from sqlalchemy.exc import DBAPIError
from test_task_source_capture_pg import _safe_pg

PRIVATE = "PRIVATE_CAPTURE_DIAGNOSTIC_DSN_CANARY"


@pytest.mark.parametrize("driver", ["sqlalchemy", "psycopg"])
@pytest.mark.parametrize("decorated", [False, True])
def test_pg_harness_suppresses_original_driver_diagnostics(driver, decorated):
    error = (
        DBAPIError(PRIVATE, {"password": PRIVATE}, RuntimeError(PRIVATE))
        if driver == "sqlalchemy"
        else psycopg.OperationalError(PRIVATE)
    )

    def body():
        raise error

    with pytest.raises(RuntimeError, match="^TASK_CAPTURE_DATABASE_OPERATION_FAILED$") as caught:
        if decorated:
            _safe_pg()(body)()
        else:
            with _safe_pg():
                body()
    assert caught.value.__suppress_context__ is True
    assert PRIVATE not in "".join(traceback.format_exception(caught.value))


def test_pg_harness_preserves_results_and_unrelated_cancellation():
    assert _safe_pg()(lambda: 123)() == 123
    with pytest.raises(asyncio.CancelledError):
        with _safe_pg():
            raise asyncio.CancelledError
