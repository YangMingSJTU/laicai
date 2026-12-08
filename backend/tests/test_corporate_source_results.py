"""Real detached action replay and SQL spies; no database, source or process IO."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta, timezone
from types import SimpleNamespace as Row

import pytest
from sqlalchemy import select
from test_confirmation_source_results import Session as PrefixSession
from test_confirmation_source_results_fixtures import _command, _fact, _response
from test_corporate_source_results_fixtures import _receipt, fixture_case

from laicai.execution import (
    accounts,
    corporate_actions,
    corporate_jobs,
    corporate_service,
    corporate_sources,
    evidence,
    readiness,
    replay,
)
from laicai.execution.corporate_models import SimulationActionEvidence
from laicai.execution.models import SimulationCommand, SimulationFact
from laicai.platform import corporate_source_results as results
from laicai.platform.corporate_source_contract import CorporateSourceEvent
from laicai.platform.corporate_transition_contract import head_fingerprint

_REAL_REFRESH = corporate_service.refresh


@pytest.fixture(autouse=True)
def no_mutable_state_lock_source_or_write(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("mutable cursor, financial writer, account lock or source IO forbidden")

    for module, names in (
        (
            accounts,
            ("_row", "_reconstruct", "read_account", "rebuild_projection", "_append", "_command"),
        ),
        (corporate_service, ("refresh", "guard_order", "_store", "_job")),
        (corporate_sources, ("load", "_load_provider", "_fixture_gate")),
        (corporate_jobs, ("scan", "dispatch", "locked_job", "update_job")),
        (evidence, ("latest_evidence", "register_evidence")),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)
    for name in ("PROVIDERS", "TRUSTED_REGISTRY", "FINALIZATION_APPROVALS"):
        monkeypatch.setattr(corporate_sources, name, object())


class Session(PrefixSession):
    def __init__(self, fixture):
        base = Row(**{key: value for key, value in vars(fixture).items() if value is not None})
        super().__init__(base)
        self.rows.update({(SimulationActionEvidence, row.id): row for row in fixture.receipts})

    def _read(self, statement):
        super()._read(statement)
        assert "action_jobs" not in str(statement) and "instruments" not in str(statement)

    def execute(self, statement):
        if statement.column_descriptions[0]["entity"] is SimulationActionEvidence:
            self._read(statement)
            assert set(statement.selected_columns.keys()) == set(results._RECEIPT_FIELDS)
            row = self.rows.get((SimulationActionEvidence, statement.compile().params["id_1"]))
            value = (
                None
                if row is None
                else {name: getattr(row, name) for name in results._RECEIPT_FIELDS}
            )
            return Row(mappings=lambda: Row(one_or_none=lambda: value))
        return super().execute(statement)


def prove(fixture, *, events=None, fault=None, session=None, checked_at=None):
    return results.prove_corporate_result(
        session or Session(fixture),
        fixture.events if events is None else events,
        fault=fault,
        checked_at=fixture.checked_at if checked_at is None else checked_at,
    )


def reseal(fixture):
    receipt = fixture.current_receipt
    receipt.input_hash = replay.digest(receipt.payload)
    receipt.id = replay.digest({"account_id": fixture.row.id, "input_hash": receipt.input_hash})
    fixture.source["after"]["last_input_hash"] = receipt.input_hash


def fault(fixture, *, at=None, head=None, source_id=1):
    revision = fixture.row.revision if head is None else head
    return dict(
        origin="source",
        source_event_id=source_id,
        platform_event_id=None,
        status="blocked",
        reason_code="CORPORATE_PROVIDER_UNAVAILABLE",
        occurred_at=at or fixture.source_checked - timedelta(microseconds=1),
        head_revision=revision,
        checked_revision=revision,
    )


def rebuild(fixture, mutate):
    """Rehash intentional immutable-chain corruption to reach semantic guards."""
    current, facts, commands = fixture.initial, [], []
    old = {command.key: command for command in fixture.commands}
    for original in fixture.facts:
        key, payload = original.command_key, deepcopy(original.payload)
        key, payload = mutate(original, key, payload)
        current, fact = _fact(
            current,
            original.operation,
            payload,
            key=key,
            at=original.processed_at,
            sequence=len(facts) + 1,
        )
        fact.recorded_at = original.recorded_at
        command = deepcopy(old[original.command_key])
        command.key = key
        response = _response(fixture.row, current, len(facts) + 1, fact.processed_at)
        command.response = {
            **response,
            **({"more_due": command.response["more_due"]} if fact.operation == "action" else {}),
        }
        facts.append(fact)
        commands.append(command)
    fixture.facts = facts
    fixture.commands = [value for value in fixture.commands if value.operation == "open"] + commands
    fixture.action_facts = [fact for fact in facts if fact.operation == "action"]
    fixture.action_commands = [value for value in commands if value.operation == "action"]
    fixture.current = current
    fixture.row.revision = len(facts)
    fixture.row.state_hash = replay.account_hash(current)
    fixture.source["context"].update(
        head_revision=len(facts),
        head_state_hash=fixture.row.state_hash,
        head_fact_id=facts[-1].id if facts else None,
    )
    fixture.source["after"]["last_seen_revision"] = len(facts)


@pytest.mark.parametrize("benchmark", [False, True])
@pytest.mark.parametrize("phases", range(5))
def test_all_real_phase_prefixes_prove_progress_or_ready_without_mutation(phases, benchmark):
    fixture = fixture_case(phases=phases, benchmark=benchmark)
    session = Session(fixture)
    before = deepcopy((vars(fixture.row), fixture.current_receipt.payload))
    result = prove(fixture, session=session)
    assert result.status == "verified", result
    assert result.outcome == ("check_ready" if phases == 4 else "check_progress")
    assert result.phase_counts.model_dump() == {
        name: int(index < phases) for index, name in enumerate(("record", "accrue", "pay", "split"))
    }
    assert result.remaining_phase_count == 4 - phases
    assert result.checked_revision == 2 + phases
    assert result.head_fingerprint == head_fingerprint(
        CorporateSourceEvent.model_validate(fixture.source)
    )
    assert result.receipt.receipt_id == fixture.current_receipt.id
    assert result.receipt.recorded_at < fixture.corporate_registry.approvals[0].approved_at
    assert (result.latest_phase is None) == (phases == 0)
    if phases:
        assert result.latest_phase.phase == fixture.action_facts[-1].payload["phase"]
        assert result.latest_phase.revision == fixture.action_facts[-1].sequence
    public = result.model_dump_json()
    assert fixture.row.id not in public
    assert not any(fact.id in public for fact in fixture.facts)
    assert "account_payload" not in public and "supplied" not in public
    if benchmark:
        assert fixture.owner.id not in public and fixture.pair.id not in public
    assert before == (vars(fixture.row), fixture.current_receipt.payload)


def test_empty_approved_coverage_supports_h0_without_manufactured_cash_claims():
    fixture = fixture_case(cash=True)
    result = prove(fixture)
    assert result.status == "verified" and result.outcome == "check_ready"
    assert result.checked_revision == 0 and result.remaining_phase_count == 0
    assert result.phase_counts.model_dump() == dict.fromkeys(
        ("record", "accrue", "pay", "split"), 0
    )
    assert result.latest_phase is None
    assert "cash" not in result.model_dump()


@pytest.mark.parametrize("change", ["first", "changed", "unchanged"])
def test_reference_change_only_describes_input_pointer(change):
    fixture = fixture_case()
    if change != "first":
        before = deepcopy(fixture.source["after"])
        before["next_check_at"] += timedelta(microseconds=1)
        if change == "changed":
            before["last_input_hash"] = "a" * 64
        fixture.source.update(operation="update", before=before)
    assert prove(fixture).reference_change == change


@pytest.mark.parametrize("advance", [timedelta(0), timedelta(minutes=1)])
def test_same_head_same_clock_or_later_recheck_reuses_original_receipt(advance):
    fixture = fixture_case()
    original = deepcopy(fixture.current_receipt.payload)
    second = deepcopy(fixture.source)
    second.update(id=4, operation="update", before=deepcopy(second["after"]))
    second["after"]["last_checked_at"] += advance
    second["after"]["next_check_at"] += advance + timedelta(microseconds=1)
    second["captured_at"] += advance
    result = prove(
        fixture, events=[fixture.source, second], checked_at=fixture.checked_at + advance
    )
    assert result.status == "verified" and result.reference_change == "unchanged"
    assert result.receipt.recorded_at == fixture.current_receipt.recorded_at
    assert fixture.current_receipt.payload == original


def test_old_action_receipts_remain_valid_under_new_current_coverage_receipt():
    fixture = fixture_case()
    prior = fixture.current_receipt
    later = fixture.source_checked + timedelta(seconds=20)
    receipt, _, _, _ = _receipt(
        fixture.row, fixture.identity, fixture.actions, later - timedelta(seconds=10), later
    )
    fixture.receipts.append(receipt)
    fixture.current_receipt = receipt
    fixture.source["after"].update(
        last_checked_at=later,
        next_check_at=later + timedelta(minutes=15),
        last_input_hash=receipt.input_hash,
    )
    fixture.source["captured_at"] = later + timedelta(seconds=1)
    result = prove(fixture, checked_at=later + timedelta(seconds=2))
    assert result.status == "verified" and result.receipt.receipt_id != prior.id
    assert all(fact.payload["receipt"]["id"] == prior.id for fact in fixture.action_facts)


@pytest.mark.parametrize("status", ["blocked", "unknown"])
def test_latest_noncheck_cannot_borrow_prior_ready_receipt(status):
    fixture = fixture_case()
    second = deepcopy(fixture.source)
    second.update(id=4, operation="update", before=deepcopy(second["after"]))
    second["after"].update(status=status, reason_code="CORPORATE_PROVIDER_UNAVAILABLE")
    session = Session(fixture)
    result = prove(fixture, events=[fixture.source, second], session=session)
    assert result.reason == "INCOMPLETE_RESULT" and result.receipt is None
    assert result.source_event_id == 4 and session.reads == []


def test_initial_wait_and_missing_input_have_no_result_or_database_reads():
    fixture = fixture_case(cash=True)
    fixture.source["after"].update(
        status="waiting", last_seen_revision=None, last_checked_at=None, last_input_hash=None
    )
    session = Session(fixture)
    assert prove(fixture, session=session).reason == "INCOMPLETE_RESULT"
    assert session.reads == []
    fixture.source["after"].update(last_checked_at=fixture.source_checked, last_seen_revision=0)
    assert prove(fixture, session=session).reason == "MISSING_REFERENCE"
    assert session.reads == []


@pytest.mark.parametrize("phases", [0, 4])
@pytest.mark.parametrize("relation", ["earlier", "equal", "later", "higher_head", "same_source"])
def test_fault_reference_has_state_specific_time_and_prefix_boundaries(phases, relation):
    fixture = fixture_case(phases=phases)
    value = fault(fixture)
    if relation == "equal":
        value["occurred_at"] = fixture.source_checked
    elif relation == "later":
        value["occurred_at"] = fixture.source_checked + timedelta(microseconds=1)
    elif relation == "higher_head":
        value.update(
            head_revision=fixture.row.revision + 1, checked_revision=fixture.row.revision + 1
        )
    elif relation == "same_source":
        value["source_event_id"] = fixture.source["id"]
    result = prove(fixture, fault=value)
    verified = relation == "earlier" or relation == "equal" and phases == 0
    assert result.status == ("verified" if verified else "unverified")
    if not verified:
        assert result.reason == "CHECK_NOT_AFTER_REFERENCE" and result.receipt is None


@pytest.mark.parametrize("phases", [0, 4])
def test_ready_and_progress_must_match_actual_due_phase_count(phases):
    fixture = fixture_case(phases=phases)
    fixture.source["after"]["status"] = "ready" if phases == 0 else "waiting"
    assert prove(fixture).reason == "INCOMPLETE_RESULT"


@pytest.mark.parametrize(
    "field",
    [
        "request_hash",
        "cash",
        "more_due",
        "extra",
        "more_due_integer",
        "disabled_integer",
        "revision_float",
    ],
)
def test_action_command_request_and_entire_original_response_are_verified(field):
    fixture = fixture_case()
    command = fixture.action_commands[0]
    if field == "request_hash":
        command.request_hash = "0" * 64
    elif field == "cash":
        command.response["cash"] = "0"
    elif field == "more_due":
        command.response["more_due"] = False
    elif field == "more_due_integer":
        command.response["more_due"] = 1
    elif field == "disabled_integer":
        command.response["simulation_enabled"] = 0
    elif field == "revision_float":
        command.response["revision"] = float(command.response["revision"])
    else:
        command.response["extra"] = "ignored"
    assert prove(fixture).reason == "HASH_MISMATCH"


@pytest.mark.parametrize("mutation", ["revision_bool", "disabled_integer", "missing_nullable"])
def test_original_opening_fields_preserve_types_and_nullable_presence(mutation):
    fixture = fixture_case(cash=True)
    command = next(value for value in fixture.commands if value.operation == "open")
    if mutation == "revision_bool":
        command.response["revision"] = False
    elif mutation == "disabled_integer":
        command.response["simulation_enabled"] = 0
    else:
        del command.response["valuation"]
    assert prove(fixture).reason == "HASH_MISMATCH"


def test_original_paired_opening_can_keep_its_extra_experiment_fields():
    fixture = fixture_case(cash=True)
    command = next(value for value in fixture.commands if value.operation == "open")
    command.response.update(
        strategy_account=deepcopy(command.response), benchmark_account={}, pair_id="f" * 64
    )
    assert prove(fixture).status == "verified"


def test_original_opening_rejects_unknown_extension_keys():
    fixture = fixture_case(cash=True)
    command = next(value for value in fixture.commands if value.operation == "open")
    command.response["unknown"] = True
    assert prove(fixture).reason == "HASH_MISMATCH"


def test_equivalent_postgres_session_timezone_does_not_change_public_proof_or_rows():
    fixture = fixture_case()
    expected = prove(fixture)
    local = timezone(timedelta(hours=8))
    fixture.row.created_at = fixture.row.created_at.astimezone(local)
    for fact in fixture.facts:
        fact.processed_at = fact.processed_at.astimezone(local)
        fact.recorded_at = fact.recorded_at.astimezone(local)
    for command in fixture.commands:
        command.created_at = command.created_at.astimezone(local)
    for receipt in fixture.receipts:
        for name in ("covered_from", "covered_through", "available_at", "recorded_at"):
            setattr(receipt, name, getattr(receipt, name).astimezone(local))
    before = deepcopy(
        (
            vars(fixture.row),
            [vars(fact) for fact in fixture.facts],
            [vars(command) for command in fixture.commands],
            [getattr(fixture.current_receipt, name) for name in results._RECEIPT_FIELDS],
        )
    )
    assert prove(fixture) == expected
    assert before == (
        vars(fixture.row),
        [vars(fact) for fact in fixture.facts],
        [vars(command) for command in fixture.commands],
        [getattr(fixture.current_receipt, name) for name in results._RECEIPT_FIELDS],
    )
    assert fixture.facts[-1].processed_at.utcoffset() == timedelta(hours=8)


@pytest.mark.parametrize("mutation", ["omitted", "terms", "ambiguity"])
def test_new_source_cannot_hide_bound_history_or_phase_ordering(mutation):
    fixture = fixture_case(phases=1 if mutation == "ambiguity" else 4)
    if mutation == "omitted":
        actions = fixture.actions[:1]
    elif mutation == "terms":
        actions = (
            replace(fixture.dividend, gross_per_share=fixture.dividend.gross_per_share * 2),
            fixture.split,
        )
    else:
        actions = (fixture.dividend, replace(fixture.split, effective_at=fixture.dividend.ex_at))
    later = fixture.source_checked + timedelta(minutes=1)
    receipt, _, _, _ = _receipt(
        fixture.row, fixture.identity, actions, later - timedelta(seconds=10), later
    )
    fixture.receipts.append(receipt)
    fixture.current_receipt = receipt
    fixture.source["after"].update(
        last_input_hash=receipt.input_hash,
        last_checked_at=later,
        next_check_at=later + timedelta(minutes=15),
    )
    fixture.source["captured_at"] = later + timedelta(seconds=1)
    assert prove(fixture, checked_at=later + timedelta(seconds=2)).reason == "INCOMPLETE_RESULT"


def test_new_check_does_not_reapprove_old_phase_at_current_clock():
    fixture = fixture_case()
    old = fixture.current_receipt
    later = fixture.source_checked + timedelta(days=31)
    receipt, _, _, _ = _receipt(
        fixture.row, fixture.identity, fixture.actions, later - timedelta(seconds=10), later
    )
    fixture.receipts.append(receipt)
    fixture.current_receipt = receipt
    fixture.source["after"].update(
        last_input_hash=receipt.input_hash,
        last_checked_at=later,
        next_check_at=later + timedelta(minutes=15),
    )
    fixture.source["captured_at"] = later + timedelta(seconds=1)
    assert replay._timestamp(old.payload["valid_until"]) < later
    assert prove(fixture, checked_at=later + timedelta(seconds=2)).status == "verified"


def test_normal_writer_clockstep_across_later_ambiguity_is_conservatively_unverified(monkeypatch):
    """Run the normal service control flow with detached writers, not a PG writer.

    The selection clock is not persisted. A later phase ambiguity can become
    due after selection but before booking, so the captured waiting prefix is
    intentionally unverified; this is not a financial-error or ready claim.
    """
    fixture = fixture_case(phases=0)
    selected_at = fixture.source_checked
    booked_at = selected_at + timedelta(seconds=2)
    ambiguous_at = selected_at + timedelta(seconds=1)
    future = replace(
        fixture.dividend,
        action_id="later-dividend",
        record_at=ambiguous_at,
        ex_at=ambiguous_at + timedelta(seconds=1),
        pay_at=ambiguous_at + timedelta(seconds=2),
    )
    actions = (
        fixture.dividend,
        replace(fixture.split, effective_at=ambiguous_at),
        future,
    )
    action_input = replace(fixture.corporate_input.evidence, events=actions)
    supplied = corporate_sources.CorporateInput(
        action_input,
        tuple(
            corporate_sources.Finalization(
                action.action_id,
                corporate_actions.terms_hash(action),
                action.available_at,
                fixture.dividend.pay_at if action is fixture.dividend else None,
            )
            for action in actions
        ),
    )
    registry = replace(
        fixture.corporate_registry,
        approvals=(
            replace(
                fixture.corporate_registry.approvals[0],
                normalized_payload_hash=readiness.evidence_digest(action_input),
            ),
        ),
    )
    final_approvals = (
        replace(
            fixture.corporate_final_approvals[0],
            input_hash=corporate_sources.input_digest(supplied),
        ),
    )

    def load(_session, row, *, now):
        return corporate_sources.validate(
            supplied,
            row=row,
            identity=fixture.identity,
            now=now,
            registry=registry,
            finalization_approvals=final_approvals,
        )

    _, payload = load(None, fixture.row, now=selected_at)
    receipt = deepcopy(fixture.current_receipt)
    receipt.payload, receipt.input_hash = payload, replay.digest(payload)
    receipt.id = replay.digest({"account_id": fixture.row.id, "input_hash": receipt.input_hash})
    fixture.receipts, fixture.current_receipt = [receipt], receipt
    clocks = iter((selected_at, selected_at, selected_at, booked_at, booked_at))
    monkeypatch.setattr(corporate_service, "utc_now", lambda: next(clocks, booked_at))
    monkeypatch.setattr(corporate_sources, "load", load)
    monkeypatch.setattr(corporate_service, "_store", lambda *_args: receipt)
    monkeypatch.setattr(accounts, "_row", lambda *_args: fixture.row)
    monkeypatch.setattr(
        accounts, "_reconstruct", lambda *_args: (fixture.current, list(fixture.facts), [])
    )
    monkeypatch.setattr(accounts, "account_gate", lambda *_args, **_kwargs: None)

    def append(_session, row, before, *, operation, payload, now, key):
        fixture.current, fact = _fact(
            before, operation, payload, key=key, at=now, sequence=len(fixture.facts) + 1
        )
        fixture.facts.append(fact)
        row.revision, row.state_hash = len(fixture.facts), replay.account_hash(fixture.current)
        return _response(row, fixture.current, row.revision, now)

    def command(_session, key, operation, request, action):
        response = action()
        fixture.commands.append(_command(key, operation, request, response))
        return response

    def job(_session, row, now, *, status, reason=None, receipt=None, more_due=False):
        fixture.source["after"].update(
            status=status,
            reason_code=reason,
            last_checked_at=now,
            last_seen_revision=row.revision,
            last_input_hash=receipt.input_hash,
            next_check_at=now + timedelta(minutes=1 if more_due else 15),
        )

    monkeypatch.setattr(accounts, "_append", append)
    monkeypatch.setattr(accounts, "_command", command)
    monkeypatch.setattr(corporate_service, "_job", job)
    detached = Row(get=lambda *_args: fixture.row)
    published = _REAL_REFRESH(detached, fixture.row.id, test_scope=True)
    assert published["more_due"] is True
    assert fixture.facts[-1].payload["phase"] == "record"
    assert fixture.source["after"]["status"] == "waiting"
    fixture.source["context"].update(
        head_revision=fixture.row.revision,
        head_state_hash=fixture.row.state_hash,
        head_fact_id=fixture.facts[-1].id,
    )
    fixture.source["captured_at"] = booked_at + timedelta(seconds=1)
    proof = prove(fixture, checked_at=booked_at + timedelta(seconds=2))
    assert proof.reason == "INCOMPLETE_RESULT" and proof.latest_phase is None
    facts_before = deepcopy(fixture.facts)
    retry = _REAL_REFRESH(detached, fixture.row.id, test_scope=True)
    assert retry == {
        "more_due": False,
        "status": "blocked",
        "reason_code": "ACTION_ORDER_AMBIGUOUS",
    }
    assert fixture.facts == facts_before


def test_arbitrary_action_command_key_is_rejected_even_with_rehashed_real_chain():
    fixture = fixture_case()
    rebuild(
        fixture,
        lambda fact, key, payload: (
            f"action:arbitrary{fact.sequence}" if fact.operation == "action" else key,
            payload,
        ),
    )
    assert prove(fixture).status == "unverified"


@pytest.mark.parametrize("model", [SimulationActionEvidence, SimulationFact, SimulationCommand])
def test_missing_exact_immutable_reference_is_unverified(model):
    fixture = fixture_case()
    session = Session(fixture)
    key = (
        fixture.current_receipt.id
        if model is SimulationActionEvidence
        else fixture.action_facts[0].id
        if model is SimulationFact
        else fixture.action_commands[0].key
    )
    del session.rows[model, key]
    assert prove(fixture, session=session).status == "unverified"


@pytest.mark.parametrize("position", [0, -1])
@pytest.mark.parametrize("value", ["future", "naive", "string"])
def test_all_fixed_prefix_fact_registration_times_are_bounded(position, value):
    fixture = fixture_case()
    fixture.facts[position].recorded_at = {
        "future": fixture.checked_at + timedelta(days=1),
        "naive": fixture.source_checked.replace(tzinfo=None),
        "string": replay.encode(fixture.source_checked),
    }[value]
    assert prove(fixture).reason == "PREFIX_UNAVAILABLE"


def test_fact_registration_may_precede_business_processed_time():
    fixture = fixture_case()
    for fact in fixture.facts:
        fact.recorded_at = fixture.row.created_at - timedelta(seconds=1)
    assert prove(fixture).status == "verified"


@pytest.mark.parametrize(
    "kind",
    [
        "extra",
        "duration_bool",
        "duration_float",
        "duration_extra",
        "future_approval",
        "missing_approval",
        "duplicate_approval",
        "wrong_policy_hash",
        "no_cases",
        "incomplete",
        "expired",
        "final_duplicate",
        "final_wrong_hash",
        "future_final_approval",
        "invalid_finalization",
    ],
)
def test_rehashed_frozen_inputs_cannot_skip_exact_original_source_gate(kind):
    fixture = fixture_case(cash=True)
    payload = fixture.current_receipt.payload
    approval = payload["registry"]["approvals"][0]
    if kind == "extra":
        payload["extra"] = 1
    elif kind.startswith("duration_"):
        approval["max_age"] = {
            "duration_bool": {"microseconds": True},
            "duration_float": {"microseconds": 1.0},
            "duration_extra": {"microseconds": 1, "extra": 1},
        }[kind]
    elif kind == "future_approval":
        approval["approved_at"] = replay.encode(fixture.checked_at + timedelta(days=1))
    elif kind == "missing_approval":
        payload["registry"]["approvals"] = []
    elif kind == "duplicate_approval":
        payload["registry"]["approvals"].append(deepcopy(approval))
    elif kind == "wrong_policy_hash":
        approval["normalized_payload_hash"] = "0" * 64
    elif kind == "no_cases":
        payload["registry"]["known_cases"] = []
    elif kind == "incomplete":
        payload["supplied"]["evidence"]["proof"]["complete"] = False
    elif kind == "expired":
        payload["valid_until"] = replay.encode(fixture.source_checked)
    elif kind == "final_duplicate":
        payload["finalization_approvals"].append(deepcopy(payload["finalization_approvals"][0]))
    elif kind == "final_wrong_hash":
        payload["finalization_approvals"][0]["input_hash"] = "0" * 64
    elif kind == "future_final_approval":
        payload["finalization_approvals"][0]["approved_at"] = replay.encode(fixture.checked_at)
    else:
        payload["supplied"]["finalizations"] = [{}]
    if kind == "duration_float":
        # Even the canonical account hash rejects floats, before input decode.
        assert prove(fixture).reason == "HASH_MISMATCH"
        return
    reseal(fixture)
    assert prove(fixture).reason == "INPUT_UNVERIFIED"


@pytest.mark.parametrize("field", ["source_id", "currency", "covered_through", "input_hash"])
def test_receipt_identity_hash_and_mirrored_proof_fields_are_bound(field):
    fixture = fixture_case(cash=True)
    setattr(
        fixture.current_receipt,
        field,
        "wrong" if field != "covered_through" else fixture.checked_at,
    )
    assert prove(fixture).status == "unverified"


@pytest.mark.parametrize(
    "mutation",
    [
        "head_hash",
        "head_fact",
        "identity",
        "timezone",
        "venue",
        "future_capture",
        "backward_id",
        "broken_edge",
        "same_head_fork",
    ],
)
def test_source_identity_chronology_and_same_head_witness_are_closed(mutation):
    fixture = fixture_case()
    second = deepcopy(fixture.source)
    second.update(id=4, operation="update", before=deepcopy(second["after"]))
    second["after"]["next_check_at"] += timedelta(microseconds=1)
    if mutation == "head_hash":
        second["context"]["head_state_hash"] = "0" * 64
    elif mutation == "head_fact":
        second["context"]["head_fact_id"] = "0" * 64
    elif mutation == "identity":
        second["context"]["currency"] = "USD"
    elif mutation == "timezone":
        second["context"]["timezone"] = "Asia/Shanghai"
    elif mutation == "venue":
        second["context"]["venue"] = "XSHG"
    elif mutation == "future_capture":
        second["captured_at"] = fixture.checked_at + timedelta(days=1)
    elif mutation == "backward_id":
        second["id"] = 2
    elif mutation == "broken_edge":
        second["before"]["last_input_hash"] = "0" * 64
    else:
        second["context"]["head_state_hash"] = "0" * 64
    assert prove(fixture, events=[fixture.source, second]).status == "unverified"


def test_later_mutable_account_head_and_unread_new_facts_cannot_change_old_proof():
    fixture = fixture_case()
    old = prove(fixture)
    fixture.row.revision = 999
    fixture.row.state_hash = "0" * 64
    fixture.row.projection = {"untrusted": True}
    session = Session(fixture)
    session.rows[SimulationFact, "newer"] = Row(
        id="newer", account_id=fixture.row.id, sequence=999, operation="unknown"
    )
    assert prove(fixture, session=session) == old
    assert all("simulation_accounts.revision" not in query for query, _ in session.reads)


@pytest.mark.parametrize("value", [None, [], {}, [None], [True]])
def test_malformed_or_empty_source_has_no_native_exception(value):
    fixture = fixture_case(cash=True)
    result = results.prove_corporate_result(Session(fixture), value, checked_at=fixture.checked_at)
    assert result.reason == "SOURCE_UNRECOGNIZED"


def test_unknown_exception_text_is_never_public():
    fixture = fixture_case()
    session = Session(fixture)
    session.failure = RuntimeError("postgresql://private:password@secret/db?token=secret")
    result = prove(fixture, session=session)
    assert result.reason == "PREFIX_UNAVAILABLE"
    assert "secret" not in result.model_dump_json() and "password" not in result.model_dump_json()
    assert all(
        value is None
        for key, value in result.model_dump().items()
        if key not in {"status", "reason", "source_event_id", "verification"}
    )


def test_compiled_proof_receipt_query_has_only_immutable_columns():
    statement = select(
        *(getattr(SimulationActionEvidence, name) for name in results._RECEIPT_FIELDS)
    )
    sql = str(statement)
    assert "action_jobs" not in sql and "FOR UPDATE" not in sql
    assert set(statement.selected_columns.keys()) == set(results._RECEIPT_FIELDS)
