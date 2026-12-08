"""Detached real replay plus SQL-spy tests; no database, process or source IO."""

import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace as Row

import pytest
from sqlalchemy.engine import make_url
from test_confirmation_source_results_fixtures import (
    _command,
    _fact,
    _response,
    fixture_benchmark,
    fixture_case,
)

from laicai.execution import accounts, corporate_service, evidence, replay
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.corporate_models import SimulationActionEvidence
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationFact,
    SimulationOpenEvidence,
)
from laicai.market.models import Instrument
from laicai.platform import confirmation_source_results as results
from laicai.platform.confirmation_source_contract import ConfirmationSourceEvent
from laicai.research.strategies.models import StrategyRelease


@pytest.fixture(autouse=True)
def forbid_live_state_locks_writers_and_source_adapters(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("financial writer, account lock or source adapter forbidden")

    for module, names in (
        (
            accounts,
            (
                "_row",
                "_reconstruct",
                "read_account",
                "rebuild_projection",
                "confirm_order",
                "_append",
                "_command",
            ),
        ),
        (corporate_service, ("refresh", "guard_order", "_store")),
        (evidence, ("latest_evidence", "register_evidence")),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)


class Session:
    """Execute only the verifier's explicit SELECT shapes against detached rows."""

    def __init__(self, fixture):
        self.fixture, self.reads, self.depth = fixture, [], 0
        self.rows = {
            (SimulationAccount, fixture.row.id): fixture.row,
            (StrategyRelease, fixture.release.id): fixture.release,
            **{(SimulationFact, row.id): row for row in fixture.facts},
            **{(SimulationCommand, row.key): row for row in fixture.commands},
            **{(SimulationOpenEvidence, row.id): row for row in fixture.openings},
        }
        self.database = "laicai_test_confirmation_proof"
        self.failure = None
        if hasattr(fixture, "owner"):
            self.rows[SimulationAccount, fixture.owner.id] = fixture.owner
            self.rows[SimulationBenchmarkPair, fixture.pair.id] = fixture.pair

    @property
    @contextmanager
    def no_autoflush(self):
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1

    def _read(self, statement):
        assert self.depth > 0
        sql = str(statement)
        assert sql.lstrip().upper().startswith("SELECT ")
        assert not any(
            word in sql.upper()
            for word in ("FOR UPDATE", "ADVISORY", "INSERT ", "UPDATE ", "DELETE ")
        )
        assert not any(name in sql for name in ("confirmation_runs", "confirmation_attempts"))
        self.reads.append((sql, statement.compile().params))
        if self.failure:
            raise self.failure

    def get_bind(self):
        assert self.depth > 0
        return Row(
            engine=Row(
                url=make_url("postgresql+psycopg://laicai:unused@127.0.0.1/" + self.database)
            )
        )

    def scalar(self, statement):
        self._read(statement)
        assert str(statement) == "SELECT current_database()"
        return self.database

    def get(self, model, identifier):
        assert self.depth > 0
        if model is Instrument:
            assert any(
                kind is SimulationAccount and row.instrument_id == identifier
                for (kind, _), row in self.rows.items()
            )
            return Row(id=identifier, verification_status="fixture", venue="TEST", currency="CNY")
        assert model in {
            SimulationCommand,
            SimulationFact,
            SimulationOpenEvidence,
            SimulationBenchmarkPair,
            SimulationActionEvidence,
            StrategyRelease,
        }
        self.reads.append(("get:" + model.__tablename__, identifier))
        if self.failure:
            raise self.failure
        return self.rows.get((model, identifier))

    def execute(self, statement):
        self._read(statement)
        assert statement.column_descriptions[0]["entity"] is SimulationAccount
        assert set(statement.selected_columns.keys()) == set(results._ACCOUNT_FIELDS)
        identifier = statement.compile().params["id_1"]
        row = self.rows.get((SimulationAccount, identifier))
        value = (
            None if row is None else {name: getattr(row, name) for name in results._ACCOUNT_FIELDS}
        )
        return Row(mappings=lambda: Row(one_or_none=lambda: value))

    def scalars(self, statement):
        self._read(statement)
        model = statement.column_descriptions[0]["entity"]
        parameters = statement.compile().params
        values = [row for (kind, _), row in self.rows.items() if kind is model]
        for name, value in parameters.items():
            if name.startswith("param_"):
                continue
            field = name.rsplit("_", 1)[0]
            if field == "sequence":
                values = [row for row in values if row.sequence <= value]
            elif field == "key" and isinstance(value, (set, list, tuple)):
                values = [row for row in values if row.key in value]
            else:
                values = [row for row in values if getattr(row, field) == value]
        if model is SimulationFact:
            values.sort(key=lambda row: row.sequence)
        limit = next(
            (value for key, value in parameters.items() if key.startswith("param_")), len(values)
        )
        return values[:limit]

    def flush(self, *_args):
        pytest.fail("proof must never flush")

    def add(self, *_args):
        pytest.fail("proof must never write")


def prove(fixture, *, session=None, events=None, fault=None):
    return results.prove_confirmation_result(
        session or Session(fixture),
        fixture.events if events is None else events,
        fault=fault,
        checked_at=fixture.checked_at,
    )


def fault_reference(number, occurred_at):
    return {
        "origin": "sample" if number is None else "source",
        "source_event_id": None if number is None else 1,
        "platform_event_id": "a" * 64 if number is None else None,
        "status": "sampled_notice" if number is None else "failed",
        "reason_code": None,
        "attempt": number,
        "occurred_at": occurred_at,
    }


@pytest.mark.parametrize("outcome", ["new", "zero", "existing"])
def test_real_replay_proves_new_zero_fill_and_existing_terminal_without_mutating_rows(outcome):
    fixture = fixture_case(outcome)
    session = Session(fixture)
    before = deepcopy(vars(fixture.row))
    result = prove(fixture, session=session)
    assert result.status == "verified", result
    assert result.reason == "VERIFIED"
    assert result.outcome == ("existing_terminal" if outcome == "existing" else "new_confirmation")
    assert result.response_revision == 2
    assert result.response_state_hash == replay.account_hash(fixture.current)
    assert (result.confirmation_reference is None) == (outcome == "existing")
    assert result.confirmation_reference not in {fact.id for fact in fixture.facts}
    assert result.command_key == f"confirm:{fixture.run_id}:2"
    assert vars(fixture.row) == before
    assert session.depth == 0
    assert session.reads
    public = result.model_dump_json()
    for private in (fixture.row.id, fixture.submit_fact.id, "account_id", 'response"', "payload"):
        assert private not in public
    if outcome == "zero":
        assert fixture.current.orders[0].filled_quantity == 0
        assert fixture.current.orders[0].status == "cancelled"


def test_no_fact_for_repeated_pending_does_not_prove_success():
    result = prove(fixture_case("pending"))
    assert result.reason == "INCOMPLETE_RESULT"
    assert result.status == "unverified"
    assert all(
        value is None
        for key, value in result.model_dump().items()
        if key
        in {
            "outcome",
            "command_key",
            "response_revision",
            "response_state_hash",
            "prefix_fingerprint",
            "confirmation_reference",
        }
    )


def test_success_pair_may_arrive_attempt_first_or_run_first():
    fixture = fixture_case()
    first = prove(fixture)
    events = deepcopy(fixture.events[::-1])
    for index, event in enumerate(events, 3):
        event["id"] = index
    second = prove(fixture, events=events)
    assert first.status == second.status == "verified"
    assert first.prefix_fingerprint == second.prefix_fingerprint
    assert (second.run_source_event_id, second.attempt_source_event_id) == (4, 3)


@pytest.mark.parametrize("side", [0, 1])
def test_one_successful_source_row_is_not_a_result(side):
    fixture = fixture_case()
    session = Session(fixture)
    result = prove(fixture, session=session, events=[fixture.events[side]])
    assert result.reason == "ATTEMPT_UNCONFIRMED"
    assert session.reads == []


@pytest.mark.parametrize("number", [None, 1])
def test_sampled_notice_or_captured_fault_uses_time_and_known_attempt_boundary(number):
    fixture = fixture_case()
    result = prove(fixture, fault=fault_reference(number, fixture.source_times.due_at))
    assert result.status == "verified"


@pytest.mark.parametrize(
    "change",
    [
        "same-attempt",
        "later-queue",
        "finished",
        "missing-start",
        "evidence",
        "reason",
        "run-waiting",
        "context",
    ],
)
def test_unpaired_or_non_subsequent_capture_never_reads_financial_state(change):
    fixture = fixture_case()
    events, fault = deepcopy(fixture.events), None
    if change == "same-attempt":
        fault = fault_reference(2, fixture.source_times.due_at)
    elif change == "later-queue":
        fault = fault_reference(None, fixture.source_times.started_at)
    elif change == "finished":
        events[0]["after"]["updated_at"] += timedelta(microseconds=1)
    elif change == "missing-start":
        events[1]["after"]["started_at"] = None
    elif change == "evidence":
        events[0]["after"]["last_evidence_id"] = "a" * 64
    elif change == "reason":
        events[1]["after"]["reason_code"] = "TASK_REASON_UNRECOGNIZED"
    elif change == "run-waiting":
        events[0]["after"]["status"] = "waiting_evidence"
    else:
        events[1]["context"]["order_id"] = "b" * 64
    session = Session(fixture)
    result = prove(fixture, session=session, events=events, fault=fault)
    assert result.status == "unverified"
    assert session.reads == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("key", "confirm:foreign:2"),
        ("account_id", "foreign"),
        ("operation", "submit"),
        ("request_hash", "a" * 64),
        ("created_at", None),
    ],
)
def test_exact_command_identity_and_request_are_required(field, value):
    fixture = fixture_case()
    setattr(fixture.command, field, value)
    result = prove(fixture)
    assert result.status == "unverified"
    assert result.command_key is result.response_revision is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("cash", "999"),
        ("state_hash", "a" * 64),
        ("id", "private-sentinel"),
        ("binding_hash", "a" * 64),
        ("revision", True),
        ("revision", 0),
        ("revision", results.MAX_FACTS + 1),
        ("processed_at", "2026-10-20T15:00:01Z"),
    ],
)
def test_full_response_not_only_its_state_hash_is_verified(field, value):
    fixture = fixture_case()
    fixture.command.response[field] = value
    result = prove(fixture)
    assert result.status == "unverified"
    assert "private-sentinel" not in result.model_dump_json()


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "payload_hash",
        "previous_hash",
        "result_hash",
        "event_id",
        "events",
        "sequence",
        "command_key",
    ],
)
def test_every_prefix_fact_hash_edge_event_and_command_is_required(field):
    fixture = fixture_case()
    fact = fixture.facts[0]
    setattr(fact, field, [] if field == "events" else 2 if field == "sequence" else "a" * 64)
    result = prove(fixture)
    assert result.status == "unverified"


@pytest.mark.parametrize(
    "model,which",
    [
        (SimulationCommand, "target"),
        (SimulationFact, "submit"),
        (SimulationCommand, "open"),
        (SimulationOpenEvidence, "opening"),
        (StrategyRelease, "release"),
    ],
)
def test_missing_immutable_reference_is_not_replaced_by_live_state(model, which):
    fixture = fixture_case()
    session = Session(fixture)
    identity = {
        "target": fixture.command.key,
        "submit": fixture.submit_fact.id,
        "open": fixture.commands[0].key,
        "opening": fixture.opening.id,
        "release": fixture.release.id,
    }[which]
    session.rows.pop((model, identity))
    assert prove(fixture, session=session).reason == "MISSING_REFERENCE"


def test_later_valid_facts_at_identical_timestamp_do_not_change_old_response_prefix():
    fixture = fixture_case("existing")
    before = prove(fixture)
    current, fact = _fact(
        fixture.current,
        "archive",
        {"archived": True},
        key="archive:later",
        at=fixture.command.created_at,
        sequence=3,
    )
    fact.recorded_at = fixture.checked_at + timedelta(days=1)
    fixture.facts.append(fact)
    fixture.commands.append(
        _command(
            "archive:later", "archive", {}, _response(fixture.row, current, 3, fact.processed_at)
        )
    )
    fixture.row.revision = 3
    fixture.row.state_hash = "not-used-current-cache"
    fixture.row.projection = {"untrusted_current_cache": True}
    after = prove(fixture)
    assert before == after


def test_fact_for_target_key_outside_response_prefix_cannot_be_mistaken_for_noop():
    fixture = fixture_case("existing")
    fake = deepcopy(fixture.facts[-1])
    fake.id, fake.command_key, fake.sequence = "a" * 64, fixture.command.key, 3
    fixture.facts.append(fake)
    assert prove(fixture).reason == "IDENTITY_MISMATCH"


@pytest.mark.parametrize("fact_index", [0, 1])
@pytest.mark.parametrize("capture_index", [0, 1])
def test_prefix_fact_must_exist_before_both_success_captures(fact_index, capture_index):
    fixture = fixture_case()
    earlier = fixture.source_times.captured_at
    fixture.events[capture_index]["captured_at"] = earlier
    fixture.events[1 - capture_index]["captured_at"] = earlier + timedelta(microseconds=2)
    fixture.facts[fact_index].recorded_at = earlier + timedelta(microseconds=1)
    assert fixture.facts[fact_index].recorded_at < fixture.checked_at
    assert prove(fixture).reason == "PREFIX_UNAVAILABLE"


@pytest.mark.parametrize("fact_index", [0, 1])
@pytest.mark.parametrize("invalid", ["future", "naive", "string", "none", "integer"])
def test_prefix_fact_recording_time_is_a_bounded_aware_datetime(fact_index, invalid):
    fixture = fixture_case()
    fixture.facts[fact_index].recorded_at = {
        "future": fixture.checked_at + timedelta(days=1),
        "naive": fixture.checked_at.replace(tzinfo=None),
        "string": fixture.checked_at.isoformat(),
        "none": None,
        "integer": 1,
    }[invalid]
    result = prove(fixture)
    assert result.reason == "PREFIX_UNAVAILABLE"
    assert result.outcome is None and result.command_key is None


@pytest.mark.parametrize("fact_index", [0, 1])
def test_recording_at_capture_boundary_or_before_processing_is_valid(fact_index):
    fixture = fixture_case()
    fixture.facts[fact_index].recorded_at = fixture.source_times.captured_at
    assert prove(fixture).status == "verified"
    fixture.facts[fact_index].recorded_at = fixture.facts[fact_index].processed_at - timedelta(
        seconds=1
    )
    assert prove(fixture).status == "verified"


def test_terminal_noop_hash_binds_but_does_not_use_supplied_evidence():
    fixture = fixture_case("existing")
    unused = "a" * 64
    fixture.events[0]["after"]["last_evidence_id"] = unused
    fixture.events[1]["after"]["evidence_id"] = unused
    fixture.command.request_hash = replay.digest(
        {
            "operation": "confirm",
            "request": {
                "account_id": fixture.row.id,
                "expected_revision": None,
                "test_scope": True,
                "order_id": fixture.order_id,
                "evidence_id": unused,
            },
        }
    )
    result = prove(fixture)
    assert result.status == "verified" and result.outcome == "existing_terminal"


def test_source_database_guard_and_failure_text_are_closed():
    fixture = fixture_case()
    session = Session(fixture)
    session.database = "laicai_local_20261020"
    assert prove(fixture, session=session).status == "unverified"
    session = Session(fixture)
    session.failure = RuntimeError("postgresql://private-sentinel/password?token=secret")
    result = prove(fixture, session=session)
    assert result.reason == "PREFIX_UNAVAILABLE"
    assert "private-sentinel" not in result.model_dump_json()


@pytest.mark.parametrize("raw", [[], None, {}, [None], [{"contract": "old"}]])
def test_invalid_source_documents_fail_closed_without_database_reads(raw):
    fixture = fixture_case()
    session = Session(fixture)
    result = results.prove_confirmation_result(session, raw, checked_at=fixture.checked_at)
    assert result.status == "unverified"
    assert session.reads == []


def test_pg_consumer_sql_guard_rejects_exact_six_mutable_relation_names():
    from sqlalchemy import select
    from test_confirmation_source_delivery_pg import MUTABLE
    from test_task_source_delivery_pg import MUTABLE_TASK_QUERY

    from laicai.execution.models import (
        SimulationConfirmationAttempt,
        SimulationConfirmationRun,
    )

    for model in (SimulationConfirmationRun, SimulationConfirmationAttempt):
        sql = " ".join(str(select(model)).upper().replace('"', "").split())
        assert MUTABLE.search(sql)
        assert not MUTABLE_TASK_QUERY.search(sql)
    for name in (
        "research_runs",
        "research_attempts",
        "backtest_runs",
        "backtest_attempts",
        "confirmation_runs",
        "confirmation_attempts",
    ):
        assert MUTABLE.search(f"SELECT * FROM PUBLIC.{name.upper()}")
        assert MUTABLE.search(f"SELECT * FROM OTHER JOIN {name.upper()} ON TRUE")
    for name in ("simulation_facts", "simulation_commands", "platform_task_source_events"):
        assert not MUTABLE.search(f"SELECT * FROM {name.upper()}")


def test_validated_models_have_same_result_and_only_closed_selects_are_used():
    fixture = fixture_case()
    models = [ConfirmationSourceEvent.model_validate(value) for value in fixture.events]
    session = Session(fixture)
    result = prove(fixture, session=session, events=models)
    assert result == prove(fixture)
    assert any(
        "sequence <=" in sql and params["sequence_1"] == 2
        for sql, params in session.reads
        if isinstance(params, dict)
    )
    assert all(
        "confirmation_runs" not in sql and "confirmation_attempts" not in sql
        for sql, _ in session.reads
    )
    assert "immutable_command_and_replayed_prefix" in json.dumps(result.model_dump())


def guarded_fixture():
    fixture = fixture_case()
    at = fixture.source_times.command_at
    proof = {
        "source_id": "TEST:guard-receipt",
        "instrument_id": fixture.row.instrument_id,
        "currency": fixture.row.currency,
        "data_mode": "fixture",
        "covered_from": fixture.row.created_at,
        "covered_through": at + timedelta(hours=1),
        "available_at": at - timedelta(seconds=2),
        "recorded_at": at - timedelta(seconds=1),
    }
    payload = {
        "supplied": {"evidence": {"proof": replay.encode(proof)}},
        "valid_until": replay.encode(at + timedelta(minutes=30)),
    }
    input_hash = replay.digest(payload)
    receipt = Row(
        id=replay.digest({"account_id": fixture.row.id, "input_hash": input_hash}),
        account_id=fixture.row.id,
        input_hash=input_hash,
        payload=payload,
        **proof,
    )
    guard = {
        "receipt_id": receipt.id,
        "input_hash": input_hash,
        "checked_at": replay.encode(at - timedelta(microseconds=1)),
        "valid_until": payload["valid_until"],
        "opens_at": replay.encode(fixture.calendar.sessions[0].opens_at),
    }
    original = fixture.facts[-1]
    before = replay.replay(fixture.initial, [accounts.fact_dict(fixture.facts[0])])
    current, fact = _fact(
        before,
        "confirm",
        {**original.payload, "corporate_guard": guard},
        key=fixture.command.key,
        at=at,
        sequence=2,
    )
    fixture.facts[-1] = fact
    fixture.current = current
    fixture.command.response = _response(fixture.row, current, 2, at)
    session = Session(fixture)
    session.rows[SimulationActionEvidence, receipt.id] = receipt
    return fixture, session, receipt


def test_private_corporate_guard_is_rechecked_without_booking_any_action():
    fixture, session, receipt = guarded_fixture()
    assert prove(fixture, session=session).status == "verified"
    assert ("get:simulation_action_evidence", receipt.id) in session.reads


@pytest.mark.parametrize(
    "change", ["missing", "account", "input", "validity", "recorded", "payload"]
)
def test_corrupt_or_unavailable_corporate_reference_cannot_prove_confirmation(change):
    fixture, session, receipt = guarded_fixture()
    if change == "missing":
        session.rows.pop((SimulationActionEvidence, receipt.id))
    elif change == "account":
        receipt.account_id = "private-sentinel"
    elif change == "input":
        receipt.input_hash = "a" * 64
    elif change == "validity":
        receipt.payload["valid_until"] = replay.encode(fixture.source_times.command_at)
    elif change == "recorded":
        receipt.recorded_at = fixture.source_times.command_at + timedelta(seconds=1)
    else:
        receipt.payload["untrusted"] = "private-sentinel"
    result = prove(fixture, session=session)
    assert result.status == "unverified"
    assert "private-sentinel" not in result.model_dump_json()


def test_normal_waiting_can_never_be_smuggled_in_as_an_original_fault():
    fixture = fixture_case()
    fault = fault_reference(1, fixture.source_times.due_at)
    fault["status"] = "waiting_evidence"
    session = Session(fixture)
    assert prove(fixture, session=session, fault=fault).reason == "SOURCE_UNRECOGNIZED"
    assert session.reads == []


def test_missing_sequence_before_fixed_response_returns_prefix_unavailable():
    fixture = fixture_case()
    session = Session(fixture)
    session.rows.pop((SimulationFact, fixture.facts[-1].id))
    assert prove(fixture, session=session).reason == "PREFIX_UNAVAILABLE"


@pytest.mark.parametrize(
    "field", ["input_hash", "id", "instrument_id", "payload", "source_id", "recorded_at"]
)
def test_full_frozen_opening_receipt_must_match_the_fact(field):
    fixture = fixture_case()
    record = fixture.opening
    if field == "recorded_at":
        record.recorded_at = fixture.source_times.command_at + timedelta(seconds=1)
    else:
        setattr(record, field, {"private-sentinel": True} if field == "payload" else "a" * 64)
    result = prove(fixture)
    assert result.status == "unverified"
    assert "private-sentinel" not in result.model_dump_json()


def test_capture_clock_cannot_precede_the_success_it_claims_to_capture():
    fixture = fixture_case()
    fixture.events[1]["captured_at"] = fixture.source_times.started_at
    session = Session(fixture)
    assert prove(fixture, session=session).status == "unverified"
    assert session.reads == []


def test_real_frozen_benchmark_proof_keeps_private_ids_out_of_public_result():
    fixture = fixture_benchmark()
    session = Session(fixture)
    result = prove(fixture, session=session)
    assert result.status == "verified", result
    assert result.outcome == "new_confirmation"
    public = result.model_dump_json()
    for private in (fixture.row.id, fixture.owner.id, fixture.pair.id, fixture.submit_fact.id):
        assert private not in public
    assert fixture.row.id != fixture.context["visible_account_id"] == fixture.owner.id
    assert all(
        "sequence <=" in sql
        for sql, params in session.reads
        if isinstance(params, dict) and "sequence_1" in params
    )


@pytest.mark.parametrize(
    "change",
    [
        "context-pair",
        "pair-owner",
        "pair-actual",
        "owner-role",
        "owner-currency",
        "owner-scope",
        "owner-instrument",
        "policy-hash",
        "same-owner-other-actual",
    ],
)
def test_benchmark_pair_actual_and_visible_identities_must_all_match(change):
    fixture = fixture_benchmark()
    session = Session(fixture)
    if change == "context-pair":
        for event in fixture.events:
            event["context"]["pair_id"] = "a" * 64
    elif change == "pair-owner":
        fixture.pair.strategy_account_id = fixture.row.id
    elif change == "pair-actual":
        fixture.pair.benchmark_account_id = fixture.owner.id
    elif change == "owner-role":
        fixture.owner.role = "benchmark"
    elif change == "owner-currency":
        fixture.owner.currency = "USD"
    elif change == "owner-scope":
        fixture.owner.data_mode = "real"
    elif change == "owner-instrument":
        fixture.owner.instrument_id = "TEST:FOREIGN"
    elif change == "policy-hash":
        fixture.pair.policy_hash = "a" * 64
    else:
        other = deepcopy(fixture.row)
        other.id = "00000000-0000-4000-8000-000000000001"
        session.rows[SimulationAccount, other.id] = other
        for event in fixture.events:
            event["context"]["account_id"] = other.id
    result = prove(fixture, session=session)
    assert result.status == "unverified"
    assert result.command_key is result.outcome is None
    assert fixture.row.id not in result.model_dump_json()


@pytest.mark.parametrize(
    "status", ["queued", "running", "waiting_evidence", "succeeded", "failed", "expired"]
)
def test_newer_delivered_attempt_cannot_be_skipped_to_reuse_old_success(status):
    fixture = fixture_case()
    later = deepcopy(fixture.events[-1])
    later["id"] = 5
    later["after"].update(number=3, status=status)
    fixture.events.append(later)
    session = Session(fixture)
    result = prove(fixture, session=session)
    assert result.reason == "ATTEMPT_UNCONFIRMED"
    assert result.attempt_source_event_id == 5
    assert result.command_key is result.outcome is None
    assert session.reads == []


def test_late_older_attempt_does_not_replace_the_exact_captured_success_pair():
    fixture = fixture_case()
    older = deepcopy(fixture.events[-1])
    older["id"] = 5
    older["after"].update(number=1, status="expired", reason_code="LEASE_EXPIRED")
    fixture.events.append(older)
    result = prove(fixture)
    assert result.status == "verified"
    assert result.attempt_source_event_id == 4
