"""Real detached paired ledgers, frozen valuation points and comparison reports.

The SELECT adapter is in-memory only. It rejects mutable jobs, writes, locks and
unknown predicate shapes; neither the builder nor the adapter accesses sources.
"""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace as Row

from sqlalchemy.sql import operators
from test_confirmation_source_results_fixtures import _command, _response
from test_valuation_source_results import Session as ValuationSession
from test_valuation_source_results_fixtures import fixture_case as valuation_case

from laicai.execution import (
    accounts,
    comparison,
    comparison_service,
    comparison_sources,
    replay,
    valuation,
    valuation_service,
    valuation_sources,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.resume_gate import registry_payload
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.platform.comparison_source_contract import ComparisonSourceEvent

SIDES = ("strategy", "benchmark")
MODES = {
    "complete",
    "missing",
    "market_unapproved",
    "actions_unapproved",
    "both_unapproved",
    "empty",
    "absent_benchmark",
    "blocked",
}


class Session(ValuationSession):
    """Only immutable single-table SELECTs against genuinely calculated rows."""

    def __init__(self, fixture):
        super().__init__(fixture.account_fixture)
        self.fixture = fixture
        self.rows = {
            key: value
            for key, value in self.rows.items()
            if key[0] is not SimulationValuationReport
        }
        self.rows.update(
            ((SimulationValuationReport, report.id), report) for report in fixture.valuation_reports
        )
        if fixture.report is not None:
            self.rows[SimulationComparisonReport, fixture.report.id] = fixture.report

    def _read(self, statement):
        super()._read(statement)
        assert "comparison_jobs" not in str(statement) and "action_jobs" not in str(statement)

    @staticmethod
    def _matches(row, expression):
        if expression.operator in (operators.and_, operators.or_):
            checks = (Session._matches(row, child) for child in expression.clauses)
            return all(checks) if expression.operator is operators.and_ else any(checks)
        assert expression.operator in {
            operators.eq,
            operators.ne,
            operators.lt,
            operators.le,
            operators.gt,
            operators.ge,
            operators.in_op,
        }, "Unexpected immutable SELECT predicate"
        actual, expected = getattr(row, expression.left.key), expression.right.value
        return (
            actual in expected
            if expression.operator is operators.in_op
            else expression.operator(actual, expected)
        )

    def _matching(self, statement):
        model = statement.column_descriptions[0]["entity"]
        values = [row for (kind, _), row in self.rows.items() if kind is model]
        values = [
            row
            for row in values
            if all(self._matches(row, predicate) for predicate in statement._where_criteria)
        ]
        if statement._distinct_on:
            values.sort(key=lambda row: (row.as_of, -row.sequence))
            unique = {}
            for row in values:
                unique.setdefault(row.as_of, row)
            values = list(unique.values())
        else:
            for order in reversed(statement._order_by_clauses):
                descending = getattr(order, "modifier", None) is operators.desc_op
                field = order.element.key if descending else order.key
                values.sort(key=lambda row: getattr(row, field), reverse=descending)
        limit = statement._limit_clause
        return values if limit is None else values[: limit.value]

    def scalars(self, statement):
        if statement.column_descriptions[0]["entity"] is not SimulationValuationReport:
            return super().scalars(statement)
        self._read(statement)
        values = self._matching(statement)
        return (
            [row.id for row in values]
            if list(statement.selected_columns.keys()) == ["id"]
            else values
        )

    def scalar(self, statement):
        if getattr(statement, "column_descriptions", [{}])[0].get("entity") not in {
            SimulationValuationReport,
            SimulationComparisonReport,
            SimulationBenchmarkPair,
        }:
            return super().scalar(statement)
        self._read(statement)
        values = self._matching(statement)
        assert len(values) <= 1
        return values[0] if values else None

    def execute(self, statement):
        model = statement.column_descriptions[0]["entity"]
        if model not in {
            SimulationValuationReport,
            SimulationComparisonReport,
            SimulationBenchmarkPair,
        }:
            return super().execute(statement)
        self._read(statement)
        values = self._matching(statement)
        assert len(values) <= 1
        names = statement.selected_columns.keys()
        value = {name: getattr(values[0], name) for name in names} if values else None
        return Row(mappings=lambda: Row(one_or_none=lambda: value))

    def get(self, model, identifier):
        if model in {SimulationValuationReport, SimulationComparisonReport}:
            assert self.depth > 0
            self.reads.append(("get:" + model.__tablename__, identifier))
            if self.failure:
                raise self.failure
            return self.rows.get((model, identifier))
        return super().get(model, identifier)


def _valuation(row, initial, facts, supplied, registry, template, sequence):
    """Use original frozen approvals to derive accepted inputs and all math."""
    identity = Row(id=row.instrument_id, currency=row.currency, timezone=supplied.calendar.timezone)
    prices, reasons = [], []
    for price in supplied.prices:
        if valuation_sources._approved(
            registry, "market", price, identity, template.as_of, template.known_at
        ):
            prices.append(price)
        else:
            reasons.append("VALUATION_MARKET_UNAPPROVED")
    actions = supplied.actions
    if actions is not None and not valuation_sources._approved(
        registry, "actions", actions, identity, template.as_of, template.known_at
    ):
        actions = None
        reasons.append("VALUATION_ACTIONS_UNAPPROVED")
    prices, reasons = tuple(prices), tuple(dict.fromkeys(reasons))
    inputs = {
        "contract": "valuation-input/v1",
        "supplied": replay.encode(supplied),
        "registry": registry_payload(registry),
        "accepted_prices": replay.encode(prices),
        "accepted_actions": replay.encode(actions),
        "reasons": list(reasons),
    }
    selected, revision, fact_id, fact_at = valuation.select_state(
        initial,
        [{"id": fact.id, **accounts.fact_dict(fact)} for fact in facts],
        as_of=template.as_of,
        known_at=template.known_at,
    )
    state_hash, input_hash = replay.account_hash(selected), replay.digest(inputs)
    identifier = replay.digest(
        valuation_service._identity(
            row, revision, state_hash, template.as_of, input_hash, template.manifest_hash
        )
    )
    payload = valuation.evaluate(
        selected,
        instrument_id=row.instrument_id,
        revision=revision,
        state_hash=state_hash,
        binding_hash=row.binding_hash,
        last_fact_at=fact_at,
        as_of=template.as_of,
        known_at=template.known_at,
        prices=prices,
        actions=actions,
        extra_reasons=reasons,
    )
    payload.update(
        report_id=identifier, data_mode="fixture", published_at=replay.encode(template.recorded_at)
    )
    result = Row(
        **{
            **vars(template),
            "id": identifier,
            "sequence": sequence,
            "account_id": row.id,
            "account_revision": revision,
            "state_hash": state_hash,
            "binding_hash": row.binding_hash,
            "last_fact_id": fact_id,
            "account_payload": replay.account_payload(selected),
            "inputs": inputs,
            "input_hash": input_hash,
            "payload": payload,
            "payload_hash": replay.digest(payload),
            "status": payload["status"],
        }
    )
    assert valuation_service.verify_report(row, result, facts=facts) == payload
    return result


def fixture_case(mode="complete"):
    """Build real paired reports; blocked means a captured valuation blocker."""
    if type(mode) is not str or mode not in MODES:
        raise ValueError("Unknown detached comparison fixture")
    base = valuation_case(benchmark=True)
    pair, owner = base.pair, base.owner
    rows, facts = (
        {"strategy": owner, "benchmark": base.row},
        {"strategy": [], "benchmark": base.facts},
    )
    summary = _response(owner, base.owner_initial, 0, owner.created_at)
    submitted = replay.replay(base.initial, [accounts.fact_dict(base.facts[0])])
    opening = _command(
        f"open:{owner.id}",
        "open",
        {
            "release_id": base.release.id,
            "initial_cash": owner.initial_cash,
            "rules": base.rule,
            "test_scope": True,
            "experiment": "independent-buy-and-hold/v1",
        },
        {
            **summary,
            "strategy_account": deepcopy(summary),
            "pair_id": pair.id,
            "benchmark_account": _response(base.row, submitted, 1, base.facts[0].processed_at),
        },
    )
    commands = [opening, *base.commands]
    supplied, registry = base.valuation_input, base.registry
    if mode == "missing":
        supplied = replace(supplied, prices=())
    denied = set()
    if mode in {"market_unapproved", "both_unapproved"}:
        denied.add("market")
    if mode in {"actions_unapproved", "both_unapproved"}:
        denied.add("actions")
    benchmark_report = _valuation(
        base.row,
        base.initial,
        base.facts,
        supplied,
        tuple(p for p in registry if p.category not in denied),
        base.report,
        3,
    )
    strategy_report = _valuation(
        owner,
        base.owner_initial,
        [],
        valuation_sources.ValuationInput(base.report.as_of, base.calendar_receipt),
        registry,
        base.report,
        1,
    )
    reports = [] if mode == "empty" else [strategy_report]
    if mode not in {"empty", "absent_benchmark"}:
        reports.append(benchmark_report)
    marks = {
        side: report.sequence if report in reports else 0
        for side, report in zip(SIDES, (strategy_report, benchmark_report), strict=True)
    }
    heads = comparison_service._heads(rows)
    known = base.report.recorded_at + timedelta(seconds=1)
    recorded, checked = known + timedelta(seconds=1), known + timedelta(seconds=2)
    blocks = dict.fromkeys(SIDES)
    if mode == "blocked":
        blocks["benchmark"] = {
            "status": "blocked",
            "reason_code": "VALUATION_PROVIDER_UNAVAILABLE",
            "last_checked_at": replay.encode(known),
            "last_seen_revision": base.row.revision,
            "last_report_id": benchmark_report.id,
        }
    calendar_approval = next(p for p in registry if p.category == "calendar")
    proof = {
        "contract": "comparison-calendar/v1",
        "identity": {
            "instrument_id": owner.instrument_id,
            "currency": owner.currency,
            "timezone": base.calendar_receipt.timezone,
            "data_mode": "fixture",
        },
        "receipt": replay.encode(base.calendar_receipt),
        "receipt_hash": valuation_sources.input_digest(base.calendar_receipt),
        "approval": registry_payload(calendar_approval),
        "created_at": replay.encode(pair.created_at),
        "as_of": replay.encode(base.report.as_of),
    }
    comparison_sources.validate(
        proof,
        instrument_id=owner.instrument_id,
        currency=owner.currency,
        created_at=pair.created_at,
        known_at=known,
    )
    account_fixture = Row(**{**vars(base), "commands": commands})
    fixture = Row(
        base=base,
        account_fixture=account_fixture,
        pair=pair,
        rows=rows,
        facts=facts,
        commands=commands,
        openings=base.openings,
        release=base.release,
        market_rows=base.market_rows,
        valuation_reports=reports,
        strategy_report=strategy_report,
        benchmark_report=benchmark_report,
        report=None,
        mode=mode,
        heads=heads,
        watermarks=marks,
        blocks=blocks,
        calendar_proof=proof,
        known_at=known,
        source_checked=checked,
        source_checked_at=checked,
        checked_at=checked + timedelta(seconds=2),
    )
    session = Session(fixture)
    with session.no_autoflush:
        inputs = comparison_service._build_inputs(
            session, pair, rows, facts, heads, marks, proof, blocks, known_at=known
        )
    runtime, payload = comparison_service.manifest(), comparison.evaluate(inputs)
    input_hash, manifest_hash = replay.digest(inputs), replay.digest(runtime)
    identifier = comparison_service._identifier(pair.id, input_hash, manifest_hash)
    payload.update(
        report_id=identifier, known_at=replay.encode(known), published_at=replay.encode(recorded)
    )
    report = Row(
        id=identifier,
        sequence=5,
        pair_id=pair.id,
        strategy_watermark=marks["strategy"],
        benchmark_watermark=marks["benchmark"],
        start_at=pair.created_at,
        end_at=replay._timestamp(payload["end_at"]),
        known_at=known,
        recorded_at=recorded,
        inputs=inputs,
        input_hash=input_hash,
        manifest=runtime,
        manifest_hash=manifest_hash,
        payload=payload,
        payload_hash=replay.digest(payload),
        status=payload["status"],
    )
    context = {
        "pair_id": pair.id,
        "strategy_account_id": owner.id,
        "benchmark_account_id": base.row.id,
        "strategy_binding_hash": owner.binding_hash,
        "benchmark_binding_hash": base.row.binding_hash,
        "policy_hash": pair.policy_hash,
        "instrument_id": owner.instrument_id,
        "currency": owner.currency,
        "data_mode": "fixture",
        "created_at": pair.created_at,
        "venue": "TEST",
        "timezone": base.calendar_receipt.timezone,
    }
    for side, valuation_report in zip(SIDES, (strategy_report, benchmark_report), strict=True):
        present = valuation_report in reports
        context[side] = {
            "head_revision": rows[side].revision,
            "head_state_hash": rows[side].state_hash,
            "head_fact_id": facts[side][-1].id if facts[side] else None,
            "valuation_sequence": marks[side],
            "valuation_block": deepcopy(blocks[side]),
            **{
                "valuation_" + name: getattr(valuation_report, column) if present else None
                for name, column in (
                    ("report_id", "id"),
                    ("account_revision", "account_revision"),
                    ("state_hash", "state_hash"),
                    ("input_hash", "input_hash"),
                    ("manifest_hash", "manifest_hash"),
                    ("payload_hash", "payload_hash"),
                    ("as_of", "as_of"),
                    ("known_at", "known_at"),
                    ("recorded_at", "recorded_at"),
                )
            },
        }
    job = {
        "pair_id": pair.id,
        "last_strategy_revision": rows["strategy"].revision,
        "last_benchmark_revision": rows["benchmark"].revision,
        "last_strategy_valuation_sequence": marks["strategy"],
        "last_benchmark_valuation_sequence": marks["benchmark"],
        "last_input_hash": input_hash,
        "last_report_id": identifier,
        "next_check_at": checked + timedelta(minutes=15),
        "last_checked_at": checked,
        "status": "ready" if report.status == "complete" else "incomplete",
        "reason_code": None if report.status == "complete" else "COMPARISON_INCOMPLETE",
    }
    source = {
        "id": 3,
        "contract": "platform-comparison-source/v1",
        "source_relation": "comparison_jobs",
        "run_id": pair.id,
        "captured_at": checked + timedelta(seconds=1),
        "operation": "insert",
        "before": None,
        "after": job,
        "context": context,
    }
    ComparisonSourceEvent.model_validate(source)
    fixture.report, fixture.context, fixture.source, fixture.events, fixture.job = (
        report,
        context,
        source,
        [source],
        job,
    )
    fixture.session_factory = lambda: Session(fixture)
    verification_session = Session(fixture)
    with verification_session.no_autoflush:
        assert (
            comparison_service.verify_report(
                verification_session, pair, rows, facts, report, reproduce=True
            )
            == payload
        )
    return fixture
