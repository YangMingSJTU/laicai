"""Pure append/read simulations; never PostgreSQL, processes, files or source IO."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from test_fund_cash_recovery_contract import GUARD, NOW, REQUEST
from test_fund_cash_source_contract import changed_clock
from test_fund_cash_source_storage import ReadSession, rows
from test_sse_fund_cash_collection import bundle

from laicai.market import fund_cash_recovery_contract as contract
from laicai.market import fund_cash_recovery_store as store
from laicai.market.fund_cash_recovery_models import FundCashRecoveryEvent as Event
from laicai.market.fund_cash_refresh_contract import RefreshRecord
from laicai.market.fund_cash_source_contract import assemble
from laicai.market.fund_cash_source_models import FundCashSourceReceipt as Receipt

AT = NOW - timedelta(hours=1)
DATABASE = "laicai_test_source_storage"
OID = 4123


class Session(ReadSession):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.events = []
        self.inserts = []
        self.actual_oid = OID

    def scalars(self, statement):
        self._read("scalars", str(statement))
        assert statement.column_descriptions[0]["entity"] is Event
        assert "ORDER BY fund_cash_recovery_events.ordinal" in str(statement)
        assert "MAX(" not in str(statement).upper()
        return SimpleNamespace(all=lambda: sorted(self.events, key=lambda row: row.ordinal))

    def scalar(self, statement):
        if hasattr(statement, "column_descriptions"):
            entity = statement.column_descriptions[0]["entity"]
            params = statement.compile().params
            if entity is Receipt and "recorded_at_1" in params:
                self._read("scalar", str(statement))
                return max(
                    (
                        row
                        for row in self.receipts.values()
                        if row.recorded_at <= params["recorded_at_1"]
                    ),
                    key=lambda row: row.ordinal,
                    default=None,
                )
        return super().scalar(statement)

    def execute(self, statement):
        self._read("execute", str(statement))
        if str(statement).startswith("SELECT current_database(), oid"):
            return SimpleNamespace(one=lambda: (self.database, self.actual_oid))
        assert statement.table.name == Event.__tablename__
        params = deepcopy(statement.compile().params)
        self.inserts.append(params)
        self.events.append(Event(**params))


def pending(at=AT):
    return RefreshRecord(
        at, None, None, None, 0, "in_progress", "FUND_CASH_REFRESH_IN_PROGRESS", None, None
    )


def started(at=AT, *, attempt_id="a" * 32, head=None):
    guard = {**GUARD, "attempt_id": attempt_id, "file_id": attempt_id}
    return contract.build_started(
        pending(at),
        attempt_id=attempt_id,
        database_name=DATABASE,
        database_oid=OID,
        source_head=head,
        guard=guard,
    )


def context(first, *, now=NOW):
    return dict(
        database_name=DATABASE,
        database_oid=OID,
        source_head=first.source_head,
        guard=first.guard,
        guard_confirmed_exclusive=True,
        now=now,
    )


def rearm(first, *, request_id=REQUEST, now=NOW):
    args = context(first, now=now)
    value = pending(datetime.fromisoformat(first.attempt_at))
    view = contract.preview(value, first, **args)
    return contract.apply(view.token, value, first, request_id=request_id, **args)


def append_first(session):
    first = started()
    state = store.append_started(session, started=first, expected_head_id=None, now=AT)
    return first, state


def append_permit(session):
    first, state = append_first(session)
    permit = rearm(first)
    state = store.append_rearm(session, rearm=permit, expected_head_id=state.head_id, now=NOW)
    return first, permit, state


def reseal(session):
    """A malicious fixture can rehash bytes; association checks must still reject."""
    previous = None
    for row in session.events:
        row.previous_id = previous
        row.event_digest = contract.event_digest(row.payload)
        row.id = store._chain_digest(
            instrument_id=row.instrument_id,
            ordinal=row.ordinal,
            previous_id=previous,
            event_digest=row.event_digest,
            recorded_at=row.recorded_at,
        )
        previous = row.id


def test_empty_read_is_select_only_and_scoped():
    session = Session()
    assert store.load_state(session, now=NOW) == store.RecoveryState()
    assert session.inserts == []
    assert not any("FOR UPDATE" in value for _, value in session.reads if type(value) is str)


def test_started_append_reloads_full_chain_and_keeps_exact_immutable_payload():
    session = Session()
    first, state = append_first(session)
    assert state.started == first and state.rearm is state.consumed is None
    assert state.ordinal == 1 and state.head_id == state.head_digest == session.events[0].id
    assert session.events[0].payload == first.model_dump(mode="json")
    assert session.events[0].previous_id is None
    assert len(session.inserts) == 1
    assert sum(kind == "scalars" for kind, _ in session.reads) == 2
    assert store.load_state(session, now=NOW) == state


def test_database_timezone_projection_preserves_the_same_recorded_instant_and_chain():
    session = Session()
    _, state = append_first(session)
    session.events[0].recorded_at = AT.astimezone(timezone(timedelta(hours=8)))
    assert store.load_state(session, now=NOW) == state


def test_normal_next_due_can_append_started_without_a_consumed_event():
    session = Session()
    first, previous = append_first(session)
    second = started(NOW, attempt_id="c" * 32)
    state = store.append_started(
        session, started=second, expected_head_id=previous.head_id, now=NOW
    )
    assert state.started == second and state.ordinal == 2
    assert [row.kind for row in session.events] == ["started", "started"]
    assert session.events[1].previous_id == previous.head_id
    assert first == contract.Started.model_validate(session.events[0].payload)


def test_permit_is_queryable_by_its_original_request_without_new_writes():
    session = Session()
    _, permit, state = append_permit(session)
    before = deepcopy(session.inserts)
    assert state.rearm == permit
    assert store.find_request(session, request_id=REQUEST, now=NOW) == permit
    assert store.find_request(session, request_id="0" * 32, now=NOW) is None
    assert session.inserts == before


def test_consumption_appends_exact_pair_and_original_request_survives_later_attempts():
    session = Session()
    _, permit, state = append_permit(session)
    due = datetime.fromisoformat(permit.next_attempt_at)
    replacement = started(due, attempt_id="c" * 32)
    current = store.append_consumed(
        session, new_started=replacement, expected_head_id=state.head_id, now=due
    )
    assert current.started == replacement and current.ordinal == 4
    assert current.rearm is current.consumed is None
    assert [row.kind for row in session.events] == ["started", "rearmed", "consumed", "started"]
    result = store.find_request_state(session, request_id=REQUEST, now=due)
    assert result.rearm == permit and result.new_started == replacement
    assert result.consumed.new_started_digest == contract.event_digest(replacement)
    assert store.find_request(session, request_id=REQUEST, now=due) == permit
    later = due + timedelta(days=1)
    store.append_started(
        session,
        started=started(later, attempt_id="d" * 32),
        expected_head_id=current.head_id,
        now=later,
    )
    assert store.find_request_state(session, request_id=REQUEST, now=later) == result


@pytest.mark.parametrize("operation", ["started", "rearm", "consumed"])
def test_stale_or_wrong_head_is_rejected_before_any_insert(operation):
    session = Session()
    first, permit, state = append_permit(session)
    before = deepcopy(session.inserts)
    due = datetime.fromisoformat(permit.next_attempt_at)
    with pytest.raises(contract.RecoveryRejected):
        if operation == "started":
            store.append_started(session, started=started(NOW), expected_head_id=None, now=NOW)
        elif operation == "rearm":
            store.append_rearm(session, rearm=permit, expected_head_id="0" * 64, now=NOW)
        else:
            store.append_consumed(
                session,
                new_started=started(due, attempt_id="c" * 32),
                expected_head_id="0" * 64,
                now=due,
            )
    assert session.inserts == before
    assert state.started == first


def test_rearm_cannot_be_bypassed_by_normal_started_and_cannot_be_duplicated():
    session = Session()
    first, permit, state = append_permit(session)
    before = deepcopy(session.inserts)
    for operation in (
        lambda: store.append_started(
            session, started=started(NOW), expected_head_id=state.head_id, now=NOW
        ),
        lambda: store.append_rearm(session, rearm=permit, expected_head_id=state.head_id, now=NOW),
    ):
        with pytest.raises(contract.RecoveryRejected):
            operation()
    assert session.inserts == before and state.started == first


def test_early_or_repeated_consumption_never_inserts():
    session = Session()
    _, permit, state = append_permit(session)
    due = datetime.fromisoformat(permit.next_attempt_at)
    early = due - timedelta(microseconds=1)
    before = deepcopy(session.inserts)
    with pytest.raises(contract.RecoveryRejected):
        store.append_consumed(
            session,
            new_started=started(early, attempt_id="c" * 32),
            expected_head_id=state.head_id,
            now=early,
        )
    assert session.inserts == before
    current = store.append_consumed(
        session,
        new_started=started(due, attempt_id="c" * 32),
        expected_head_id=state.head_id,
        now=due,
    )
    before = deepcopy(session.inserts)
    with pytest.raises(contract.RecoveryRejected):
        store.append_consumed(
            session,
            new_started=started(due + timedelta(seconds=1), attempt_id="d" * 32),
            expected_head_id=current.head_id,
            now=due + timedelta(seconds=1),
        )
    assert session.inserts == before


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "0" * 64),
        ("ordinal", True),
        ("ordinal", 0),
        ("ordinal", 2),
        ("instrument_id", "XSHG:600519"),
        ("previous_id", "0" * 64),
        ("kind", "rearmed"),
        ("attempt_id", "0" * 32),
        ("request_id", "0" * 32),
        ("event_digest", "0" * 64),
        ("recorded_at", AT - timedelta(microseconds=1)),
        ("recorded_at", datetime(2026, 10, 23)),
    ],
)
def test_corrupt_newest_metadata_never_falls_back(field, value):
    session = Session()
    append_first(session)
    setattr(session.events[-1], field, value)
    with pytest.raises(contract.RecoveryRejected):
        store.load_state(session, now=NOW)


def test_full_prefix_is_admitted_even_when_latest_event_and_digest_are_valid():
    session = Session()
    _, _, state = append_permit(session)
    session.events[0].payload["guard"]["private"] = "forbidden"
    with pytest.raises(contract.RecoveryRejected):
        store.load_state(session, now=NOW)
    assert session.events[-1].id == state.head_id


def test_missing_ordinal_reordered_clock_and_half_consumption_are_rejected():
    session = Session()
    _, permit, state = append_permit(session)
    due = datetime.fromisoformat(permit.next_attempt_at)
    store.append_consumed(
        session,
        new_started=started(due, attempt_id="c" * 32),
        expected_head_id=state.head_id,
        now=due,
    )
    complete = session.events[:]
    for invalid in (complete[1:], complete[:-1], [complete[0], *complete[2:]]):
        session.events = invalid
        with pytest.raises(contract.RecoveryRejected):
            store.load_state(session, now=due)


@pytest.mark.parametrize(
    "field,value",
    [
        ("started_digest", "0" * 64),
        ("guard_proof_digest", "0" * 64),
        ("original_pending_digest", "0" * 64),
        ("attempt_id", "0" * 32),
    ],
)
def test_rehashed_permit_with_wrong_association_is_rejected(field, value):
    session = Session()
    append_permit(session)
    session.events[-1].payload[field] = value
    if field == "attempt_id":
        session.events[-1].attempt_id = value
    reseal(session)
    with pytest.raises(contract.RecoveryRejected):
        store.load_state(session, now=NOW)


def test_actual_database_oid_and_configured_name_are_required_on_every_read():
    session = Session()
    append_first(session)
    session.actual_oid += 1
    with pytest.raises(contract.RecoveryRejected):
        store.load_state(session, now=NOW)
    session.actual_oid = OID
    session.database = "another_database"
    with pytest.raises(contract.RecoveryRejected):
        store.load_state(session, now=NOW)


def test_actual_source_head_is_independent_from_old_schedule_and_exactly_revalidated():
    batch = assemble(bundle())
    snapshot, receipt = rows(batch)
    session = Session(snapshot, (receipt,))
    head = dict(snapshot_id=snapshot.id, receipt_id=receipt.id, ordinal=receipt.ordinal)
    first = started(head=head)
    state = store.append_started(session, started=first, expected_head_id=None, now=AT)
    assert state.started.source_head == contract.SourceHead.model_validate(head)
    session.events[0].payload["source_head"]["ordinal"] += 1
    reseal(session)
    with pytest.raises(contract.RecoveryRejected):
        store.load_state(session, now=NOW)


def test_source_absence_cannot_hide_an_already_registered_source():
    batch = assemble(bundle())
    snapshot, receipt = rows(batch)
    session = Session(snapshot, (receipt,))
    with pytest.raises(contract.RecoveryRejected):
        store.append_started(session, started=started(), expected_head_id=None, now=AT)
    assert session.inserts == []


def test_later_standalone_source_keeps_history_valid_but_closes_old_recovery_permission():
    batch = assemble(bundle())
    snapshot, receipt = rows(batch)
    session = Session(snapshot, (receipt,))
    head = dict(snapshot_id=snapshot.id, receipt_id=receipt.id, ordinal=receipt.ordinal)
    first = started(head=head)
    state = store.append_started(session, started=first, expected_head_id=None, now=AT)
    fresh = assemble(changed_clock(batch.bundle, 10830))
    _, later = rows(fresh, ordinal=2, recorded=AT + timedelta(seconds=31))
    session.receipts[later.id] = later
    assert store.load_state(session, now=NOW) == state
    before = deepcopy(session.inserts)
    with pytest.raises(contract.RecoveryRejected):
        store.append_rearm(session, rearm=rearm(first), expected_head_id=state.head_id, now=NOW)
    assert session.inserts == before
    latest_head = dict(snapshot_id=snapshot.id, receipt_id=later.id, ordinal=2)
    following = started(NOW, attempt_id="c" * 32, head=latest_head)
    assert (
        store.append_started(
            session, started=following, expected_head_id=state.head_id, now=NOW
        ).started
        == following
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_id", "0" * 32),
        ("attempt_id", "0" * 32),
        ("rearm_digest", "0" * 64),
        ("new_attempt_id", "0" * 32),
        ("new_started_digest", "0" * 64),
    ],
)
def test_rehashed_consumed_must_match_both_original_permit_and_following_started(field, value):
    session = Session()
    _, permit, state = append_permit(session)
    due = datetime.fromisoformat(permit.next_attempt_at)
    store.append_consumed(
        session,
        new_started=started(due, attempt_id="c" * 32),
        expected_head_id=state.head_id,
        now=due,
    )
    consumed = session.events[2]
    consumed.payload[field] = value
    if field in {"request_id", "attempt_id"}:
        setattr(consumed, field, value)
    reseal(session)
    with pytest.raises(contract.RecoveryRejected):
        store.load_state(session, now=due)


@pytest.mark.parametrize("request_id", [True, "a" * 31, "a" * 32 + "\n", "A" * 32])
def test_bad_request_id_rejects_before_any_database_read(request_id):
    session = Session()
    with pytest.raises(contract.RecoveryRejected):
        store.find_request(session, request_id=request_id, now=NOW)
    assert session.reads == []


def test_bad_instrument_or_clock_rejects_before_any_database_read():
    for args in (dict(instrument_id="XSHG:600519"), dict(now=NOW.replace(tzinfo=None))):
        session = Session()
        with pytest.raises(contract.RecoveryRejected):
            store.load_state(session, **{"now": NOW, **args})
        assert session.reads == []


def test_duplicate_attempt_is_rejected_even_after_ordinary_schedule_progress():
    session = Session()
    first, state = append_first(session)
    duplicate = contract.build_started(
        replace(pending(), attempt=NOW),
        attempt_id=first.attempt_id,
        database_name=DATABASE,
        database_oid=OID,
        source_head=None,
        guard=first.guard,
    )
    with pytest.raises(contract.RecoveryRejected):
        store.append_started(session, started=duplicate, expected_head_id=state.head_id, now=NOW)


def test_insert_that_does_not_reappear_in_the_full_readback_cannot_claim_success():
    class MissingInsertSession(Session):
        def execute(self, statement):
            result = super().execute(statement)
            if not str(statement).startswith("SELECT"):
                self.events.pop()
            return result

    session = MissingInsertSession()
    with pytest.raises(contract.RecoveryRejected):
        append_first(session)
