"""Full fixed-prefix comparison proof with detached rows and SELECT-only spies."""

import socket
import subprocess
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta, timezone
from types import SimpleNamespace as Row

import pytest
import sqlalchemy
from test_comparison_source_results_fixtures import MODES, Session, _valuation, fixture_case

from laicai.execution import (
    accounts,
    comparison,
    comparison_jobs,
    comparison_service,
    comparison_sources,
    corporate_service,
    evidence,
    replay,
    valuation_audit,
    valuation_jobs,
    valuation_service,
    valuation_sources,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.execution.resume_gate import registry_payload
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.platform import comparison_source_results as results
from laicai.platform import immutable_valuation_proof as immutable
from laicai.platform.comparison_source_contract import ComparisonSourceEvent
from laicai.platform.comparison_transition_contract import head_fingerprint, valuation_fingerprint


@pytest.fixture(autouse=True)
def no_resource_live_job_lock_source_or_writer(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("resource, mutable job, account lock, source or writer forbidden")

    for module, names in (
        (socket, ("socket", "create_connection")),
        (subprocess, ("Popen", "run")),
        (sqlalchemy, ("create_engine",)),
        (accounts, ("_row", "_reconstruct", "read_account", "_append", "_command")),
        (corporate_service, ("refresh", "guard_order", "_store")),
        (evidence, ("latest_evidence", "register_evidence")),
        (valuation_service, ("refresh", "history")),
        (valuation_sources, ("load", "_load")),
        (valuation_audit, ("verify",)),
        (valuation_jobs, ("scan", "dispatch", "locked_job", "update_job")),
        (comparison_service, ("refresh", "lock_pair", "history", "detail", "watermarks")),
        (comparison_sources, ("load",)),
        (comparison_jobs, ("scan", "dispatch", "locked_job", "update_job")),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)


def prove(fixture, *, session=None, events=None, fault=None, checked_at=None):
    return results.prove_comparison_result(
        session or Session(fixture),
        fixture.events if events is None else events,
        fault=fault,
        checked_at=fixture.checked_at if checked_at is None else checked_at,
    )


def unverified(result, reason=None):
    assert result.status == "unverified", result
    if reason is not None:
        assert result.reason == reason
    payload = result.model_dump(mode="python")
    for name in (
        "outcome",
        "source_checked_at",
        "reference_change",
        "strategy",
        "benchmark",
        "report",
        "quality",
    ):
        assert payload[name] is None


def reseal(fixture):
    """Reach semantic guards, never manufacture a normal source collection."""
    report = fixture.report
    report.input_hash, report.manifest_hash = (
        replay.digest(report.inputs),
        replay.digest(report.manifest),
    )
    report.id = comparison_service._identifier(
        fixture.pair.id, report.input_hash, report.manifest_hash
    )
    report.payload.update(report_id=report.id, status=report.status)
    report.payload_hash = replay.digest(report.payload)
    fixture.source["after"].update(last_input_hash=report.input_hash, last_report_id=report.id)


def rebuild(fixture, *, known_at=None):
    """Real comparison builder/evaluator after an explicitly changed TEST input."""
    report = fixture.report
    session = Session(fixture)
    with session.no_autoflush:
        report.inputs = comparison_service._build_inputs(
            session,
            fixture.pair,
            fixture.rows,
            fixture.facts,
            fixture.heads,
            fixture.watermarks,
            fixture.calendar_proof,
            fixture.blocks,
            known_at=known_at or report.known_at,
        )
    report.payload = comparison.evaluate(report.inputs)
    for side in results.SIDES:
        setattr(report, side + "_watermark", fixture.watermarks[side])
    report.status = report.payload["status"]
    report.payload.update(
        known_at=replay.encode(report.known_at), published_at=replay.encode(report.recorded_at)
    )
    fixture.source["after"].update(
        status="ready" if report.status == "complete" else "incomplete",
        reason_code=None if report.status == "complete" else "COMPARISON_INCOMPLETE",
    )
    reseal(fixture)


def install_valuation(fixture, side, report):
    fixture.valuation_reports = [
        row for row in fixture.valuation_reports if row.account_id != report.account_id
    ] + [report]
    setattr(fixture, side + "_report", report)
    fixture.watermarks[side] = report.sequence
    fixture.source["after"]["last_" + side + "_valuation_sequence"] = report.sequence
    witness = fixture.context[side]
    witness["valuation_sequence"] = report.sequence
    for field in results.VALUATION_ANCHOR_FIELDS:
        witness[field] = getattr(
            report, "id" if field == "valuation_report_id" else field.removeprefix("valuation_")
        )


def fault(fixture, *, at=None):
    return dict(
        origin="source",
        source_event_id=1,
        platform_event_id=None,
        status="blocked",
        reason_code="COMPARISON_PROVIDER_UNAVAILABLE",
        occurred_at=fixture.source_checked - timedelta(microseconds=1) if at is None else at,
        strategy_revision=fixture.rows["strategy"].revision,
        benchmark_revision=fixture.rows["benchmark"].revision,
        strategy_valuation_sequence=fixture.watermarks["strategy"],
        benchmark_valuation_sequence=fixture.watermarks["benchmark"],
    )


@pytest.mark.parametrize("mode", sorted(MODES))
def test_real_complete_and_incomplete_reports_keep_all_points_and_private_identities(mode):
    fixture = fixture_case(mode)
    before = deepcopy((fixture.rows, fixture.facts, fixture.valuation_reports, fixture.report))
    session = Session(fixture)
    result = prove(fixture, session=session)
    assert result.status == "verified", result
    assert result.outcome == ("complete_report" if mode == "complete" else "incomplete_report")
    assert result.report.report_id == fixture.report.id
    assert result.report.sequence == 5 and result.report.recorded_at == fixture.report.recorded_at
    assert result.quality.point_count == 2
    assert result.quality.comparable_points == (2 if mode == "complete" else 1)
    source = ComparisonSourceEvent.model_validate(fixture.source)
    for side in results.SIDES:
        public = getattr(result, side)
        assert public.head_revision == fixture.rows[side].revision
        assert public.head_fingerprint == head_fingerprint(source, side)
        assert public.valuation_fingerprint == valuation_fingerprint(source, side)
        assert sum(getattr(result.quality, side).model_dump().values()) == 2
    assert before == (fixture.rows, fixture.facts, fixture.valuation_reports, fixture.report)
    wire = result.model_dump_json()
    for identifier in (
        fixture.pair.id,
        *(row.id for row in fixture.rows.values()),
        *(fact.id for values in fixture.facts.values() for fact in values),
    ):
        assert identifier not in wire
    assert "inputs" not in wire and "account_payload" not in wire and "binding_hash" not in wire
    assert session.reads and session.depth == 0


def test_missing_price_is_not_zero_or_an_old_complete_fallback():
    fixture = fixture_case("missing")
    result = prove(fixture)
    assert result.status == "verified" and result.quality.benchmark.incomplete == 1
    point = fixture.report.payload["points"][-1]
    assert point["benchmark"]["nav"] is None
    assert fixture.benchmark_report.payload["components"]["equity"] is None
    assert "PRICE_MISSING" in {item["code"] for item in fixture.benchmark_report.payload["reasons"]}


def test_late_economic_suffix_invalidates_point_without_reinterpreting_original_report():
    fixture = fixture_case()
    template = Row(**vars(fixture.benchmark_report))
    template.known_at = fixture.facts["benchmark"][1].processed_at - timedelta(microseconds=1)
    template.recorded_at = template.known_at
    original = _valuation(
        fixture.rows["benchmark"],
        fixture.base.initial,
        fixture.facts["benchmark"],
        replace(fixture.base.valuation_input, prices=()),
        fixture.base.registry,
        template,
        3,
    )
    assert original.account_revision == 1 and original.status == "incomplete"
    install_valuation(fixture, "benchmark", original)
    rebuild(fixture)
    saved = deepcopy(vars(original))
    result = prove(fixture)
    assert result.status == "verified", result
    assert result.quality.benchmark.invalid == 1
    assert (
        "COMPARISON_HISTORICAL_FACTS_CHANGED"
        in fixture.report.inputs["points"][-1]["benchmark"]["invalid_reasons"]
    )
    assert vars(original) == saved


@pytest.mark.parametrize("change", ["first", "changed", "unchanged"])
def test_reference_change_is_pointer_semantics_not_new_report(change):
    fixture = fixture_case()
    if change != "first":
        before = deepcopy(fixture.job)
        before["last_checked_at"] -= timedelta(microseconds=1)
        if change == "changed":
            before["last_report_id"] = "f" * 64
        fixture.source.update(operation="update", before=before)
    assert prove(fixture).reference_change == change


def test_later_real_check_can_reuse_old_id_even_when_history_contains_a_later_sequence():
    fixture = fixture_case()
    original = deepcopy(vars(fixture.report))
    session = Session(fixture)
    newer = Row(**{**deepcopy(original), "id": "a" * 64, "sequence": 9})
    session.rows[SimulationComparisonReport, newer.id] = newer
    first = deepcopy(fixture.source)
    newest = deepcopy(first)
    newest.update(id=4, operation="update", before=first["after"])
    newest["after"]["last_checked_at"] += timedelta(minutes=1)
    newest["after"]["next_check_at"] += timedelta(minutes=1)
    newest["captured_at"] += timedelta(minutes=1)
    result = prove(
        fixture,
        session=session,
        events=[first, newest],
        checked_at=fixture.checked_at + timedelta(minutes=1),
    )
    assert result.status == "verified" and result.reference_change == "unchanged"
    assert result.report.sequence == 5 and vars(fixture.report) == original


@pytest.mark.parametrize("mode", ["complete", "missing"])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_fault_time_equality_only_allows_incomplete_progress_not_recovery(mode, delta):
    fixture = fixture_case(mode)
    reference = fault(fixture, at=fixture.source_checked + timedelta(microseconds=delta))
    result = prove(fixture, fault=reference)
    expected = delta < 0 or delta == 0 and mode == "missing"
    assert (result.status == "verified") is expected
    if not expected:
        unverified(result, "CHECK_NOT_AFTER_REFERENCE")


@pytest.mark.parametrize(
    "field",
    [
        "strategy_revision",
        "benchmark_revision",
        "strategy_valuation_sequence",
        "benchmark_valuation_sequence",
        "source_event_id",
    ],
)
def test_fault_cannot_be_from_future_source_or_progress(field):
    fixture = fixture_case()
    reference = fault(fixture)
    reference[field] = fixture.source["id"] if field == "source_event_id" else reference[field] + 1
    unverified(prove(fixture, fault=reference), "CHECK_NOT_AFTER_REFERENCE")


@pytest.mark.parametrize(
    "status,reason",
    [
        ("waiting", None),
        ("blocked", "COMPARISON_PROVIDER_UNAVAILABLE"),
        ("unknown", "COMPARISON_REASON_UNRECOGNIZED"),
        ("incomplete", "COMPARISON_PROVIDER_UNAVAILABLE"),
    ],
)
def test_nonreporting_source_never_reads_finance_or_falls_back(status, reason):
    fixture = fixture_case()
    fixture.source["after"].update(status=status, reason_code=reason)
    session = Session(fixture)
    unverified(prove(fixture, session=session), "INCOMPLETE_RESULT")
    assert session.reads == []


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "pair_id",
        "input_hash",
        "manifest_hash",
        "payload_hash",
        "status",
        "start_at",
        "end_at",
        "known_at",
        "recorded_at",
        "strategy_watermark",
        "benchmark_watermark",
    ],
)
def test_report_metadata_tamper_is_closed(field):
    fixture = fixture_case()
    old = getattr(fixture.report, field)
    value = (
        old + timedelta(days=1)
        if hasattr(old, "tzinfo")
        else old + 1
        if type(old) is int
        else "f" * 64
    )
    setattr(fixture.report, field, value)
    unverified(prove(fixture))


@pytest.mark.parametrize("field", ["sequence", "strategy_watermark", "benchmark_watermark"])
@pytest.mark.parametrize("value", [True, False, 1.0, 3.0, -1])
def test_report_numeric_metadata_is_not_python_loose_equality(field, value):
    fixture = fixture_case()
    setattr(fixture.report, field, value)
    unverified(prove(fixture))


@pytest.mark.parametrize("mutation", ["comparable", "count", "nav", "status", "extra"])
def test_strict_math_rejects_rehashed_payload_including_bool_int(mutation):
    fixture = fixture_case()
    point = fixture.report.payload["points"][-1]
    if mutation == "comparable":
        point["comparable"] = 1
    elif mutation == "count":
        fixture.report.payload["summary"]["comparable_points"] = True
    elif mutation == "nav":
        point["strategy"]["nav"] = "900"
    elif mutation == "status":
        point["benchmark"]["status"] = "missing"
    else:
        fixture.report.payload["secret"] = "not a canonical field"
    fixture.report.payload_hash = replay.digest(fixture.report.payload)
    unverified(prove(fixture), "HASH_MISMATCH")


@pytest.mark.parametrize("mutation", ["head", "watermark", "point", "calendar", "block", "extra"])
def test_rehashed_frozen_inputs_cannot_substitute_private_capture(mutation):
    fixture = fixture_case()
    inputs = fixture.report.inputs
    if mutation == "head":
        inputs["heads"]["strategy"]["revision"] = True
    elif mutation == "watermark":
        inputs["watermarks"]["strategy"] = True
    elif mutation == "point":
        inputs["points"][-1]["strategy"]["account_revision"] = False
    elif mutation == "calendar":
        inputs["calendar"]["identity"]["timezone"] = "Asia/Shanghai"
    elif mutation == "block":
        inputs["valuation_blocks"]["benchmark"] = {"status": "blocked"}
    else:
        inputs["extra"] = "forbidden"
    reseal(fixture)
    unverified(prove(fixture))


@pytest.mark.parametrize("mode", ["complete", "missing", "market_unapproved", "actions_unapproved"])
@pytest.mark.parametrize("mutation", ["accepted", "reasons", "payload"])
def test_each_selected_valuation_is_strongly_reproduced_even_when_incomplete(mode, mutation):
    fixture = fixture_case(mode)
    report = fixture.benchmark_report
    if mutation == "accepted":
        report.inputs["accepted_prices"] = (
            []
            if report.inputs["accepted_prices"]
            else replay.encode(fixture.base.valuation_input.prices)
        )
    elif mutation == "reasons":
        report.inputs["reasons"] = (
            [] if report.inputs["reasons"] else ["VALUATION_MARKET_UNAPPROVED"]
        )
    else:
        report.payload["components"]["equity"] = "999999"
    # This checks the strong helper is actually invoked, not merely _reference's
    # weak metadata check. Its independent negative suite covers rehashed forms.
    unverified(prove(fixture))


@pytest.mark.parametrize(
    "kind",
    [
        SimulationBenchmarkPair,
        SimulationAccount,
        SimulationCommand,
        SimulationFact,
        SimulationComparisonReport,
        SimulationValuationReport,
    ],
)
def test_missing_immutable_references_never_become_ready(kind):
    fixture = fixture_case()
    session = Session(fixture)
    for key in list(session.rows):
        if key[0] is kind:
            del session.rows[key]
    unverified(prove(fixture, session=session))


@pytest.mark.parametrize("value", [None, "2026-01-10", 1, True])
def test_fact_recording_clock_requires_aware_timestamp(value):
    fixture = fixture_case()
    fixture.facts["benchmark"][0].recorded_at = value
    unverified(prove(fixture), "PREFIX_UNAVAILABLE")


def test_fact_registration_after_capture_rejected_even_if_before_later_verification():
    fixture = fixture_case()
    fixture.facts["benchmark"][0].recorded_at = fixture.source["captured_at"] + timedelta(
        microseconds=1
    )
    unverified(
        prove(fixture, checked_at=fixture.checked_at + timedelta(days=1)), "PREFIX_UNAVAILABLE"
    )


def test_source_block_change_cannot_reuse_old_inputs_or_old_complete_report():
    fixture = fixture_case()
    block = fixture_case("blocked").blocks["benchmark"]
    block["last_report_id"] = fixture.benchmark_report.id
    fixture.context["benchmark"]["valuation_block"] = block
    unverified(prove(fixture), "INPUT_UNVERIFIED")


@pytest.mark.parametrize("change", ["id", "edge", "identity", "head", "watermark", "capture"])
def test_delivered_stream_closes_edges_identity_and_fixed_anchors(change):
    fixture = fixture_case()
    old = deepcopy(fixture.source)
    newest = deepcopy(old)
    newest.update(id=4, operation="update", before=deepcopy(old["after"]))
    newest["after"]["next_check_at"] += timedelta(seconds=1)
    if change == "id":
        newest["id"] = old["id"]
    elif change == "edge":
        newest["before"]["last_input_hash"] = "f" * 64
    elif change == "identity":
        newest["context"]["currency"] = "USD"
    elif change == "head":
        newest["context"]["strategy"]["head_state_hash"] = "f" * 64
    elif change == "watermark":
        newest["context"]["strategy"]["valuation_payload_hash"] = "f" * 64
    else:
        newest["captured_at"] += timedelta(days=1)
    unverified(prove(fixture, events=[old, newest]))


@pytest.mark.parametrize(
    "field",
    [
        "last_strategy_revision",
        "last_benchmark_revision",
        "last_strategy_valuation_sequence",
        "last_benchmark_valuation_sequence",
    ],
)
@pytest.mark.parametrize("value", [True, 0.0, -1])
def test_private_progress_requires_exact_integers(field, value):
    fixture = fixture_case()
    fixture.source["after"][field] = value
    unverified(prove(fixture), "SOURCE_UNRECOGNIZED")


@pytest.mark.parametrize("events", [None, [], {}, [None]])
def test_unrecognized_or_empty_event_input_is_closed(events):
    fixture = fixture_case()
    unverified(
        results.prove_comparison_result(Session(fixture), events, checked_at=fixture.checked_at),
        "SOURCE_UNRECOGNIZED",
    )


def test_resource_limits_apply_before_frozen_unbounded_selection(monkeypatch):
    fixture = fixture_case()
    monkeypatch.setattr(results, "MAX_SELECTED", 0)
    unverified(prove(fixture), "PREFIX_UNAVAILABLE")


def test_source_batch_limit_is_closed_without_sql(monkeypatch):
    fixture = fixture_case()
    monkeypatch.setattr(results, "MAX_EVENTS", 0)
    session = Session(fixture)
    unverified(prove(fixture, session=session), "SOURCE_UNRECOGNIZED")
    assert session.reads == []


def test_unknown_private_exception_is_redacted_and_cannot_leave_financial_anchors():
    fixture = fixture_case()
    session = Session(fixture)
    session.failure = RuntimeError("postgres://private:password@host/db?secret=abc")
    result = prove(fixture, session=session)
    unverified(result, "PREFIX_UNAVAILABLE")
    assert "password" not in result.model_dump_json() and "postgres" not in result.model_dump_json()


def test_runtime_failure_is_not_a_verified_historical_report(monkeypatch):
    fixture = fixture_case()
    monkeypatch.setattr(comparison_service, "manifest", lambda: {"changed": True})
    unverified(prove(fixture), "RUNTIME_UNAVAILABLE")


def test_every_unique_valuation_and_watermark_is_reproduced_at_original_clock(monkeypatch):
    fixture = fixture_case()
    calls = []
    original = immutable.reproduce_valuation_report

    def tracking(session, row, facts, report, **kwargs):
        calls.append((row.id, report.id, report.known_at, kwargs["recorded_through"]))
        return original(session, row, facts, report, **kwargs)

    monkeypatch.setattr(immutable, "reproduce_valuation_report", tracking)
    assert prove(fixture).status == "verified"
    assert len(calls) == 2
    assert {call[1] for call in calls} == {report.id for report in fixture.valuation_reports}
    assert all(call[3] == fixture.source["captured_at"] for call in calls)


def test_offset_equivalent_database_clocks_are_detached_and_preserve_original_objects():
    fixture = fixture_case()
    expected = prove(fixture)
    offset = timezone(timedelta(hours=8))
    objects = [
        fixture.report,
        fixture.pair,
        *fixture.rows.values(),
        *fixture.valuation_reports,
        *fixture.commands,
        *(fact for values in fixture.facts.values() for fact in values),
    ]
    for row in objects:
        for name, value in vars(row).items():
            if hasattr(value, "tzinfo"):
                setattr(row, name, value.astimezone(offset))
    before = deepcopy([vars(row) for row in objects])
    assert prove(fixture) == expected
    assert before == [vars(row) for row in objects]


def test_query_spy_never_reads_current_account_projection_or_mutable_jobs():
    fixture = fixture_case()
    session = Session(fixture)
    assert prove(fixture, session=session).status == "verified"
    for sql, _ in session.reads:
        if sql.startswith("SELECT simulation_accounts."):
            assert "simulation_accounts.revision" not in sql
            assert "simulation_accounts.projection" not in sql
        assert not any(
            word in sql.lower()
            for word in (
                "max(",
                "for update",
                "comparison_jobs",
                "valuation_jobs",
                "confirmation_runs",
            )
        )


@pytest.mark.parametrize("side", results.SIDES)
@pytest.mark.parametrize(
    "field,value",
    [("revision", False), ("revision", 0.0), ("simulation_enabled", 1), ("unexpected", True)],
)
def test_opening_response_has_exact_json_summary_and_only_original_paired_extras(
    side, field, value
):
    fixture = fixture_case()
    command = next(
        command
        for command in fixture.commands
        if command.account_id == fixture.rows[side].id and command.operation == "open"
    )
    command.response[field] = value
    unverified(prove(fixture), "HASH_MISMATCH")


@pytest.mark.parametrize(
    "field,value", [("revision", True), ("revision", 1.0), ("state_hash", 1), ("state_hash", None)]
)
def test_fact_command_response_anchors_have_strict_json_types(field, value):
    fixture = fixture_case()
    key = fixture.facts["benchmark"][0].command_key
    command = next(command for command in fixture.commands if command.key == key)
    command.response[field] = value
    unverified(prove(fixture), "HASH_MISMATCH")


def multi_day_case():
    fixture = fixture_case()
    new_close = fixture.report.end_at + timedelta(days=1)
    template = Row(**vars(fixture.strategy_report))
    template.as_of = new_close
    template.known_at = new_close + timedelta(seconds=10)
    template.recorded_at = new_close + timedelta(seconds=11)
    original_calendar = fixture.base.valuation_input.calendar
    calendar = replace(
        original_calendar,
        calendar=replace(
            original_calendar.calendar,
            covers_through=original_calendar.calendar.covers_through + timedelta(days=1),
        ),
    )
    registry = tuple(
        replace(
            policy,
            normalized_hash=valuation_sources.input_digest(calendar),
            valid_through=policy.valid_through + timedelta(days=1),
        )
        if policy.category == "calendar"
        else policy
        for policy in fixture.base.registry
    )
    supplied = replace(
        fixture.base.valuation_input,
        as_of=new_close,
        calendar=calendar,
        prices=(),
        actions=None,
    )
    latest = _valuation(
        fixture.rows["strategy"],
        fixture.base.owner_initial,
        [],
        supplied,
        registry,
        template,
        4,
    )
    fixture.valuation_reports.append(latest)
    fixture.strategy_report = latest
    fixture.watermarks["strategy"] = latest.sequence
    witness = fixture.context["strategy"]
    witness["valuation_sequence"] = latest.sequence
    for field in results.VALUATION_ANCHOR_FIELDS:
        witness[field] = getattr(
            latest, "id" if field == "valuation_report_id" else field.removeprefix("valuation_")
        )
    fixture.calendar_proof["as_of"] = replay.encode(new_close)
    fixture.calendar_proof["receipt"] = replay.encode(calendar)
    fixture.calendar_proof["receipt_hash"] = valuation_sources.input_digest(calendar)
    fixture.calendar_proof["approval"] = registry_payload(
        next(policy for policy in registry if policy.category == "calendar")
    )
    fixture.report.end_at = new_close
    fixture.report.known_at = new_close + timedelta(seconds=12)
    fixture.report.recorded_at = new_close + timedelta(seconds=13)
    fixture.source_checked = new_close + timedelta(seconds=14)
    fixture.checked_at = new_close + timedelta(seconds=16)
    fixture.source["captured_at"] = new_close + timedelta(seconds=15)
    fixture.source["after"].update(
        last_strategy_valuation_sequence=4,
        last_checked_at=fixture.source_checked,
        next_check_at=new_close + timedelta(minutes=15),
    )
    rebuild(fixture)
    return fixture


def test_every_selected_older_valuation_is_reproduced_not_just_watermark_anchors(monkeypatch):
    fixture = multi_day_case()
    calls = []
    original = immutable.reproduce_valuation_report

    def tracking(session, row, facts, report, **kwargs):
        calls.append(report.id)
        return original(session, row, facts, report, **kwargs)

    monkeypatch.setattr(immutable, "reproduce_valuation_report", tracking)
    result = prove(fixture)
    assert result.status == "verified", result
    assert result.outcome == "incomplete_report" and result.quality.point_count == 3
    assert result.quality.benchmark.missing == 1
    assert len(calls) == 3 and len(set(calls)) == 3
    assert set(calls) == {report.id for report in fixture.valuation_reports}


def test_old_selected_report_not_equal_to_current_watermark_is_still_strongly_checked():
    fixture = multi_day_case()
    old = next(report for report in fixture.valuation_reports if report.sequence == 1)
    old.inputs["reasons"] = ["VALUATION_MARKET_UNAPPROVED"]
    unverified(prove(fixture))


def test_exact_captured_watermark_does_not_advance_to_newer_global_or_same_account_reports():
    fixture = fixture_case()
    session = Session(fixture)
    for number, original in enumerate(fixture.valuation_reports, 10):
        newer = Row(
            **{**deepcopy(vars(original)), "id": replay.digest({"new": number}), "sequence": number}
        )
        session.rows[SimulationValuationReport, newer.id] = newer
    result = prove(fixture, session=session)
    assert result.status == "verified"
    assert result.strategy.valuation_sequence == 1 and result.benchmark.valuation_sequence == 3
