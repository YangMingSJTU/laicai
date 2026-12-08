"""Private frozen-report fixtures and fake SQL only; never PostgreSQL or producers."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from test_account_job_alerts import HIDDEN, OWNER, job

from laicai.execution import kernel, replay, valuation_service
from laicai.platform import account_job_alerts
from laicai.platform import incident_contract as contract
from laicai.platform import valuation_incident_sources as sources
from laicai.platform.incident_schemas import IncidentBinding, IncidentRow, IncidentSnapshot

NOW = datetime(2026, 10, 16, 10, tzinfo=UTC)
PRIVATE = "postgresql://PRIVATE_PASSWORD@private-host/private-source"
RUNTIME = {
    "contract": "valuation-runtime/v2",
    "account_runtime": {"contract": "forward-account/v7"},
}


def fixture(*, benchmark=False, revision=2, prefix=0):
    created = NOW - timedelta(days=3)
    checked = NOW - timedelta(minutes=5)
    row = job(
        benchmark=benchmark,
        current_revision=revision,
        last_seen_revision=revision,
        account_created_at=created,
        last_checked_at=checked,
        next_check_at=checked + timedelta(minutes=1),
        status="ready",
        reason_code=None,
        initial_cash=Decimal("100000"),
        binding_hash="c" * 64,
        current_state_hash="b" * 64,
        maximum_fact_sequence=revision if revision else None,
        head_fact_id="d" * 64 if revision else None,
        head_account_id=HIDDEN if benchmark and revision else OWNER if revision else None,
        head_sequence=revision if revision else None,
        head_state_hash="b" * 64 if revision else None,
        head_processed_at=checked - timedelta(minutes=1) if revision else None,
        pair_created_at=created if benchmark else None,
        owner_created_at=created if benchmark else None,
    )
    actual = row["account_id"]
    row["binding"] = {
        "data_mode": "fixture",
        "instrument_id": row["instrument_id"],
        "currency": row["currency"],
        "initial_state": "running",
    }
    row["binding_hash"] = replay.digest(row["binding"])
    initial = kernel.Account(actual, "CNY", row["initial_cash"], created)
    account_payload = replay.account_payload(initial)
    state_hash = replay.digest(account_payload)
    if revision == 0:
        row["current_state_hash"] = state_hash
    as_of = NOW - timedelta(hours=2)
    known = as_of + timedelta(minutes=1)
    recorded = known + timedelta(minutes=1)
    inputs = {"private_fixture": PRIVATE}
    identity = SimpleNamespace(id=actual, binding_hash=row["binding_hash"])
    input_hash, manifest_hash = replay.digest(inputs), replay.digest(RUNTIME)
    report_id = replay.digest(
        valuation_service._identity(identity, prefix, state_hash, as_of, input_hash, manifest_hash)
    )
    payload = {
        "contract": "account-valuation/v1",
        "report_id": report_id,
        "account_id": actual,
        "instrument_id": row["instrument_id"],
        "currency": "CNY",
        "data_mode": "fixture",
        "account_revision": prefix,
        "account_state_hash": state_hash,
        "binding_hash": row["binding_hash"],
        "as_of": replay.encode(as_of),
        "known_at": replay.encode(known),
        "published_at": replay.encode(recorded),
        "status": "complete",
        "reasons": [],
        "private_fixture": PRIVATE,
    }
    report = {
        "id": report_id,
        "sequence": 7,
        "account_id": actual,
        "account_revision": prefix,
        "state_hash": state_hash,
        "binding_hash": row["binding_hash"],
        "last_fact_id": "e" * 64 if prefix else None,
        "as_of": as_of,
        "known_at": known,
        "recorded_at": recorded,
        "account_payload": account_payload,
        "inputs": inputs,
        "input_hash": input_hash,
        "manifest": deepcopy(RUNTIME),
        "manifest_hash": manifest_hash,
        "payload": payload,
        "payload_hash": replay.digest(payload),
        "status": "complete",
        "anchor_id": "e" * 64 if prefix else None,
        "anchor_account_id": actual if prefix else None,
        "anchor_sequence": prefix if prefix else None,
        "anchor_state_hash": state_hash if prefix else None,
        "anchor_processed_at": known if prefix else None,
    }
    row.update(last_report_id=report_id, last_input_hash=input_hash)
    old = deepcopy(row)
    old.update(
        status="blocked",
        reason_code="VALUATION_EVIDENCE_MISSING",
        last_checked_at=NOW - timedelta(minutes=30),
        next_check_at=NOW - timedelta(minutes=15),
    )
    item = account_job_alerts._project(
        old, kind="account_valuation", scope="fixture", checked_at=NOW
    )
    binding = IncidentBinding(
        source_scope="fixture",
        source_type="task",
        source_key="account_valuation",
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
    return row, report, target


class Rows(list):
    def mappings(self):
        return self


class Session:
    def __init__(self, jobs, reports, *, database="laicai_test_valuation_incidents"):
        self.jobs, self.reports = jobs, reports
        self.database = self.connected = database
        self.statements, self.scalar_calls = [], []
        self.inside = False
        self.fail = False
        self.flush = Mock(side_effect=AssertionError("No flush"))
        self.commit = Mock(side_effect=AssertionError("No commit"))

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

    def get(self, model, identifier):
        return SimpleNamespace(
            id=identifier, verification_status="fixture", venue="TEST", currency="CNY"
        )

    def scalar(self, statement):
        assert self.inside
        self.scalar_calls.append(str(statement))
        return self.connected

    def execute(self, statement):
        assert self.inside
        self.statements.append(statement)
        if self.fail:
            raise RuntimeError(PRIVATE)
        if len(self.statements) == 1:
            return Rows(deepcopy(self.jobs))
        identifiers = statement.compile().params["id_1"]
        return Rows(deepcopy([row for row in self.reports if row["id"] in identifiers]))


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    manifest = Mock(return_value=deepcopy(RUNTIME))
    monkeypatch.setattr(valuation_service, "manifest", manifest)
    forbidden = Mock(side_effect=AssertionError("No source, replay or financial write"))
    monkeypatch.setattr(valuation_service, "refresh", forbidden)
    monkeypatch.setattr(valuation_service.valuation_sources, "load", forbidden)
    return manifest


def collect(row, report, target, *, at=NOW):
    return sources.collect_valuation_candidates(
        Session([row], [report]), scope="fixture", checked_at=at, targets=[target]
    )


def after(target, finding, *, detected=NOW, state=None):
    value = target.model_dump()
    value.update(
        version=target.version + 1,
        event_id="2" * 64,
        state=state or finding.state,
        snapshot=finding.snapshot.model_dump(),
        source_occurred_at=finding.source_occurred_at,
        detected_at=detected,
        recorded_at=detected,
        acknowledgement=None,
    )
    return IncidentRow.model_validate(value)


@pytest.mark.parametrize("benchmark", [False, True])
@pytest.mark.parametrize("prefix", [0, 1])
def test_exact_ready_can_reuse_an_old_complete_historical_prefix(benchmark, prefix):
    row, report, target = fixture(benchmark=benchmark, prefix=prefix)
    result = collect(row, report, target)
    assert len(result) == 1
    finding = result[0]
    evidence = finding.snapshot.valuation
    contract.validate_finding(finding, detected_at=NOW)
    assert finding.state == "recovered" and finding.binding == target.binding
    assert evidence.object_id == OWNER
    assert evidence.account_role == ("benchmark" if benchmark else "strategy")
    assert evidence.report.report_id == row["last_report_id"]
    assert evidence.report.account_revision == prefix < evidence.checked_revision == 2
    assert evidence.report.recorded_at < target.snapshot.task.occurred_at
    assert evidence.report.verification == "hash_and_anchor"
    assert evidence.source_checked_at == row["last_checked_at"]
    assert evidence.next_check_at < NOW  # Scheduled time is not liveness evidence.
    public = finding.model_dump_json()
    assert PRIVATE not in public and HIDDEN not in public
    assert "account_payload" not in public and "private_fixture" not in public


def test_zero_revision_checks_the_real_opening_and_nullable_fact_anchors():
    row, report, target = fixture(revision=0)
    assert collect(row, report, target)[0].snapshot.valuation.checked_revision == 0


@pytest.mark.parametrize("change", [None, "state", "id", "clock"])
def test_report_at_current_revision_must_be_the_same_exact_current_fact_anchor(change):
    row, report, target = fixture(prefix=2)
    row.update(
        current_state_hash=report["state_hash"],
        head_state_hash=report["state_hash"],
        head_fact_id=report["last_fact_id"],
        head_processed_at=report["anchor_processed_at"],
    )
    if change == "state":
        row.update(current_state_hash="b" * 64, head_state_hash="b" * 64)
    elif change == "id":
        row["head_fact_id"] = "d" * 64
    elif change == "clock":
        row["head_processed_at"] += timedelta(seconds=1)
    assert collect(row, report, target)[0].state == (
        "recovered" if change is None else "unverified"
    )


def test_zero_current_head_cannot_accept_false_maximum_as_a_missing_value():
    row, report, target = fixture(revision=0)
    row["maximum_fact_sequence"] = False
    assert collect(row, report, target)[0].state == "unverified"


def test_current_head_cannot_regress_below_previously_observed_account_head():
    row, report, target = fixture()
    row.update(current_revision=1, last_seen_revision=1, maximum_fact_sequence=1, head_sequence=1)
    assert collect(row, report, target)[0].state == "unverified"


def test_two_batched_queries_are_unlocked_and_runtime_is_checked_once(runtime):
    first = fixture()
    second = fixture(benchmark=True)
    session = Session([first[0], second[0]], [first[1], second[1]])
    result = sources.collect_valuation_candidates(
        session, scope="fixture", checked_at=NOW, targets=[first[2], second[2]]
    )
    assert len(result) == 2 and len(session.statements) == 2
    assert session.scalar_calls == ["SELECT current_database()"] * 3
    runtime.assert_called_once_with()
    sql = [str(query.compile(dialect=postgresql.dialect())).lower() for query in session.statements]
    assert "left outer join simulation_accounts" in sql[0]
    assert "left outer join simulation_benchmark_pairs" in sql[0]
    assert "valuation_incident_visible_owner" in sql[0]
    assert "valuation_incident_current_head" in sql[0]
    assert "max(simulation_facts.sequence)" in sql[0]
    assert "data_mode" in sql[0] and "where" in sql[0]
    assert "last_report_id" in sql[0] and "last_input_hash" in sql[0]
    assert "left outer join simulation_facts as valuation_incident_report_anchor" in sql[1]
    assert "where account_valuations.id in" in sql[1]
    assert "max(" not in sql[1] and "account_valuations.payload" in sql[1]
    assert all(
        forbidden not in query
        for query in sql
        for forbidden in (
            "for update",
            "for share",
            "pg_advisory",
            "projection",
            "archived",
            "desired_state",
            "simulation_facts.events",
            "simulation_facts.payload",
        )
    )
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_no_targets_or_other_scope_cannot_create_a_healthy_baseline(scope, runtime):
    row, report, _target = fixture()
    session = Session([row], [report])
    assert (
        sources.collect_valuation_candidates(session, scope=scope, checked_at=NOW, targets=[]) == []
    )
    assert not session.statements and not session.scalar_calls
    runtime.assert_not_called()


def test_nonempty_real_request_never_reads_fixture_finance(runtime):
    row, report, target = fixture()
    session = Session([row], [report])
    assert (
        sources.collect_valuation_candidates(
            session, scope="real", checked_at=NOW, targets=[target]
        )
        == []
    )
    assert not session.statements and not session.scalar_calls
    runtime.assert_not_called()


@pytest.mark.parametrize("status", ["waiting", "blocked", "incomplete"])
def test_nonready_cursor_is_left_to_original_task_and_absence_projection(status, runtime):
    row, report, target = fixture()
    row["status"] = status
    assert collect(row, report, target) == []
    runtime.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"reason_code": PRIVATE},
        {"account_id": None},
        {"account_role": "unknown"},
        {"data_mode": "real"},
        {"instrument_id": "TEST:other"},
        {"currency": "USD"},
        {"current_revision": True},
        {"current_revision": -1},
        {"last_seen_revision": 1},
        {"last_seen_revision": None},
        {"maximum_fact_sequence": 3},
        {"maximum_fact_sequence": True},
        {"head_fact_id": "bad"},
        {"head_account_id": HIDDEN},
        {"head_sequence": 1},
        {"head_state_hash": "a" * 64},
        {"head_processed_at": NOW},
        {"head_processed_at": NOW.replace(tzinfo=None)},
        {"last_checked_at": NOW + timedelta(seconds=1)},
        {"last_checked_at": NOW.replace(tzinfo=None)},
        {"last_checked_at": NOW - timedelta(minutes=30)},
        {"next_check_at": NOW - timedelta(minutes=6)},
        {"next_check_at": None},
        {"initial_cash": Decimal("NaN")},
        {"initial_cash": "100000"},
        {"last_report_id": PRIVATE},
        {"last_report_id": []},
        {"last_input_hash": "a" * 64},
        {"binding_hash": "a" * 64},
    ],
)
def test_invalid_ready_is_static_unverified_without_untrusted_source_or_report_fields(changes):
    row, report, target = fixture()
    row.update(changes)
    findings = collect(row, report, target)
    assert len(findings) == 1
    item = findings[0]
    evidence = item.snapshot.valuation
    assert item.state == "unverified" and item.source_occurred_at is None
    assert evidence.object_id == OWNER and evidence.reference_kind == "platform_observation"
    assert evidence.reference_at == NOW and evidence.basis_event_id == target.event_id
    assert (
        evidence.source_checked_at
        is evidence.next_check_at
        is evidence.checked_revision
        is evidence.report
        is None
    )
    assert evidence.verification == "unverified"
    assert PRIVATE not in item.model_dump_json()
    contract.validate_finding(item, detected_at=NOW)


@pytest.mark.parametrize(
    "changes",
    [
        {"account_id": HIDDEN},
        {"account_revision": True},
        {"account_revision": 3},
        {"sequence": False},
        {"status": "incomplete"},
        {"known_at": NOW + timedelta(seconds=1)},
        {"recorded_at": NOW},
        {"as_of": NOW.replace(tzinfo=None)},
        {"input_hash": "a" * 64},
        {"manifest_hash": "a" * 64},
        {"payload_hash": "a" * 64},
        {"account_payload": {"private": PRIVATE}},
        {"inputs": {"changed": PRIVATE}},
        {"manifest": {"changed": PRIVATE}},
        {"payload": {"changed": PRIVATE}},
        {"last_fact_id": "f" * 64},
        {"anchor_id": "f" * 64},
    ],
)
def test_corrupted_referenced_report_never_becomes_recovery(changes):
    row, report, target = fixture()
    report.update(changes)
    assert collect(row, report, target)[0].state == "unverified"


@pytest.mark.parametrize(
    "changes",
    [
        {"pair_id": None},
        {"owner_id": None},
        {"owner_role": "benchmark"},
        {"owner_data_mode": "real"},
        {"owner_instrument_id": "TEST:other"},
        {"owner_currency": "USD"},
        {"pair_created_at": NOW},
        {"owner_created_at": NOW},
    ],
)
def test_hidden_benchmark_relation_cannot_be_guessed_or_leaked(changes):
    row, report, target = fixture(benchmark=True)
    row.update(changes)
    finding = collect(row, report, target)[0]
    assert finding.state == "unverified"
    assert HIDDEN not in finding.model_dump_json() and PRIVATE not in finding.model_dump_json()


@pytest.mark.parametrize(
    "changes",
    [
        {"anchor_account_id": HIDDEN},
        {"anchor_sequence": 2},
        {"anchor_state_hash": "a" * 64},
        {"anchor_processed_at": NOW},
    ],
)
def test_exact_historical_prefix_anchor_is_checked_without_replay(changes):
    row, report, target = fixture(prefix=1)
    report.update(changes)
    assert collect(row, report, target)[0].state == "unverified"


def test_fact_booked_after_as_of_but_within_known_time_is_a_legal_prefix():
    row, report, target = fixture(prefix=1)
    assert report["as_of"] < report["anchor_processed_at"] <= report["known_at"]
    assert collect(row, report, target)[0].state == "recovered"


@pytest.mark.parametrize("kind", ["jobs", "reports"])
def test_missing_or_duplicated_references_do_not_hide_a_ready_candidate(kind):
    row, report, target = fixture()
    session = Session(
        [row, row] if kind == "jobs" else [row], [report, report] if kind == "reports" else [report]
    )
    assert (
        sources.collect_valuation_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )[0].state
        == "unverified"
    )
    session = Session([row], [])
    assert (
        sources.collect_valuation_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )[0].state
        == "unverified"
    )


def test_unchanged_future_record_catching_up_to_clock_never_recovers():
    row, report, target = fixture()
    row.update(
        last_checked_at=NOW + timedelta(minutes=5), next_check_at=NOW + timedelta(minutes=20)
    )
    failed = collect(row, report, target)[0]
    previous = after(target, failed)
    later = collect(row, report, previous, at=NOW + timedelta(minutes=10))[0]
    assert later.state == "unverified"
    assert (
        later.snapshot.valuation.record_fingerprint == failed.snapshot.valuation.record_fingerprint
    )
    assert later.snapshot.valuation.reference_at == NOW + timedelta(minutes=10)
    # The candidate remains present; store owns no-op dedupe and preserves the
    # first rejection baseline instead of source-absence not_reported events.
    row.update(
        last_checked_at=NOW + timedelta(minutes=11), next_check_at=NOW + timedelta(minutes=26)
    )
    genuine = collect(row, report, previous, at=NOW + timedelta(minutes=12))[0]
    assert genuine.state == "recovered"
    assert (
        genuine.snapshot.valuation.record_fingerprint
        != failed.snapshot.valuation.record_fingerprint
    )
    assert genuine.snapshot.valuation.reference_at == NOW


def test_different_invalid_records_change_fingerprint_but_never_expose_private_values():
    row, report, target = fixture()
    row["last_input_hash"] = PRIVATE
    first = collect(row, report, target)[0]
    previous = after(target, first)
    row["last_input_hash"] = PRIVATE + "/different"
    second = collect(row, report, previous)[0]
    assert (
        first.snapshot.valuation.record_fingerprint != second.snapshot.valuation.record_fingerprint
    )
    assert PRIVATE not in second.model_dump_json()


def test_already_recovered_valid_ready_is_quiet_but_bad_ready_remains_visible():
    row, report, target = fixture()
    finding = collect(row, report, target)[0]
    previous = after(target, finding)
    assert collect(row, report, previous) == []
    row["last_input_hash"] = PRIVATE
    assert collect(row, report, previous)[0].state == "unverified"


def test_regressed_ready_check_after_recovery_is_unverified_not_silently_healthy():
    row, report, target = fixture()
    [finding] = collect(row, report, target)
    previous = after(target, finding)
    row["last_checked_at"] -= timedelta(seconds=1)
    row["next_check_at"] -= timedelta(seconds=1)
    assert collect(row, report, previous)[0].state == "unverified"


def test_a_not_reported_verified_snapshot_requires_a_new_actual_source_check():
    row, report, target = fixture()
    finding = collect(row, report, target)[0]
    previous = after(target, finding, state="unverified")
    assert collect(row, report, previous)[0].state == "unverified"
    row.update(
        last_checked_at=NOW - timedelta(minutes=1), next_check_at=NOW + timedelta(minutes=14)
    )
    assert collect(row, report, previous)[0].state == "recovered"


def test_runtime_unavailable_or_mismatched_is_not_a_current_ready_proof(runtime):
    row, report, target = fixture()
    runtime.side_effect = RuntimeError(PRIVATE)
    first = collect(row, report, target)[0]
    assert first.state == "unverified" and PRIVATE not in first.model_dump_json()
    runtime.side_effect = None
    runtime.return_value = {"changed": PRIVATE}
    assert collect(row, report, target)[0].state == "unverified"


def test_db_timezone_is_normalized_without_mutating_private_rows_or_fingerprint():
    row, report, target = fixture(prefix=1)
    expected = collect(row, report, target)[0]
    zone = timezone(timedelta(hours=8))
    for values in (row, report):
        for key, value in values.items():
            if isinstance(value, datetime):
                values[key] = value.astimezone(zone)
    before = deepcopy((row, report))
    result = collect(row, report, target)[0]
    assert result == expected and (row, report) == before


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_testing", "laicai_testing"),
        ("laicai_test_sources", "other_test_database"),
    ],
)
def test_actual_fixture_gate_precedes_all_financial_queries(database, connected):
    row, report, target = fixture()
    session = Session([row], [report], database=database)
    session.connected = connected
    with pytest.raises(contract.IncidentError) as error:
        sources.collect_valuation_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )
    assert (error.value.code, error.value.status) == ("INCIDENTS_FIXTURE_ISOLATION_REQUIRED", 403)
    assert not session.statements and session.scalar_calls == ["SELECT current_database()"]


def test_sql_failure_is_static_not_partial_recovery_or_private_exception():
    row, report, target = fixture()
    session = Session([row], [report])
    session.fail = True
    with pytest.raises(contract.IncidentError) as error:
        sources.collect_valuation_candidates(
            session, scope="fixture", checked_at=NOW, targets=[target]
        )
    assert str(error.value) == "INCIDENTS_STORAGE_UNAVAILABLE" and error.value.__suppress_context__
    assert PRIVATE not in str(error.value)


@pytest.mark.parametrize(
    "at", [NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_api_clock_remains_strict_utc(at):
    row, report, target = fixture()
    with pytest.raises(contract.IncidentError):
        collect(row, report, target, at=at)


def test_unrelated_ready_jobs_do_not_request_or_expose_their_report():
    row, report, target = fixture()
    unrelated = deepcopy(row)
    unrelated.update(job_account_id=HIDDEN, account_id=HIDDEN, last_report_id="f" * 64)
    session = Session([row, unrelated], [report])
    result = sources.collect_valuation_candidates(
        session, scope="fixture", checked_at=NOW, targets=[target]
    )
    assert len(result) == 1
    assert session.statements[1].compile().params["id_1"] == [row["last_report_id"]]
