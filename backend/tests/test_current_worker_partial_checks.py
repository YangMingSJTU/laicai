"""Offline Worker valuation oracles, without real engines or resource execution."""

import ast
import inspect
import json
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import current_worker_partial_checks as checks
import pytest
from test_comparison import fixture_input, reference

from laicai.execution import (
    comparison,
    corporate_actions,
    corporate_service,
    corporate_sources,
    kernel,
    replay,
    valuation,
)
from laicai.execution.models import SimulationFact

D = Decimal
CLOSE = datetime(2026, 10, 20, 15, tzinfo=UTC)
CREATED = CLOSE - timedelta(days=4, hours=3)
START = datetime(2026, 10, 20, 16, 1, tzinfo=UTC)
SEAL = START - timedelta(seconds=2)
KNOWN = START + timedelta(seconds=10)


def descriptor(variant="priced"):
    import test_current_worker_partial_fixture as fixture_tests

    value = fixture_tests.descriptor()
    assert variant == "priced"
    value["chain"].update(
        strategy_account_id="strategy", benchmark_account_id="benchmark", pair_id="f" * 64
    )
    seal(value["chain"])
    seal(value)
    return value


def seal(value):
    value["context_hash"] = replay.digest(
        {key: item for key, item in value.items() if key != "context_hash"}
    )


def report_curve(value):
    inputs = fixture_input()
    inputs["pair"].update(
        id="f" * 64,
        instrument_id="TEST:WORKER_PARTIAL_UNIT",
        created_at=replay.encode(CREATED),
        strategy_account_id="strategy",
        benchmark_account_id="benchmark",
    )
    latest = {}
    inputs["points"] = [
        {"as_of": replay.encode(CLOSE + timedelta(days=index)), "strategy": None, "benchmark": None}
        for index in range(-4, 1)
    ]
    for index, role in enumerate(checks.ROLES):
        wanted = checks.EXPECTED[role]
        ref = reference(
            inputs,
            role,
            CLOSE,
            equity=wanted["equity"],
            quantity=wanted["quantity"],
            unit_price="50.5",
            fees=wanted["fees"],
            net=wanted["dividend_net_paid"],
            tax=wanted["dividend_tax_paid"],
            revision=9 if role == "strategy" else 6,
            sequence=51 + index * 12,
            complete=value["variant"] == "priced",
        )
        payload = ref["valuation"]
        payload["components"]["cash"] = payload["components"]["available_cash"] = wanted["cash"]
        payload["positions"][0]["cost"] = wanted["cost"]
        if value["variant"] == "missing":
            payload["positions"][0].update(unit_price=None, market_value=None, source_ref=None)
            payload["sources"] = []
            payload["reasons"] = [
                {
                    "code": "PRICE_MISSING",
                    "message": "Missing raw close.",
                    "instrument_id": "TEST:WORKER_PARTIAL_UNIT",
                }
            ]
            ref["price_key"] = None
        ref["payload_hash"] = replay.digest(payload)
        inputs["points"][-1][role] = ref
        inputs["heads"][role] = {
            "revision": ref["account_revision"],
            "state_hash": ref["state_hash"],
        }
        inputs["watermarks"][role] = ref["sequence"]
        latest[role] = SimpleNamespace(id=ref["report_id"], payload=payload)
    payload = comparison.evaluate(inputs)
    payload.update(
        report_id=replay.digest(inputs),
        known_at=replay.encode(KNOWN),
        published_at=replay.encode(KNOWN + timedelta(seconds=1)),
    )
    return inputs, payload, latest


@pytest.mark.parametrize("variant", ["priced"])
def test_real_pure_comparison_retains_gaps_and_exact_endpoint_math(variant):
    value = descriptor(variant)
    inputs, payload, latest = report_curve(value)
    checks._comparison_numbers(payload, value, latest, CREATED)
    assert payload["status"] == "incomplete"
    assert payload["summary"]["comparable_points"] == (2 if variant == "priced" else 1)
    assert payload["summary"]["excess_return"] == ("-0.0036" if variant == "priced" else None)
    assert len(inputs["points"]) == 5 and len(payload["points"]) == 6
    for role in checks.ROLES:
        checks._latest_numbers(latest[role].payload, role, variant)
        side = payload["points"][-1][role]
        assert side["dividend_net_paid"] == checks.EXPECTED[role]["dividend_net_paid"]
        assert side["equity"] == (checks.EXPECTED[role]["equity"] if variant == "priced" else None)
    exported = checks.comparison_exports.render(payload, "json")
    document = json.loads(exported.content)
    assert document["report_id"] == payload["report_id"]
    assert document["points"][1]["strategy"]["equity"] is None
    assert checks.comparison_exports.render(payload, "csv").content.startswith(b"\xef\xbb\xbf")


def test_single_close_range_does_not_rebase_cumulative_nav_or_call_spread_period_return():
    _, payload, _ = report_curve(descriptor())
    selected = comparison.select_range(payload, start_at=CLOSE, end_at=CLOSE)
    assert selected["status"] == "complete"
    assert selected["summary"]["excess_return"] == "0"
    for role in checks.ROLES:
        assert selected["summary"][role]["period_return"] == "0"
        assert selected["summary"][role]["end_nav"] == checks.EXPECTED[role]["nav"]


@pytest.mark.parametrize("role", checks.ROLES)
@pytest.mark.parametrize("variant", ["priced"])
@pytest.mark.parametrize("key", ["cash", "fees", "held_market_value", "equity"])
def test_latest_math_rejects_zero_fallback_double_fee_and_missing_values(role, variant, key):
    _, _, latest = report_curve(descriptor(variant))
    payload = deepcopy(latest[role].payload)
    payload["components"][key] = "0"
    with pytest.raises(checks.PartialChecksRejected, match="VALUATION_AMOUNT_MISMATCH"):
        checks._latest_numbers(payload, role, variant)


@pytest.mark.parametrize("key", ["quantity", "cost", "unit_price", "market_value", "source_ref"])
def test_latest_position_and_raw_receipt_cannot_be_substituted(key):
    _, _, latest = report_curve(descriptor())
    payload = deepcopy(latest["strategy"].payload)
    payload["positions"][0][key] = None
    with pytest.raises(checks.PartialChecksRejected, match="VALUATION_AMOUNT_MISMATCH"):
        checks._latest_numbers(payload, "strategy", "priced")


@pytest.mark.parametrize(
    "change", ["gap-time", "drop-gap", "gap-status", "endpoint-nav", "spread", "net", "initial"]
)
def test_curve_oracle_is_independent_of_production_point_selection(change):
    value = descriptor()
    _, payload, latest = report_curve(value)
    if change == "gap-time":
        payload["points"][1]["as_of"] = replay.encode(CLOSE - timedelta(days=9))
    elif change == "drop-gap":
        payload["points"].pop(1)
    elif change == "gap-status":
        payload["points"][1]["strategy"]["status"] = "complete"
    elif change == "endpoint-nav":
        payload["points"][-1]["strategy"]["nav"] = "1"
    elif change == "spread":
        payload["summary"]["excess_return"] = "0"
    elif change == "net":
        payload["points"][-1]["strategy"]["dividend_net_paid"] = "0"
    else:
        payload["points"][0]["strategy"]["equity"] = "0"
    with pytest.raises(checks.PartialChecksRejected, match="COMPARISON_AMOUNT_MISMATCH"):
        checks._comparison_numbers(payload, value, latest, CREATED)


@pytest.mark.parametrize("variant", ["priced"])
def test_sealed_descriptor_parses_without_provider_or_registry_access(variant):
    value = descriptor(variant)
    source, registry = checks._sealed(value)
    assert source.as_of == CLOSE and len(registry) == (3 if variant == "priced" else 2)
    assert len(source.prices) == (1 if variant == "priced" else 0)
    assert source.actions.events[0].gross_per_share == 1
    assert source.actions.events[1].ratio == 2


@pytest.mark.parametrize(
    "change",
    ["hash", "price", "basis", "asof", "no-action", "partial", "different-action", "anchor"],
)
def test_reject_mutated_or_resealed_incompatible_inputs(change):
    value = descriptor()
    source = value["valuation"]["supplied"]
    if change == "hash":
        value["variant"] = "missing"
    elif change == "price":
        source["prices"][0]["price"]["amount"] = "100"
    elif change == "basis":
        source["prices"][0]["price"]["basis"] = "adjusted"
    elif change == "asof":
        source["prices"][0]["price"]["as_of"] = replay.encode(CLOSE - timedelta(days=1))
    elif change == "no-action":
        source["actions"] = None
    elif change == "partial":
        source["actions"]["complete"] = False
    elif change == "different-action":
        source["actions"]["events"][0]["gross_per_share"] = "2"
    else:
        value["valuation"]["price_publication"] = {}
    if change != "hash":
        seal(value)
    with pytest.raises((checks.PartialChecksRejected, ValueError)):
        checks._sealed(value)


class Session:
    no_autoflush = nullcontext()

    def __init__(self):
        self.records, self.tables = {}, {}

    def get(self, model, identifier):
        return self.records.get((model, identifier))

    def scalars(self, query):
        model = query.column_descriptions[0]["entity"]
        values = self.tables.get(model, [])
        for name, expected in query.compile().params.items():
            attribute = name.rsplit("_", 1)[0]
            if attribute != "param":
                values = [row for row in values if getattr(row, attribute) == expected]

        class Rows(list):
            def all(self):
                return list(self)

        return Rows(values)


@pytest.fixture
def boundary(monkeypatch):
    value = descriptor()
    inputs, curve, latest_payloads = report_curve(value)
    session = Session()
    rows, reports, latest = {}, {}, {}
    for role in checks.ROLES:
        ref = inputs["points"][-1][role]
        row = checks.SimulationAccount(
            id=role,
            role=role,
            data_mode="fixture",
            currency="CNY",
            initial_cash=D("100000"),
            created_at=CREATED,
            instrument_id="TEST:WORKER_PARTIAL_UNIT",
            revision=ref["account_revision"],
            state_hash=ref["state_hash"],
            binding_hash=ref["binding_hash"],
        )
        report = checks.SimulationValuationReport(
            id=ref["report_id"],
            sequence=ref["sequence"],
            account_id=role,
            account_revision=row.revision,
            state_hash=row.state_hash,
            binding_hash=row.binding_hash,
            last_fact_id=ref["last_fact_id"],
            as_of=CLOSE,
            known_at=KNOWN,
            recorded_at=KNOWN + timedelta(seconds=1),
            payload=latest_payloads[role].payload,
            input_hash=ref["input_hash"],
            manifest={"runtime": "valuation"},
            inputs={"heads": inputs["heads"]},
            status="complete",
        )
        job = checks.SimulationValuationJob(
            account_id=role,
            status="ready",
            last_seen_revision=row.revision,
            last_report_id=report.id,
            last_input_hash=report.input_hash,
            last_checked_at=KNOWN + timedelta(seconds=2),
            next_check_at=KNOWN + timedelta(minutes=15),
            reason_code=None,
        )
        session.records[checks.SimulationAccount, role] = row
        session.records[checks.SimulationValuationJob, role] = job
        early = checks.SimulationValuationReport(
            id=("a" if role == "strategy" else "b") * 64,
            sequence=1 if role == "strategy" else 2,
            account_id=role,
            account_revision=value["chain"]["prepared_accounts"][role]["revision"],
            payload={"old": True},
            known_at=KNOWN,
            recorded_at=KNOWN + timedelta(seconds=1),
            manifest={"runtime": "valuation"},
        )
        rows[role], reports[role], latest[role] = row, [early, report], report
    pair = checks.SimulationBenchmarkPair(
        id="f" * 64,
        strategy_account_id="strategy",
        benchmark_account_id="benchmark",
        created_at=CREATED,
    )
    comp = checks.SimulationComparisonReport(
        id=curve["report_id"],
        sequence=97,
        pair_id=pair.id,
        inputs=inputs,
        payload=curve,
        input_hash=replay.digest(inputs),
        manifest={"runtime": "comparison"},
        known_at=KNOWN + timedelta(seconds=2),
        recorded_at=KNOWN + timedelta(seconds=3),
        status="incomplete",
    )
    job = checks.SimulationComparisonJob(
        pair_id=pair.id,
        status="incomplete",
        last_report_id=comp.id,
        last_input_hash=comp.input_hash,
        last_strategy_revision=rows["strategy"].revision,
        last_benchmark_revision=rows["benchmark"].revision,
        last_strategy_valuation_sequence=latest["strategy"].sequence,
        last_benchmark_valuation_sequence=latest["benchmark"].sequence,
        last_checked_at=KNOWN + timedelta(seconds=3),
        next_check_at=KNOWN + timedelta(minutes=15),
        reason_code="COMPARISON_INCOMPLETE",
    )
    session.records[checks.SimulationBenchmarkPair, pair.id] = pair
    session.records[checks.SimulationComparisonJob, pair.id] = job
    session.tables[checks.SimulationValuationReport] = [
        report for role in checks.ROLES for report in reports[role]
    ]
    session.tables[checks.SimulationComparisonReport] = [comp]
    monkeypatch.setattr(checks, "_actions_ready", lambda *_: True)
    monkeypatch.setattr(checks, "financial_snapshot", lambda *_args, **_kw: {"complete": True})
    monkeypatch.setattr(
        checks.common, "_read_verified", lambda _s, _d, role: (rows[role], None, [], {})
    )
    monkeypatch.setattr(checks, "_source", lambda *_args, **_kw: {"sealed": True})
    monkeypatch.setattr(checks, "_report_inputs", lambda *_args, **_kw: None)
    monkeypatch.setattr(checks, "_replay_valuation", lambda _row, report, _facts: report.payload)
    monkeypatch.setattr(checks.benchmark_service, "verify_pair", lambda *_: None)
    monkeypatch.setattr(checks.comparison_service, "manifest", lambda: {"runtime": "comparison"})
    monkeypatch.setattr(checks.comparison_service, "verify_report", lambda *_args, **_kw: None)
    monkeypatch.setattr(checks, "utc_now", lambda: KNOWN + timedelta(seconds=30))
    return SimpleNamespace(
        session=session,
        descriptor=value,
        rows=rows,
        reports=reports,
        latest=latest,
        pair=pair,
        comparison=comp,
        job=job,
    )


def test_ready_and_snapshot_are_read_only_and_fixed_across_later_poll_times(boundary):
    item = boundary
    assert checks.ready_to_audit(item.session, item.descriptor)
    before = checks.snapshot(item.session, item.descriptor, started_at=START)
    assert before["current"]["watermarks"] == {"strategy": 51, "benchmark": 63}
    assert len(before["comparison_export_hashes"]) == 2
    item.job.last_checked_at += timedelta(seconds=1)
    item.job.next_check_at += timedelta(seconds=1)
    assert checks.snapshot(item.session, item.descriptor, started_at=START) == before
    assert not {"last_checked_at", "next_check_at"} & before.keys()
    assert json.loads(json.dumps(before)) == before


@pytest.mark.parametrize(
    "change",
    [
        "phase",
        "valuation-job",
        "revision",
        "old-report",
        "mark",
        "head",
        "comp-status",
        "latest-ref",
        "later-valuation",
    ],
)
def test_ready_waits_for_actual_final_current_heads_not_old_success(boundary, monkeypatch, change):
    item = boundary
    if change == "phase":
        monkeypatch.setattr(checks, "_actions_ready", lambda *_: False)
    elif change == "valuation-job":
        item.session.records[checks.SimulationValuationJob, "strategy"].status = "blocked"
    elif change == "revision":
        item.rows["strategy"].revision -= 1
    elif change == "old-report":
        item.latest["strategy"].account_revision -= 1
    elif change == "mark":
        item.job.last_strategy_valuation_sequence = 8
    elif change == "head":
        item.comparison.inputs["heads"]["strategy"]["state_hash"] = "0" * 64
    elif change == "comp-status":
        item.job.status = "blocked"
    elif change == "latest-ref":
        item.comparison.inputs["points"][-1]["strategy"]["report_id"] = "0" * 64
    else:
        item.session.records[checks.SimulationValuationJob, "strategy"].last_checked_at = (
            KNOWN + timedelta(seconds=10)
        )
    assert not checks.ready_to_audit(item.session, item.descriptor)
    with pytest.raises(checks.PartialChecksRejected, match="NOT_READY"):
        checks.snapshot(item.session, item.descriptor, started_at=START)


def test_extra_financial_revision_is_rejected_not_polled_forever(boundary):
    boundary.rows["strategy"].revision += 1
    with pytest.raises(checks.PartialChecksRejected, match="FINANCIAL_HEAD_CHANGED"):
        checks.ready_to_audit(boundary.session, boundary.descriptor)


def test_early_immutable_report_columns_are_kept_in_fixed_snapshot(boundary):
    item = boundary
    early = checks.SimulationValuationReport(
        id="e" * 64,
        account_id="strategy",
        sequence=0,
        account_revision=4,
        payload={"early": True},
        known_at=KNOWN,
        recorded_at=KNOWN,
        manifest={"runtime": "valuation"},
    )
    item.session.tables[checks.SimulationValuationReport].insert(0, early)
    before = checks.snapshot(item.session, item.descriptor, started_at=START)
    assert before["valuation_reports"]["strategy"][0]["id"] == early.id
    early.payload = {"early": "changed"}
    assert checks.snapshot(item.session, item.descriptor, started_at=START) != before


def test_report_bound_is_failure_not_silent_history_truncation(boundary):
    item = boundary
    item.session.tables[checks.SimulationValuationReport] = [item.latest["strategy"]] * (
        checks.MAX_REPORTS + 1
    )
    with pytest.raises(checks.PartialChecksRejected, match="REPORT_LIMIT_EXCEEDED"):
        checks.ready_to_audit(item.session, item.descriptor)


@pytest.mark.parametrize("field", ["last_checked_at", "next_check_at", "reason_code"])
def test_job_timing_and_reason_are_verified_without_becoming_fingerprint(boundary, field):
    item = boundary
    if field == "last_checked_at":
        item.job.last_checked_at = START - timedelta(seconds=1)
    elif field == "next_check_at":
        item.job.next_check_at = item.job.last_checked_at
    else:
        item.job.reason_code = None
    with pytest.raises(checks.PartialChecksRejected, match="CURRENT_JOB_INVALID"):
        checks._jobs(
            item.session,
            item.rows,
            item.pair,
            "priced",
            started_at=START,
            observed_at=KNOWN + timedelta(minutes=1),
        )


def test_all_column_snapshot_encodes_market_dates_without_losing_fields():
    row = checks.DataSnapshot(
        id="snapshot", decision_date=CLOSE.date(), cutoff=SEAL, input_hash="f" * 64
    )
    value = checks._columns(row)
    assert value["decision_date"] == CLOSE.date().isoformat()
    assert set(value) == {column.name for column in row.__table__.columns}


@pytest.mark.parametrize("initial_state", ["running", "created"])
def test_actual_valuation_replay_uses_only_saved_prefix_and_current_manifest(initial_state):
    row = checks.SimulationAccount(
        id="cash",
        instrument_id="TEST:CASH",
        currency="CNY",
        initial_cash=D("100000"),
        created_at=CREATED,
        revision=1,
        binding_hash="a" * 64,
        data_mode="fixture",
        binding={"initial_state": initial_state},
    )
    account = kernel.Account(
        row.id, row.currency, row.initial_cash, row.created_at, desired_state=initial_state
    )
    inputs = {
        "contract": "valuation-input/v1",
        "supplied": {},
        "registry": [],
        "accepted_prices": [],
        "accepted_actions": None,
        "reasons": [],
    }
    runtime = checks.valuation_service.manifest()
    report = checks.SimulationValuationReport(
        account_id=row.id,
        account_revision=0,
        state_hash=replay.account_hash(account),
        binding_hash=row.binding_hash,
        last_fact_id=None,
        as_of=CLOSE,
        known_at=KNOWN,
        recorded_at=KNOWN + timedelta(seconds=1),
        account_payload=replay.account_payload(account),
        inputs=inputs,
        input_hash=replay.digest(inputs),
        manifest=runtime,
        manifest_hash=replay.digest(runtime),
        status="complete",
    )
    report.id = replay.digest(
        checks.valuation_service._identity(
            row, 0, report.state_hash, CLOSE, report.input_hash, report.manifest_hash
        )
    )
    payload = valuation.evaluate(
        account,
        instrument_id=row.instrument_id,
        revision=0,
        state_hash=report.state_hash,
        binding_hash=row.binding_hash,
        last_fact_at=CREATED,
        as_of=CLOSE,
        known_at=KNOWN,
        prices=(),
        actions=None,
    )
    payload.update(
        report_id=report.id, data_mode="fixture", published_at=replay.encode(report.recorded_at)
    )
    report.payload, report.payload_hash = payload, replay.digest(payload)
    # An unreadable later fact must not enter this saved revision-zero replay.
    assert checks._replay_valuation(row, report, [SimpleNamespace(sequence=1)]) == payload
    report.manifest = {"new-runtime": True}
    report.manifest_hash = replay.digest(report.manifest)
    report.id = replay.digest(
        checks.valuation_service._identity(
            row, 0, report.state_hash, CLOSE, report.input_hash, report.manifest_hash
        )
    )
    report.payload["report_id"] = report.id
    report.payload_hash = replay.digest(report.payload)
    with pytest.raises(checks.PartialChecksRejected, match="VALUATION_RUNTIME_CHANGED"):
        checks._replay_valuation(row, report, [])


def test_unknown_failures_are_static_without_rows_urls_or_native_exception_text(
    boundary, monkeypatch, capsys
):
    def fail(*_args, **_kwargs):
        raise RuntimeError("postgresql://private@host/db SELECT secret_row")

    monkeypatch.setattr(checks, "_state", fail)
    for operation in (
        lambda: checks.ready_to_audit(boundary.session, boundary.descriptor),
        lambda: checks.snapshot(boundary.session, boundary.descriptor, started_at=START),
    ):
        with pytest.raises(checks.PartialChecksRejected, match="^CURRENT_PARTIAL_READ_INVALID$"):
            operation()
    assert capsys.readouterr() == ("", "")


@pytest.fixture
def source_boundary(monkeypatch):
    import test_current_worker_partial_fixture as source_test

    value = source_test.descriptor()
    session, frame, _ = source_test.persisted(monkeypatch, value)
    source, registry = checks._sealed(value)
    anchor = value["valuation"]["price_publication"]

    def scalars(query):
        assert "FOR UPDATE" not in str(query)
        model = query.column_descriptions[0]["entity"]
        if model is checks.SnapshotBar:
            return iter(
                checks.SnapshotBar(
                    snapshot_id=anchor["snapshot_id"], position=position, bar_id=bar_id
                )
                for position, bar_id in session.members
            )
        if model is checks.BarRevision:
            return iter(
                row
                for (kind, _), row in session.rows.items()
                if kind is checks.BarRevision and row.completed_at == source.as_of
            )
        pytest.fail("unexpected source SQL")

    session.scalars = scalars
    row = SimpleNamespace(instrument_id=frame.identity.id, currency="CNY", data_mode="fixture")
    inputs = {
        "contract": "valuation-input/v1",
        "supplied": deepcopy(value["valuation"]["supplied"]),
        "registry": deepcopy(value["valuation"]["registry"]),
        "accepted_prices": deepcopy(value["valuation"]["supplied"]["prices"]),
        "accepted_actions": deepcopy(value["valuation"]["supplied"]["actions"]),
        "reasons": [],
    }
    return SimpleNamespace(
        value=value,
        source=source,
        registry=registry,
        session=session,
        row=row,
        anchor=anchor,
        started_at=source_test.NOW,
        observed_at=source_test.NOW + timedelta(seconds=10),
        report=SimpleNamespace(
            as_of=source.as_of,
            known_at=source_test.NOW + timedelta(seconds=1),
            recorded_at=source_test.NOW + timedelta(seconds=2),
            inputs=inputs,
        ),
    )


def test_actual_fixed_source_publication_and_approvals_are_checked_without_adapter(source_boundary):
    item = source_boundary
    result = checks._source(
        item.session, item.value, item.source, item.registry, started_at=item.started_at
    )
    assert result["bar"]["raw_hash"]
    assert result["member"]["position"] == 0
    assert result["bar"]["completed_at"] == replay.encode(item.source.as_of)
    checks._report_inputs(
        item.session,
        item.value,
        item.source,
        item.registry,
        item.row,
        item.report,
        started_at=item.started_at,
        observed_at=item.observed_at,
    )


@pytest.mark.parametrize(
    "change",
    [
        "double-member",
        "wrong-member",
        "position",
        "late-publication",
        "adjusted",
        "price",
        "raw-hash",
        "content-hash",
        "currency",
        "source",
        "volume",
        "turnover",
        "normalization",
    ],
)
def test_current_raw_publication_rejects_independent_identity_and_time_mutations(
    source_boundary, change
):
    item = source_boundary
    bar = item.session.get(checks.BarRevision, item.anchor["bar_id"])
    observation = item.session.get(checks.Observation, item.anchor["observation_id"])
    if change == "double-member":
        item.session.members *= 2
    elif change == "wrong-member":
        item.session.members = [(0, "different-bar")]
    elif change == "position":
        item.session.members = [(1, bar.id)]
    elif change == "late-publication":
        observation.observed_at = item.started_at
    elif change == "adjusted":
        bar.price_basis = "forward-adjusted"
    elif change == "price":
        bar.close = D("100")
    elif change == "raw-hash":
        bar.raw_hash = "f" * 64
    elif change == "content-hash":
        bar.content_hash = "f" * 64
    elif change == "currency":
        bar.currency = "USD"
    elif change == "volume":
        bar.volume = D("100001")
    elif change == "turnover":
        bar.turnover = D("5050001")
    elif change == "normalization":
        bar.normalization_version = "test-pre-split-price/v1"
    else:
        bar.source_id = "unapproved-source"
    with pytest.raises(checks.PartialChecksRejected, match="PRICE_PUBLICATION_INVALID"):
        checks._source(
            item.session, item.value, item.source, item.registry, started_at=item.started_at
        )


@pytest.mark.parametrize(
    "change",
    [
        "supplied",
        "registry",
        "accepted-price",
        "accepted-action",
        "reason",
        "known",
        "recorded",
        "close",
    ],
)
def test_saved_inputs_are_original_presealed_values_and_real_worker_times(source_boundary, change):
    item = source_boundary
    if change == "supplied":
        item.report.inputs["supplied"]["prices"][0]["price"]["amount"] = "100"
    elif change == "registry":
        item.report.inputs["registry"] = []
    elif change == "accepted-price":
        item.report.inputs["accepted_prices"] = []
    elif change == "accepted-action":
        item.report.inputs["accepted_actions"] = None
    elif change == "reason":
        item.report.inputs["reasons"] = ["VALUATION_MARKET_UNAPPROVED"]
    elif change == "known":
        item.report.known_at = item.started_at - timedelta(seconds=1)
    elif change == "recorded":
        item.report.recorded_at = item.observed_at + timedelta(seconds=1)
    else:
        item.report.as_of -= timedelta(days=1)
    with pytest.raises(checks.PartialChecksRejected, match="VALUATION_SOURCE_CHANGED"):
        checks._report_inputs(
            item.session,
            item.value,
            item.source,
            item.registry,
            item.row,
            item.report,
            started_at=item.started_at,
            observed_at=item.observed_at,
        )


def test_sealed_approval_expiry_and_duplicate_policies_do_not_self_authorize(source_boundary):
    item = source_boundary
    for registry in (
        (*item.registry, item.registry[0]),
        tuple(replace(value, valid_through=item.report.known_at) for value in item.registry),
    ):
        with pytest.raises(checks.PartialChecksRejected, match="SOURCE_UNAPPROVED"):
            checks._report_inputs(
                item.session,
                item.value,
                item.source,
                registry,
                item.row,
                item.report,
                started_at=item.started_at,
                observed_at=item.observed_at,
            )


def test_source_receipt_and_approval_cannot_be_created_after_first_worker(source_boundary):
    item = source_boundary
    with pytest.raises(checks.PartialChecksRejected, match="SOURCE_NOT_PRESEALED"):
        checks._source(
            item.session,
            item.value,
            item.source,
            item.registry,
            started_at=item.source.calendar.recorded_at,
        )


def corporate_receipt(value, role, now=START):
    """Use the actual pure source gate and content-addressed receipt storage."""
    frame = checks.fixture._frame(value)
    supplied, registry, finals = checks.fixture._decode_corporate(value)
    account = SimpleNamespace(
        id=role,
        instrument_id=frame.identity.id,
        currency="CNY",
        data_mode="fixture",
        created_at=replay._timestamp(value["chain"]["synthetic_times"]["benchmark_at"]),
    )
    accepted, payload = corporate_sources.validate(
        supplied,
        row=account,
        identity=frame.identity,
        now=now,
        registry=registry,
        finalization_approvals=finals,
    )
    rows = {}
    store = SimpleNamespace(
        get=lambda model, identifier: rows.get((model, identifier)),
        add=lambda row: rows.__setitem__((type(row), row.id), row),
        flush=lambda: None,
    )
    receipt = corporate_service._store(store, account, accepted, payload)
    assert corporate_service._store(store, account, accepted, payload) is receipt
    assert len(rows) == 1
    return receipt


def applied_chain(role):
    """Normal pure action application using one actually admitted frozen receipt."""

    value = descriptor()
    chain = value["chain"]
    dividend = corporate_actions.decode_action(chain["action_terms"])
    split = corporate_actions.decode_action(chain["split_terms"])
    receipt = corporate_receipt(value, role)
    quantity = D("300") if role == "strategy" else D("500")
    cost = D("30030") if role == "strategy" else D("50050")
    account = kernel.Account(
        role,
        "CNY",
        D("100000"),
        dividend.available_at - timedelta(days=1),
        events=(
            kernel.Event(
                "original-fill",
                "fill",
                dividend.record_at - timedelta(hours=1),
                dividend.record_at - timedelta(hours=1),
                instrument_id=dividend.instrument_id,
                quantity=quantity,
                cash=-cost,
                cost=cost,
                commission=D("30") if role == "strategy" else D("50"),
            ),
        ),
    )
    facts = []
    for index, (event, phase) in enumerate(
        ((dividend, "record"), (dividend, "accrue"), (dividend, "pay"), (split, "split"))
    ):
        now = START + timedelta(seconds=index + 1)
        data = corporate_service.phase_payload(receipt, event, phase)
        account = corporate_actions.apply(account, data, now)
        facts.append(
            SimulationFact(
                id=str(index),
                operation="action",
                payload=data,
                sequence=index + 2,
                processed_at=now,
                recorded_at=now - timedelta(microseconds=1),
            )
        )
    return account, chain, facts


@pytest.mark.parametrize("role", checks.ROLES)
def test_original_dividend_entitlement_and_split_delta_follow_normal_pure_execution(role):
    account, chain, facts = applied_chain(role)
    receipt = corporate_receipt(descriptor(), role)
    proof = descriptor()["corporate"]["supplied"]["evidence"]["proof"]
    assert {fact.payload["receipt"]["id"] for fact in facts} == {receipt.id}
    assert receipt.input_hash == replay.digest(receipt.payload)
    assert receipt.id == replay.digest({"account_id": role, "input_hash": receipt.input_hash})
    assert receipt.recorded_at < START
    for fact in facts:
        assert fact.payload == corporate_service.phase_payload(
            receipt, corporate_actions.decode_action(fact.payload["action"]), fact.payload["phase"]
        )
        assert all(
            fact.payload["receipt"][key] == proof[key]
            for key in ("recorded_at", "available_at", "source_id")
        )
    checks.validate_dividend_events(account, role, chain)
    checks.validate_split_event(account, role, chain)
    checks.validate_action_facts(
        facts,
        chain,
        started_at=START,
        observed_at=KNOWN,
        receipt_proof=descriptor()["corporate"]["supplied"]["evidence"]["proof"],
    )
    position = kernel.project(account).position(chain["instrument_id"])
    assert position.quantity == D("600" if role == "strategy" else "1000")
    assert position.cost == D("30030" if role == "strategy" else "50050")
    assert kernel.project(account).cash == D("70240" if role == "strategy" else "50400")
    assert account.entitlements[0].quantity == D("300" if role == "strategy" else "500")
    source, _ = checks._sealed(descriptor())
    price = source.prices[0]
    projected = valuation.evaluate(
        account,
        instrument_id=chain["instrument_id"],
        revision=9 if role == "strategy" else 6,
        state_hash=replay.account_hash(account),
        binding_hash="a" * 64,
        last_fact_at=facts[-1].processed_at,
        as_of=source.as_of,
        known_at=KNOWN,
        prices=(price,),
        actions=source.actions,
    )
    assert projected["components"]["equity"] == ("100540" if role == "strategy" else "100900")
    assert projected["positions"][0]["unit_price"] == "50.5"


@pytest.mark.parametrize(
    "field",
    [
        "cash",
        "frozen",
        "cost",
        "commission",
        "tax",
        "receivable",
        "payable",
        "realized_pnl",
        "quantity",
        "instrument_id",
        "event_id",
        "effective_at",
        "reason",
    ],
)
def test_split_event_oracle_rejects_any_non_neutral_component_or_identity(field):
    account, chain, _ = applied_chain("strategy")
    event = account.events[-1]
    replacement = (
        "wrong"
        if field in {"instrument_id", "event_id", "reason"}
        else event.effective_at + timedelta(seconds=1)
        if field == "effective_at"
        else D("1")
    )
    account = replace(
        account, events=(*account.events[:-1], replace(event, **{field: replacement}))
    )
    with pytest.raises(checks.PartialChecksRejected, match="SPLIT_EVENT_INVALID"):
        checks.validate_split_event(account, "strategy", chain)


@pytest.mark.parametrize(
    "field", ["entitlement", "record_quantity", "gross", "tax", "net", "missing", "duplicate"]
)
def test_dividend_entitlement_never_uses_doubled_post_split_quantity(field):
    account, chain, _ = applied_chain("strategy")
    events = list(account.events)
    if field == "entitlement":
        account = replace(
            account, entitlements=(replace(account.entitlements[0], quantity=D("600")),)
        )
    elif field == "record_quantity":
        events[1] = replace(events[1], quantity=D("300"))
    elif field == "gross":
        events[2] = replace(events[2], receivable=D("600"))
    elif field == "tax":
        events[2] = replace(events[2], payable=D("60"))
    elif field == "net":
        events[3] = replace(events[3], cash=D("540"))
    elif field == "missing":
        events.pop(1)
    else:
        events.insert(2, events[1])
    account = replace(account, events=tuple(events))
    with pytest.raises(checks.PartialChecksRejected, match="FINANCIAL_ORACLE_MISMATCH"):
        checks.validate_dividend_events(account, "strategy", chain)


@pytest.mark.parametrize(
    "field",
    ["phase", "duplicate", "id", "terms", "payload", "payment", "processed", "recorded", "receipt"],
)
def test_four_phase_facts_require_original_terms_and_actual_worker_timeline(field):
    _, chain, facts = applied_chain("strategy")
    if field == "phase":
        facts[-1].payload["phase"] = "pay"
    elif field == "duplicate":
        facts.append(facts[-1])
    elif field == "id":
        facts[-1].payload["action_key"] = chain["action_id"]
    elif field == "terms":
        facts[-1].payload["terms_hash"] = chain["action_terms_hash"]
    elif field == "payload":
        facts[-1].payload["action"]["ratio"] = "1"
    elif field == "payment":
        facts[-1].payload["receipt"]["payment_confirmed_at"] = replay.encode(START)
    elif field == "processed":
        facts[-1].processed_at = START - timedelta(microseconds=1)
    elif field == "recorded":
        facts[-1].recorded_at = KNOWN + timedelta(microseconds=1)
    else:
        facts[-1].payload["receipt"]["recorded_at"] = replay.encode(KNOWN)
    with pytest.raises(checks.PartialChecksRejected, match="ACTION_(FACT|TIME)_INVALID"):
        checks.validate_action_facts(
            facts,
            chain,
            started_at=START,
            observed_at=KNOWN,
            receipt_proof=descriptor()["corporate"]["supplied"]["evidence"]["proof"],
        )


@pytest.mark.parametrize("count", [0, 1, 2, 3, 4])
def test_action_readiness_accepts_only_exact_partial_prefix_without_locks(count):
    value = descriptor()["chain"]

    class ReadSession:
        def scalars(self, query, params):
            assert str(query).startswith("SELECT ")
            assert "FOR UPDATE" not in str(query)
            assert params["id"] in {"strategy", "benchmark"}
            return SimpleNamespace(all=lambda: ["record", "accrue", "pay", "split"][:count])

        def get(self, model, account_id):
            assert model is checks.CorporateActionJob
            return SimpleNamespace(status="ready")

    assert checks._actions_ready(ReadSession(), value) is (count == 4)


@pytest.mark.parametrize(
    "phases", [["split"], ["record", "pay"], ["record", "accrue", "pay", "split", "split"]]
)
def test_action_readiness_never_hides_invalid_phase_order(phases):
    session = SimpleNamespace(scalars=lambda *_args: SimpleNamespace(all=lambda: phases))
    with pytest.raises(checks.PartialChecksRejected, match="ACTION_FACT_INVALID"):
        checks._actions_ready(session, descriptor()["chain"])


@pytest.mark.parametrize("field", ["cash", "fees", "quantity", "cost", "filled", "identity"])
def test_financial_summary_separates_original_fill_from_final_split_position(field):
    chain = descriptor()["chain"]
    account = {
        "data_mode": "fixture",
        "instrument_id": chain["instrument_id"],
        "currency": "CNY",
        "cash": "70240",
        "fees": "30",
        "frozen_cash": "0",
        "positions": [{"quantity": "600", "cost": "30030"}],
        "orders": [
            {
                "id": "original",
                "quantity": "300",
                "status": "filled",
                "filled_quantity": "300",
                "cancelled_quantity": "0",
                "liquidity_cap": "500",
                "execution_price": "100",
                "reason": "filled",
            }
        ],
    }
    checks.validate_amounts(account, "strategy", "original")
    if field in {"cash", "fees"}:
        account[field] = "0"
    elif field in {"quantity", "cost"}:
        account["positions"][0][field] = "300" if field == "quantity" else "60060"
    elif field == "filled":
        account["orders"][0]["filled_quantity"] = "600"
    else:
        account["instrument_id"] = "TEST:WORKER_VALUATION_NOT_SPLIT"
    with pytest.raises(checks.PartialChecksRejected, match="FINANCIAL_ORACLE_MISMATCH"):
        checks.validate_amounts(account, "strategy", "original")


@pytest.mark.parametrize(
    "field",
    [
        "chain-hash",
        "terms-hash",
        "split-time",
        "pay-time",
        "ratio",
        "legacy-contract",
        "missing-variant",
    ],
)
def test_resealed_outer_cannot_hide_chain_or_unit_contract_drift(field):
    value = descriptor()
    if field == "chain-hash":
        value["chain"]["context_hash"] = "0" * 64
    elif field == "terms-hash":
        value["chain"]["split_terms_hash"] = "0" * 64
        seal(value["chain"])
    elif field == "legacy-contract":
        value["chain"]["contract"] = "current-worker-dividend-fixture/v1"
        seal(value["chain"])
    elif field == "missing-variant":
        value["variant"] = "missing"
    else:
        source = value["valuation"]["supplied"]["actions"]["events"]
        target = source[1] if field != "pay-time" else source[0]
        target[
            "ratio" if field == "ratio" else "effective_at" if field == "split-time" else "pay_at"
        ] = "1" if field == "ratio" else replay.encode(CLOSE)
    seal(value)
    with pytest.raises((checks.PartialChecksRejected, ValueError)):
        checks._sealed(value)


@pytest.mark.parametrize(
    "field",
    [
        "missing",
        "extra",
        "supplied-shape",
        "registry-extra",
        "approval-tuple",
        "finalization-tuple",
        "finalization-clock",
        "proof-clock",
        "proof-complete",
        "duration-bool",
        "source-type",
        "action-extra",
    ],
)
def test_corporate_decoder_rejects_noncanonical_or_untyped_envelopes(field):
    value = descriptor()
    corporate = value["corporate"]
    if field == "missing":
        value.pop("corporate")
    elif field == "extra":
        corporate["extra"] = True
    elif field == "supplied-shape":
        corporate["supplied"] = {}
    elif field == "registry-extra":
        corporate["registry"]["extra"] = True
    elif field == "approval-tuple":
        corporate["registry"]["approvals"] = tuple(corporate["registry"]["approvals"])
    elif field == "finalization-tuple":
        corporate["finalization_approvals"] = tuple(corporate["finalization_approvals"])
    elif field == "finalization-clock":
        corporate["finalization_approvals"][0]["approved_at"] = False
    elif field == "proof-clock":
        corporate["supplied"]["evidence"]["proof"]["recorded_at"] = "not-a-clock"
    elif field == "proof-complete":
        corporate["supplied"]["evidence"]["proof"]["complete"] = 1
    elif field == "duration-bool":
        corporate["registry"]["approvals"][0]["max_age"]["microseconds"] = True
    elif field == "source-type":
        corporate["supplied"]["evidence"]["proof"]["source_id"] = 1
    else:
        corporate["supplied"]["evidence"]["events"][0]["extra"] = True
    with pytest.raises(RuntimeError, match="^CURRENT_PARTIAL_CORPORATE_ENCODING_INVALID$"):
        checks.fixture._decode_corporate(value)


@pytest.mark.parametrize(
    "field",
    [
        "recorded-before",
        "recorded-after",
        "available-before",
        "available-after",
        "as-of",
        "new-runtime-clock",
        "source",
        "evidence-id",
        "adapter",
        "approval-source",
        "approval-clock",
        "approval-hash",
        "approval-age",
        "final-approval-clock",
        "final-approval-source",
        "final-approval-hash",
        "final-approval-window",
        "payment-confirmation",
    ],
)
def test_resigning_cannot_rebase_original_corporate_receipts_or_source_policy(field):
    value = descriptor()
    corporate = value["corporate"]
    proof = corporate["supplied"]["evidence"]["proof"]
    stamp = replay._timestamp(proof["recorded_at"])
    approval = corporate["registry"]["approvals"][0]
    final = corporate["finalization_approvals"][0]
    if field.startswith("recorded-") or field.startswith("available-"):
        name, direction = field.split("-")
        proof[name + "_at"] = replay.encode(
            stamp + timedelta(microseconds=1 if direction == "after" else -1)
        )
    elif field == "as-of":
        proof["as_of"] = replay.encode(stamp - timedelta(microseconds=1))
    elif field == "new-runtime-clock":
        proof.update(
            {key: replay.encode(START) for key in ("as_of", "available_at", "recorded_at")}
        )
    elif field in {"source", "evidence-id", "adapter"}:
        key = {"source": "source_id", "evidence-id": "evidence_id", "adapter": "adapter_hash"}[
            field
        ]
        proof[key] = "0" * 64
    elif field == "approval-source":
        approval["source_id"] = "different-source"
    elif field == "approval-clock":
        approval["approved_at"] = replay.encode(START)
    elif field == "approval-hash":
        approval["normalized_payload_hash"] = "0" * 64
    elif field == "approval-age":
        approval["max_age"]["microseconds"] += 1
    elif field == "final-approval-clock":
        final["approved_at"] = replay.encode(START)
    elif field == "final-approval-source":
        final["source_id"] = "different-source"
    elif field == "final-approval-hash":
        final["input_hash"] = "0" * 64
    elif field == "final-approval-window":
        final["valid_through"] = replay.encode(
            replay._timestamp(final["valid_through"]) + timedelta(days=1)
        )
    else:
        corporate["supplied"]["finalizations"][0]["payment_confirmed_at"] = replay.encode(START)
    seal(value)
    # Every alteration is still decodable: rejection comes from the original
    # independent envelope oracle, not a broken hash or malformed JSON.
    checks.fixture._decode_corporate(value)
    with pytest.raises(
        checks.PartialChecksRejected, match="^CURRENT_PARTIAL_SEALED_CORPORATE_INVALID$"
    ):
        checks._sealed(value)


def original_order(role):
    """Submit and confirm the unchanged real kernel request with its 500-share cap."""
    value = descriptor()
    chain = value["chain"]
    frame = checks.fixture._frame(value)
    times = chain["synthetic_times"]
    formal = replay._timestamp(times["formal"])
    account = kernel.Account(role, "CNY", D("100000"), formal - timedelta(hours=3))
    request = kernel.Request(
        chain[f"{role}_order_id"],
        "independent-partial-intent",
        frame.identity.id,
        "buy",
        D("300" if role == "strategy" else "900"),
        D("40000" if role == "strategy" else "100000"),
        formal + timedelta(minutes=1),
        formal + timedelta(minutes=1),
        replay._timestamp(times["submitted_at"]),
        D("5000"),
        formal,
        formal + timedelta(minutes=1),
    )
    account = kernel.submit_order(account, request, frame.rules, frame.calendar)
    opening = kernel.OpenEvidence(
        chain["evidence_id"],
        frame.identity.id,
        replay._timestamp(times["opens_at"]),
        replay._timestamp(times["execution_close"]),
        "tradable",
        D("100"),
    )
    return kernel.confirm_open(account, request.order_id, opening, START), request.order_id


@pytest.mark.parametrize("role", checks.ROLES)
def test_partial_event_oracle_admits_normal_original_kernel_confirmation(role):
    account, order_id = original_order(role)
    checks.validate_partial_events(account, role, order_id)
    order = account.orders[0]
    assert order.request.quantity == D("300" if role == "strategy" else "900")
    assert order.request.historical_volume == 5000 and order.liquidity_cap == 500
    assert order.filled_quantity == D("300" if role == "strategy" else "500")
    assert order.cancelled_quantity == D("0" if role == "strategy" else "400")
    assert order.status == ("filled" if role == "strategy" else "partial_cancelled")
    assert kernel.project(account).frozen == 0


@pytest.mark.parametrize("role", checks.ROLES)
@pytest.mark.parametrize(
    "field",
    [
        "missing-order",
        "volume",
        "cap",
        "missing-fill",
        "duplicate-fill",
        "quantity",
        "cash",
        "frozen",
    ],
)
def test_partial_event_oracle_rejects_original_order_or_fill_substitution(role, field):
    account, order_id = original_order(role)
    order = account.orders[0]
    events = list(account.events)
    index = next(index for index, event in enumerate(events) if event.kind == "fill")
    if field == "missing-order":
        account = replace(account, orders=())
    elif field == "volume":
        account = replace(
            account,
            orders=(replace(order, request=replace(order.request, historical_volume=D("4999"))),),
        )
    elif field == "cap":
        account = replace(account, orders=(replace(order, liquidity_cap=D("400")),))
    elif field == "missing-fill":
        events.pop(index)
    elif field == "duplicate-fill":
        events.append(events[index])
    else:
        events[index] = replace(events[index], **{field: getattr(events[index], field) + 1})
    account = replace(account, events=tuple(events))
    with pytest.raises(
        checks.PartialChecksRejected, match="^CURRENT_PARTIAL_PARTIAL_EVENT_INVALID$"
    ):
        checks.validate_partial_events(account, role, order_id)


@pytest.mark.parametrize(
    "field", ["missing", "duplicate", "cash", "frozen", "quantity", "cost", "commission", "tax"]
)
def test_partial_remainder_must_exist_once_and_cannot_release_money_twice(field):
    account, order_id = original_order("benchmark")
    events = list(account.events)
    index = next(index for index, event in enumerate(events) if event.kind == "remainder_cancelled")
    if field == "missing":
        events.pop(index)
    elif field == "duplicate":
        events.append(events[index])
    else:
        events[index] = replace(events[index], **{field: D("1")})
    with pytest.raises(
        checks.PartialChecksRejected, match="^CURRENT_PARTIAL_PARTIAL_EVENT_INVALID$"
    ):
        checks.validate_partial_events(
            replace(account, events=tuple(events)), "benchmark", order_id
        )


def test_fully_filled_strategy_cannot_acquire_benchmark_remainder_event():
    account, order_id = original_order("strategy")
    remainder = kernel.Event(
        f"order:{order_id}:cancel-remainder",
        "remainder_cancelled",
        START,
        START,
    )
    with pytest.raises(
        checks.PartialChecksRejected, match="^CURRENT_PARTIAL_PARTIAL_EVENT_INVALID$"
    ):
        checks.validate_partial_events(
            replace(account, events=(*account.events, remainder)), "strategy", order_id
        )


def test_old_d_report_price_is_not_accepted_as_post_split_source(source_boundary):
    item = source_boundary
    bar = item.session.get(checks.BarRevision, item.anchor["bar_id"])
    bar.raw_hash = replay.digest(
        [
            checks.SOURCE_MARKER,
            bar.instrument_id,
            replay.encode(item.source.as_of),
            replay.encode(item.source.prices[0].recorded_at),
            "50.5",
        ]
    )
    with pytest.raises(checks.PartialChecksRejected, match="PRICE_PUBLICATION_INVALID"):
        checks._source(
            item.session, item.value, item.source, item.registry, started_at=item.started_at
        )


def test_no_old_three_phase_oracles_writers_locks_clock_or_provider_override():
    source = inspect.getsource(checks)
    tree = ast.parse(source)
    imports = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not any(
        "current_worker_dividend_acceptance" in name or "current_worker_valuation_checks" in name
        for name in imports
    )
    forbidden = {
        "commit",
        "rollback",
        "add",
        "flush",
        "execute_run",
        "refresh_account",
        "refresh_pair",
        "scan",
        "create_engine",
        "Popen",
        "patch",
        "provide_inputs",
    }
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not called & forbidden
    assert "FOR UPDATE" not in source and "FOR SHARE" not in source


def test_final_reports_must_retain_an_actual_older_financial_head(boundary):
    item = boundary
    item.session.tables[checks.SimulationValuationReport] = list(item.latest.values())
    with pytest.raises(checks.PartialChecksRejected, match="EARLY_REPORT_MISSING"):
        checks.ready_to_audit(item.session, item.descriptor)


@pytest.mark.parametrize("pending", ["valuation-job", "comparison-job", "old-report"])
def test_partial_final_head_waits_before_rejecting_missing_early_prefix(boundary, pending):
    item = boundary
    item.session.tables[checks.SimulationValuationReport] = list(item.latest.values())
    if pending == "valuation-job":
        item.session.records[checks.SimulationValuationJob, "strategy"].status = "waiting"
    elif pending == "comparison-job":
        item.job.last_strategy_valuation_sequence -= 1
    else:
        item.latest["strategy"].account_revision -= 1
    assert checks.ready_to_audit(item.session, item.descriptor) is False


@pytest.fixture
def prepared_financial(monkeypatch):
    chain = descriptor()["chain"]
    session = Session()
    summaries, rows = {}, {}
    for role in checks.ROLES:
        prepared = chain["prepared_accounts"][role]
        row = checks.SimulationAccount(
            id=role,
            revision=prepared["revision"],
            binding_hash=prepared["binding_hash"],
            state_hash=prepared["state_hash"],
            instrument_id=chain["instrument_id"],
        )
        rows[role] = row
        summaries[role] = {
            "id": role,
            "revision": prepared["revision"],
            "binding_hash": prepared["binding_hash"],
            "state_hash": prepared["state_hash"],
            "cash": "100000",
            "fees": "0",
            "frozen_cash": prepared["frozen"],
            "available_cash": "0",
            "positions": [],
            "orders": [{"id": chain[f"{role}_order_id"], "status": "accepted"}],
        }
        session.records[checks.SimulationAccount, role] = row
    session.tables[checks.SimulationConfirmationRun] = [
        checks.SimulationConfirmationRun(
            id=role + "-run",
            account_id=role,
            order_id=chain[f"{role}_order_id"],
            status="waiting",
            attempt=0,
            created_at=SEAL,
            updated_at=SEAL,
        )
        for role in checks.ROLES
    ]
    monkeypatch.setattr(
        checks.common,
        "_read_verified",
        lambda _s, _d, role: (
            rows[role],
            None,
            [],
            summaries[role],
        ),
    )
    return session, chain, summaries


def test_initial_financial_snapshot_preserves_actual_pending_confirmation_columns(
    prepared_financial,
):
    session, chain, _ = prepared_financial
    before = checks.financial_snapshot(session, chain, complete=False)
    assert set(before) == {"strategy", "benchmark"}
    for role in checks.ROLES:
        value = before[role]
        assert value["run"]["status"] == "waiting" and value["run"]["attempt"] == 0
        assert (
            value["facts"] == value["attempts"] == value["commands"] == value["fact_receipts"] == []
        )
        assert value["account"]["revision"] == chain["prepared_accounts"][role]["revision"]
        assert "export_hashes" not in value
    session.tables[checks.SimulationConfirmationRun][0].updated_at += timedelta(microseconds=1)
    assert checks.financial_snapshot(session, chain, complete=False) != before


@pytest.mark.parametrize(
    "change", ["filled", "cash", "fees", "position", "revision", "state", "run", "attempt"]
)
def test_initial_financial_snapshot_cannot_begin_after_preexecution(prepared_financial, change):
    session, chain, summaries = prepared_financial
    summary = summaries["strategy"]
    if change == "filled":
        summary["orders"][0]["status"] = "filled"
    elif change in {"cash", "fees"}:
        summary[change] = "1"
    elif change == "position":
        summary["positions"] = [{"quantity": "1"}]
    elif change == "revision":
        summary["revision"] += 1
    elif change == "state":
        summary["state_hash"] = "0" * 64
    elif change == "run":
        session.tables[checks.SimulationConfirmationRun][0].status = "succeeded"
    else:
        session.tables[checks.SimulationConfirmationAttempt] = [
            checks.SimulationConfirmationAttempt(run_id="strategy-run", number=1)
        ]
    with pytest.raises(checks.PartialChecksRejected, match="PREPARATION_ALREADY_EXECUTED"):
        checks.financial_snapshot(session, chain, complete=False)


def test_financial_unknown_failure_is_closed_without_private_native_text(
    prepared_financial, monkeypatch
):
    session, chain, _ = prepared_financial

    def fail(*_args):
        raise RuntimeError("postgresql://private/password SELECT sensitive_value")

    monkeypatch.setattr(checks.common, "_read_verified", fail)
    with pytest.raises(
        checks.PartialChecksRejected, match="^CURRENT_PARTIAL_FINANCIAL_READ_INVALID$"
    ):
        checks.financial_snapshot(session, chain, complete=False)
