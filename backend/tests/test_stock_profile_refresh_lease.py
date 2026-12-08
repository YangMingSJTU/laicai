"""Pure stock physical-lease boundaries; no engine, socket, subprocess or DB."""

import pytest
from test_profile_refresh_lease import PID, PRIVATE, Driver
from test_profile_refresh_lease import Connection as FundConnection

from laicai.market import profile_refresh
from laicai.market.stock_profile_refresh import LOCK_KEY, _Lease
from laicai.market.stock_profile_refresh_contract import RefreshInvalid

DATABASE = "laicai_test_stock_profile_lease"


class Connection(FundConnection):
    """Reuse only the existing offline double, never the fund production lease."""

    def __init__(self):
        super().__init__()
        self.acquire_row = self.owned_row = (PID, DATABASE, True)


@pytest.fixture(autouse=True)
def no_private_output(capsys, caplog):
    yield
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err + caplog.text


def acquired():
    connection = Connection()
    lease = _Lease(connection, DATABASE)
    assert lease.acquire() is True
    return connection, lease


def rejected(lease):
    with pytest.raises(RefreshInvalid) as caught:
        lease.close()
    assert caught.value.code == str(caught.value) == "STOCK_PROFILE_REFRESH_CLEANUP_FAILED"
    assert caught.value.__suppress_context__ is True


def test_stock_lock_is_independent_and_original_physical_session_unlocks_exactly_once():
    assert LOCK_KEY == (600519, 33) and LOCK_KEY != profile_refresh.LOCK_KEY
    connection, lease = acquired()
    lease.assert_owned()
    lease.close()
    assert [name for name, _ in connection.calls] == ["acquire", "owned", "owned", "unlock"]
    assert connection.calls[0][1] == connection.calls[-1][1] == {"a": 600519, "b": 33}
    assert connection.calls[1][1] == {"classid": 600519, "objid": 33}
    assert connection.commit_calls == 2 and connection.rollback_calls == 1
    assert connection.invalidate_calls == connection.driver.close_calls == 0


def test_busy_does_not_unlock_or_invalidate_some_other_owner():
    connection = Connection()
    connection.acquire_row = (PID, DATABASE, False)
    lease = _Lease(connection, DATABASE)
    assert lease.acquire() is False
    lease.close()
    assert connection.calls == [("acquire", {"a": LOCK_KEY[0], "b": LOCK_KEY[1]})]
    assert connection.invalidate_calls == connection.driver.close_calls == 0


@pytest.mark.parametrize("stage", ["execute", "one", "commit_ack"])
def test_uncertain_acquisition_always_discards_original_driver(stage):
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


@pytest.mark.parametrize(
    "row",
    [
        (True, DATABASE, True),
        (PID, "laicai_test_wrong", True),
        (PID, DATABASE, 1),
        (PID, DATABASE, None),
    ],
)
def test_acquisition_requires_exact_database_pid_type_and_boolean_lock(row):
    connection = Connection()
    connection.acquire_row = row
    lease = _Lease(connection, DATABASE)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_OWNERSHIP_LOST"):
        lease.acquire()
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1


@pytest.mark.parametrize(
    "fault", ["invalidated", "connection_closed", "driver_closed", "broken", "replacement"]
)
def test_physical_session_loss_never_reconnects_or_uses_a_replacement_driver(fault):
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
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_OWNERSHIP_LOST"):
        lease.assert_owned()
    assert connection.wrapper_reads == reads + (fault == "replacement")
    assert [name for name, _ in connection.calls] == ["acquire"]
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert replacement.close_calls == 0


@pytest.mark.parametrize(
    "row",
    [
        (PID + 1, DATABASE, True),
        (PID, "laicai_test_wrong", True),
        (PID, DATABASE, False),
        (PID, DATABASE, 1),
    ],
)
def test_owned_proof_matches_pid_database_and_actual_bool(row):
    connection, lease = acquired()
    connection.owned_row = row
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_OWNERSHIP_LOST"):
        lease.assert_owned()
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert "unlock" not in [name for name, _ in connection.calls]


@pytest.mark.parametrize("result", [False, None, 1])
def test_unconfirmed_unlock_cannot_return_possibly_locked_session_to_pool(result):
    connection, lease = acquired()
    connection.unlock_result = result
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1


@pytest.mark.parametrize("stage", ["owned_query", "unlock_query", "rollback", "unlock_commit_ack"])
def test_cleanup_sql_errors_close_driver_and_return_only_static_reason(stage):
    connection, lease = acquired()
    connection.owned_error = stage == "owned_query"
    connection.unlock_error = stage == "unlock_query"
    if stage == "rollback":
        connection.transaction = connection.rollback_error = True
    if stage == "unlock_commit_ack":
        connection.commit_error_at = 2
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1


@pytest.mark.parametrize("stage", ["invalidate", "driver_close", "both"])
def test_cleanup_of_cleanup_attempts_both_actions_independently(stage):
    connection, lease = acquired()
    connection.unlock_result = False
    connection.invalidate_error = stage in {"invalidate", "both"}
    connection.driver.close_error = stage in {"driver_close", "both"}
    rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
