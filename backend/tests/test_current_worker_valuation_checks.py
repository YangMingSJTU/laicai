"""Offline Worker valuation oracles, without real engines or resource execution."""

import json
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import current_worker_valuation_checks as checks
import pytest
from test_comparison import fixture_input, reference

from laicai.execution import (
    comparison,
    corporate_actions,
    kernel,
    replay,
    valuation,
    valuation_sources,
)

D = Decimal
CLOSE = datetime(2026, 10, 19, 15, tzinfo=UTC)
CREATED = CLOSE - timedelta(days=4, hours=3)
START = datetime(2026, 10, 20, 12, tzinfo=UTC)
SEAL = START - timedelta(seconds=2)
KNOWN = START + timedelta(seconds=10)


def descriptor(variant="priced"):
    calendar = kernel.Calendar(
        tuple(
            kernel.Session(CLOSE + timedelta(days=i, hours=-6), CLOSE + timedelta(days=i))
            for i in range(-5, 2)
        ),
        CREATED - timedelta(days=2),
        CLOSE + timedelta(days=2),
        CREATED - timedelta(days=2),
    )
    action = kernel.Dividend(
        "D:nonempty",
        "TEST:VALUATION",
        "CNY",
        CLOSE - timedelta(days=2, hours=1),
        CLOSE - timedelta(days=1, hours=1),
        CLOSE - timedelta(hours=1),
        CREATED - timedelta(days=1),
        D("1"),
        D("0.1"),
        D("0.01"),
    )
    receipt = valuation_sources.CalendarReceipt("calendar", "c" * 64, calendar, SEAL, "UTC")
    coverage = valuation.ActionCoverage(
        "actions",
        "a" * 64,
        "TEST:VALUATION",
        "CNY",
        calendar.covers_from,
        calendar.covers_through,
        SEAL,
        SEAL,
        True,
        (action,),
    )
    prices = (
        ()
        if variant == "missing"
        else (
            valuation.PriceReceipt(
                "market",
                "snapshot",
                "bar",
                "d" * 64,
                kernel.Price("TEST:VALUATION", "CNY", D("101"), CLOSE, SEAL, "raw"),
                SEAL,
            ),
        )
    )
    supplied = valuation_sources.ValuationInput(CLOSE, receipt, prices, coverage)
    entries = [("calendar", receipt), ("actions", coverage), *[("market", p) for p in prices]]
    approvals = tuple(
        valuation_sources.Approval(
            category,
            value.source_id,
            valuation_sources.input_digest(value),
            "TEST:VALUATION",
            "CNY",
            "UTC",
            "fixture",
            SEAL,
            calendar.covers_from,
            calendar.covers_through,
            timedelta(days=2),
        )
        for category, value in entries
    )
    from laicai.execution.resume_gate import registry_payload

    result = {
        "variant": variant,
        "dividend": {
            "instrument_id": "TEST:VALUATION",
            "pair_id": "f" * 64,
            "strategy_account_id": "strategy",
            "benchmark_account_id": "benchmark",
            "prepared_accounts": {"strategy": {"revision": 4}, "benchmark": {"revision": 1}},
            "action_terms": corporate_actions.action_payload(action),
        },
        "valuation": {
            "supplied": replay.encode(supplied),
            "registry": registry_payload(approvals),
            "price_publication": None
            if variant == "missing"
            else {
                "snapshot_id": "snapshot",
                "bar_id": "bar",
                "observation_id": "observation",
            },
        },
    }
    seal(result)
    return result


def seal(value):
    value["context_hash"] = replay.digest(
        {key: item for key, item in value.items() if key != "context_hash"}
    )


def report_curve(value):
    inputs = fixture_input()
    inputs["pair"].update(
        id="f" * 64,
        instrument_id="TEST:VALUATION",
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
            unit_price="101",
            fees=wanted["fees"],
            net=wanted["dividend_net_paid"],
            tax=wanted["dividend_tax_paid"],
            revision=8 if role == "strategy" else 5,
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
                    "instrument_id": "TEST:VALUATION",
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


@pytest.mark.parametrize("variant", ["priced", "missing"])
def test_real_pure_comparison_retains_gaps_and_exact_endpoint_math(variant):
    value = descriptor(variant)
    inputs, payload, latest = report_curve(value)
    checks._comparison_numbers(payload, value, latest, CREATED)
    assert payload["status"] == "incomplete"
    assert payload["summary"]["comparable_points"] == (2 if variant == "priced" else 1)
    assert payload["summary"]["excess_return"] == ("-0.0108" if variant == "priced" else None)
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
@pytest.mark.parametrize("variant", ["priced", "missing"])
@pytest.mark.parametrize("key", ["cash", "fees", "held_market_value", "equity"])
def test_latest_math_rejects_zero_fallback_double_fee_and_missing_values(role, variant, key):
    _, _, latest = report_curve(descriptor(variant))
    payload = deepcopy(latest[role].payload)
    payload["components"][key] = "0"
    with pytest.raises(checks.ValuationChecksRejected, match="VALUATION_AMOUNT_MISMATCH"):
        checks._latest_numbers(payload, role, variant)


@pytest.mark.parametrize("key", ["quantity", "cost", "unit_price", "market_value", "source_ref"])
def test_latest_position_and_raw_receipt_cannot_be_substituted(key):
    _, _, latest = report_curve(descriptor())
    payload = deepcopy(latest["strategy"].payload)
    payload["positions"][0][key] = None
    with pytest.raises(checks.ValuationChecksRejected, match="VALUATION_AMOUNT_MISMATCH"):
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
    with pytest.raises(checks.ValuationChecksRejected, match="COMPARISON_AMOUNT_MISMATCH"):
        checks._comparison_numbers(payload, value, latest, CREATED)


@pytest.mark.parametrize("variant", ["priced", "missing"])
def test_sealed_descriptor_parses_without_provider_or_registry_access(variant):
    value = descriptor(variant)
    source, registry = checks._sealed(value)
    assert source.as_of == CLOSE and len(registry) == (3 if variant == "priced" else 2)
    assert len(source.prices) == (1 if variant == "priced" else 0)
    assert source.actions.events[0].gross_per_share == 1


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
    with pytest.raises((checks.ValuationChecksRejected, ValueError)):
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
        return iter(values)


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
            instrument_id="TEST:VALUATION",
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
        rows[role], reports[role], latest[role] = row, [report], report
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
    monkeypatch.setattr(checks.dividend, "ready_to_audit", lambda *_: True)
    monkeypatch.setattr(
        checks.dividend, "financial_snapshot", lambda *_args, **_kw: {"complete": True}
    )
    monkeypatch.setattr(
        checks.dividend.common, "_read_verified", lambda _s, _d, role: (rows[role], None, [], {})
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
        monkeypatch.setattr(checks.dividend, "ready_to_audit", lambda *_: False)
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
    with pytest.raises(checks.ValuationChecksRejected, match="NOT_READY"):
        checks.snapshot(item.session, item.descriptor, started_at=START)


def test_extra_financial_revision_is_rejected_not_polled_forever(boundary):
    boundary.rows["strategy"].revision += 1
    with pytest.raises(checks.ValuationChecksRejected, match="FINANCIAL_HEAD_CHANGED"):
        checks.ready_to_audit(boundary.session, boundary.descriptor)


def test_early_immutable_report_columns_are_kept_in_fixed_snapshot(boundary):
    item = boundary
    early = checks.SimulationValuationReport(
        id="e" * 64, account_id="strategy", sequence=2, payload={"early": True}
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
    with pytest.raises(checks.ValuationChecksRejected, match="REPORT_LIMIT_EXCEEDED"):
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
    with pytest.raises(checks.ValuationChecksRejected, match="CURRENT_JOB_INVALID"):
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
    with pytest.raises(checks.ValuationChecksRejected, match="VALUATION_RUNTIME_CHANGED"):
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
        with pytest.raises(
            checks.ValuationChecksRejected, match="^CURRENT_VALUATION_READ_INVALID$"
        ):
            operation()
    assert capsys.readouterr() == ("", "")


@pytest.fixture
def source_boundary(monkeypatch):
    import test_current_worker_valuation_fixture as source_test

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
    else:
        bar.source_id = "unapproved-source"
    with pytest.raises(checks.ValuationChecksRejected, match="PRICE_PUBLICATION_INVALID"):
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
    with pytest.raises(checks.ValuationChecksRejected, match="VALUATION_SOURCE_CHANGED"):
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
        with pytest.raises(checks.ValuationChecksRejected, match="SOURCE_UNAPPROVED"):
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
    with pytest.raises(checks.ValuationChecksRejected, match="SOURCE_NOT_PRESEALED"):
        checks._source(
            item.session,
            item.value,
            item.source,
            item.registry,
            started_at=item.source.calendar.recorded_at,
        )


def test_missing_scenario_must_have_no_current_close_bar(source_boundary):
    item = source_boundary
    value = deepcopy(item.value)
    value["variant"] = "missing"
    value["valuation"]["supplied"]["prices"] = []
    value["valuation"]["price_publication"] = None
    seal(value)
    source, registry = checks._sealed(value)
    with pytest.raises(checks.ValuationChecksRejected, match="MISSING_PRICE_HAS_CURRENT_BAR"):
        checks._source(item.session, value, source, registry, started_at=item.started_at)
