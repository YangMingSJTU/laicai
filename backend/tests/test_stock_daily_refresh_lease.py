"""Pure daily physical-lease boundaries; no engine, socket, subprocess or DB."""

import socket
import subprocess

import psycopg
import pytest
from test_profile_refresh_lease import PID, PRIVATE, Driver
from test_profile_refresh_lease import Connection as FundConnection

from laicai.market import profile_refresh, stock_daily_refresh, stock_profile_refresh
from laicai.market.stock_daily_refresh import LOCK_KEY, RefreshInvalid, _Lease

DATABASE = "laicai_test_stock_daily_lease"


class Connection(FundConnection):
    """Reuse only an offline double, never either profile production lease."""

    def __init__(self):
        super().__init__()
        self.acquire_row = self.owned_row = (PID, DATABASE, True)


@pytest.fixture(autouse=True)
def offline_and_private_output(monkeypatch, capsys, caplog):
    def forbidden(*_args, **_kwargs):
        pytest.fail("STOCK_DAILY_LEASE_TEST_RESOURCE_ATTEMPT", pytrace=False)

    monkeypatch.setattr(psycopg, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    yield
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err + caplog.text


def acquired():
    connection = Connection()
    lease = _Lease(connection, DATABASE)
    assert lease.driver is connection.driver
    assert lease.acquire() is True
    assert lease.pid == PID and lease.locked is True and lease.uncertain is False
    return connection, lease


def rejected(lease):
    with pytest.raises(RefreshInvalid) as caught:
        lease.close()
    assert caught.value.code == str(caught.value) == "STOCK_DAILY_REFRESH_CLEANUP_FAILED"
    assert caught.value.__suppress_context__ is True
    assert PRIVATE not in str(caught.value) + repr(caught.value)


def test_daily_has_its_own_lock_and_lease_not_either_profile_protocol():
    assert LOCK_KEY == (600519, 40)
    assert LOCK_KEY not in {profile_refresh.LOCK_KEY, stock_profile_refresh.LOCK_KEY}
    assert _Lease.__module__ == stock_daily_refresh.__name__
    assert _Lease is not profile_refresh._Lease and _Lease is not stock_profile_refresh._Lease


def test_same_physical_session_is_checked_without_reacquire_then_unlocked_once():
    connection, lease = acquired()
    lease.assert_owned()
    lease.close()
    assert [name for name, _ in connection.calls] == ["acquire", "owned", "owned", "unlock"]
    assert connection.calls[0][1] == connection.calls[-1][1] == {"a": 600519, "b": 40}
    assert connection.calls[1][1] == connection.calls[2][1] == {"classid": 600519, "objid": 40}
    assert connection.commit_calls == 2 and connection.rollback_calls == 1
    assert not connection.in_transaction()
    assert connection.invalidate_calls == connection.driver.close_calls == 0


def test_busy_result_never_unlocks_or_discards_some_other_owner():
    connection = Connection()
    connection.acquire_row = (PID, DATABASE, False)
    lease = _Lease(connection, DATABASE)
    assert lease.acquire() is False
    assert lease.uncertain is False and lease.locked is False
    lease.close()
    assert connection.calls == [("acquire", {"a": 600519, "b": 40})]
    assert connection.commit_calls == 1 and connection.rollback_calls == 0
    assert connection.invalidate_calls == connection.driver.close_calls == 0


@pytest.mark.parametrize("stage", ["execute", "one", "commit_ack"])
def test_uncertain_acquisition_discards_original_driver_without_retry(stage):
    connection = Connection()
    connection.acquire_error = stage == "execute"
    connection.result_error = stage == "one"
    connection.commit_error_at = 1 if stage == "commit_ack" else None
    lease = _Lease(connection, DATABASE)
    with pytest.raises(RuntimeError):
        lease.acquire()
    assert lease.uncertain is True
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert connection.driver.closed
    assert connection.calls == [("acquire", {"a": 600519, "b": 40})]


@pytest.mark.parametrize(
    "row",
    [
        (True, DATABASE, True),
        (PID, "laicai_test_wrong", True),
        (PID, DATABASE, 1),
        (PID, DATABASE, None),
    ],
)
def test_acquire_requires_actual_pid_type_database_and_boolean_lock(row):
    connection = Connection()
    connection.acquire_row = row
    lease = _Lease(connection, DATABASE)
    with pytest.raises(RefreshInvalid, match="^STOCK_DAILY_REFRESH_OWNERSHIP_LOST$"):
        lease.acquire()
    assert lease.uncertain is True
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert [name for name, _ in connection.calls] == ["acquire"]


@pytest.mark.parametrize(
    "fault", ["invalidated", "connection_closed", "driver_closed", "broken", "replacement"]
)
def test_lost_physical_session_never_reconnects_or_uses_a_replacement_driver(fault):
    connection, lease = acquired()
    replacement = Driver()
    if fault == "replacement":
        connection.wrapper.driver_connection = replacement
    elif fault == "connection_closed":
        connection.closed = True
    elif fault == "driver_closed":
        connection.driver.closed = True
    elif fault == "broken":
        connection.driver.broken = True
    else:
        connection.invalidated = True
    reads = connection.wrapper_reads
    with pytest.raises(RefreshInvalid, match="^STOCK_DAILY_REFRESH_OWNERSHIP_LOST$"):
        lease.assert_owned()
    assert connection.wrapper_reads == reads + (fault == "replacement")
    assert [name for name, _ in connection.calls] == ["acquire"]
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert lease.driver is connection.driver and replacement.close_calls == 0


@pytest.mark.parametrize(
    "row",
    [
        (PID + 1, DATABASE, True),
        (PID, "laicai_test_wrong", True),
        (PID, DATABASE, False),
        (PID, DATABASE, 1),
    ],
)
def test_owned_proof_is_the_same_pid_database_and_actual_boolean(row):
    connection, lease = acquired()
    connection.owned_row = row
    with pytest.raises(RefreshInvalid, match="^STOCK_DAILY_REFRESH_OWNERSHIP_LOST$"):
        lease.assert_owned()
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert "unlock" not in [name for name, _ in connection.calls]


@pytest.mark.parametrize("result", [False, None, 1])
def test_unconfirmed_unlock_discards_instead_of_pooling_a_possibly_locked_driver(result):
    connection, lease = acquired()
    connection.unlock_result = result
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert [name for name, _ in connection.calls] == ["acquire", "owned", "unlock"]
    assert connection.commit_calls == 1


@pytest.mark.parametrize("stage", ["owned_query", "unlock_query", "rollback", "unlock_commit_ack"])
def test_cleanup_sql_failure_is_finite_and_has_only_a_static_reason(stage):
    connection, lease = acquired()
    connection.owned_error = stage == "owned_query"
    connection.unlock_error = stage == "unlock_query"
    if stage == "rollback":
        connection.transaction = connection.rollback_error = True
    if stage == "unlock_commit_ack":
        connection.commit_error_at = 2
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert connection.driver.closed
    assert [name for name, _ in connection.calls].count("acquire") == 1
    assert [name for name, _ in connection.calls].count("owned") <= 1
    assert [name for name, _ in connection.calls].count("unlock") <= 1
    assert connection.commit_calls <= 2 and connection.rollback_calls <= 1


@pytest.mark.parametrize("stage", ["invalidate", "driver_close", "both"])
def test_discard_attempts_pool_invalidation_and_original_driver_close_independently(stage):
    connection, lease = acquired()
    connection.unlock_result = False
    connection.invalidate_error = stage in {"invalidate", "both"}
    connection.driver.close_error = stage in {"driver_close", "both"}
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1


@pytest.mark.parametrize("error_type", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("stage", ["owned_query", "unlock_query", "invalidate", "driver_close"])
def test_cancellation_during_close_still_attempts_both_discard_actions(
    monkeypatch, error_type, stage
):
    connection, lease = acquired()

    def interrupted_query(*_args, **_kwargs):
        raise error_type(PRIVATE)

    def interrupted_invalidation():
        connection.invalidate_calls += 1
        raise error_type(PRIVATE)

    def interrupted_driver_close():
        connection.driver.close_calls += 1
        raise error_type(PRIVATE)

    if stage == "owned_query":
        monkeypatch.setattr(connection, "execute", interrupted_query)
    elif stage == "unlock_query":
        monkeypatch.setattr(connection, "scalar", interrupted_query)
    else:
        connection.unlock_result = False
        monkeypatch.setattr(
            connection if stage == "invalidate" else connection.driver,
            "invalidate" if stage == "invalidate" else "close",
            interrupted_invalidation if stage == "invalidate" else interrupted_driver_close,
        )
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
