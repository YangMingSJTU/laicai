"""Detached decision fixtures: real ledgers, sealed research and original receipts.

Readiness hashes are honest synthetic summary references, not source approvals.
The SELECT spy never exposes mutable windows, research jobs or account caches.
"""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as Row
from uuid import uuid4

from sqlalchemy.sql import operators
from test_confirmation_source_results import Session as PrefixSession
from test_confirmation_source_results_fixtures import _command, _fact, _response
from test_decision_receipt_contract import valid_receipt

from laicai.execution import accounts, decision_jobs, kernel, replay, resume_contract, signals
from laicai.execution.decision_receipt_contract import CONTRACT as RECEIPT_CONTRACT
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import SimulationAccount
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.decision_source_contract import CONTRACT, DecisionSourceEvent
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

SOURCE_MODELS = {
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    StrategyVersion,
    StrategyObservation,
    SimulationDecisionReceipt,
}


class Session(PrefixSession):
    """Explicit, bounded immutable SELECTs only; no live resources are constructed."""

    def __init__(self, fixture):
        super().__init__(fixture)
        self.rows.update(fixture.source_rows)
        self.database = "laicai_test_decision_proof"

    def _read(self, statement):
        super()._read(statement)
        assert not any(
            name in str(statement)
            for name in (
                "decision_windows",
                "research_runs",
                "research_attempts",
                "valuation_jobs",
                "action_jobs",
                "comparison_jobs",
            )
        )

    @staticmethod
    def _matches(row, expression):
        if expression.operator in (operators.and_, operators.or_):
            values = (Session._matches(row, item) for item in expression.clauses)
            return all(values) if expression.operator is operators.and_ else any(values)
        assert expression.operator in {
            operators.eq,
            operators.ne,
            operators.lt,
            operators.le,
            operators.gt,
            operators.ge,
            operators.in_op,
        }, "Unknown immutable predicate"
        actual, expected = getattr(row, expression.left.key), expression.right.value
        return (
            actual in expected
            if expression.operator is operators.in_op
            else expression.operator(actual, expected)
        )

    def _matching(self, statement):
        model = statement.column_descriptions[0]["entity"]
        values = [value for (kind, _), value in self.rows.items() if kind is model]
        values = [
            row
            for row in values
            if all(self._matches(row, item) for item in statement._where_criteria)
        ]
        for order in reversed(statement._order_by_clauses):
            descending = getattr(order, "modifier", None) is operators.desc_op
            field = order.element.key if descending else order.key
            values.sort(key=lambda row: getattr(row, field), reverse=descending)
        limit = statement._limit_clause
        return values if limit is None else values[: limit.value]

    def get(self, model, identifier):
        if model not in SOURCE_MODELS:
            return super().get(model, identifier)
        assert self.depth > 0
        self.reads.append(("get:" + model.__tablename__, identifier))
        if self.failure:
            raise self.failure
        return self.rows.get((model, identifier))

    def execute(self, statement):
        model = statement.column_descriptions[0]["entity"]
        if model is SimulationAccount:
            return super().execute(statement)
        self._read(statement)
        if model is SnapshotBar:
            assert list(statement.selected_columns.keys())[0] == "position"
            parameters = statement.compile().params
            assert parameters.pop("snapshot_id_1") == self.fixture.env.snapshot.id
            assert not parameters or set(parameters) == {"param_1"}
            values = list(enumerate(self.fixture.env.bars))
            return values[: parameters.get("param_1", len(values))]
        assert model in SOURCE_MODELS
        values = self._matching(statement)
        assert len(values) <= 1
        value = (
            {name: getattr(values[0], name) for name in statement.selected_columns.keys()}
            if values
            else None
        )
        return Row(mappings=lambda: Row(one_or_none=lambda: value))

    def scalars(self, statement):
        if statement.column_descriptions[0]["entity"] not in SOURCE_MODELS:
            return super().scalars(statement)
        self._read(statement)
        return self._matching(statement)

    def scalar(self, statement):
        if getattr(statement, "column_descriptions", [{}])[0].get("entity") not in SOURCE_MODELS:
            return super().scalar(statement)
        self._read(statement)
        values = self._matching(statement)
        assert len(values) <= 1
        return values[0] if values else None


def _proof(template, row, account, revision, *, checked, valid_until):
    """Freeze summary references only; no claim of independent approval replay."""
    return {
        **deepcopy(template),
        "account_id": row.id,
        "binding_hash": row.binding_hash,
        "revision": revision,
        "state_hash": replay.account_hash(account),
        "checked_at": replay.encode(checked),
        "valid_until": replay.encode(valid_until),
    }


def fixture_case(outcome="no_trade"):
    """Build a registered resume and one original terminal opportunity, offline."""
    if type(outcome) is not str or outcome not in {"no_trade", "submitted", "missed", "superseded"}:
        raise ValueError("Unknown detached decision outcome")
    template = valid_receipt(
        decreasing=outcome != "submitted", capital="100" if outcome == "submitted" else "100000"
    )
    env = template.env
    identifier = str(uuid4())
    rules = replay.decode_rules(template.binding["rules"])
    calendar = replay.decode_calendar(template.payload["readiness_proof"]["calendar"])
    decision = decision_jobs.window_values(
        calendar, StrategyConfig.model_validate(env.release.config), rules, env.close
    )
    binding = {
        **deepcopy(template.binding),
        "created_at": replay.encode(env.created),
        "initial_cash": "100000",
        "pair_id": None,
        "environment": accounts.environment_manifest(),
        "benchmark": {"kind": "buy_and_hold", "status": "not_configured"},
    }
    row = Row(
        id=identifier,
        role="strategy",
        release_id=env.release.id,
        instrument_id=env.snapshot.instrument_id,
        currency="CNY",
        data_mode="fixture",
        initial_cash=Decimal("100000"),
        created_at=env.created,
        binding=binding,
        binding_hash=replay.digest(binding),
        archived=False,
    )
    initial = kernel.Account(row.id, row.currency, row.initial_cash, row.created_at)
    commands = [
        _command(
            f"open:{identifier}",
            "open",
            {
                "release_id": row.release_id,
                "initial_cash": initial.initial_cash,
                "rules": rules,
                "test_scope": True,
            },
            _response(row, initial, 0, row.created_at),
        )
    ]
    pause_key = f"pause:{identifier}"
    paused, pause = _fact(
        initial,
        "state",
        {"state": "paused"},
        key=pause_key,
        at=env.created,
        sequence=1,
    )
    commands.append(
        _command(
            pause_key,
            "state",
            {
                "account_id": identifier,
                "expected_revision": 0,
                "state": "paused",
                "test_scope": True,
            },
            _response(row, paused, 1, env.created),
        )
    )
    resume_proof = _proof(
        template.payload["readiness_proof"],
        row,
        paused,
        1,
        checked=env.resumed,
        valid_until=env.close,
    )
    resume_key = f"resume:{identifier}"
    payload = {
        "proof": resume_proof,
        "check_id": resume_contract.check_id(resume_proof),
        "resume_after": replay.encode(env.resumed),
    }
    resumed, resume = _fact(paused, "resume", payload, key=resume_key, at=env.resumed, sequence=2)
    commands.append(
        _command(
            resume_key,
            "resume",
            {
                "account_id": identifier,
                "expected_revision": 1,
                "check_id": payload["check_id"],
                "test_scope": True,
            },
            _response(row, resumed, 2, env.resumed),
        )
    )
    facts, current = [pause, resume], resumed
    window_id = replay.digest(
        {"account_id": identifier, "epoch": resume.id, "decision_close": env.close}
    )
    window = Row(
        id=window_id,
        account_id=identifier,
        release_id=row.release_id,
        resume_fact_id=resume.id,
        decision_close=env.close,
        **{key: value for key, value in decision.items() if key != "closes_at"},
        calendar=replay.encode(calendar),
        calendar_hash=replay.digest(replay.encode(calendar)),
        created_at=env.resumed,
    )
    consumed_at = env.submitted
    receipt = plan = None
    terminal_key = f"decision:{window_id}"
    request = {"account_id": identifier, "window_id": window.id, "test_scope": True}
    if outcome in {"no_trade", "submitted"}:
        with env.session.no_autoflush:
            plan = signals.build_registered_decision(
                env.session,
                account=resumed,
                release=env.release,
                registered_observation_id=env.fact.id,
                rules=rules,
                calendar=calendar,
                submitted_at=consumed_at,
            )
        proof = _proof(
            template.payload["readiness_proof"],
            row,
            resumed,
            2,
            checked=consumed_at,
            valid_until=window.window_end,
        )
        planned = plan if outcome == "no_trade" else plan["submission"]
        planned["provenance"].update(
            decision_generated_at=replay.encode(consumed_at),
            resume_fact_id=resume.id,
            decision_window_id=window.id,
            readiness_proof=deepcopy(proof),
        )
        if outcome == "no_trade":
            assert plan["outcome"] == "no_trade"
            payload = replay.encode(
                {
                    "contract": RECEIPT_CONTRACT,
                    "command_key": terminal_key,
                    "account_id": identifier,
                    "binding_hash": row.binding_hash,
                    "account_revision": 2,
                    "state_hash": replay.account_hash(resumed),
                    "head_fact_id": resume.id,
                    "window": {
                        name: getattr(window, name)
                        for name in (
                            "id",
                            "account_id",
                            "resume_fact_id",
                            "release_id",
                            "decision_close",
                            "window_start",
                            "window_end",
                            "opens_at",
                            "execution_closes_at",
                            "calendar_hash",
                        )
                    },
                    "consumed_at": consumed_at,
                    "plan": plan,
                    "readiness_proof": proof,
                }
            )
            receipt = SimulationDecisionReceipt(
                id=replay.digest(payload),
                sequence=7,
                account_id=identifier,
                window_id=window.id,
                resume_fact_id=resume.id,
                release_id=row.release_id,
                registered_observation_id=env.fact.id,
                decision_close=env.close,
                consumed_at=consumed_at,
                account_revision=2,
                head_fact_id=resume.id,
                state_hash=replay.account_hash(resumed),
                payload=payload,
            )
        else:
            assert plan["outcome"] == "trade"
            current, submitted = _fact(
                resumed, "submit", planned, key=terminal_key, at=consumed_at, sequence=3
            )
            facts.append(submitted)
        checked = consumed_at
        reason = plan.get("reason_code")
    elif outcome == "missed":
        checked, reason = window.window_end, "DECISION_WINDOW_EXPIRED"
    else:
        checked, reason = consumed_at, "RESUME_EPOCH_INACTIVE"
        key = f"pause-again:{identifier}"
        current, stopped = _fact(
            resumed,
            "state",
            {"state": "paused"},
            key=key,
            at=checked - timedelta(seconds=1),
            sequence=3,
        )
        facts.append(stopped)
        commands.append(
            _command(
                key,
                "state",
                {
                    "account_id": identifier,
                    "expected_revision": 2,
                    "state": "paused",
                    "test_scope": True,
                },
                _response(row, current, 3, stopped.processed_at),
            )
        )
    commands.append(
        _command(terminal_key, "submit", request, _response(row, current, len(facts), checked))
    )
    row.revision, row.state_hash = len(facts), replay.account_hash(current)
    row.projection = accounts._cache(current, False)
    waiting = {
        "id": window.id,
        "status": "waiting",
        "reason_code": None,
        "successor_reason_code": None,
        "last_checked_at": None,
        "next_check_at": window.window_start,
        "order_id": None,
    }
    after = {
        **waiting,
        "status": outcome,
        "reason_code": reason,
        "last_checked_at": checked,
        "next_check_at": None,
        "order_id": current.orders[0].request.order_id if outcome == "submitted" else None,
    }
    vars(window).update(after)
    stable = {
        **{
            name: getattr(window, name)
            for name in (
                "account_id",
                "release_id",
                "resume_fact_id",
                "calendar_hash",
                "decision_close",
                "window_start",
                "window_end",
                "opens_at",
                "execution_closes_at",
                "created_at",
            )
        },
        "window_id": window.id,
        "binding_hash": row.binding_hash,
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "data_mode": row.data_mode,
        "venue": "TEST",
        "timezone": env.calendar.timezone,
        "resume_revision": 2,
        "resume_processed_at": resume.processed_at,
    }
    context = {
        **stable,
        "prefix_revision": len(facts),
        "prefix_state_hash": row.state_hash,
        "prefix_fact_id": facts[-1].id,
        "no_trade": None
        if receipt is None
        else {
            name: getattr(receipt, "id" if name == "receipt_id" else name)
            for name in (
                "receipt_id",
                "sequence",
                "account_revision",
                "head_fact_id",
                "state_hash",
                "consumed_at",
            )
        },
    }
    first_context = {
        **stable,
        "prefix_revision": 2,
        "prefix_state_hash": resume.result_hash,
        "prefix_fact_id": resume.id,
        "no_trade": None,
    }
    captured_at = checked + timedelta(seconds=1)
    events = [
        {
            "id": 11,
            "contract": CONTRACT,
            "source_relation": "decision_windows",
            "run_id": window.id,
            "captured_at": env.resumed + timedelta(microseconds=1),
            "operation": "insert",
            "before": None,
            "after": waiting,
            "context": first_context,
        },
        {
            "id": 17,
            "contract": CONTRACT,
            "source_relation": "decision_windows",
            "run_id": window.id,
            "captured_at": captured_at,
            "operation": "update",
            "before": waiting,
            "after": after,
            "context": context,
        },
    ]
    events = [
        DecisionSourceEvent.model_validate(event).model_dump(mode="python") for event in events
    ]
    source_rows = {
        key: value for key, value in env.session.objects.items() if key[0] in SOURCE_MODELS
    }
    source_rows.update({(BarRevision, bar.id): bar for bar in env.bars})
    if receipt is not None:
        source_rows[SimulationDecisionReceipt, receipt.id] = receipt
    return Row(
        row=row,
        facts=facts,
        commands=commands,
        opening=None,
        openings=[],
        release=env.release,
        initial=initial,
        paused=paused,
        resumed=resumed,
        current=current,
        resume_fact=resume,
        receipt=receipt,
        window=window,
        source=events[-1],
        events=events,
        context=context,
        checked_at=captured_at + timedelta(seconds=1),
        source_checked=checked,
        captured_at=captured_at,
        source_rows=source_rows,
        env=env,
        plan=plan,
        rule=rules,
        calendar=calendar,
        terminal_key=terminal_key,
    )
