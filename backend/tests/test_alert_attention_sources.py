"""Source-only attention verification with fake SELECTs, never a database."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from resume_fixtures import fixture_rules
from sqlalchemy.dialects import postgresql

from laicai.execution import accounts, decision_jobs, kernel, replay
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow
from laicai.market.models import Instrument
from laicai.platform import alert_attention_sources as source
from laicai.platform import alerts, decision_window_alerts
from laicai.platform.alert_schemas import AlertItem
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig
from laicai.research.strategies.service import templates

BASE = datetime(2026, 10, 12, 9, tzinfo=UTC)
NOW = BASE + timedelta(hours=7)
ACCOUNT = "20000000-0000-4000-8000-000000000001"
RELEASE = "30000000-0000-4000-8000-000000000001"
EPOCH = "a" * 64
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"


def fixture(mode="fixture"):
    instrument_id = "TEST:attention" if mode == "fixture" else "XTEST:attention"
    config = StrategyConfig.model_validate(
        {**templates()[0]["default_config"], "instrument_ids": [instrument_id]}
    )
    sessions = tuple(
        kernel.Session(BASE + timedelta(days=day), BASE + timedelta(days=day, hours=6))
        for day in range(6)
    )
    calendar = kernel.Calendar(
        sessions, sessions[0].opens_at, sessions[-1].closes_at, BASE - timedelta(days=2)
    )
    row = SimpleNamespace(
        id=ACCOUNT,
        release_id=RELEASE,
        role="strategy",
        data_mode=mode,
        currency="CNY",
        instrument_id=instrument_id,
        created_at=BASE - timedelta(days=2),
        revision=2,
        state_hash="c" * 64,
        binding_hash="d" * 64,
        binding={"config": config.model_dump(mode="json"), "rules": replay.encode(fixture_rules())},
        archived=False,
    )
    release = SimpleNamespace(id=RELEASE, published_at=BASE - timedelta(days=3))
    facts = [
        SimpleNamespace(
            id="b" * 64,
            account_id=ACCOUNT,
            sequence=1,
            operation="state",
            payload={"state": "paused"},
            processed_at=BASE - timedelta(days=1),
            result_hash="e" * 64,
        ),
        SimpleNamespace(
            id=EPOCH,
            account_id=ACCOUNT,
            sequence=2,
            operation="resume",
            payload={"proof": {"calendar": replay.encode(calendar)}},
            processed_at=BASE,
            result_hash=row.state_hash,
        ),
    ]
    values = decision_jobs.window_values(calendar, config, fixture_rules(), sessions[0].closes_at)
    window = SimpleNamespace(
        account_id=ACCOUNT,
        release_id=RELEASE,
        resume_fact_id=EPOCH,
        created_at=BASE,
        calendar=replay.encode(calendar),
        calendar_hash=replay.digest(calendar),
        decision_close=values["closes_at"],
        **{key: value for key, value in values.items() if key != "closes_at"},
        status="waiting_input",
        last_checked_at=NOW - timedelta(minutes=10),
        next_check_at=NOW + timedelta(minutes=5),
        reason_code="REGISTERED_FORMAL_OBSERVATION_REQUIRED",
        successor_reason_code=None,
        order_id=None,
    )
    rehash(window)
    return SimpleNamespace(
        row=row,
        release=release,
        facts=facts,
        account=SimpleNamespace(desired_state="running"),
        calendar=calendar,
        config=config,
        windows=[window],
    )


def rehash(window):
    window.id = replay.digest(
        {
            "account_id": window.account_id,
            "epoch": window.resume_fact_id,
            "decision_close": window.decision_close,
        }
    )


def raw(value, window=None):
    window = value.windows[0] if window is None else window
    fact = next(item for item in value.facts if item.id == window.resume_fact_id)
    return {
        **vars(window),
        "actual_account_id": value.row.id,
        "account_role": value.row.role,
        "data_mode": value.row.data_mode,
        "instrument_id": value.row.instrument_id,
        "account_release_id": value.row.release_id,
        "account_created_at": value.row.created_at,
        "stored_release_id": value.release.id,
        "release_published_at": value.release.published_at,
        "resume_id": fact.id,
        "resume_account_id": fact.account_id,
        "resume_operation": fact.operation,
        "resume_processed_at": fact.processed_at,
    }


def item(value, window=None, *, checked_at=NOW):
    return AlertItem.model_validate(
        decision_window_alerts._project(
            raw(value, window), scope=value.row.data_mode, checked_at=checked_at
        )
    )


def next_window(value, *, status="waiting", index=1):
    original = value.windows[0]
    window = deepcopy(original)
    window.created_at = value.calendar.sessions[index - 1].closes_at + timedelta(minutes=50)
    close = value.calendar.sessions[index].closes_at
    times = decision_jobs.window_values(value.calendar, value.config, fixture_rules(), close)
    window.decision_close = times.pop("closes_at")
    for key, at in times.items():
        setattr(window, key, at)
    window.status = status
    window.last_checked_at = window.next_check_at = None
    window.reason_code = window.successor_reason_code = window.order_id = None
    if status == "waiting":
        window.next_check_at = window.window_start
    rehash(window)
    return window


class FakeSession:
    def __init__(self, value=None, *, database="laicai_test_attention_sources"):
        self.value = fixture() if value is None else value
        self.rows = [self.value.row]
        self.database = self.connected = database
        self.statements, self.scalar_calls, self.gets = [], [], []
        self.inside = False
        self.flush = Mock(side_effect=AssertionError("No flush"))
        self.commit = Mock(side_effect=AssertionError("No commit"))
        self.add = Mock(side_effect=AssertionError("No add"))

    @property
    @contextmanager
    def no_autoflush(self):
        self.inside = True
        try:
            yield
        finally:
            self.inside = False

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        assert self.inside
        self.scalar_calls.append(str(statement))
        return self.connected

    def scalars(self, statement):
        assert self.inside
        self.statements.append(statement)
        entity = statement.column_descriptions[0]["entity"]
        if entity is SimulationAccount:
            return self.rows
        assert entity is SimulationDecisionWindow
        return self.value.windows

    def execute(self, statement):
        assert self.inside and statement.column_descriptions[0]["entity"] is Instrument
        self.statements.append(statement)
        values = [
            {
                "id": identifier,
                "venue": identifier.split(":", 1)[0],
                "currency": "CNY",
                "verification_status": "fixture" if identifier.startswith("TEST:") else "verified",
            }
            for identifier in statement.compile().params["id_1"]
        ]
        return SimpleNamespace(mappings=lambda: values)

    def get(self, model, identifier):
        assert self.inside and model is StrategyRelease
        self.gets.append(identifier)
        return self.value.release


@pytest.fixture
def capture(monkeypatch):
    """Capture verified inputs separately from the parent's pure classification tests."""
    from laicai.platform import alert_attention

    seen = []

    def build(items, *, scope, checked_at, contexts):
        seen.append((items, scope, checked_at, contexts))
        return alert_attention.AttentionBatch(items=(), context_digest="f" * 64, observed_at=())

    monkeypatch.setattr(alert_attention, "build_attention", build)
    return seen


def reconstruct(monkeypatch, value):
    def verify(session, row, *, verify_cache):
        assert session.inside and verify_cache is True and row is value.row
        return value.account, value.facts, value.row.archived

    mocked = Mock(side_effect=verify)
    monkeypatch.setattr(accounts, "_reconstruct", mocked)
    return mocked


def load(session, supplied=None, *, checked_at=NOW, scope="fixture"):
    if supplied is None:
        supplied = [item(session.value)]
    return source.load_attention(session, scope=scope, checked_at=checked_at, items=supplied)


def test_empty_fixture_still_verifies_actual_database_before_pure_projection(capture):
    session = FakeSession()
    batch = load(session, [])
    assert session.scalar_calls == ["SELECT current_database()"]
    assert not session.statements and not session.gets
    assert capture[0][0] == [] and capture[0][3] == {}
    assert batch.observed_at == ()


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize("kind", ["market_research", "registered_observation", "backtest"])
def test_nonfinancial_missed_run_forwards_original_outcome_without_account_reads(
    capture, scope, kind
):
    session = FakeSession()
    notice = AlertItem(
        id="a" * 64,
        kind=kind,
        object_id=ACCOUNT,
        instrument_id="TEST:attention" if scope == "fixture" else "XSHG:510300",
        occurred_at=NOW,
        severity="error",
        state="active",
        reason_code="WINDOW_EXPIRED",
        message="原任务窗口已错过。",
        suggested_action="核对后续任务；不可补做原窗口。",
        attempt=1,
        source_status="missed",
        recovery=None,
    )
    load(session, [notice], scope=scope)
    assert not session.statements and not session.gets
    assert capture[0][0] == [notice]


@pytest.mark.parametrize(
    "configured,connected",
    [
        ("laicai_daily", "laicai_daily"),
        ("laicai_testing", "laicai_testing"),
        ("laicai_test_attention", "laicai_daily"),
    ],
)
def test_actual_fixture_gate_also_rejects_empty_candidates_before_financial_reads(
    capture, configured, connected
):
    session = FakeSession(database=configured)
    session.connected = connected
    with pytest.raises(decision_window_alerts.DecisionWindowScopeRejected) as error:
        load(session, [])
    assert str(error.value) == "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    assert not session.statements and not session.gets


def test_once_per_affected_account_loads_all_epochs_and_normal_skipped_windows_without_locks(
    capture, monkeypatch
):
    value = fixture()
    upcoming = next_window(value)
    value.windows.append(upcoming)
    assert (
        decision_window_alerts._project(raw(value, upcoming), scope="fixture", checked_at=NOW)
        is None
    )
    session = FakeSession(value)
    mocked = reconstruct(monkeypatch, value)
    notice = item(value)
    batch = load(session, [notice])
    mocked.assert_called_once_with(session, value.row, verify_cache=True)
    assert len(session.statements) == 3
    for statement in (session.statements[0], session.statements[2]):
        sql = str(statement.compile(dialect=postgresql.dialect())).lower()
        assert sql.startswith("select ")
        assert all(word not in sql for word in (" for update", " for share", " limit ", " offset "))
    window_sql = str(session.statements[2]).lower()
    assert "decision_windows.account_id in" in window_sql
    assert "decision_windows.status =" not in window_sql and "resume_fact_id =" not in window_sql
    context = capture[0][3][ACCOUNT]
    assert len(context.windows) == 2
    assert context.current_resume_fact_id == EPOCH
    assert context.account_revision == value.row.revision
    assert context.head_fact_id == value.facts[-1].id
    assert context.head_state_hash == value.row.state_hash
    assert context.observed_at == batch.observed_at
    assert upcoming.created_at in batch.observed_at
    assert upcoming.decision_close not in batch.observed_at
    assert upcoming.next_check_at not in batch.observed_at
    assert all(at <= NOW for at in batch.observed_at)
    session.add.assert_not_called()
    session.flush.assert_not_called()
    session.commit.assert_not_called()


def test_multiple_real_diagnostics_share_one_verified_reconstruction(monkeypatch):
    value = fixture()
    checked_at = NOW + timedelta(days=1)
    current = next_window(value, status="waiting_input")
    current.last_checked_at = checked_at - timedelta(minutes=10)
    current.next_check_at = checked_at + timedelta(minutes=5)
    current.reason_code = "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    future = next_window(value, index=2)
    value.windows.extend([current, future])
    session = FakeSession(value)
    mocked = reconstruct(monkeypatch, value)
    batch = load(
        session,
        [item(value, checked_at=checked_at), item(value, current, checked_at=checked_at)],
        checked_at=checked_at,
    )
    mocked.assert_called_once_with(session, value.row, verify_cache=True)
    by_reason = {entry.reason_code: entry for entry in batch.items}
    assert set(by_reason) == {"CURRENT_WINDOW_OVERDUE", "CURRENT_WINDOW_WAITING"}
    assert by_reason["CURRENT_WINDOW_OVERDUE"].state == "active"
    assert by_reason["CURRENT_WINDOW_WAITING"].state == "waiting"
    assert all(entry.evidence.frontier.window_id == future.id for entry in batch.items)
    assert current.last_checked_at in batch.observed_at
    assert future.window_start not in batch.observed_at


def test_real_pure_projection_consumes_fully_validated_context_without_masking_current_active(
    monkeypatch,
):
    value = fixture()
    value.windows.append(next_window(value))
    reconstruct(monkeypatch, value)
    result = load(FakeSession(value))
    assert len(result.items) == 1 and result.items[0].state == "waiting"
    assert result.items[0].reason_code == "CURRENT_WINDOW_WAITING"
    assert result.items[0].evidence.frontier.window_id == value.windows[1].id
    assert result.items[0].evidence.successor.window_id == value.windows[1].id
    assert result.items[0].historical_missed is False
    assert len(result.context_digest) == 64


def test_normalizes_only_detached_clocks_without_dirtying_loaded_orm_values(capture, monkeypatch):
    value = fixture()
    offset = timezone(timedelta(hours=8))
    for target in [value.row, value.release, *value.facts, *value.windows]:
        for name, at in vars(target).items():
            if isinstance(at, datetime):
                setattr(target, name, at.astimezone(offset))
    before = deepcopy(value)
    reconstruct(monkeypatch, value)
    load(FakeSession(value))
    assert vars(value.row) == vars(before.row)
    assert [vars(row) for row in value.windows] == [vars(row) for row in before.windows]
    context = capture[0][3][ACCOUNT]
    assert all(at.tzinfo is UTC for at in context.observed_at)
    assert context.windows[0].reference.created_at.tzinfo is UTC
    assert value.windows[0].created_at.tzinfo is offset


@pytest.mark.parametrize("field", ["message", "source_status", "decision_window"])
def test_public_candidates_must_exactly_match_the_validated_window(capture, monkeypatch, field):
    value = fixture()
    reconstruct(monkeypatch, value)
    notice = item(value)
    if field == "message":
        notice = notice.model_copy(update={"message": PRIVATE})
    elif field == "source_status":
        notice = notice.model_copy(update={"source_status": "blocked"})
    else:
        notice = notice.model_copy(
            update={
                "decision_window": notice.decision_window.model_copy(update={"window_id": "f" * 64})
            }
        )
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value), [notice])
    assert not capture


def test_even_resealed_calendar_and_times_cannot_skip_the_first_close_after_creation(
    capture, monkeypatch
):
    value = fixture()
    original = item(value)
    skipped = next_window(value)
    skipped.created_at = value.windows[0].created_at
    value.windows.append(skipped)
    reconstruct(monkeypatch, value)
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value), [original])
    assert not capture


@pytest.mark.parametrize(
    "field,bad",
    [
        ("calendar_hash", "f" * 64),
        ("calendar", {}),
        ("id", "f" * 64),
        ("resume_fact_id", "f" * 64),
        ("release_id", ACCOUNT),
        ("account_id", RELEASE),
        ("created_at", NOW + timedelta(microseconds=1)),
        ("last_checked_at", NOW + timedelta(microseconds=1)),
        ("next_check_at", None),
        ("next_check_at", BASE + timedelta(days=3)),
        ("opens_at", BASE + timedelta(days=3)),
        ("status", "coverage_missing"),
        ("successor_reason_code", "UNKNOWN"),
        ("order_id", "f" * 64),
    ],
)
def test_invalid_or_missing_window_source_never_returns_partial_attention(
    capture, monkeypatch, field, bad
):
    value = fixture()
    original = item(value)
    setattr(value.windows[0], field, bad)
    reconstruct(monkeypatch, value)
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value), [original])
    assert not capture


def test_valid_calendar_hash_cannot_replace_the_original_resume_calendar(capture, monkeypatch):
    value = fixture()
    original = item(value)
    value.windows[0].calendar["available_at"] = replay.encode(BASE - timedelta(days=3))
    value.windows[0].calendar_hash = replay.digest(value.windows[0].calendar)
    reconstruct(monkeypatch, value)
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value), [original])


@pytest.mark.parametrize(
    "field,bad",
    [
        ("role", "benchmark"),
        ("data_mode", "real"),
        ("instrument_id", "XSHG:510300"),
        ("revision", True),
        ("revision", 9007199254740992),
        ("state_hash", "f" * 64),
        ("created_at", NOW + timedelta(microseconds=1)),
    ],
)
def test_account_identity_scope_head_and_clock_fail_closed(capture, monkeypatch, field, bad):
    value = fixture()
    original = item(value)
    setattr(value.row, field, bad)
    reconstruct(monkeypatch, value)
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value), [original])
    assert not capture


@pytest.mark.parametrize("change", ["missing", "duplicate", "foreign"])
def test_account_query_must_return_exactly_the_affected_set(capture, monkeypatch, change):
    value = fixture()
    session = FakeSession(value)
    original = item(value)
    reconstruct(monkeypatch, value)
    if change == "missing":
        session.rows = []
    elif change == "duplicate":
        session.rows *= 2
    else:
        extra = deepcopy(value.row)
        extra.id = RELEASE
        session.rows.append(extra)
    with pytest.raises(alerts.AlertsInvalid):
        load(session, [original])


@pytest.mark.parametrize(
    "change", ["empty", "sequence", "foreign", "future", "head_hash", "no_resume", "control"]
)
def test_reconstructed_fact_head_and_latest_control_require_valid_actual_references(
    capture, monkeypatch, change
):
    value = fixture()
    original = item(value)
    if change == "empty":
        value.facts = []
    elif change == "sequence":
        value.facts[-1].sequence = 3
    elif change == "foreign":
        value.facts[-1].account_id = RELEASE
    elif change == "future":
        value.facts[-1].processed_at = NOW + timedelta(microseconds=1)
    elif change == "head_hash":
        value.facts[-1].result_hash = "f" * 64
    elif change == "no_resume":
        value.facts[-1].operation = "state"
        value.facts[-1].payload = {"state": "running"}
    else:
        value.account.desired_state = "paused"
    reconstruct(monkeypatch, value)
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value), [original])


def test_invalid_normal_window_omitted_by_original_alerts_is_not_a_successor_witness(
    capture, monkeypatch
):
    value = fixture()
    original = item(value)
    future = next_window(value)
    future.next_check_at += timedelta(seconds=1)
    value.windows.append(future)
    reconstruct(monkeypatch, value)
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value), [original])


def test_duplicate_windows_rejected_even_when_only_one_has_public_diagnostic(capture, monkeypatch):
    value = fixture()
    value.windows.append(deepcopy(value.windows[0]))
    reconstruct(monkeypatch, value)
    with pytest.raises(alerts.AlertsInvalid):
        load(FakeSession(value))


def test_running_epoch_cannot_be_missing_or_have_only_superseded_frontier(capture, monkeypatch):
    value = fixture()
    original = item(value)
    value.facts.append(
        SimpleNamespace(
            id="f" * 64,
            account_id=ACCOUNT,
            sequence=3,
            operation="resume",
            payload=deepcopy(value.facts[-1].payload),
            processed_at=BASE + timedelta(minutes=5),
            result_hash=value.row.state_hash,
        )
    )
    value.row.revision = 3
    reconstruct(monkeypatch, value)
    for has_window in (False, True):
        if has_window:
            future = deepcopy(value.windows[0])
            future.resume_fact_id = "f" * 64
            future.created_at = BASE + timedelta(minutes=5)
            future.status, future.reason_code = "superseded", "ACCOUNT_INACTIVE"
            future.last_checked_at = BASE + timedelta(minutes=10)
            future.next_check_at = None
            rehash(future)
            value.windows.append(future)
        with pytest.raises(alerts.AlertsInvalid):
            load(FakeSession(value), [original])


@pytest.mark.parametrize(
    "desired,archived", [("paused", False), ("stopped", False), ("running", True)]
)
def test_inactive_context_allows_valid_early_superseded_frontier_without_making_it_a_successor(
    capture, monkeypatch, desired, archived
):
    value = fixture()
    original = item(value)
    future = next_window(value, status="superseded")
    future.last_checked_at = future.created_at + timedelta(minutes=1)
    future.reason_code = "ACCOUNT_INACTIVE"
    value.windows.append(future)
    value.account.desired_state = desired
    value.row.archived = archived
    operation = "archive" if archived else "state"
    value.facts.append(
        SimpleNamespace(
            id="f" * 64,
            account_id=ACCOUNT,
            sequence=3,
            operation=operation,
            payload={"archived": archived} if archived else {"state": desired},
            processed_at=NOW - timedelta(minutes=2),
            result_hash=value.row.state_hash,
        )
    )
    value.row.revision = 3
    reconstruct(monkeypatch, value)
    load(FakeSession(value), [original])
    context = capture[0][3][ACCOUNT]
    assert context.desired_state == desired and context.archived is archived
    assert context.windows[-1].reference.status == "superseded"
    assert context.windows[-1].successor_missing is False


@pytest.mark.parametrize("changed", ["normal_window", "head", "control"])
def test_context_fingerprint_changes_even_when_original_alert_bytes_do_not(
    capture, monkeypatch, changed
):
    value = fixture()
    upcoming = next_window(value)
    value.windows.append(upcoming)
    original = item(value)
    reconstruct(monkeypatch, value)
    load(FakeSession(value), [original])
    first = capture[-1][3][ACCOUNT].context_fingerprint
    if changed == "normal_window":
        upcoming.created_at += timedelta(microseconds=1)
    elif changed == "head":
        value.facts.append(
            SimpleNamespace(
                id="f" * 64,
                account_id=ACCOUNT,
                sequence=3,
                operation="audit",
                payload={},
                processed_at=NOW - timedelta(minutes=1),
                result_hash=value.row.state_hash,
            )
        )
        value.row.revision = 3
    else:
        value.facts.append(
            SimpleNamespace(
                id="f" * 64,
                account_id=ACCOUNT,
                sequence=3,
                operation="state",
                payload={"state": "paused"},
                processed_at=NOW - timedelta(minutes=1),
                result_hash=value.row.state_hash,
            )
        )
        value.row.revision = 3
        value.account.desired_state = "paused"
    load(FakeSession(value), [original])
    second = capture[-1][3][ACCOUNT].context_fingerprint
    assert first != second and item(value) == original


@pytest.mark.parametrize(
    "scope,at",
    [
        ("REAL", NOW),
        ("fixture", NOW.replace(tzinfo=None)),
        ("fixture", NOW.astimezone(timezone(timedelta(hours=8)))),
    ],
)
def test_bad_request_scope_or_clock_rejected_before_reads(capture, scope, at):
    session = FakeSession()
    with pytest.raises(alerts.AlertsInvalid):
        load(session, [], scope=scope, checked_at=at)
    assert not session.scalar_calls and not session.statements and not capture


def test_real_scope_rejects_a_fixture_decision_candidate_not_zero(capture):
    session = FakeSession()
    with pytest.raises(alerts.AlertsInvalid):
        load(session, [item(session.value)], scope="real")
    assert len(session.statements) == 1 and not capture


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_same_scope_attention_replays_original_windows_without_fresh_sources(mode, monkeypatch):
    value = fixture(mode)
    session = FakeSession(value)
    mocked = reconstruct(monkeypatch, value)
    batch = load(session, [item(value)], scope=mode)
    mocked.assert_called_once_with(session, value.row, verify_cache=True)
    assert len(batch.items) == 1
    assert batch.items[0].alert_id == item(value).id
    assert len(session.statements) == 3
    session.flush.assert_not_called()
    session.commit.assert_not_called()


def test_private_reconstruction_failure_is_static_and_never_partial_success(capture, monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(accounts, "_reconstruct", Mock(side_effect=ValueError(PRIVATE)))
    with pytest.raises(alerts.AlertsInvalid) as error:
        load(session)
    assert PRIVATE not in str(error.value) and str(error.value) == "ALERTS_SOURCE_INVALID"
    assert not capture
