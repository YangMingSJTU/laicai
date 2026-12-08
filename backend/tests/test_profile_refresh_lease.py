"""Pure session-lease boundary tests; no SQL engine, socket, process, or database."""

from types import SimpleNamespace

import pytest

from laicai.market.profile_refresh import LOCK_KEY, _Lease
from laicai.market.profile_refresh_contract import RefreshInvalid

DATABASE = "laicai_test_profile_lease"
PID = 4132
PRIVATE = "PRIVATE_LEASE_DETAIL_MUST_NOT_BE_RENDERED"


class Driver:
    def __init__(self):
        self.closed = False
        self.broken = False
        self.close_calls = 0
        self.close_error = False

    def close(self):
        self.close_calls += 1
        self.closed = True
        if self.close_error:
            raise RuntimeError(PRIVATE)


class Result:
    def __init__(self, row, *, fail=False):
        self.row, self.fail = row, fail

    def one(self):
        if self.fail:
            raise RuntimeError(PRIVATE)
        return self.row


class Connection:
    """Small explicit double that detects every ownership and cleanup operation."""

    def __init__(self):
        self.driver = Driver()
        self.wrapper = SimpleNamespace(driver_connection=self.driver)
        self.wrapper_reads = 0
        self.invalidated = False
        self.closed = False
        self.transaction = False
        self.calls = []
        self.commit_calls = self.rollback_calls = self.invalidate_calls = 0
        self.acquire_row = (PID, DATABASE, True)
        self.owned_row = (PID, DATABASE, True)
        self.acquire_error = self.result_error = False
        self.owned_error = self.unlock_error = False
        self.rollback_error = self.invalidate_error = False
        self.commit_error_at = None
        self.unlock_result = True

    @property
    def connection(self):
        self.wrapper_reads += 1
        # Access here would permit SQLAlchemy's implicit physical reconnection.
        if self.invalidated:
            raise AssertionError("LEASE_MUST_NOT_RECONNECT")
        return self.wrapper

    def execute(self, statement, parameters):
        sql = str(statement)
        self.transaction = True
        if "pg_try_advisory_lock" in sql:
            self.calls.append(("acquire", parameters))
            if self.acquire_error:
                raise RuntimeError(PRIVATE)
            return Result(self.acquire_row, fail=self.result_error)
        assert "FROM pg_locks" in sql
        self.calls.append(("owned", parameters))
        if self.owned_error:
            raise RuntimeError(PRIVATE)
        return Result(self.owned_row)

    def scalar(self, statement, parameters):
        assert "pg_advisory_unlock" in str(statement)
        self.calls.append(("unlock", parameters))
        if self.unlock_error:
            raise RuntimeError(PRIVATE)
        return self.unlock_result

    def commit(self):
        self.commit_calls += 1
        # Model acknowledgement loss after the server has completed COMMIT.
        self.transaction = False
        if self.commit_calls == self.commit_error_at:
            raise RuntimeError(PRIVATE)

    def in_transaction(self):
        return self.transaction

    def rollback(self):
        self.rollback_calls += 1
        self.transaction = False
        if self.rollback_error:
            raise RuntimeError(PRIVATE)

    def invalidate(self):
        self.invalidate_calls += 1
        self.invalidated = True
        if self.invalidate_error:
            raise RuntimeError(PRIVATE)


@pytest.fixture(autouse=True)
def no_private_output(capsys, caplog):
    yield
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err + caplog.text


def acquired():
    connection = Connection()
    lease = _Lease(connection, DATABASE)
    assert lease.acquire() is True
    assert lease.driver is connection.driver
    return connection, lease


def cleanup_rejected(lease):
    with pytest.raises(RefreshInvalid) as caught:
        lease.close()
    assert caught.value.code == "PROFILE_REFRESH_CLEANUP_FAILED"
    assert str(caught.value) == "PROFILE_REFRESH_CLEANUP_FAILED"
    assert caught.value.__suppress_context__ is True


def test_successful_lease_checks_without_reacquiring_and_unlocks_exactly_once():
    connection, lease = acquired()
    lease.assert_owned()
    assert connection.in_transaction()
    lease.close()
    assert [name for name, _ in connection.calls] == ["acquire", "owned", "owned", "unlock"]
    assert connection.calls[0][1] == {"a": LOCK_KEY[0], "b": LOCK_KEY[1]}
    assert connection.calls[1][1] == {"classid": LOCK_KEY[0], "objid": LOCK_KEY[1]}
    assert connection.calls[-1][1] == connection.calls[0][1]
    assert connection.commit_calls == 2 and connection.rollback_calls == 1
    assert not connection.in_transaction()
    assert connection.invalidate_calls == connection.driver.close_calls == 0


def test_busy_session_never_unlocks_another_session_or_discards_a_confirmed_connection():
    connection = Connection()
    connection.acquire_row = (PID, DATABASE, False)
    lease = _Lease(connection, DATABASE)
    assert lease.acquire() is False
    assert lease.uncertain is False and lease.locked is False
    lease.close()
    assert [name for name, _ in connection.calls] == ["acquire"]
    assert connection.commit_calls == 1 and connection.rollback_calls == 0
    assert connection.invalidate_calls == connection.driver.close_calls == 0


@pytest.mark.parametrize("stage", ["execute", "one", "commit_acknowledgement"])
def test_unknown_acquisition_outcome_discards_original_physical_driver(stage):
    connection = Connection()
    if stage == "execute":
        connection.acquire_error = True
    elif stage == "one":
        connection.result_error = True
    else:
        connection.commit_error_at = 1
    lease = _Lease(connection, DATABASE)
    with pytest.raises(RuntimeError):
        lease.acquire()
    assert lease.uncertain is True
    cleanup_rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert connection.driver.closed
    assert [name for name, _ in connection.calls] == ["acquire"]


@pytest.mark.parametrize(
    "row",
    [
        (True, DATABASE, True),
        (PID, "laicai_test_other_database", True),
        (PID, DATABASE, 1),
        (PID, DATABASE, None),
    ],
)
def test_untrusted_acquisition_identity_is_discarded_even_if_server_may_have_granted_lock(row):
    connection = Connection()
    connection.acquire_row = row
    lease = _Lease(connection, DATABASE)
    with pytest.raises(RefreshInvalid, match="PROFILE_REFRESH_OWNERSHIP_LOST"):
        lease.acquire()
    cleanup_rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert [name for name, _ in connection.calls] == ["acquire"]


@pytest.mark.parametrize(
    "fault", ["invalidated", "connection_closed", "driver_closed", "broken", "replacement"]
)
def test_physical_session_loss_never_reconnects_or_uses_substituted_driver(fault):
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
    before = connection.wrapper_reads
    with pytest.raises(RefreshInvalid, match="PROFILE_REFRESH_OWNERSHIP_LOST"):
        lease.assert_owned()
    assert connection.wrapper_reads == before + (fault == "replacement")
    assert [name for name, _ in connection.calls] == ["acquire"]
    cleanup_rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert replacement.close_calls == 0


@pytest.mark.parametrize(
    "row",
    [
        (PID + 1, DATABASE, True),
        (PID, "laicai_test_other_database", True),
        (PID, DATABASE, False),
        (PID, DATABASE, 1),
    ],
)
def test_ownership_proof_requires_same_pid_database_and_actual_boolean_lock(row):
    connection, lease = acquired()
    connection.owned_row = row
    with pytest.raises(RefreshInvalid, match="PROFILE_REFRESH_OWNERSHIP_LOST"):
        lease.assert_owned()
    cleanup_rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert "unlock" not in [name for name, _ in connection.calls]


@pytest.mark.parametrize("result", [False, None, 1])
def test_unconfirmed_unlock_never_returns_a_possibly_locked_driver_to_pool(result):
    connection, lease = acquired()
    connection.unlock_result = result
    cleanup_rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert [name for name, _ in connection.calls] == ["acquire", "owned", "unlock"]


@pytest.mark.parametrize(
    "stage", ["owned_query", "unlock_query", "rollback", "unlock_commit_acknowledgement"]
)
def test_cleanup_sql_failure_closes_original_driver_and_exposes_only_static_reason(stage):
    connection, lease = acquired()
    if stage == "owned_query":
        connection.owned_error = True
    elif stage == "unlock_query":
        connection.unlock_error = True
    elif stage == "rollback":
        connection.transaction = True
        connection.rollback_error = True
    else:
        connection.commit_error_at = 2
    cleanup_rejected(lease)
    assert connection.invalidate_calls == connection.driver.close_calls == 1
    assert connection.driver.closed


@pytest.mark.parametrize("stage", ["invalidate", "original_driver_close", "both"])
def test_cleanup_of_cleanup_is_best_effort_and_cannot_leak_private_exception(stage):
    connection, lease = acquired()
    connection.unlock_result = False
    connection.invalidate_error = stage in {"invalidate", "both"}
    connection.driver.close_error = stage in {"original_driver_close", "both"}
    cleanup_rejected(lease)
    # The original driver close must still be attempted if pool invalidation fails.
    assert connection.invalidate_calls == connection.driver.close_calls == 1
