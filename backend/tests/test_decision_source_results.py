"""Detached real financial/research replay, strict JSON and read-only SQL spies."""

import socket
import subprocess
from copy import deepcopy
from datetime import timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy
from psycopg import OperationalError
from test_confirmation_source_results_fixtures import _command, _fact, _response
from test_decision_source_results_fixtures import Session, fixture_case

from laicai.execution import (
    accounts,
    decision_jobs,
    decision_receipts,
    replay,
    resume_gate,
    signals,
)
from laicai.execution import registered_signal_contract as registered
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import SimulationCommand, SimulationFact
from laicai.market.models import DataSnapshot, Observation
from laicai.platform import decision_source_results as results
from laicai.platform.decision_source_contract import DecisionSourceEvent
from laicai.platform.decision_transition_contract import (
    no_trade_fingerprint,
    order_fingerprint,
    state_fingerprint,
    submit_fingerprint,
)
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.strategies.models import StrategyRelease


@pytest.fixture(autouse=True)
def no_resource_or_financial_writer(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("resource, account lock, live schedule or financial writer forbidden")

    for module, names in (
        (socket, ("socket", "create_connection")),
        (subprocess, ("Popen", "run")),
        (sqlalchemy, ("create_engine",)),
        (
            accounts,
            ("_row", "_reconstruct", "read_account", "_append", "_command", "submit_scheduled"),
        ),
        (
            decision_jobs,
            (
                "current_epoch",
                "locked_window",
                "register_resume",
                "finish",
                "advance",
                "scan",
                "dispatch",
                "summary",
            ),
        ),
        (decision_receipts, ("record_no_trade", "find_no_trade")),
        (resume_gate, ("evaluate", "evaluate_submission")),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)


def prove(fixture, *, events=None, session=None, checked_at=None):
    return results.prove_decision_result(
        session or Session(fixture),
        fixture.events if events is None else events,
        checked_at=fixture.checked_at if checked_at is None else checked_at,
    )


def unverified(result, reason=None):
    assert result.status == "unverified", result
    if reason is not None:
        assert result.reason == reason
    assert all(
        getattr(result, field) is None
        for field in ("outcome", "source_checked_at", "verification", "prefix", "reference")
    )


def terminal_command(fixture):
    return next(command for command in fixture.commands if command.key == fixture.terminal_key)


def append_pause(fixture, *, at=None, captured=False):
    at = at or fixture.source_checked + timedelta(milliseconds=500)
    key = "later-state:" + fixture.row.id
    current, fact = _fact(
        fixture.current,
        "state",
        {"state": "paused"},
        key=key,
        at=at,
        sequence=len(fixture.facts) + 1,
    )
    fixture.facts.append(fact)
    fixture.commands.append(
        _command(
            key,
            "state",
            {
                "account_id": fixture.row.id,
                "expected_revision": fact.sequence - 1,
                "state": "paused",
                "test_scope": True,
            },
            _response(fixture.row, current, fact.sequence, at),
        )
    )
    fixture.row.revision, fixture.row.state_hash = fact.sequence, replay.account_hash(current)
    fixture.row.projection = accounts._cache(current, False)
    if captured:
        fixture.source["context"].update(
            prefix_revision=fact.sequence,
            prefix_state_hash=fact.result_hash,
            prefix_fact_id=fact.id,
        )
        fixture.source["after"]["successor_reason_code"] = "NEXT_COVERAGE_MISSING"
    return fact


@pytest.mark.parametrize("outcome", ["submitted", "no_trade", "missed", "superseded"])
def test_real_fixed_prefix_and_original_result_have_separate_honest_scopes(outcome):
    fixture = fixture_case(outcome)
    session = Session(fixture)
    original = deepcopy((vars(fixture.row), fixture.events, [vars(row) for row in fixture.facts]))
    result = prove(fixture, session=session)
    assert result.status == "verified", result
    assert result.outcome == outcome and result.source_checked_at == fixture.source_checked
    source = DecisionSourceEvent.model_validate(fixture.source)
    assert result.prefix.revision == len(fixture.facts)
    assert result.prefix.state_fingerprint == state_fingerprint(source)
    if outcome in {"missed", "superseded"}:
        assert result.verification == "captured_terminal_and_binding" and result.reference is None
    elif outcome == "no_trade":
        assert result.verification == "no_trade_receipt_and_command"
        assert result.reference.reference_fingerprint == no_trade_fingerprint(source)
        assert result.reference.original_revision == 2 and result.reference.receipt_sequence == 7
        assert result.reference.original_processed_at == fixture.receipt.consumed_at
        assert result.reference.order_fingerprint is None
    else:
        assert result.verification == "submit_fact_and_command"
        fact = fixture.facts[-1]
        assert result.reference.reference_fingerprint == submit_fingerprint(source, fact.id)
        assert result.reference.order_fingerprint == order_fingerprint(
            source, fixture.source["after"]["order_id"]
        )
        assert result.reference.original_revision == 3 and result.reference.receipt_sequence is None
    public = result.model_dump_json()
    assert fixture.row.id not in public and fixture.window.id not in public
    assert not any(fact.id in public for fact in fixture.facts)
    assert fixture.terminal_key not in public and "readiness_proof" not in public
    assert original == (vars(fixture.row), fixture.events, [vars(row) for row in fixture.facts])
    assert session.depth == 0


@pytest.mark.parametrize("outcome", ["no_trade", "submitted"])
def test_old_capture_proof_is_unchanged_after_later_uncaptured_financial_facts(outcome):
    fixture = fixture_case(outcome)
    original = prove(fixture)
    append_pause(fixture)
    assert prove(fixture) == original


def test_old_receipt_r_is_valid_under_later_captured_p_without_reinterpreting_old_epoch():
    fixture = fixture_case()
    old = prove(fixture)
    append_pause(fixture, captured=True)
    result = prove(fixture)
    assert result.status == "verified", result
    assert result.reference == old.reference
    assert result.reference.original_revision == 2 < result.prefix.revision == 3
    assert result.prefix.prefix_fingerprint != old.prefix.prefix_fingerprint
    assert result.reference.original_processed_at < fixture.facts[-1].processed_at


@pytest.mark.parametrize("outcome", ["no_trade", "submitted"])
def test_later_repair_after_exclusive_window_end_reuses_original_financial_result(outcome):
    fixture = fixture_case(outcome)
    original = prove(fixture)
    fixture.source["after"]["last_checked_at"] = fixture.window.window_end + timedelta(hours=2)
    fixture.source["captured_at"] = fixture.source["after"]["last_checked_at"] + timedelta(
        seconds=1
    )
    result = prove(fixture, checked_at=fixture.source["captured_at"] + timedelta(seconds=1))
    assert result.status == "verified", result
    assert result.reference == original.reference
    assert (
        result.reference.original_processed_at
        < fixture.window.window_end
        < result.source_checked_at
    )


def test_receipt_consumption_and_original_command_completion_can_differ():
    fixture = fixture_case()
    command = terminal_command(fixture)
    command.created_at += timedelta(milliseconds=10)
    command.response["processed_at"] = replay.encode(command.created_at)
    fixture.source["after"]["last_checked_at"] = command.created_at
    result = prove(fixture)
    assert result.status == "verified", result
    assert (
        result.reference.original_processed_at == fixture.receipt.consumed_at < command.created_at
    )


def test_missed_registered_expiry_can_be_earlier_than_window_end_without_cause_claim():
    fixture = fixture_case("missed")
    fixture.source["after"].update(
        reason_code="REGISTERED_VALIDITY_EXPIRED", last_checked_at=fixture.window.window_start
    )
    result = prove(fixture)
    assert result.status == "verified" and result.verification == "captured_terminal_and_binding"
    assert result.source_checked_at < fixture.window.window_end and result.reference is None


def test_superseded_can_be_before_start_and_does_not_prove_an_unrecorded_cause():
    fixture = fixture_case("superseded")
    fixture.source["after"].update(
        reason_code="SIGNAL_BEFORE_RESUME_BOUNDARY", last_checked_at=fixture.window.created_at
    )
    result = prove(fixture)
    assert result.status == "verified" and result.source_checked_at < fixture.window.window_start
    assert result.verification == "captured_terminal_and_binding" and result.reference is None


@pytest.mark.parametrize("outcome", ["no_trade", "submitted", "missed", "superseded"])
def test_registered_resume_prefix_does_not_depend_on_current_projection_head(outcome):
    fixture = fixture_case(outcome)
    fixture.row.revision = 1
    fixture.row.state_hash = fixture.facts[0].result_hash
    fixture.row.projection = {"not_the_registered_resume": True}
    assert prove(fixture).status == "verified"


def test_latest_initial_wait_never_borrows_a_prior_terminal_or_queries_finance():
    fixture = fixture_case()
    session = Session(fixture)
    unverified(prove(fixture, events=fixture.events[:1], session=session), "INPUT_UNVERIFIED")
    assert session.reads == []


@pytest.mark.parametrize(
    "model",
    [
        SimulationFact,
        SimulationCommand,
        SimulationDecisionReceipt,
        StrategyRelease,
        DataSnapshot,
        Observation,
    ],
)
def test_missing_original_references_withdraw_all_anchors(model):
    fixture = fixture_case()
    session = Session(fixture)
    for key in list(session.rows):
        if key[0] is model:
            del session.rows[key]
    unverified(prove(fixture, session=session))


@pytest.mark.parametrize(
    "field,value",
    [
        ("revision", 2.0),
        ("simulation_enabled", 0),
        ("confirmation_enabled", 1),
        ("cash", "0"),
        ("extra", "private"),
        ("state_hash", "f" * 64),
    ],
)
def test_original_command_summary_is_full_and_strict_not_legacy_four_field_equality(field, value):
    fixture = fixture_case()
    terminal_command(fixture).response[field] = value
    unverified(prove(fixture))


@pytest.mark.parametrize(
    "field,value",
    [
        ("operation", "confirm"),
        ("request_hash", "f" * 64),
        ("account_id", "x"),
        ("created_at", None),
    ],
)
@pytest.mark.parametrize("outcome", ["no_trade", "submitted"])
def test_original_command_identity_and_request_are_exact(field, value, outcome):
    fixture = fixture_case(outcome)
    setattr(terminal_command(fixture), field, value)
    unverified(prove(fixture))


@pytest.mark.parametrize(
    "field,value",
    [("revision", False), ("revision", 0.0), ("simulation_enabled", 0), ("unrecognized", True)],
)
def test_opening_response_has_strict_json_summary_and_closed_extra_keys(field, value):
    fixture = fixture_case()
    fixture.commands[0].response[field] = value
    unverified(prove(fixture), "HASH_MISMATCH")


@pytest.mark.parametrize("value", [True, 1.0, "1", None])
def test_each_fixed_fact_command_revision_anchor_is_strict(value):
    fixture = fixture_case()
    fixture.commands[1].response["revision"] = value
    unverified(prove(fixture), "HASH_MISMATCH")


@pytest.mark.parametrize("field", ["sequence", "account_revision"])
@pytest.mark.parametrize("value", [True, 2.0, -1, 0])
def test_receipt_numeric_metadata_is_not_python_loose_equality(field, value):
    fixture = fixture_case()
    setattr(fixture.receipt, field, value)
    unverified(prove(fixture))


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "window_id",
        "account_id",
        "resume_fact_id",
        "release_id",
        "head_fact_id",
        "state_hash",
        "registered_observation_id",
    ],
)
def test_receipt_identity_and_registered_original_source_are_exact(field):
    fixture = fixture_case()
    setattr(fixture.receipt, field, "f" * 64)
    unverified(prove(fixture))


@pytest.mark.parametrize("clock", [None, "bad", 1, True])
def test_fixed_fact_registration_clock_is_not_invented(clock):
    fixture = fixture_case()
    fixture.facts[0].recorded_at = clock
    unverified(prove(fixture), "PREFIX_UNAVAILABLE")


def test_later_verification_cannot_admit_facts_registered_after_capture():
    fixture = fixture_case()
    fixture.facts[-1].recorded_at = fixture.source["captured_at"] + timedelta(microseconds=1)
    unverified(
        prove(fixture, checked_at=fixture.checked_at + timedelta(days=1)), "PREFIX_UNAVAILABLE"
    )


@pytest.mark.parametrize(
    "field",
    ["binding_hash", "calendar_hash", "resume_fact_id", "prefix_fact_id", "prefix_state_hash"],
)
def test_private_context_commitments_cannot_substitute_other_immutable_objects(field):
    fixture = fixture_case()
    fixture.source["context"][field] = "f" * 64
    unverified(prove(fixture))


@pytest.mark.parametrize("field", ["prefix_revision", "resume_revision"])
@pytest.mark.parametrize("value", [True, 2.0, 0, -1])
def test_context_revisions_are_strict_positive_counters(field, value):
    fixture = fixture_case()
    fixture.source["context"][field] = value
    unverified(prove(fixture), "SOURCE_UNRECOGNIZED")


@pytest.mark.parametrize("change", ["identity", "edge", "source_id", "clock", "same_prefix_fork"])
def test_delivered_stream_is_one_original_window_not_an_allocation_watermark(change):
    fixture = fixture_case()
    if change == "identity":
        fixture.source["context"]["currency"] = "USD"
    elif change == "edge":
        fixture.source["before"]["reason_code"] = "DECISION_FAILED"
    elif change == "source_id":
        fixture.source["id"] = fixture.events[0]["id"]
    elif change == "clock":
        fixture.source["captured_at"] = fixture.checked_at + timedelta(seconds=1)
    else:
        fixture.events[0]["context"]["prefix_state_hash"] = "f" * 64
    unverified(prove(fixture))


@pytest.mark.parametrize("events", [None, [], {}, [None]])
def test_unknown_source_input_is_redacted_and_cannot_prove_success(events):
    fixture = fixture_case()
    unverified(
        results.prove_decision_result(Session(fixture), events, checked_at=fixture.checked_at),
        "SOURCE_UNRECOGNIZED",
    )


def test_reading_original_research_never_replays_current_run_attempt_or_source_provider(
    monkeypatch,
):
    fixture = fixture_case("submitted")
    fixture.env.run.status = fixture.env.receipt.status = "failed"

    def forbidden(*_args, **_kwargs):
        pytest.fail("runtime input acquisition is not immutable history proof")

    monkeypatch.setattr(registered, "load_registered_signal", forbidden)
    monkeypatch.setattr(signals, "build_registered_decision", forbidden)
    session = Session(fixture)
    original = session.get

    def checked_get(model, identifier):
        assert model not in {ResearchRun, ResearchAttempt}
        return original(model, identifier)

    session.get = checked_get
    assert prove(fixture, session=session).status == "verified"


@pytest.mark.parametrize("outcome", ["no_trade", "submitted"])
def test_equivalent_offset8_database_clocks_preserve_proof_and_original_objects(outcome):
    fixture = fixture_case(outcome)
    expected = prove(fixture)
    offset = timezone(timedelta(hours=8))
    rows = [
        fixture.row,
        *([fixture.receipt] if fixture.receipt is not None else []),
        *fixture.facts,
        *fixture.commands,
        fixture.env.fact,
        fixture.env.release,
        fixture.env.snapshot,
        fixture.env.source,
        fixture.env.calendar,
        *fixture.env.bars,
    ]
    for row in rows:
        for name, value in vars(row).items():
            if hasattr(value, "tzinfo"):
                setattr(row, name, value.astimezone(offset))

    def values():
        return [
            {key: value for key, value in vars(row).items() if key != "_sa_instance_state"}
            for row in rows
        ]

    before = deepcopy(values())
    assert prove(fixture) == expected
    assert before == values()


@pytest.mark.parametrize("outcome", ["submitted", "no_trade"])
@pytest.mark.parametrize("field", ["input_count", "snapshot_count", "attempt", "instance_revision"])
@pytest.mark.parametrize("replacement", ["float", "bool"])
def test_original_registered_source_uses_strict_integer_types(outcome, field, replacement):
    fixture = fixture_case(outcome)
    if field == "input_count":
        owner, name = fixture.env.fact.input_refs, "sample_count"
    elif field == "snapshot_count":
        owner, name = fixture.env.snapshot.quality, "sample_count"
    else:
        owner, name = vars(fixture.env.fact), field
    owner[name] = float(owner[name]) if replacement == "float" else True
    unverified(prove(fixture))


def test_rehashed_and_replayed_submit_cannot_substitute_a_different_instrument():
    fixture = fixture_case("submitted")
    original = fixture.facts[-1]
    payload = deepcopy(original.payload)
    payload["request"]["instrument_id"] = "TEST:WRONG_INSTRUMENT"
    before = replay.replay(
        fixture.initial, [accounts.fact_dict(fact) for fact in fixture.facts[:-1]]
    )
    current, changed = _fact(
        before,
        "submit",
        payload,
        key=original.command_key,
        at=original.processed_at,
        sequence=original.sequence,
    )
    fixture.facts[-1] = changed
    fixture.source["context"].update(
        prefix_fact_id=changed.id,
        prefix_state_hash=changed.result_hash,
    )
    fixture.row.state_hash = changed.result_hash
    fixture.row.projection = accounts._cache(current, False)
    terminal_command(fixture).response = _response(
        fixture.row, current, changed.sequence, changed.processed_at
    )
    unverified(prove(fixture), "IDENTITY_MISMATCH")


def test_sql_numeric_scale_reproduces_original_planning_strings_without_loosening_digest():
    fixture = fixture_case("submitted")
    original = fixture.facts[-1]
    before = replay.replay(
        fixture.initial, [accounts.fact_dict(fact) for fact in fixture.facts[:-1]]
    )
    fixture.env.fact.target_weight = fixture.env.fact.target_weight.quantize(
        Decimal("0.0000000001")
    )
    actual = signals.plan_quantity(
        before,
        replay.decode_rules(fixture.row.binding["rules"]),
        fixture.row.instrument_id,
        fixture.env.bars[-1].close,
        fixture.env.fact.target_weight,
        results.StrategyConfig.model_validate(fixture.row.binding["config"]).risk.min_cash_weight,
    )
    payload = deepcopy(original.payload)
    assert payload["provenance"]["planning"] != actual["planning"]
    payload["provenance"]["planning"] = actual["planning"]
    current, changed = _fact(
        before,
        "submit",
        payload,
        key=original.command_key,
        at=original.processed_at,
        sequence=original.sequence,
    )
    fixture.facts[-1] = changed
    fixture.source["context"].update(
        prefix_fact_id=changed.id, prefix_state_hash=changed.result_hash
    )
    terminal_command(fixture).response = _response(
        fixture.row, current, changed.sequence, changed.processed_at
    )
    assert prove(fixture).status == "verified"


def test_two_genuinely_replayed_submits_for_same_close_cannot_hide_behind_different_windows():
    fixture = fixture_case("submitted")
    payload = deepcopy(fixture.facts[-1].payload)
    provenance = payload["provenance"]
    frozen = provenance["registered_observation"]
    frozen["run_id"] = str(uuid4())
    frozen["id"] = replay.digest({"run": frozen["run_id"], "input": frozen["input_hash"]})
    frozen["instance_revision"] += 1
    publication = frozen["publication"]
    publication["request"]["instance_revision"] = frozen["instance_revision"]
    publication["request_hash"] = replay.digest(publication["request"])
    publication["idempotency_key"] = registered._request_identity(publication["request"])
    publication["receipt"]["token"] = str(uuid4())
    publication["receipt"]["queue_job_id"] += 1
    frozen["result_hash"] = replay.digest(
        {name: value for name, value in frozen.items() if name != "result_hash"}
    )
    provenance["decision_window_id"] = replay.digest({"different_window": fixture.window.id})
    at = fixture.source_checked + timedelta(seconds=1)
    provenance["decision_generated_at"] = replay.encode(at)
    provenance["readiness_proof"].update(
        revision=3,
        state_hash=replay.account_hash(fixture.current),
        checked_at=replay.encode(at),
    )
    intent = replay.digest(
        {
            "account": fixture.row.id,
            "release": provenance["release_id"],
            "observation": provenance["observation_id"],
            "snapshot": provenance["snapshot_id"],
            "registered_observation": frozen["id"],
        }
    )
    payload["request"].update(
        order_id=replay.digest({"intent": intent, "operation": "order"}),
        intent_id=intent,
        quantity="100",
        cash_budget="10000",
        decision_at=replay.encode(at),
        submitted_at=replay.encode(at),
    )
    key = "second-decision:" + fixture.row.id
    current, fact = _fact(fixture.current, "submit", payload, key=key, at=at, sequence=4)
    fixture.facts.append(fact)
    fixture.commands.append(
        _command(
            key,
            "submit",
            {
                "account_id": fixture.row.id,
                "window_id": provenance["decision_window_id"],
                "test_scope": True,
            },
            _response(fixture.row, current, 4, at),
        )
    )
    assert replay.account_hash(
        replay.replay(fixture.initial, [accounts.fact_dict(value) for value in fixture.facts])
    ) == replay.account_hash(current)
    assert len(current.orders) == 2
    fixture.source["context"].update(
        prefix_revision=4, prefix_state_hash=fact.result_hash, prefix_fact_id=fact.id
    )
    fixture.source["after"]["successor_reason_code"] = "NEXT_COVERAGE_MISSING"
    fixture.source["captured_at"] = at + timedelta(seconds=1)
    # Both commands/facts really replay; a different window does not make a
    # second consumption of this same close acceptable to this result proof.
    unverified(
        prove(fixture, checked_at=fixture.source["captured_at"] + timedelta(seconds=1)),
        "MISSING_REFERENCE",
    )


def test_bounded_source_and_json_paths_fail_closed_without_new_resources(monkeypatch):
    fixture = fixture_case()
    monkeypatch.setattr(results, "MAX_EVENTS", 1)
    unverified(prove(fixture), "SOURCE_UNRECOGNIZED")
    monkeypatch.setattr(results, "MAX_EVENTS", 10_000)
    monkeypatch.setattr(results, "MAX_NODES", 1)
    unverified(prove(fixture), "INPUT_UNVERIFIED")


def test_private_exception_is_never_returned_in_public_proof():
    fixture = fixture_case()
    session = Session(fixture)
    session.failure = RuntimeError("postgresql://private:password@host/secret")
    result = prove(fixture, session=session)
    unverified(result, "PREFIX_UNAVAILABLE")
    assert "password" not in result.model_dump_json() and "postgres" not in result.model_dump_json()


@pytest.mark.parametrize(
    "error",
    [
        sqlalchemy.exc.SQLAlchemyError("private database outage"),
        OperationalError("private database outage"),
    ],
)
def test_database_failure_propagates_for_atomic_delivery_retry_not_a_permanent_receipt(error):
    fixture = fixture_case()
    session = Session(fixture)
    session.failure = error
    with pytest.raises(type(error)) as raised:
        prove(fixture, session=session)
    assert raised.value is error and session.depth == 0
