"""Imported fixtures retain their own opt-ins, without any database allocation."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import test_process_database_support as database_tests
import test_release_results_pg as support

database_boundary = database_tests.boundary


@pytest.mark.parametrize("flag", support.FLAGS)
@pytest.mark.parametrize("value", [None, "0", "true", "01"])
def test_imported_owned_fixture_requires_each_exact_flag_before_engine_or_database(
    monkeypatch, flag, value
):
    for name in support.FLAGS:
        monkeypatch.setenv(name, "1")
    if value is None:
        monkeypatch.delenv(flag)
    else:
        monkeypatch.setenv(flag, value)
    monkeypatch.setenv(
        support.ADMIN,
        "postgresql+psycopg://laicai:unit-only@127.0.0.1:15432/laicai_test_release_results_admin",
    )
    allocate, engine = Mock(), Mock()
    monkeypatch.setattr(support, "isolated_process_database", allocate)
    monkeypatch.setattr(support, "create_database_engine", engine)
    fixture = support.owned.__wrapped__(Mock())
    with pytest.raises(pytest.fail.Exception, match="RELEASE_RESULTS_TEST_ADMIN_INVALID"):
        next(fixture)
    allocate.assert_not_called()
    engine.assert_not_called()


@pytest.fixture
def yielded_owned(monkeypatch, database_boundary):
    """Use the real ownership context with only its SQL/process IO faked."""
    database = database_boundary
    for flag in support.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(
        support.ADMIN,
        "postgresql+psycopg://laicai:unit-only@127.0.0.1:15432/laicai_test_release_results_admin",
    )

    def execute(query):
        assert str(query).startswith("SELECT current_database(),d.oid,current_user")
        return SimpleNamespace(
            one=lambda: (
                database.name,
                database.oid,
                "laicai",
                database.owner,
                database.comment,
                "7700000000000000001",
            )
        )

    def scalar(query):
        if str(query) == "SELECT version_num FROM alembic_version":
            return "0046_forward_simulation"
        assert str(query).startswith("SELECT count(*) FROM pg_stat_activity")
        return 0

    connection = SimpleNamespace(execute=execute, scalar=scalar)
    engine = SimpleNamespace(connect=lambda: nullcontext(connection), dispose=Mock())
    monkeypatch.setattr(support, "create_database_engine", Mock(return_value=engine))
    record = Mock()
    fixture = support.owned.__wrapped__(record)
    state = next(fixture)
    return fixture, state, database, engine, record


@pytest.mark.parametrize("outcome", [True, None, 1, "missing"])
def test_next_resume_with_explicit_unknown_retains_actual_owned_context(yielded_owned, outcome):
    fixture, state, database, engine, record = yielded_owned
    # pytest resumes yield fixtures with next(), not generator.throw(body_error).
    if outcome == "missing":
        del state.outcome_unconfirmed
    else:
        state.outcome_unconfirmed = outcome
    with pytest.raises(support.CleanupUnconfirmed) as failure:
        next(fixture)
    assert vars(failure.value)["code"] == support.UNKNOWN
    assert database.created and not database.drops
    assert engine.dispose.call_count == 2
    assert not any(
        call.args[0] == "owned_database_cleanup_confirmed" for call in record.call_args_list
    )


def test_only_explicit_confirmed_resume_allows_owned_cleanup(yielded_owned):
    fixture, state, database, engine, record = yielded_owned
    assert state.outcome_unconfirmed is False
    with pytest.raises(StopIteration):
        next(fixture)
    assert not database.created and len(database.drops) == 1
    assert engine.dispose.call_count == 2
    record.assert_any_call("owned_database_cleanup_confirmed", True)


def test_unknown_cleanup_failure_still_cannot_drop_or_confirm(yielded_owned):
    fixture, state, database, engine, record = yielded_owned
    state.outcome_unconfirmed = True
    engine.dispose.side_effect = RuntimeError("synthetic cleanup failure")
    with pytest.raises(support.CleanupUnconfirmed):
        next(fixture)
    assert database.created and not database.drops
    assert not any(
        call.args[0] == "owned_database_cleanup_confirmed" for call in record.call_args_list
    )
