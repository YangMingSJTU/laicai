"""Rollback-only PostgreSQL dispatch storage checks in an explicitly isolated database."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from resume_fixtures import fixture_rules
from sqlalchemy import delete, event, func, insert, select, update
from sqlalchemy.exc import DBAPIError
from test_decision_jobs import NOW, calendar, config
from test_execution_storage_postgres import fact_values, opening_values
from test_execution_storage_postgres import workspace as workspace  # noqa: F401

from laicai.execution import accounts, replay
from laicai.execution import decision_jobs as jobs
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow, SimulationFact
from laicai.market.models import Instrument

pytestmark = pytest.mark.integration


class BorrowedSession:
    """Keep the diagnostic helper inside this test's mandatory outer rollback."""

    def __init__(self, session):
        self.session = session

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def __getattr__(self, name):
        return getattr(self.session, name)

    def begin(self):
        return self.session.begin_nested()


def registered(session, *, operation="resume", overrides=None, proof_changes=None):
    """Minimum DDL fixture only; never advertise it as a replayable financial account."""
    values = opening_values(session)
    identity = session.get(Instrument, values["instrument_id"])
    # The generic raw-storage fixture uses XTEST. Admit this fixture's actual
    # TEST catalog identity normally, before any immutable account is inserted.
    identity.venue = "TEST"
    session.flush()
    selected_config = config().model_dump(mode="json")
    selected_config["instrument_ids"] = [identity.id]
    values.update(
        created_at=NOW - timedelta(minutes=1),
        role="strategy",
        binding={
            "name": "Dispatch DDL fixture",
            "role": "strategy",
            "release_id": values["release_id"],
            "data_mode": values["data_mode"],
            "instrument_id": identity.id,
            "currency": identity.currency,
            "initial_state": "running",
            "environment": accounts.environment_manifest(),
            "subject": {
                "id": identity.id,
                "venue": identity.venue,
                "currency": identity.currency,
                "timezone": identity.timezone,
                "data_mode": values["data_mode"],
            },
            "config": selected_config,
            "rules": replay.encode(fixture_rules()),
        },
    )
    session.execute(insert(SimulationAccount).values(**values))
    row = session.get(SimulationAccount, values["id"])
    supplied = calendar()
    decision = jobs.window_values(
        supplied, config(), fixture_rules(), supplied.sessions[0].closes_at
    )
    proof = {
        "calendar": replay.encode(supplied),
        "decision": replay.encode(decision),
        "data_mode": row.data_mode,
        "instrument_id": row.instrument_id,
        **(deepcopy(proof_changes) if proof_changes else {}),
    }
    fact = fact_values(row.id, operation=operation, processed_at=NOW, payload={"proof": proof})
    if overrides:
        fact.update(overrides)
    session.execute(insert(SimulationFact).values(**fact))
    return SimpleNamespace(row=row, fact=session.get(SimulationFact, fact["id"]), proof=proof)


def add_window(session, item):
    return jobs.register_resume(
        session, row=item.row, fact_id=item.fact.id, proof=item.proof, now=NOW
    )


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "account_id",
        "resume_fact_id",
        "release_id",
        "calendar",
        "calendar_hash",
        "decision_close",
        "window_start",
        "window_end",
        "opens_at",
        "execution_closes_at",
        "created_at",
    ],
)
def test_database_rejects_every_binding_rewrite(workspace, field):
    value = add_window(workspace, registered(workspace))
    original = getattr(value, field)
    if field == "calendar":
        replacement = {"replacement": True}
    elif field in ("decision_close", "window_start", "window_end") or field.endswith("_at"):
        replacement = original + timedelta(seconds=1)
    else:
        replacement = "different"
    with pytest.raises(DBAPIError, match="binding is immutable"):
        with workspace.begin_nested():
            workspace.execute(
                update(SimulationDecisionWindow)
                .where(SimulationDecisionWindow.id == value.id)
                .values(**{field: replacement})
            )
    assert getattr(workspace.get(SimulationDecisionWindow, value.id), field) == original


def test_window_cannot_be_deleted_and_retry_is_exactly_idempotent(workspace):
    item = registered(workspace)
    value = add_window(workspace, item)
    again = add_window(workspace, item)
    assert again.id == value.id
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationDecisionWindow)
            .where(SimulationDecisionWindow.account_id == item.row.id)
        )
        == 1
    )
    with pytest.raises(DBAPIError, match="cannot be deleted"):
        with workspace.begin_nested():
            workspace.execute(
                delete(SimulationDecisionWindow).where(SimulationDecisionWindow.id == value.id)
            )


@pytest.mark.parametrize(
    "case", ["unknown", "wrong_account", "non_resume", "wrong_time", "wrong_proof"]
)
def test_register_only_accepts_its_exact_immutable_resume_receipt(workspace, case):
    item = registered(workspace, operation="state" if case == "non_resume" else "resume")
    row, fact_id, now, proof = item.row, item.fact.id, NOW, item.proof
    if case == "unknown":
        fact_id = "f" * 64
    elif case == "wrong_account":
        row = registered(workspace).row
    elif case == "wrong_time":
        now += timedelta(microseconds=1)
    elif case == "wrong_proof":
        proof = {**proof, "changed": True}
    with pytest.raises(jobs.DecisionRejected, match="RESUME_EPOCH_INVALID"):
        jobs.register_resume(workspace, row=row, fact_id=fact_id, proof=proof, now=now)


@pytest.mark.parametrize(
    "case", ["extra_field", "changed_window", "unavailable_calendar", "bad_timestamp"]
)
def test_untrusted_window_payload_is_recomputed_before_insert(workspace, case):
    original = calendar()
    decision = replay.encode(
        jobs.window_values(original, config(), fixture_rules(), original.sessions[0].closes_at)
    )
    proof = {"calendar": replay.encode(original), "decision": decision}
    if case == "extra_field":
        proof["decision"]["sneaky"] = "value"
    elif case == "changed_window":
        proof["decision"]["opens_at"] = replay.encode(NOW + timedelta(days=2))
    elif case == "unavailable_calendar":
        proof["calendar"]["available_at"] = replay.encode(NOW + timedelta(microseconds=1))
    else:
        proof["decision"]["closes_at"] = "2026-09-20"
    item = registered(workspace, proof_changes=proof)
    with pytest.raises(jobs.DecisionRejected, match="(WINDOW_INVALID|WINDOW_MISMATCH)"):
        jobs.register_resume(
            workspace, row=item.row, fact_id=item.fact.id, proof=item.proof, now=NOW
        )


def sql_values(value):
    return {
        column.name: getattr(value, column.name)
        for column in SimulationDecisionWindow.__table__.columns
    }


@pytest.mark.parametrize("case", ["another_account", "non_resume", "before_resume"])
def test_database_rejects_forged_epoch_even_without_service(workspace, case):
    value = add_window(workspace, registered(workspace))
    values = sql_values(value) | {"id": uuid4().hex * 2}
    if case == "another_account":
        values["account_id"] = registered(workspace).row.id
    elif case == "non_resume":
        item = registered(workspace, operation="state")
        values.update(
            account_id=item.row.id, release_id=item.row.release_id, resume_fact_id=item.fact.id
        )
    else:
        values["created_at"] = NOW - timedelta(seconds=1)
    with pytest.raises(DBAPIError, match="requires its own account resume epoch"):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationDecisionWindow).values(**values))


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "running"),
        ("calendar", []),
        ("window_end", NOW),
        ("created_at", NOW + timedelta(days=1)),
    ],
)
def test_database_rejects_invalid_storage_shape(workspace, field, value):
    item = registered(workspace)
    known = add_window(workspace, item)
    values = sql_values(known) | {"id": uuid4().hex * 2, field: value}
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationDecisionWindow).values(**values))


def test_account_epoch_decision_close_is_unique_independent_of_id(workspace):
    value = add_window(workspace, registered(workspace))
    with pytest.raises(DBAPIError, match="unique constraint"):
        with workspace.begin_nested():
            workspace.execute(
                insert(SimulationDecisionWindow).values(
                    **(sql_values(value) | {"id": uuid4().hex * 2})
                )
            )


def test_locked_window_revalidates_owner_and_monotonic_check_clock(workspace):
    item = registered(workspace)
    value = add_window(workspace, item)
    assert jobs.locked_window(workspace, item.row.id, value.id, NOW).id == value.id
    with pytest.raises(jobs.DecisionRejected, match="NOT_FOUND"):
        jobs.locked_window(workspace, "another-account", value.id, NOW)
    jobs.defer(workspace, value, now=value.window_start, reason_code="INPUT_MISSING")
    with pytest.raises(jobs.DecisionRejected, match="CLOCK_INVALID"):
        jobs.locked_window(workspace, item.row.id, value.id, NOW)


def test_deferral_never_books_money_and_terminal_window_cannot_repeat(workspace):
    item = registered(workspace)
    value = add_window(workspace, item)
    at = value.window_start
    initial = deepcopy(item.row.projection)
    jobs.defer(workspace, value, now=at, reason_code="MISSING_INPUT")
    waiting = deepcopy(sql_values(value))
    # Raw scheduling data is not the immutable no-trade receipt. The normal
    # no-trade path remains covered by the pure dispatch/receipt tests.
    with pytest.raises(DBAPIError, match="decision source no-trade anchor invalid"):
        with workspace.begin_nested():
            jobs.finish(
                workspace,
                value,
                now=at + timedelta(minutes=15),
                status="no_trade",
                reason_code="TARGET_ALREADY_MET",
            )
    workspace.refresh(value)
    assert sql_values(value) == waiting
    jobs.finish(
        workspace,
        value,
        now=value.window_end,
        status="missed",
        reason_code="WINDOW_EXPIRED",
    )
    with pytest.raises(jobs.DecisionRejected, match="TERMINAL"):
        jobs.finish(
            workspace,
            value,
            now=value.window_end + timedelta(minutes=1),
            status="submitted",
            order_id="a" * 64,
        )
    assert item.row.projection == initial and item.row.revision == 0
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationFact)
            .where(SimulationFact.account_id == item.row.id)
        )
        == 1
    )


def test_advance_retains_epoch_and_finite_calendar_reports_missing_without_losing_outcome(
    workspace,
):
    item = registered(workspace)
    value = add_window(workspace, item)
    jobs.finish(workspace, value, now=value.window_end, status="missed")
    following = jobs.advance(workspace, value, row=item.row, now=value.window_end)
    assert following.resume_fact_id == value.resume_fact_id and following.id != value.id
    assert following.decision_close > value.window_end
    view = jobs.summary(workspace, item.row.id)
    assert view["id"] == following.id and view["status"] == "waiting"
    last_at = NOW + timedelta(days=2, hours=8)
    waiting = deepcopy(sql_values(following))
    with pytest.raises(DBAPIError, match="decision source no-trade anchor invalid"):
        with workspace.begin_nested():
            jobs.finish(
                workspace,
                following,
                now=last_at,
                status="no_trade",
                reason_code="TARGET_ALREADY_MET",
            )
    workspace.refresh(following)
    assert sql_values(following) == waiting
    jobs.finish(workspace, following, now=last_at, status="missed", reason_code="WINDOW_EXPIRED")
    assert jobs.advance(workspace, following, row=item.row, now=last_at) is None
    assert following.status == "missed" and following.reason_code == "WINDOW_EXPIRED"
    assert following.successor_reason_code == "NEXT_COVERAGE_MISSING"


@pytest.mark.parametrize("control", ["paused", "stopped", "archived", "new_epoch"])
def test_control_changes_cannot_roll_old_window_forward(workspace, control):
    item = registered(workspace)
    value = add_window(workspace, item)
    jobs.finish(workspace, value, now=value.window_end, status="missed")
    if control == "archived":
        item.row.archived = True
        workspace.flush()
    else:
        workspace.execute(
            insert(SimulationFact).values(
                **fact_values(
                    item.row.id,
                    sequence=2,
                    operation="resume" if control == "new_epoch" else "state",
                    processed_at=value.window_end,
                    previous_hash=item.fact.result_hash,
                    payload={"state": control},
                )
            )
        )
    assert jobs.advance(workspace, value, row=item.row, now=value.window_end) is None


def test_window_and_resume_fact_registration_rollback_together(workspace):
    with pytest.raises(RuntimeError, match="rollback"):
        with workspace.begin_nested():
            item = registered(workspace)
            value = add_window(workspace, item)
            identifier, fact_id = value.id, item.fact.id
            raise RuntimeError("rollback")
    assert (
        workspace.scalar(
            select(SimulationDecisionWindow.id).where(SimulationDecisionWindow.id == identifier)
        )
        is None
    )
    assert workspace.scalar(select(SimulationFact.id).where(SimulationFact.id == fact_id)) is None


def diagnostic(monkeypatch, session, item, value, *, now, code):
    # The helper still executes its actual command/account/window locking SQL;
    # only process/session ownership and test time are injected.
    monkeypatch.setattr(jobs, "Session", lambda _: BorrowedSession(session))
    monkeypatch.setattr(jobs, "utc_now", lambda: now)
    jobs._mark_error(
        session.get_bind(), item.row.id, value.id, "diagnostic-test-" + uuid4().hex, code
    )


def test_diagnostics_are_sanitized_and_keep_financial_history_unchanged(workspace, monkeypatch):
    item = registered(workspace)
    value = add_window(workspace, item)
    diagnostic(
        monkeypatch,
        workspace,
        item,
        value,
        now=value.window_start,
        code="postgresql://secret:password@host/db",
    )
    assert value.status == "blocked" and value.reason_code == "DECISION_FAILED"
    assert value.next_check_at == value.window_start + timedelta(minutes=15)
    assert item.row.revision == 0
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationFact)
            .where(SimulationFact.account_id == item.row.id)
        )
        == 1
    )


@pytest.mark.parametrize("case", ["old_epoch", "terminal", "paused", "stopped", "archived"])
def test_diagnostic_error_cannot_reopen_new_epoch_or_inactive_account(workspace, monkeypatch, case):
    item = registered(workspace)
    value = add_window(workspace, item)
    if case == "terminal":
        jobs.finish(workspace, value, now=value.window_start, status="submitted", order_id="a" * 64)
    elif case == "archived":
        item.row.archived = True
        workspace.flush()
    else:
        control = fact_values(
            item.row.id,
            sequence=2,
            operation="resume" if case == "old_epoch" else "state",
            processed_at=value.window_start,
            previous_hash=item.fact.result_hash,
            payload={"state": case},
        )
        workspace.execute(insert(SimulationFact).values(**control))
        # Advancing the disposable head is required before a later window
        # transition may capture this newly appended two-fact prefix.
        item.row.revision = control["sequence"]
        item.row.state_hash = control["result_hash"]
        workspace.flush()
    diagnostic(monkeypatch, workspace, item, value, now=value.window_end, code="FAILURE")
    expected = (
        "waiting" if case == "old_epoch" else "submitted" if case == "terminal" else "superseded"
    )
    assert value.status == expected
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationDecisionWindow)
            .where(SimulationDecisionWindow.account_id == item.row.id)
        )
        == 1
    )


def test_regressed_diagnostic_clock_cannot_rewrite_newer_status(workspace, monkeypatch):
    item = registered(workspace)
    value = add_window(workspace, item)
    jobs.defer(workspace, value, now=value.window_start, reason_code="INPUT_MISSING")
    with pytest.raises(jobs.DecisionRejected, match="CLOCK_INVALID"):
        diagnostic(monkeypatch, workspace, item, value, now=NOW, code="FAILURE")
    workspace.refresh(value)
    assert value.status == "waiting_input" and value.reason_code == "INPUT_MISSING"


@pytest.mark.parametrize("case", ["wrong_calendar", "wrong_identifier"])
def test_locked_window_rejects_a_self_consistent_but_forged_binding(workspace, case):
    item = registered(workspace)
    original = add_window(workspace, item)
    following_close = calendar().sessions[1].closes_at
    values = sql_values(original)
    decision = jobs.window_values(calendar(), config(), fixture_rules(), following_close)
    values.update(
        **{key: value for key, value in decision.items() if key != "closes_at"},
        decision_close=following_close,
        next_check_at=decision["window_start"],
        id=replay.digest(
            {"account_id": item.row.id, "epoch": item.fact.id, "decision_close": following_close}
        ),
    )
    if case == "wrong_identifier":
        values["id"] = uuid4().hex * 2
    else:
        values["calendar"] = {
            **values["calendar"],
            "available_at": replay.encode(NOW - timedelta(days=2)),
        }
        values["calendar_hash"] = replay.digest(values["calendar"])
    if case == "wrong_identifier":
        # The raw hash shape is legal; the service must still reject its
        # mismatch with the original account/epoch/close-derived identifier.
        workspace.execute(insert(SimulationDecisionWindow).values(**values))
        with pytest.raises(jobs.DecisionRejected, match="BINDING_INVALID"):
            jobs.locked_window(workspace, item.row.id, values["id"], NOW)
    else:
        original_values = deepcopy(sql_values(original))
        with pytest.raises(DBAPIError, match="decision source original resume invalid"):
            with workspace.begin_nested():
                workspace.execute(insert(SimulationDecisionWindow).values(**values))
        workspace.refresh(original)
        assert sql_values(original) == original_values
        assert workspace.get(SimulationDecisionWindow, values["id"]) is None

        class DetachedWindowSession:
            """Independently exercise the reader, without persisting a forged row."""

            def scalar(self, statement):
                descriptions = getattr(statement, "column_descriptions", ())
                if descriptions and descriptions[0]["entity"] is SimulationDecisionWindow:
                    return SimpleNamespace(**values)
                return workspace.scalar(statement)

            def get(self, *args, **kwargs):
                return workspace.get(*args, **kwargs)

            def get_bind(self):
                return workspace.get_bind()

        with pytest.raises(jobs.DecisionRejected, match="BINDING_INVALID"):
            jobs.locked_window(DetachedWindowSession(), item.row.id, values["id"], NOW)


def test_diagnostic_lock_order_is_command_then_account_then_window(workspace, monkeypatch):
    item = registered(workspace)
    value = add_window(workspace, item)
    statements = []

    def trace(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    connection = workspace.get_bind()
    event.listen(connection, "before_cursor_execute", trace)
    try:
        diagnostic(monkeypatch, workspace, item, value, now=value.window_start, code="MISSING")
    finally:
        event.remove(connection, "before_cursor_execute", trace)
    command = next(
        i for i, statement in enumerate(statements) if "pg_advisory_xact_lock" in statement
    )
    account = next(
        i
        for i, statement in enumerate(statements)
        if "FROM simulation_accounts" in statement and "FOR UPDATE" in statement
    )
    window = next(
        i
        for i, statement in enumerate(statements)
        if "FROM decision_windows" in statement and "FOR UPDATE" in statement
    )
    assert command < account < window
