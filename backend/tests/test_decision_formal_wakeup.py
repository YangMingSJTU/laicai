"""Current service guard boundaries, with no database or child resources."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from laicai.execution import accounts, job_subjects, resume_gate
from laicai.execution import decision_jobs as jobs
from laicai.market.models import Instrument

NOW = datetime(2026, 10, 25, 12, 39, tzinfo=UTC)


@pytest.fixture
def state(monkeypatch):
    subject = {
        "id": "TEST:FORMAL",
        "venue": "TEST",
        "currency": "CNY",
        "timezone": "UTC",
        "data_mode": "fixture",
    }
    row = SimpleNamespace(
        id="account",
        release_id="release",
        data_mode="fixture",
        instrument_id=subject["id"],
        currency="CNY",
        role="strategy",
        archived=False,
        created_at=NOW - timedelta(hours=2),
        binding={
            "subject": subject,
            "data_mode": "fixture",
            "instrument_id": subject["id"],
            "currency": "CNY",
        },
    )
    identity = SimpleNamespace(
        **{key: value for key, value in subject.items() if key != "data_mode"},
        verification_status="fixture",
    )
    window = SimpleNamespace(
        id="window",
        status="waiting_input",
        reason_code="REGISTERED_FORMAL_OBSERVATION_REQUIRED",
        resume_fact_id="resume",
        decision_close=NOW - timedelta(minutes=31),
        window_start=NOW - timedelta(minutes=1),
        window_end=NOW + timedelta(minutes=14),
        next_check_at=NOW + timedelta(minutes=14),
        opens_at=NOW + timedelta(minutes=29),
        execution_closes_at=NOW + timedelta(minutes=30),
        last_checked_at=NOW - timedelta(seconds=1),
        created_at=NOW - timedelta(hours=1),
    )
    resume = SimpleNamespace(id="resume", operation="resume", processed_at=NOW - timedelta(hours=1))
    account = SimpleNamespace(desired_state="running", orders=())
    events, queries = [], []
    registered = SimpleNamespace(
        id="formal", snapshot_id="snapshot", generated_at=NOW - timedelta(seconds=3)
    )

    class Session:
        result = registered

        def get(self, model, identifier):
            events.append("identity" if model is Instrument else "snapshot")
            return (
                identity
                if model is Instrument
                else SimpleNamespace(id="snapshot", cutoff=NOW - timedelta(seconds=2))
            )

        def scalar(self, statement):
            queries.append(statement)
            return self.result

        def flush(self):
            events.append("flush")

    session = Session()
    monkeypatch.setattr(accounts, "decision_jobs", jobs)
    monkeypatch.setattr(accounts, "_row", lambda *_: events.append("account_lock") or row)
    monkeypatch.setattr(accounts, "account_gate", lambda *a, **k: None)
    monkeypatch.setattr(accounts, "_reconstruct", lambda *_: (account, [resume], None))
    monkeypatch.setattr(accounts, "_clock", lambda *_: NOW)
    monkeypatch.setattr(accounts, "_summary", lambda *_: {"same_account": True})
    monkeypatch.setattr(jobs, "locked_window", lambda *a: events.append("window_lock") or window)
    monkeypatch.setattr(accounts.decision_receipts, "find_no_trade", lambda *_: None)

    def command(session, key, kind, request, action):
        events.append("command_lock")
        return action()

    def source(*args, **kwargs):
        events.append("full_source_admission")
        raise resume_gate.ResumeRejected("ORIGINAL_FULL_READINESS_REJECTED")

    monkeypatch.setattr(accounts, "_command", command)
    monkeypatch.setattr(accounts.resume_gate, "evaluate_submission", source)
    return SimpleNamespace(
        row=row,
        identity=identity,
        window=window,
        session=session,
        events=events,
        queries=queries,
        registered=registered,
    )


def submit(state):
    return accounts.submit_scheduled(
        state.session, "account", window_id="window", key="same-original-command", test_scope=True
    )


def test_late_visible_formal_wakes_before_retry_but_still_runs_original_full_guard(state):
    prior_next = state.window.next_check_at
    submit(state)
    assert state.events[:3] == ["command_lock", "account_lock", "window_lock"]
    assert state.events[-2:] == ["full_source_admission", "flush"]
    assert state.registered.generated_at < state.window.last_checked_at
    assert state.window.status == "blocked"
    assert state.window.reason_code == "ORIGINAL_FULL_READINESS_REJECTED"
    assert state.window.next_check_at == prior_next
    # Its bad formal is now blocked; it cannot cause minute-loop retries.
    state.events.clear()
    state.queries.clear()
    submit(state)
    assert not state.queries and "full_source_admission" not in state.events


def test_missing_formal_keeps_original_next_check_and_has_no_write(state):
    state.session.result = None
    before = vars(state.window).copy()
    assert submit(state) == {"same_account": True}
    assert vars(state.window) == before and "flush" not in state.events


def test_ordinary_due_retains_original_metadata_query_and_error_priority(state, monkeypatch):
    state.window.next_check_at = NOW
    state.identity.timezone = "Etc/GMT-13"
    monkeypatch.setattr(jobs, "formal_for_window", lambda *a: pytest.fail("early-only guard"))
    submit(state)
    assert "full_source_admission" in state.events
    assert state.window.reason_code == "ORIGINAL_FULL_READINESS_REJECTED"
    compiled = state.queries[0].compile(dialect=postgresql.dialect())
    assert (NOW + timedelta(hours=13)).date() in compiled.params.values()


@pytest.mark.parametrize(
    "status,reason",
    [
        ("blocked", "REGISTERED_FORMAL_OBSERVATION_REQUIRED"),
        ("waiting", "REGISTERED_FORMAL_OBSERVATION_REQUIRED"),
        ("waiting_input", "REGISTERED_SNAPSHOT_NOT_FOUND"),
        ("waiting_input", "SOURCE_MISSING"),
        ("waiting_input", None),
    ],
)
def test_other_waits_never_borrow_visible_formal_to_bypass_retry(state, status, reason):
    state.window.status, state.window.reason_code = status, reason
    before = vars(state.window).copy()
    submit(state)
    assert vars(state.window) == before and not state.queries


@pytest.mark.parametrize(
    "change",
    ["bad_zone", "different_zone", "currency", "venue", "unverified", "missing", "extra_frozen"],
)
def test_frozen_and_current_identity_must_agree_in_locked_path(state, change):
    if change == "bad_zone":
        state.identity.timezone = "Invalid/Timezone"
    elif change == "different_zone":
        state.identity.timezone = "Asia/Shanghai"
    elif change == "currency":
        state.identity.currency = "USD"
    elif change == "venue":
        state.identity.venue = "XSHG"
    elif change == "unverified":
        state.identity.verification_status = "unverified"
    elif change == "extra_frozen":
        state.row.binding["subject"]["extra"] = True
    else:
        state.identity.id = "TEST:OTHER"
    with pytest.raises(jobs.DecisionRejected, match="FORMAL_IDENTITY_INVALID"):
        submit(state)
    assert not state.queries and "flush" not in state.events


def test_exact_formal_metadata_query_binds_original_release_mode_local_day(state):
    state.identity.timezone = state.row.binding["subject"]["timezone"] = "Etc/GMT-13"
    jobs.formal_for_window(state.session, state.row, state.window)
    compiled = state.queries[0].compile(dialect=postgresql.dialect())
    assert {"release", "fixture", "formal", "valid", (NOW + timedelta(hours=13)).date()}.issubset(
        set(compiled.params.values())
    )
    assert "generated_at >" not in str(compiled) and "recorded_at >" not in str(compiled)


def test_scanner_uses_one_safe_correlated_exists_before_original_limit(state, monkeypatch):
    monkeypatch.setattr(
        job_subjects, "account_clause", lambda *_: accounts.SimulationAccount.data_mode == "fixture"
    )
    statement = jobs.candidate_statement(state.session, NOW)
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "EXISTS (SELECT strategy_observations.id" in sql
    assert "JOIN pg_catalog.pg_timezone_names AS decision_formal_zone" in sql
    assert "timezone(decision_formal_zone.name, decision_windows.decision_close)" in sql
    assert "timezone(instruments.timezone" not in sql
    assert "FROM strategy_observations JOIN instruments" in sql
    inner = sql.split("EXISTS (SELECT strategy_observations.id", 1)[1].split("WHERE", 1)[0]
    assert ", simulation_accounts" not in inner and ", decision_windows" not in inner
    assert "FOR UPDATE" not in sql and statement._limit_clause.value == 50
    assert "generated_at >" not in sql and "recorded_at >" not in sql
    assert jobs.RETRY_INTERVAL == timedelta(minutes=15)


@pytest.mark.parametrize("offset", [timedelta(minutes=2), timedelta(minutes=-14)])
def test_original_window_start_and_deadline_still_precede_formal_lookup(state, offset, monkeypatch):
    if offset > timedelta(0):
        state.window.window_start = NOW + offset
    else:
        state.window.window_end = NOW
        monkeypatch.setattr(jobs, "advance", lambda *a, **k: None)
        monkeypatch.setattr(jobs, "finish", lambda *a, **k: state.events.append("missed"))
    submit(state)
    assert not state.queries
