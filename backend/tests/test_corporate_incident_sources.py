"""Captured synthetic action receipts and fake SQL; no database or producers."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from test_account_job_alerts import HIDDEN, OWNER
from test_execution_readiness import inputs
from test_valuation_incident_sources import NOW, PRIVATE, Session, after
from test_valuation_incident_sources import fixture as valuation_fixture

from laicai.execution import (
    corporate_actions,
    corporate_service,
    corporate_sources,
    readiness,
    replay,
)
from laicai.platform import account_job_alerts
from laicai.platform import corporate_incident_sources as sources
from laicai.platform import incident_contract as contract
from laicai.platform.incident_schemas import IncidentBinding, IncidentRow, IncidentSnapshot


def reseal(row, receipt):
    receipt["input_hash"] = replay.digest(receipt["payload"])
    receipt["id"] = replay.digest(
        {"account_id": receipt["account_id"], "input_hash": receipt["input_hash"]}
    )
    row["last_input_hash"] = receipt["input_hash"]


def fixture(*, benchmark=False, revision=2):
    row, _, _ = valuation_fixture(benchmark=benchmark, revision=revision)
    row.pop("last_report_id")
    _, bundle, registry = inputs()
    created = row["account_created_at"]
    proof = replace(
        bundle.actions.proof,
        evidence_id=PRIVATE,
        instrument_id=row["instrument_id"],
        covered_from=created - timedelta(days=1),
        covered_through=NOW + timedelta(days=10),
        as_of=NOW - timedelta(hours=3),
        available_at=NOW - timedelta(hours=3) + timedelta(minutes=1),
        recorded_at=NOW - timedelta(hours=3) + timedelta(minutes=2),
    )
    evidence = replace(bundle.actions, proof=proof)
    approval = replace(
        next(item for item in registry.approvals if item.category == "actions"),
        instrument_id=row["instrument_id"],
        approved_at=created - timedelta(hours=1),
        valid_from=proof.covered_from,
        valid_through=proof.covered_through,
        max_age=timedelta(days=30),
        normalized_payload_hash=readiness.evidence_digest(evidence),
    )
    supplied = corporate_sources.CorporateInput(evidence, ())
    final = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        proof.source_id,
        row["instrument_id"],
        row["currency"],
        created - timedelta(hours=1),
        proof.covered_from,
        proof.covered_through,
    )
    _, payload = corporate_sources.validate(
        supplied,
        row=SimpleNamespace(
            **{
                "id": row["account_id"],
                "instrument_id": row["instrument_id"],
                "currency": row["currency"],
                "created_at": created,
                "data_mode": "fixture",
            }
        ),
        identity=SimpleNamespace(
            id=row["instrument_id"], venue="TEST", currency="CNY", timezone="UTC"
        ),
        now=row["last_checked_at"],
        registry=readiness.TrustedRegistry((approval,), registry.known_cases),
        finalization_approvals=(final,),
    )
    receipt = {
        "account_id": row["account_id"],
        "payload": payload,
        **{
            name: getattr(proof, name)
            for name in (
                "instrument_id",
                "currency",
                "source_id",
                "data_mode",
                "covered_from",
                "covered_through",
                "available_at",
                "recorded_at",
            )
        },
    }
    reseal(row, receipt)
    old = deepcopy(row)
    old.update(
        status="blocked",
        reason_code="CORPORATE_EVIDENCE_MISSING",
        last_checked_at=NOW - timedelta(minutes=30),
        next_check_at=NOW - timedelta(minutes=15),
    )
    item = account_job_alerts._project(
        old, kind="corporate_action", scope="fixture", checked_at=NOW
    )
    binding = IncidentBinding(
        source_scope="fixture",
        source_type="task",
        source_key="corporate_action",
        source_id=item["id"],
        instrument_id=item["instrument_id"],
    )
    target = IncidentRow(
        incident_id=contract.binding_id(binding),
        binding=binding,
        first_detected_at=NOW - timedelta(minutes=20),
        version=1,
        event_id="1" * 64,
        state="waiting",
        snapshot=IncidentSnapshot(task=item, scan=None, monitor=None),
        source_occurred_at=item["occurred_at"],
        detected_at=NOW - timedelta(minutes=20),
        recorded_at=NOW - timedelta(minutes=20),
        acknowledgement=None,
        history_terminal=False,
    )
    return row, receipt, target


@pytest.fixture(autouse=True)
def no_source_or_financial_write(monkeypatch):
    forbidden = Mock(side_effect=AssertionError("No producer, phases, replay or financial write"))
    monkeypatch.setattr(corporate_service, "refresh", forbidden)
    monkeypatch.setattr(corporate_service, "_choose", forbidden)
    monkeypatch.setattr(corporate_sources, "load", forbidden)
    monkeypatch.setattr(corporate_actions, "apply", forbidden)
    monkeypatch.setattr(corporate_sources, "TRUSTED_REGISTRY", readiness.TrustedRegistry())
    monkeypatch.setattr(corporate_sources, "FINALIZATION_APPROVALS", ())


def collect(row, receipt, target, *, at=NOW):
    return sources.collect_corporate_candidates(
        Session([row], [receipt]), scope="fixture", checked_at=at, targets=[target]
    )


def unverified(result, target, *, at=NOW):
    assert len(result) == 1
    finding = result[0]
    contract.validate_finding(finding, detected_at=at)
    evidence = finding.snapshot.corporate
    assert finding.state == "unverified" and finding.source_occurred_at is None
    assert finding.binding == target.binding and evidence.object_id == OWNER
    assert evidence.reference_kind == "platform_observation" and evidence.reference_at == at
    assert evidence.reason_code == "CORPORATE_RECOVERY_UNVERIFIED"
    assert evidence.source_checked_at is evidence.next_check_at is None
    assert evidence.checked_revision is evidence.receipt is None
    public = finding.model_dump_json()
    assert PRIVATE not in public and HIDDEN not in public
    return finding


@pytest.mark.parametrize("benchmark", [False, True])
@pytest.mark.parametrize("revision", [0, 2])
def test_exact_ready_checks_old_sealed_reference_without_reauthorizing_registry(
    benchmark, revision
):
    row, receipt, target = fixture(benchmark=benchmark, revision=revision)
    result = collect(row, receipt, target)
    assert len(result) == 1
    finding = result[0]
    contract.validate_finding(finding, detected_at=NOW)
    evidence = finding.snapshot.corporate
    assert finding.state == "recovered" and evidence.verification == "verified"
    assert evidence.object_id == OWNER and evidence.checked_revision == revision
    assert evidence.account_role == ("benchmark" if benchmark else "strategy")
    assert evidence.receipt.receipt_id == receipt["id"]
    assert evidence.receipt.input_hash == row["last_input_hash"]
    assert evidence.receipt.recorded_at < target.snapshot.task.occurred_at
    assert evidence.receipt.verification == "hash_and_metadata"
    assert evidence.source_checked_at == row["last_checked_at"]
    assert evidence.next_check_at < NOW  # No liveness or current source-validity claim.
    assert receipt["payload"]["actions"] == []  # Explicit complete zero-action evidence.
    assert corporate_sources.TRUSTED_REGISTRY == readiness.TrustedRegistry()
    public = finding.model_dump_json()
    assert PRIVATE not in public and HIDDEN not in public
    assert "finalization_approvals" not in public and "actions-source" not in public


def test_two_batched_selects_plus_actual_database_gate_are_readonly():
    row, receipt, target = fixture()
    session = Session([row], [receipt])
    sources.collect_corporate_candidates(session, scope="fixture", checked_at=NOW, targets=[target])
    assert len(session.statements) == 2 and len(session.scalar_calls) == 2
    sql = [
        str(statement.compile(dialect=postgresql.dialect())).lower()
        for statement in session.statements
    ]
    assert all(
        statement.startswith("select ") and "for update" not in statement for statement in sql
    )
    assert "corporate_incident_current_head" in sql[0]
    assert "corporate_incident_visible_owner" in sql[0] and "left outer join" in sql[0]
    assert "max(simulation_facts.sequence)" in sql[0]
    assert "simulation_facts.payload" not in sql[0] and "simulation_facts.events" not in sql[0]
    assert "desired_state" not in sql[0] and "archived" not in sql[0]
    assert "simulation_action_evidence.payload" in sql[1] and "max(" not in sql[1]
    assert session.statements[1].compile().params["id_1"] == [receipt["id"]]
    session.flush.assert_not_called()
    session.commit.assert_not_called()


def test_only_exact_receipt_is_used_not_a_newer_or_other_account_record():
    row, receipt, target = fixture()
    unrelated = deepcopy(receipt)
    unrelated.update(id="f" * 64, account_id=HIDDEN, recorded_at=NOW)
    session = Session([row], [unrelated, receipt])
    result = sources.collect_corporate_candidates(
        session, scope="fixture", checked_at=NOW, targets=[target]
    )
    assert result[0].snapshot.corporate.receipt.receipt_id == receipt["id"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("reason_code", PRIVATE),
        ("account_id", None),
        ("account_role", "unknown"),
        ("data_mode", "real"),
        ("instrument_id", "TEST:OTHER"),
        ("currency", "USD"),
        ("current_revision", True),
        ("current_revision", -1),
        ("last_seen_revision", 1),
        ("maximum_fact_sequence", 3),
        ("maximum_fact_sequence", False),
        ("current_state_hash", PRIVATE),
        ("binding_hash", "A" * 64),
        ("head_fact_id", PRIVATE),
        ("head_account_id", HIDDEN),
        ("head_sequence", 1),
        ("head_state_hash", "f" * 64),
        ("head_processed_at", NOW),
        ("head_processed_at", NOW.replace(tzinfo=None)),
        ("account_created_at", NOW),
        ("last_checked_at", NOW + timedelta(seconds=1)),
        ("last_checked_at", NOW.replace(tzinfo=None)),
        ("last_checked_at", NOW - timedelta(minutes=30)),
        ("next_check_at", NOW - timedelta(minutes=5)),
        ("initial_cash", Decimal("NaN")),
        ("initial_cash", Decimal("0")),
        ("initial_cash", "100000"),
        ("last_input_hash", PRIVATE),
        ("last_input_hash", [PRIVATE]),
    ],
)
def test_invalid_ready_head_never_becomes_recovered_or_leaks_private_fields(field, value):
    row, receipt, target = fixture()
    row[field] = value
    unverified(collect(row, receipt, target), target)


@pytest.mark.parametrize(
    "field,value",
    [
        ("pair_id", None),
        ("pair_strategy_account_id", HIDDEN),
        ("pair_benchmark_account_id", OWNER),
        ("owner_id", None),
        ("owner_role", "benchmark"),
        ("owner_data_mode", "real"),
        ("owner_instrument_id", "TEST:OTHER"),
        ("owner_currency", "USD"),
        ("pair_created_at", NOW),
        ("owner_created_at", NOW),
    ],
)
def test_invalid_benchmark_relationship_has_no_hidden_identifier(field, value):
    row, receipt, target = fixture(benchmark=True)
    row[field] = value
    unverified(collect(row, receipt, target), target)


@pytest.mark.parametrize(
    "field,value",
    [
        ("account_id", HIDDEN),
        ("instrument_id", "TEST:OTHER"),
        ("currency", "USD"),
        ("source_id", PRIVATE),
        ("data_mode", "real"),
        ("input_hash", "a" * 64),
        ("id", "f" * 64),
        ("covered_from", NOW),
        ("covered_through", NOW - timedelta(days=4)),
        ("available_at", NOW),
        ("recorded_at", NOW),
        ("recorded_at", NOW.replace(tzinfo=None)),
    ],
)
def test_exact_receipt_metadata_is_validated(field, value):
    row, receipt, target = fixture()
    receipt[field] = value
    unverified(collect(row, receipt, target), target)


def test_absent_or_duplicated_sealed_receipt_and_duplicate_ready_rows_are_unverified():
    row, receipt, target = fixture()
    for jobs, receipts in (([row], []), ([row], [receipt, receipt]), ([row, row], [receipt])):
        unverified(
            sources.collect_corporate_candidates(
                Session(jobs, receipts), scope="fixture", checked_at=NOW, targets=[target]
            ),
            target,
        )


@pytest.mark.parametrize(
    "path,value",
    [
        (("contract",), "private-contract"),
        (("unknown",), PRIVATE),
        (("supplied", "unknown"), PRIVATE),
        (("registry", "unknown"), PRIVATE),
        (("supplied", "evidence", "unknown"), PRIVATE),
        (("supplied", "evidence", "proof", "unknown"), PRIVATE),
        (("supplied", "evidence", "proof", "complete"), False),
        (("supplied", "evidence", "proof", "complete"), 1),
        (("supplied", "evidence", "proof", "venue"), "XTEST"),
        (("supplied", "evidence", "proof", "access_mode"), "paid"),
        (("supplied", "evidence", "proof", "as_of"), NOW.isoformat()),
        (("supplied", "evidence", "proof", "as_of"), NOW.replace(tzinfo=None).isoformat()),
        (("supplied", "evidence", "proof", "as_of"), "2026-10-16T17:00:00+08:00"),
        (("valid_until",), (NOW - timedelta(minutes=5)).isoformat()),
        (("valid_until",), (NOW + timedelta(days=11)).isoformat()),
        (("valid_until",), PRIVATE),
        (("actions",), [PRIVATE]),
        (("finalization_approvals",), {}),
        (("supplied", "finalizations"), [None]),
        (("registry", "approvals"), [PRIVATE]),
        (("registry", "known_cases"), "private"),
        (("supplied", "evidence", "events"), {}),
        (("supplied", "evidence", "known_cases"), [PRIVATE]),
    ],
)
def test_even_resealed_bad_envelope_or_source_clocks_are_unverified(path, value):
    row, receipt, target = fixture()
    destination = receipt["payload"]
    for key in path[:-1]:
        destination = destination[key]
    destination[path[-1]] = value
    reseal(row, receipt)
    unverified(collect(row, receipt, target), target)


def test_receipt_source_recording_can_precede_account_opening():
    row, receipt, target = fixture()
    proof = receipt["payload"]["supplied"]["evidence"]["proof"]
    for name, hours in (("as_of", 3), ("available_at", 2), ("recorded_at", 1)):
        value = row["account_created_at"] - timedelta(hours=hours)
        proof[name] = replay.encode(value)
        if name != "as_of":
            receipt[name] = value
    reseal(row, receipt)
    evidence = collect(row, receipt, target)[0].snapshot.corporate
    assert (
        evidence.verification == "verified"
        and evidence.receipt.recorded_at < row["account_created_at"]
    )


def test_receipt_need_only_have_been_valid_at_the_observed_ready_check_not_live_now():
    row, receipt, target = fixture()
    valid_until = row["last_checked_at"] + timedelta(seconds=1)
    receipt["payload"]["valid_until"] = replay.encode(valid_until)
    reseal(row, receipt)
    evidence = collect(row, receipt, target)[0].snapshot.corporate
    assert evidence.verification == "verified" and evidence.receipt.valid_until < NOW


def test_same_raw_future_record_cannot_naturally_become_recovered_as_clock_catches_up():
    row, receipt, target = fixture()
    future = NOW + timedelta(minutes=5)
    row.update(last_checked_at=future, next_check_at=future + timedelta(minutes=1))
    invalid = unverified(collect(row, receipt, target), target)
    rejected = after(target, invalid)
    later = future + timedelta(seconds=1)
    repeated = unverified(collect(row, receipt, rejected, at=later), rejected, at=later)
    assert (
        repeated.snapshot.corporate.record_fingerprint
        == invalid.snapshot.corporate.record_fingerprint
    )
    assert repeated.snapshot.corporate.basis_event_id == rejected.event_id
    row.update(last_checked_at=later, next_check_at=later + timedelta(minutes=1))
    result = collect(row, receipt, rejected, at=later)
    assert result[0].state == "recovered"
    assert result[0].snapshot.corporate.reference_at == NOW


def test_same_invalid_fingerprint_stays_present_for_store_dedupe_not_absence():
    row, receipt, target = fixture()
    row["reason_code"] = PRIVATE
    finding = unverified(collect(row, receipt, target), target)
    rejected = after(target, finding)
    result = collect(row, receipt, rejected, at=NOW + timedelta(minutes=1))
    repeated = unverified(result, rejected, at=NOW + timedelta(minutes=1))
    assert (
        repeated.snapshot.corporate.record_fingerprint
        == finding.snapshot.corporate.record_fingerprint
    )


def test_coherent_already_recovered_ready_skips_but_changed_bad_ready_is_unverified():
    row, receipt, target = fixture()
    finding = collect(row, receipt, target)[0]
    recovered = after(target, finding)
    assert collect(row, receipt, recovered, at=NOW + timedelta(seconds=1)) == []
    row["head_state_hash"] = PRIVATE
    unverified(
        collect(row, receipt, recovered, at=NOW + timedelta(seconds=1)),
        recovered,
        at=NOW + timedelta(seconds=1),
    )


def test_non_utc_database_timestamps_are_normalized_on_detached_copies_only():
    row, receipt, target = fixture(benchmark=True)
    expected = collect(row, receipt, target)[0]
    offset = timezone(timedelta(hours=8))
    for values in (row, receipt):
        for key, value in values.items():
            if hasattr(value, "astimezone"):
                values[key] = value.astimezone(offset)
    original = deepcopy((row, receipt))
    actual = collect(row, receipt, target)[0]
    assert actual == expected
    assert (row, receipt) == original
    assert actual.snapshot.corporate.source_checked_at.tzinfo == UTC


@pytest.mark.parametrize("status", ["ready_missing", "waiting", "blocked"])
def test_nonready_is_omitted_without_guessing_recovery(status):
    row, receipt, target = fixture()
    row["status"] = status
    assert collect(row, receipt, target) == []


def test_missing_job_is_omitted_and_no_new_healthy_stream_is_created():
    _, _, target = fixture()
    session = Session([], [])
    assert (
        sources.collect_corporate_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )
        == []
    )
    assert len(session.statements) == 2


@pytest.mark.parametrize("scope,targets", [("real", True), ("fixture", False)])
def test_no_fixture_target_or_real_scope_does_not_read_financial_tables(scope, targets):
    _, _, target = fixture()
    session = Session([], [])
    assert (
        sources.collect_corporate_candidates(
            session, scope=scope, checked_at=NOW, targets=[target] if targets else []
        )
        == []
    )
    assert session.statements == session.scalar_calls == []


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_test_corporate", "laicai_preview"),
    ],
)
def test_actual_fixture_isolation_is_checked_before_any_job_read(database, connected):
    row, receipt, target = fixture()
    session = Session([row], [receipt], database=database)
    session.connected = connected
    with pytest.raises(contract.IncidentError) as caught:
        sources.collect_corporate_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )
    assert (
        caught.value.code == "INCIDENTS_FIXTURE_ISOLATION_REQUIRED" and caught.value.status == 403
    )
    assert session.statements == []


def test_sql_errors_are_static_unavailable_without_partial_success():
    row, receipt, target = fixture()
    session = Session([row], [receipt])
    session.fail = True
    with pytest.raises(contract.IncidentError) as caught:
        sources.collect_corporate_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )
    assert caught.value.status == 503 and PRIVATE not in str(caught.value)


@pytest.mark.parametrize(
    "at", [NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_platform_input_clock_must_be_strict_utc(at):
    row, receipt, target = fixture()
    with pytest.raises(contract.IncidentError):
        collect(row, receipt, target, at=at)


def test_duplicate_target_is_rejected_and_does_not_write_or_guess_owner():
    row, receipt, target = fixture()
    session = Session([row], [receipt])
    with pytest.raises(contract.IncidentError):
        sources.collect_corporate_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target, target]
        )
    assert session.statements == []
