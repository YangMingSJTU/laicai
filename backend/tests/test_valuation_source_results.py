"""Real detached report replay and SQL spies; no database or resource access."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace as Row

import pytest
from sqlalchemy import select
from test_confirmation_source_results import Session as PrefixSession
from test_confirmation_source_results_fixtures import _command, _fact, _response
from test_valuation_source_results_fixtures import fixture_case

from laicai.execution import (
    accounts,
    corporate_service,
    evidence,
    replay,
    valuation_audit,
    valuation_jobs,
    valuation_service,
    valuation_sources,
)
from laicai.execution.models import SimulationCommand, SimulationFact
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.market.models import BarRevision, DataSnapshot, Observation, SnapshotBar
from laicai.platform import valuation_source_results as results
from laicai.platform.valuation_source_contract import ValuationSourceEvent
from laicai.platform.valuation_transition_contract import head_fingerprint


@pytest.fixture(autouse=True)
def no_live_state_lock_source_or_write(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("mutable job, lock, source or financial writer forbidden")

    for module, names in (
        (
            accounts,
            ("_row", "_reconstruct", "read_account", "confirm_order", "_append", "_command"),
        ),
        (corporate_service, ("refresh", "guard_order", "_store")),
        (evidence, ("latest_evidence", "register_evidence")),
        (valuation_service, ("refresh", "history")),
        (valuation_sources, ("load", "_load")),
        (valuation_audit, ("verify",)),
        (valuation_jobs, ("scan", "dispatch", "locked_job", "update_job")),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)


class Session(PrefixSession):
    def __init__(self, fixture):
        super().__init__(fixture)
        self.rows[SimulationValuationReport, fixture.report.id] = fixture.report
        self.rows.update(fixture.market_rows)

    def _read(self, statement):
        super()._read(statement)
        assert "valuation_jobs" not in str(statement)

    def execute(self, statement):
        if statement.column_descriptions[0]["entity"] is SimulationValuationReport:
            self._read(statement)
            assert set(statement.selected_columns.keys()) == set(results._REPORT_FIELDS)
            row = self.rows.get((SimulationValuationReport, statement.compile().params["id_1"]))
            value = (
                None
                if row is None
                else {name: getattr(row, name) for name in results._REPORT_FIELDS}
            )
            return Row(mappings=lambda: Row(one_or_none=lambda: value))
        return super().execute(statement)

    def get(self, model, identifier):
        if model in {DataSnapshot, BarRevision}:
            self._read(select(model))
            return self.rows.get((model, identifier))
        return super().get(model, identifier)

    def scalar(self, statement):
        if str(statement) == "SELECT current_database()":
            return super().scalar(statement)
        self._read(statement)
        model = statement.column_descriptions[0]["entity"]
        parameters = statement.compile().params
        assert model in {SnapshotBar, Observation}
        for (kind, _identifier), row in self.rows.items():
            if kind is not model:
                continue
            matched = True
            for key, value in parameters.items():
                if key.startswith("param_"):
                    continue
                name = key.rsplit("_", 1)[0]
                actual = getattr(row, name)
                matched = matched and (
                    actual <= value if name == "observed_at" else actual == value
                )
            if matched:
                return row.bar_id if model is SnapshotBar else row.id
        return None


def prove(fixture, *, events=None, fault=None, session=None, checked_at=None):
    return results.prove_valuation_result(
        session or Session(fixture),
        fixture.events if events is None else events,
        fault=fault,
        checked_at=checked_at or fixture.checked_at,
    )


def reseal(fixture):
    """Rehash a deliberately invalid semantic report to reach deeper guards."""
    report = fixture.report
    report.state_hash = replay.digest(report.account_payload)
    report.input_hash = replay.digest(report.inputs)
    report.manifest_hash = replay.digest(report.manifest)
    report.id = replay.digest(
        valuation_service._identity(
            fixture.row,
            report.account_revision,
            report.state_hash,
            report.as_of,
            report.input_hash,
            report.manifest_hash,
        )
    )
    report.payload.update(
        report_id=report.id,
        account_revision=report.account_revision,
        account_state_hash=report.state_hash,
        as_of=replay.encode(report.as_of),
        known_at=replay.encode(report.known_at),
        published_at=replay.encode(report.recorded_at),
        status=report.status,
    )
    report.payload_hash = replay.digest(report.payload)
    fixture.source["after"].update(last_input_hash=report.input_hash, last_report_id=report.id)


def fault(fixture, *, at=None, revision=None):
    revision = fixture.row.revision if revision is None else revision
    return dict(
        origin="source",
        source_event_id=1,
        platform_event_id=None,
        status="blocked",
        reason_code="VALUATION_PROVIDER_UNAVAILABLE",
        occurred_at=at or fixture.source_checked - timedelta(microseconds=1),
        head_revision=revision,
        checked_revision=revision,
    )


@pytest.mark.parametrize(
    "options", [{}, {"cash": True}, {"benchmark": True}, {"older_prefix": True}]
)
def test_real_frozen_report_prefix_replays_without_current_head_or_mutation(options):
    fixture = fixture_case(**options)
    session = Session(fixture)
    before = deepcopy((vars(fixture.row), vars(fixture.report)))
    result = prove(fixture, session=session)
    assert result.status == "verified", result
    assert result.reason == "VERIFIED" and result.outcome == "ready_report"
    assert result.checked_revision == fixture.row.revision
    assert result.report.account_revision == fixture.report.account_revision
    assert result.source_checked_at == fixture.source_checked
    assert result.report.recorded_at == fixture.report.recorded_at
    assert result.head_fingerprint == head_fingerprint(
        ValuationSourceEvent.model_validate(fixture.source)
    )
    assert result.verification == "captured_check_and_reproduced_report"
    assert before == (vars(fixture.row), vars(fixture.report))
    public = result.model_dump_json()
    assert fixture.row.id not in public
    assert not any(fact.id in public for fact in fixture.facts)
    assert "account_payload" not in public and "accepted_prices" not in public
    if options.get("benchmark"):
        assert fixture.owner.id not in public and fixture.pair.id not in public
    if options.get("older_prefix"):
        assert result.report.account_revision == 0 < result.checked_revision == 1


@pytest.mark.parametrize("change", ["first", "changed", "unchanged"])
def test_reference_change_describes_pointer_not_report_creation(change):
    fixture = fixture_case()
    if change != "first":
        before = deepcopy(fixture.source["after"])
        before["last_checked_at"] -= timedelta(microseconds=1)
        if change == "changed":
            before["last_report_id"] = "a" * 64
        fixture.source.update(operation="update", before=before)
    assert prove(fixture).reference_change == change


def test_same_original_report_is_valid_after_later_true_check_without_retiming_inputs():
    fixture = fixture_case()
    old = deepcopy(vars(fixture.report))
    first = deepcopy(fixture.source)
    second = deepcopy(first)
    second.update(id=first["id"] + 1, operation="update", before=first["after"])
    second["after"]["last_checked_at"] += timedelta(minutes=1)
    second["after"]["next_check_at"] += timedelta(minutes=1)
    second["captured_at"] += timedelta(minutes=1)
    result = prove(
        fixture, events=[first, second], checked_at=fixture.checked_at + timedelta(minutes=1)
    )
    assert result.status == "verified" and result.reference_change == "unchanged"
    assert result.source_checked_at > result.report.recorded_at
    assert vars(fixture.report) == old


@pytest.mark.parametrize("status", ["waiting", "incomplete", "blocked", "unknown"])
def test_latest_nonready_never_falls_back_to_prior_ready_report(status):
    fixture = fixture_case()
    old = deepcopy(fixture.source)
    newest = deepcopy(old)
    newest.update(id=4, operation="update", before=old["after"])
    newest["after"]["status"] = status
    newest["after"]["last_checked_at"] += timedelta(microseconds=1)
    newest["captured_at"] += timedelta(microseconds=1)
    session = Session(fixture)
    result = prove(fixture, events=[old, newest], session=session)
    assert result.reason == "INCOMPLETE_RESULT" and result.report is None
    assert result.source_event_id == 4 and session.reads == []


def test_initial_never_checked_waiting_has_no_fictitious_result_or_reads():
    fixture = fixture_case(cash=True)
    for name in ("last_seen_revision", "last_input_hash", "last_report_id", "last_checked_at"):
        fixture.source["after"][name] = None
    fixture.source["after"]["status"] = "waiting"
    session = Session(fixture)
    result = prove(fixture, session=session)
    assert result.reason == "INCOMPLETE_RESULT" and session.reads == []


@pytest.mark.parametrize("delta", [timedelta(0), timedelta(microseconds=1)])
def test_ready_must_be_strictly_after_fault_not_merely_after_report(delta):
    fixture = fixture_case()
    session = Session(fixture)
    result = prove(
        fixture, fault=fault(fixture, at=fixture.source_checked + delta), session=session
    )
    assert result.reason == "CHECK_NOT_AFTER_REFERENCE" and session.reads == []
    assert result.report is None and result.prefix_fingerprint is None


def test_report_may_predate_fault_and_sampled_fault_can_have_unknown_revision():
    fixture = fixture_case()
    assert prove(fixture, fault=fault(fixture)).status == "verified"
    sample = dict(
        origin="sample",
        source_event_id=None,
        platform_event_id="a" * 64,
        status="sampled_notice",
        reason_code="ACCOUNT_JOB_BLOCKED",
        occurred_at=fixture.source_checked - timedelta(microseconds=1),
        head_revision=None,
        checked_revision=None,
    )
    assert fixture.report.recorded_at < sample["occurred_at"]
    assert prove(fixture, fault=sample).status == "verified"


@pytest.mark.parametrize("change", ["clock", "revision", "event"])
def test_fault_cannot_belong_to_future_check_or_higher_head(change):
    fixture = fixture_case()
    value = fault(fixture)
    if change == "clock":
        value["occurred_at"] = fixture.source_checked
    elif change == "revision":
        value["head_revision"] = value["checked_revision"] = fixture.row.revision + 1
    else:
        value["source_event_id"] = fixture.source["id"]
    session = Session(fixture)
    assert prove(fixture, fault=value, session=session).reason == "CHECK_NOT_AFTER_REFERENCE"
    assert session.reads == []


@pytest.mark.parametrize("which", ["context", "id", "clock", "edge", "order"])
def test_delivered_prefix_identity_and_edges_are_exact(which):
    fixture = fixture_case()
    first = deepcopy(fixture.source)
    second = deepcopy(first)
    second.update(id=4, operation="update", before=deepcopy(first["after"]))
    second["after"]["last_checked_at"] += timedelta(microseconds=1)
    if which == "context":
        second["context"]["binding_hash"] = "a" * 64
    elif which == "id":
        second["id"] = first["id"]
    elif which == "clock":
        second["captured_at"] = fixture.checked_at + timedelta(days=1)
    elif which == "edge":
        second["before"]["last_report_id"] = "a" * 64
    else:
        first, second = second, first
    session = Session(fixture)
    assert prove(fixture, events=[first, second], session=session).status == "unverified"
    assert session.reads == []


@pytest.mark.parametrize("which", ["hash", "fact", "seen", "oversize"])
def test_captured_head_is_fixed_and_matches_replayed_prefix(which):
    fixture = fixture_case()
    if which == "hash":
        fixture.source["context"]["head_state_hash"] = "a" * 64
    elif which == "fact":
        fixture.source["context"]["head_fact_id"] = "a" * 64
    elif which == "seen":
        fixture.source["after"]["last_seen_revision"] -= 1
    else:
        fixture.source["context"]["head_revision"] = fixture.source["after"][
            "last_seen_revision"
        ] = results.prefix.MAX_FACTS + 1
    assert prove(fixture).status == "unverified"


@pytest.mark.parametrize("which", ["missing", "account", "operation", "state", "payload"])
def test_command_and_fact_integrity_is_part_of_valuation_proof(which):
    fixture = fixture_case()
    session = Session(fixture)
    command = fixture.commands[-1]
    if which == "missing":
        session.rows.pop((SimulationCommand, command.key))
    elif which == "account":
        command.account_id = fixture.owner.id if hasattr(fixture, "owner") else "not-owner"
    elif which == "operation":
        command.operation = "archive"
    elif which == "state":
        command.response["state_hash"] = "a" * 64
    else:
        fixture.facts[-1].payload["order_id"] = "a" * 64
    assert prove(fixture, session=session).status == "unverified"


@pytest.mark.parametrize("bad", ["future", "naive", "string", "none"])
def test_all_fixed_head_facts_have_real_recording_time_before_capture(bad):
    fixture = fixture_case()
    fixture.facts[0].recorded_at = {
        "future": fixture.source["captured_at"] + timedelta(microseconds=1),
        "naive": fixture.checked_at.replace(tzinfo=None),
        "string": fixture.checked_at.isoformat(),
        "none": None,
    }[bad]
    assert prove(fixture).reason == "PREFIX_UNAVAILABLE"


@pytest.mark.parametrize(
    "field", ["input_hash", "manifest_hash", "payload_hash", "state_hash", "id"]
)
def test_report_raw_hash_tampering_never_becomes_ready(field):
    fixture = fixture_case()
    setattr(fixture.report, field, "a" * 64)
    assert prove(fixture).status == "unverified"


@pytest.mark.parametrize("field", ["account_id", "binding_hash", "account_revision", "sequence"])
def test_report_identity_revision_and_sequence_are_strict(field):
    fixture = fixture_case()
    setattr(
        fixture.report,
        field,
        {
            "account_id": "not-owner",
            "binding_hash": "a" * 64,
            "account_revision": 3,
            "sequence": True,
        }[field],
    )
    assert prove(fixture).reason == "IDENTITY_MISMATCH"


@pytest.mark.parametrize("field", ["as_of", "known_at", "recorded_at"])
def test_original_report_clocks_cannot_be_future_or_naive(field):
    fixture = fixture_case()
    setattr(fixture.report, field, fixture.source_checked + timedelta(days=1))
    assert prove(fixture).reason == "IDENTITY_MISMATCH"
    setattr(fixture.report, field, fixture.checked_at.replace(tzinfo=None))
    assert prove(fixture).reason == "IDENTITY_MISMATCH"


def test_rehashed_wrong_amounts_fail_actual_pure_reproduction():
    fixture = fixture_case()
    fixture.report.payload["components"]["equity"] = "999999"
    reseal(fixture)
    assert prove(fixture).reason == "HASH_MISMATCH"


@pytest.mark.parametrize("kind", ["incomplete", "reasons"])
def test_old_complete_pointer_cannot_authorize_incomplete_report(kind):
    fixture = fixture_case()
    if kind == "incomplete":
        fixture.report.status = "incomplete"
    else:
        fixture.report.payload["reasons"] = [{"code": "PRICE_MISSING"}]
    reseal(fixture)
    assert prove(fixture).reason == "INCOMPLETE_RESULT"


def test_manifest_mismatch_is_closed_even_when_report_hashes_are_self_consistent():
    fixture = fixture_case()
    fixture.report.manifest["contract"] = "old-runtime"
    reseal(fixture)
    assert prove(fixture).reason == "RUNTIME_UNAVAILABLE"


@pytest.mark.parametrize(
    "kind",
    ["supplied", "accepted", "registry", "duplicate", "expired", "future", "calendar", "actions"],
)
def test_rehashed_report_inputs_must_close_against_original_frozen_authorization(kind):
    fixture = fixture_case()
    inputs = fixture.report.inputs
    if kind == "supplied":
        inputs["supplied"]["prices"] = []
    elif kind == "accepted":
        inputs["accepted_prices"][0]["price"]["amount"] = "12"
    elif kind == "registry":
        inputs["registry"] = []
    elif kind == "duplicate":
        inputs["registry"].append(deepcopy(inputs["registry"][0]))
    elif kind == "expired":
        inputs["registry"][0]["valid_through"] = replay.encode(fixture.report.known_at)
    elif kind == "future":
        inputs["registry"][0]["approved_at"] = replay.encode(
            fixture.report.known_at + timedelta(seconds=1)
        )
    elif kind == "calendar":
        inputs["supplied"]["as_of"] = replay.encode(fixture.report.as_of - timedelta(seconds=1))
    else:
        inputs["accepted_actions"] = None
    reseal(fixture)
    assert prove(fixture).reason == "INPUT_UNVERIFIED"


@pytest.mark.parametrize("kind", ["bar", "member", "publication", "future", "raw", "currency"])
def test_original_price_requires_exact_immutable_publication_and_membership(kind):
    fixture = fixture_case()
    session = Session(fixture)
    if kind == "bar":
        session.rows.pop((BarRevision, fixture.bar.id))
    elif kind == "member":
        fixture.member.bar_id = "a" * 64
    elif kind == "publication":
        session.rows.pop((Observation, fixture.publication.id))
    elif kind == "future":
        fixture.publication.observed_at = fixture.report.known_at + timedelta(microseconds=1)
    elif kind == "raw":
        fixture.bar.price_basis = "adjusted"
    else:
        fixture.bar.currency = "USD"
    assert prove(fixture, session=session).reason == "INPUT_UNVERIFIED"


def test_later_same_timestamp_fact_and_mutable_cache_do_not_enter_old_captured_head():
    fixture = fixture_case()
    before = prove(fixture)
    current, fact = _fact(
        fixture.current,
        "archive",
        {"archived": True},
        key="archive-after-valuation",
        at=fixture.facts[-1].processed_at,
        sequence=3,
    )
    fact.recorded_at = fixture.checked_at + timedelta(days=1)
    fixture.facts.append(fact)
    fixture.commands.append(
        _command(
            fact.command_key, "archive", {}, _response(fixture.row, current, 3, fact.processed_at)
        )
    )
    fixture.row.revision = 3
    fixture.row.projection = {"untrusted_latest": True}
    fixture.row.state_hash = "not-the-captured-head"
    assert prove(fixture) == before


def test_fixed_head_suffix_cannot_be_omitted_if_it_changes_valuation_selection():
    fixture = fixture_case()
    current, fact = _fact(
        fixture.current,
        "archive",
        {"archived": True},
        key="archive-before-check",
        at=fixture.facts[-1].processed_at,
        sequence=3,
    )
    fixture.facts.append(fact)
    fixture.commands.append(
        _command(
            fact.command_key, "archive", {}, _response(fixture.row, current, 3, fact.processed_at)
        )
    )
    fixture.source["context"].update(
        head_revision=3, head_state_hash=fact.result_hash, head_fact_id=fact.id
    )
    fixture.source["after"]["last_seen_revision"] = 3
    assert prove(fixture).reason == "HASH_MISMATCH"


@pytest.mark.parametrize("raw", [None, [], {}, [None], [{"contract": "old"}]])
def test_bad_sources_are_closed_without_reads(raw):
    fixture = fixture_case()
    session = Session(fixture)
    assert (
        results.prove_valuation_result(session, raw, checked_at=fixture.checked_at).status
        == "unverified"
    )
    assert session.reads == []


def test_unknown_errors_never_expose_private_diagnostic_or_financial_anchors():
    fixture = fixture_case()
    session = Session(fixture)
    session.failure = RuntimeError("postgresql://private/password?token=PRIVATE")
    result = prove(fixture, session=session)
    assert result.reason == "PREFIX_UNAVAILABLE"
    assert "PRIVATE" not in result.model_dump_json()
    assert result.report is None and result.head_fingerprint is None


@pytest.mark.parametrize("missing", ["report", "fact", "release", "opening"])
def test_missing_immutable_references_are_not_replaced_from_current_state(missing):
    from laicai.execution.models import SimulationOpenEvidence
    from laicai.research.strategies.models import StrategyRelease

    fixture = fixture_case()
    session = Session(fixture)
    key = {
        "report": (SimulationValuationReport, fixture.report.id),
        "fact": (SimulationFact, fixture.facts[0].id),
        "release": (StrategyRelease, fixture.release.id),
        "opening": (SimulationOpenEvidence, fixture.opening.id),
    }[missing]
    session.rows.pop(key)
    result = prove(fixture, session=session)
    assert result.status == "unverified" and result.report is None


@pytest.mark.parametrize("target", ["actual", "visible", "pair", "binding", "release"])
def test_hidden_benchmark_proof_needs_exact_private_immutable_identity(target):
    fixture = fixture_case(benchmark=True)
    if target == "actual":
        fixture.source["run_id"] = fixture.source["context"]["account_id"] = fixture.owner.id
    elif target == "visible":
        fixture.source["context"]["visible_account_id"] = "00000000-0000-0000-0000-000000000001"
    elif target == "pair":
        fixture.source["context"]["pair_id"] = "a" * 64
    elif target == "binding":
        fixture.row.binding["initial_cash"] = "1"
    else:
        fixture.release.code_hash = "a" * 64
    assert prove(fixture).status == "unverified"


def test_fact_transaction_time_can_precede_business_processing_and_equal_capture():
    fixture = fixture_case()
    fixture.facts[0].recorded_at = fixture.facts[0].processed_at - timedelta(days=1)
    fixture.facts[1].recorded_at = fixture.source["captured_at"]
    assert prove(fixture).status == "verified"


def test_historical_test_business_report_time_is_not_sql_fact_recording_time():
    fixture = fixture_case()
    for fact in fixture.facts:
        fact.recorded_at = fixture.source["captured_at"]
        assert fact.recorded_at > fixture.report.recorded_at
    assert prove(fixture).status == "verified"


def test_accepted_receipts_preserve_exact_normalized_supplied_encoding():
    fixture = fixture_case()
    fixture.report.inputs["accepted_prices"][0]["price"]["amount"] = "11.0"
    reseal(fixture)
    assert prove(fixture).reason == "INPUT_UNVERIFIED"


def test_recheck_finish_is_not_original_input_authorization_time():
    fixture = fixture_case()
    # The actual input load was authorized at original known_at. A finish one
    # second later can cross freshness policy without rewriting that load time.
    for policy in fixture.report.inputs["registry"]:
        policy["valid_through"] = replay.encode(fixture.report.known_at + timedelta(microseconds=1))
    reseal(fixture)
    assert fixture.source_checked > fixture.report.known_at + timedelta(microseconds=1)
    assert prove(fixture).status == "verified"


@pytest.mark.parametrize("field", ["accepted_prices", "registry", "reasons"])
def test_input_collections_are_bounded_before_their_decoder(field, monkeypatch):
    fixture = fixture_case()
    monkeypatch.setattr(results, "MAX_INPUT_ROWS", 3)
    fixture.report.inputs[field] = [None] * 4
    reseal(fixture)

    def forbidden(*_args, **_kwargs):
        pytest.fail("unbounded collection reached decoder")

    monkeypatch.setattr(valuation_audit, "_inputs", forbidden)
    assert prove(fixture).reason == "INPUT_UNVERIFIED"


def test_database_identity_gate_and_models_are_strict_without_current_job_queries():
    fixture = fixture_case()
    session = Session(fixture)
    session.database = "laicai_local_20261020"
    assert prove(fixture, session=session).status == "unverified"
    models = [ValuationSourceEvent.model_validate(row) for row in fixture.events]
    session = Session(fixture)
    assert prove(fixture, session=session, events=models) == prove(fixture)
    assert any(
        "sequence <=" in sql and parameters["sequence_1"] == fixture.context["head_revision"]
        for sql, parameters in session.reads
        if isinstance(parameters, dict)
    )
    assert all("valuation_jobs" not in sql for sql, _parameters in session.reads)


@pytest.mark.parametrize("field", ["head_state_hash", "head_fact_id"])
def test_same_revision_sources_cannot_disagree_on_immutable_head(field):
    fixture = fixture_case()
    first = deepcopy(fixture.source)
    second = deepcopy(first)
    first["context"][field] = "a" * 64
    second.update(id=4, operation="update", before=deepcopy(first["after"]))
    second["after"]["last_checked_at"] += timedelta(microseconds=1)
    session = Session(fixture)
    assert prove(fixture, events=[first, second], session=session).reason == "IDENTITY_MISMATCH"
    assert session.reads == []
