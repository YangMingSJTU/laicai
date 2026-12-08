"""Finite retained v7 TEST chain; no Worker, network, broker or old database.

Historical preparation uses scoped, increasing synthetic clocks. The final
valuation/comparison and provider-free audit use UTC. Only an operator creates
the exact fresh database; this helper never creates, drops or migrates one.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

from accept_account_matrix import assert_fresh, fingerprint, guarded_reads, publish_batch, store_new
from accept_comparison_ui import read_only_app
from accept_registered_account_bridge import early_frame
from account_matrix_fixtures import (
    CurrencyFrame,
    benchmark_inputs,
    frames,
    historical_clock,
    key,
    publish,
    readiness_inputs,
    valuation_input,
    valuation_inputs,
)
from resume_account_fixtures import publish_registered
from resume_fixtures import approve_fixture
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    account_exports,
    account_views,
    accounts,
    benchmark_service,
    benchmark_sources,
    comparison_exports,
    comparison_service,
    corporate_actions,
    corporate_service,
    corporate_sources,
    corporate_views,
    decision_jobs,
    evidence,
    kernel,
    readiness,
    replay,
    resume_gate,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow, SimulationFact
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.market.models import BarRevision, DataSnapshot, Instrument, SnapshotBar
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.pipeline import CalendarSession, ObservationBatch
from laicai.research.strategies import service as strategies
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import InstanceCommand

DATABASE = "laicai_test_current_chain_accepted20261011"
RESTORE_DATABASE = "laicai_test_current_chain_restore20261011"
CONTRACT = "current-account-chain-fixture/v1"
ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "artifacts" / "current-account-chain-manifest-20261011.json"
BASELINE = ROOT / "artifacts" / "current-account-chain-baseline-20261011.json"
FLAGS = ("LAICAI_CURRENT_CHAIN_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
STAGES = ("formal", "confirmed", "record", "accrue", "pay", "split", "final")
ROLES = ("strategy", "benchmark")
ACTION_IDS = {"dividend": "current-chain-dividend", "split": "current-chain-split"}
PRICES = tuple(map(Decimal, ("100", "100", "100", "99", "99", "49.5", "55")))


def check_target(engine, *, restored=False):
    if type(restored) is not bool:
        raise RuntimeError("CHAIN_EXPLICIT_RESTORE_TARGET_REQUIRED")
    target = RESTORE_DATABASE if restored else DATABASE
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("CHAIN_EXPLICIT_ISOLATION_REQUIRED")
    if (
        (engine.url.host, engine.url.port, engine.url.database) != ("127.0.0.1", 15432, target)
        or engine.url.query
        or engine.url.username != "laicai"
    ):
        raise RuntimeError("CHAIN_EXACT_DATABASE_REQUIRED")
    with engine.connect() as connection:
        if connection.scalar(text("SELECT current_database()")) != target:
            raise RuntimeError("CHAIN_CONNECTED_DATABASE_MISMATCH")


def checked_engine(settings, *, restored=False):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("CHAIN_EXPLICIT_ISOLATION_REQUIRED")
    engine = create_database_engine(settings)
    try:
        check_target(engine, restored=restored)
        if database_health(engine).status != "ready":
            raise RuntimeError("CHAIN_MIGRATED_DATABASE_REQUIRED")
        return engine
    except Exception:
        engine.dispose()
        raise


def expected(stage, role):
    """Independent fixed Decimal oracle: no production planner/kernel/replay.

    Quantities 300/900 are independently affordable whole lots at the sealed
    references 100/99.95. Fees apply once; dividend tax is not a trading fee.
    """
    if stage not in STAGES or role not in ROLES:
        raise ValueError("unsupported oracle case")
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        index = STAGES.index(stage)
        original = Decimal(300 if role == "strategy" else 900)
        quantity = Decimal(0) if index == 0 else original * (2 if index >= 5 else 1)
        fees = Decimal(0) if index == 0 else original * Decimal("100") * Decimal("0.001")
        cost = Decimal(0) if index == 0 else original * Decimal("100") + fees
        gross, tax = original, original * Decimal("0.1")
        cash = Decimal("100000") - cost + (gross - tax if index >= 4 else 0)
        receivables = gross if index == 3 else Decimal(0)
        payables = tax if index == 3 else Decimal(0)
        equity = cash + quantity * PRICES[index] + receivables - payables
        return {
            "cash": cash,
            "quantity": quantity,
            "cost": cost,
            "fees": fees,
            "receivables": receivables,
            "payables": payables,
            "equity": equity,
            "nav": equity / Decimal("100000"),
        }


@dataclass(frozen=True)
class Scenario:
    frame: CurrencyFrame
    closes: tuple[datetime, ...]
    batches: tuple[ObservationBatch, ...]
    actions: tuple[kernel.Dividend | readiness.SplitEvent, ...]


def scenario(now, *, token=None):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("aware scenario clock required")
    now = now.astimezone(UTC)
    latest = now.replace(hour=15, minute=0, second=0, microsecond=0)
    if latest > now:
        latest -= timedelta(days=1)
    base = frames(latest - timedelta(days=4), token=token or uuid4().hex.upper())[0]
    formal = base.formal_batch.bars[-1].completed_at
    closes = tuple(formal + timedelta(days=index) for index in range(7))
    first = formal - timedelta(days=21)
    future = (now + timedelta(days=2)).replace(hour=15, minute=0, second=0, microsecond=0)
    dates = tuple(
        first + timedelta(days=index) for index in range((future.date() - first.date()).days + 1)
    )
    raw_calendar = base.initial_batch.calendar.model_copy(
        update={
            "covered_start": first.date(),
            "covered_end": future.date(),
            "as_of": first - timedelta(days=1),
            "sessions": tuple(CalendarSession(trading_date=at.date(), close_at=at) for at in dates),
        }
    )
    calendar = kernel.Calendar(
        tuple(kernel.Session(at - timedelta(hours=6), at) for at in dates),
        datetime.combine(first.date(), time.min, UTC),
        datetime.combine(future.date(), time.max, UTC),
        raw_calendar.as_of,
    )
    identifier = "TEST:CHAIN_" + base.identity.symbol.rsplit("_", 1)[-1]
    identity = base.identity.model_copy(
        update={
            "id": identifier,
            "symbol": identifier.removeprefix("TEST:"),
            "name": "当前完整链路 · CNY 合成验收 ETF",
        }
    )
    template = base.initial_batch.bars[-1]

    def bar(at, price):
        return template.model_copy(
            update={
                "trading_date": at.date(),
                "completed_at": at,
                "received_at": at + timedelta(minutes=1),
                "open": price,
                "high": price + 1,
                "low": price - 1,
                "close": price,
                "volume": Decimal("100000"),
                "turnover": price * Decimal("100000"),
                "raw_hash": replay.digest([CONTRACT, identifier, at.isoformat(), str(price)]),
            }
        )

    warm = tuple(
        bar(at, Decimal("100") - Decimal("0.05") * (21 - index))
        for index, at in enumerate(dates[:22])
    )
    source = base.initial_batch.source.model_copy(
        update={
            "reviewed_at": raw_calendar.as_of,
            "covered_start": first.date(),
            "covered_end": future.date(),
        }
    )
    initial = base.initial_batch.model_copy(
        update={
            "instrument_id": identifier,
            "calendar": raw_calendar,
            "source": source,
            "decision_date": formal.date(),
            "cutoff": formal + timedelta(minutes=35),
            "bars": warm,
        }
    )
    batches = [initial.model_copy(update={"kind": "formal"})]
    bars = warm
    for index in range(1, 7):
        bars = (*bars, bar(closes[index], PRICES[index]))
        batches.append(
            initial.model_copy(
                update={
                    "decision_date": closes[index].date(),
                    "cutoff": closes[index] + timedelta(minutes=2),
                    "bars": bars,
                }
            )
        )
    frame = replace(
        base,
        identity=identity,
        calendar=calendar,
        initial_batch=initial,
        formal_batch=batches[0],
        valuation_batch=batches[-1],
        execution_price=Decimal("100"),
        final_price=PRICES[-1],
        last_close=closes[-1],
    )
    actions = (
        kernel.Dividend(
            ACTION_IDS["dividend"],
            identifier,
            "CNY",
            closes[2] - timedelta(hours=1),
            closes[3] - timedelta(hours=1),
            closes[4] - timedelta(hours=1),
            formal - timedelta(days=2),
            Decimal("1"),
            Decimal("0.1"),
            Decimal("0.01"),
        ),
        readiness.SplitEvent(
            ACTION_IDS["split"],
            identifier,
            "CNY",
            closes[5] - timedelta(hours=1),
            formal - timedelta(days=2),
            Decimal("2"),
        ),
    )
    return Scenario(frame, closes, tuple(batches), actions)


@contextmanager
def clocks(at):
    """Only explicit TEST preparation; all patched callers share one clock."""
    with historical_clock(at) as clock, ExitStack() as stack:
        for module in (
            evidence,
            corporate_service,
            valuation_service,
            comparison_service,
            decision_jobs,
        ):
            stack.enter_context(patch.object(module, "utc_now", lambda: clock["now"]))

        def advance(value):
            if not isinstance(value, datetime) or value.utcoffset() is None or value < clock["now"]:
                raise RuntimeError("CHAIN_TEST_CLOCK_REGRESSED")
            clock["now"] = value

        yield advance


def readiness_bundle(frame, now, actions):
    request, bundle, registry = readiness_inputs(frame, now)
    bundle = replace(bundle, actions=replace(bundle.actions, events=actions))
    return request, bundle, approve_fixture(registry, bundle)


@contextmanager
def resume_inputs(frame, now, actions):
    request, bundle, registry = readiness_bundle(frame, now, actions)
    with (
        patch.object(resume_gate, "TRUSTED_REGISTRY", registry),
        patch.object(resume_gate, "PROVIDERS", {frame.identity.id: lambda *_: (request, bundle)}),
    ):
        yield


@contextmanager
def action_inputs(frame, now, actions, *, paid):
    _, bundle, registry = readiness_bundle(frame, now, actions)
    finals = tuple(
        corporate_sources.Finalization(
            event.action_id,
            corporate_actions.terms_hash(event),
            event.available_at,
            event.pay_at if paid and isinstance(event, kernel.Dividend) else None,
        )
        for event in actions
    )
    supplied = corporate_sources.CorporateInput(bundle.actions, finals)
    final = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        bundle.actions.proof.source_id,
        frame.identity.id,
        "CNY",
        now - timedelta(seconds=1),
        frame.calendar.covers_from,
        frame.calendar.covers_through,
    )
    with (
        patch.object(corporate_sources, "PROVIDERS", {frame.identity.id: lambda *_: supplied}),
        patch.object(corporate_sources, "TRUSTED_REGISTRY", registry),
        patch.object(corporate_sources, "FINALIZATION_APPROVALS", (final,)),
    ):
        yield


def prepared_valuation(session, data, index, now):
    frame, at = data.frame, data.closes[index]
    snapshot = session.scalars(
        select(DataSnapshot).where(
            DataSnapshot.instrument_id == frame.identity.id, DataSnapshot.decision_date == at.date()
        )
    ).one()
    bar = session.scalar(
        select(BarRevision)
        .join(SnapshotBar)
        .where(SnapshotBar.snapshot_id == snapshot.id, BarRevision.completed_at == at)
    )
    supplied, approvals = valuation_input(replace(frame, last_close=at), snapshot, bar, now)
    actions = replace(
        supplied.actions,
        events=data.actions,
        input_hash=replay.digest([CONTRACT, "action-coverage", frame.identity.id]),
    )
    supplied = replace(supplied, actions=actions)
    approvals = tuple(
        replace(value, normalized_hash=valuation_sources.input_digest(actions))
        if value.category == "actions"
        else value
        for value in approvals
    )
    return supplied, approvals


def assert_valuation(payload, stage, role):
    oracle = expected(stage, role)
    if payload["status"] != "complete":
        raise RuntimeError("CHAIN_VALUATION_NOT_COMPLETE")
    components = payload["components"]
    for name in ("cash", "fees", "receivables", "payables", "equity"):
        if Decimal(components[name]) != oracle[name]:
            raise RuntimeError("CHAIN_VALUATION_DIFFERS_FROM_ORACLE")
    for name in ("quantity", "cost"):
        if sum((Decimal(item[name]) for item in payload["positions"]), Decimal(0)) != oracle[name]:
            raise RuntimeError("CHAIN_POSITION_DIFFERS_FROM_ORACLE")


def mark(session, data, item, index, now):
    stage = STAGES[index]
    result = {"stage": stage, "as_of": replay.encode(data.closes[index])}
    with valuation_inputs({data.frame.identity.id: prepared_valuation(session, data, index, now)}):
        for role in ROLES:
            identifier = item[f"{role}_account_id"]
            first = valuation_service.refresh(session, identifier, test_scope=True)
            repeated = valuation_service.refresh(session, identifier, test_scope=True)
            if first["status"] != "complete" or repeated != {**first, "created": False}:
                raise RuntimeError("CHAIN_VALUATION_NOT_IDEMPOTENT")
            report = session.get(SimulationValuationReport, first["report_id"])
            valuation_audit.verify(session, identifier, report.id, test_scope=True)
            assert_valuation(report.payload, stage, role)
            result[f"{role}_valuation_report_id"] = report.id
            result[role] = replay.encode(expected(stage, role))
    item["stages"].append(result)


def financial_signature(session, identifier):
    row = session.get(SimulationAccount, identifier)
    return (
        row.revision,
        row.state_hash,
        session.scalar(
            select(text("count(*)"))
            .select_from(SimulationFact)
            .where(SimulationFact.account_id == identifier)
        ),
    )


def apply_phase(session, data, item, index, now):
    phase = {2: "record", 3: "accrue", 4: "pay", 5: "split"}[index]
    with action_inputs(data.frame, now, data.actions, paid=index >= 4):
        for role in ROLES:
            identifier = item[f"{role}_account_id"]
            before = financial_signature(session, identifier)
            result = corporate_service.refresh(session, identifier, test_scope=True)
            after = financial_signature(session, identifier)
            if result.get("status") == "blocked" or after[0] != before[0] + 1:
                raise RuntimeError("CHAIN_ACTION_PHASE_NOT_PUBLISHED")
            fact = session.scalar(
                select(SimulationFact)
                .where(
                    SimulationFact.account_id == identifier, SimulationFact.operation == "action"
                )
                .order_by(SimulationFact.sequence.desc())
                .limit(1)
            )
            if fact.payload["phase"] != phase:
                raise RuntimeError("CHAIN_ACTION_PHASE_ORDER_INVALID")
            repeated = corporate_service.refresh(session, identifier, test_scope=True)
            if (
                repeated.get("status") == "blocked"
                or financial_signature(session, identifier) != after
            ):
                raise RuntimeError("CHAIN_ACTION_REPEAT_CHANGED_FINANCIAL_FACTS")


def prepare_history(connection, data):
    frame, formal = data.frame, data.closes[0]
    with (
        Session(connection) as session,
        session.begin(),
        clocks(formal - timedelta(hours=4)) as advance,
    ):
        session.add(Instrument(**frame.identity.model_dump(mode="json")))
        session.flush()
        early = early_frame(frame)
        source = publish_batch(session, early.initial_batch)
        release = publish(session, frame, "price-momentum")
        strategies.change_instance(
            session,
            release["id"],
            InstanceCommand(
                expected_revision=1, desired_state="running", idempotency_key=key("enable")
            ),
        )
        at = formal - timedelta(hours=3)
        advance(at)
        with benchmark_inputs(early, at, source.snapshot_id):
            opened = benchmark_service.open_experiment(
                session,
                release_id=release["id"],
                initial_cash=frame.initial_cash,
                rules=frame.rules,
                key=key("open"),
                test_scope=True,
            )
        item = {
            "key": "CNY-price-momentum",
            "algorithm_id": "price-momentum",
            "currency": "CNY",
            "instrument_id": frame.identity.id,
            "release_id": release["id"],
            "release_version": release["version"],
            "strategy_account_id": opened["strategy_account"]["id"],
            "benchmark_account_id": opened["benchmark_account"]["id"],
            "pair_id": opened["pair_id"],
            "benchmark_order_id": opened["benchmark_account"]["orders"][0]["id"],
            "action_ids": ACTION_IDS.copy(),
            "stages": [],
        }
        strategy_id = item["strategy_account_id"]
        at += timedelta(minutes=1)
        advance(at)
        paused = accounts.set_state(
            session,
            strategy_id,
            state="paused",
            expected_revision=0,
            key=key("pause"),
            test_scope=True,
        )
        at += timedelta(minutes=1)
        advance(at)
        with resume_inputs(early, at, data.actions):
            checked = account_views.resume_check(session, strategy_id, scope="fixture")
            if checked["status"] != "ready":
                raise RuntimeError("CHAIN_RESUME_NOT_READY")
            accounts.resume_account(
                session,
                strategy_id,
                expected_revision=paused["revision"],
                check_id=checked["check_id"],
                key=key("resume"),
                test_scope=True,
            )
        source = publish_batch(session, frame.formal_batch)
        registered = publish_registered(
            session, SimpleNamespace(release_id=release["id"], batch=frame.formal_batch), source
        )
        at = frame.formal_batch.cutoff + timedelta(seconds=2)
        advance(at)
        window = session.scalar(
            select(SimulationDecisionWindow).where(
                SimulationDecisionWindow.account_id == strategy_id
            )
        )
        with resume_inputs(frame, at, data.actions):
            submitted = accounts.submit_scheduled(
                session, strategy_id, window_id=window.id, key=key("dispatch"), test_scope=True
            )
            repeated = accounts.submit_scheduled(
                session,
                strategy_id,
                window_id=window.id,
                key=key("repeat-dispatch"),
                test_scope=True,
            )
        if submitted != repeated or len(submitted["orders"]) != 1 or window.status != "submitted":
            raise RuntimeError("CHAIN_REGISTERED_SUBMISSION_NOT_EXACTLY_ONCE")
        item.update(
            {
                "strategy_order_id": submitted["orders"][0]["id"],
                "registered_observation_id": registered.id,
                "window_id": window.id,
            }
        )
        if Decimal(submitted["orders"][0]["quantity"]) != 300:
            raise RuntimeError("CHAIN_PLANNED_QUANTITY_DIFFERS_FROM_ORACLE")
        mark(session, data, item, 0, at)
        for index in range(1, 6):
            at = data.closes[index] + timedelta(minutes=5)
            advance(at)
            publish_batch(session, data.batches[index])
            if index == 1:
                opening = next(s for s in frame.calendar.sessions if s.closes_at == data.closes[1])
                receipt = evidence.register_evidence(
                    session,
                    kernel.OpenEvidence(
                        key("opening"),
                        frame.identity.id,
                        opening.opens_at,
                        opening.closes_at,
                        "tradable",
                        Decimal("100"),
                    ),
                    test_scope=True,
                )
                with action_inputs(frame, at, data.actions, paid=False):
                    for role in ROLES:
                        identifier, command = item[f"{role}_account_id"], key("confirm")
                        values = dict(
                            order_id=item[f"{role}_order_id"],
                            evidence_id=receipt.id,
                            key=command,
                            test_scope=True,
                        )
                        result = accounts.confirm_order(session, identifier, **values)
                        if accounts.confirm_order(session, identifier, **values) != result:
                            raise RuntimeError("CHAIN_CONFIRMATION_NOT_IDEMPOTENT")
                        oracle = expected("confirmed", role)
                        if any(Decimal(result[name]) != oracle[name] for name in ("cash", "fees")):
                            raise RuntimeError("CHAIN_CONFIRMATION_DIFFERS_FROM_ORACLE")
                current = accounts.read_account(session, strategy_id, test_scope=True)
                accounts.set_state(
                    session,
                    strategy_id,
                    state="paused",
                    expected_revision=current["revision"],
                    key=key("hold"),
                    test_scope=True,
                )
            else:
                apply_phase(session, data, item, index, at)
            mark(session, data, item, index, at)
        publish_batch(session, data.batches[-1])
    return item


def exports(session, item):
    result = {}
    for role in ROLES:
        account = accounts.read_account(session, item[f"{role}_account_id"], test_scope=True)
        saved = {
            name: account[name]
            for name in ("cash", "fees", "revision", "state_hash", "binding_hash")
        }
        saved.update(
            **{
                name: replay.encode(expected("final", role)[name])
                for name in ("quantity", "equity")
            },
        )
        if role == "strategy":
            document = account_exports.load(
                session, account["id"], scope="fixture", expected_revision=account["revision"]
            )
            result[role] = {
                kind: hashlib.sha256(account_exports.render(document, kind).content).hexdigest()
                for kind in ("json", "csv")
            }
            saved["ledger_id"] = document["ledger_id"]
            item.update(saved)
        else:
            item[role] = saved
    report = comparison_service.detail(
        session, item["strategy_account_id"], item["current_report_id"], scope="fixture"
    )
    result["comparison"] = {
        kind: hashlib.sha256(comparison_exports.render(report, kind).content).hexdigest()
        for kind in ("json", "csv")
    }
    return result


def assert_comparison(payload, item):
    if payload["status"] != "complete" or payload["summary"]["point_count"] != 8:
        raise RuntimeError("CHAIN_COMPARISON_NOT_COMPLETE")
    points = {point["as_of"]: point for point in payload["points"]}
    for stage in item["stages"]:
        point = points.get(stage["as_of"])
        if point is None:
            raise RuntimeError("CHAIN_COMPARISON_STAGE_MISSING")
        for role in ROLES:
            expected_values = expected(stage["stage"], role)
            if point[role]["valuation_report_id"] != stage[f"{role}_valuation_report_id"] or any(
                Decimal(point[role][name]) != expected_values[name]
                for name in ("equity", "nav", "fees")
            ):
                raise RuntimeError("CHAIN_COMPARISON_STAGE_DIFFERS_FROM_ORACLE")
    summary = payload["summary"]
    for role in ROLES:
        quantity = Decimal(300 if role == "strategy" else 900)
        if any(
            Decimal(summary[role][name]) != value
            for name, value in {
                "end_equity": expected("final", role)["equity"],
                "cumulative_return": expected("final", role)["nav"] - 1,
                "cumulative_fees": quantity * Decimal("0.1"),
                "cumulative_dividend_net_paid": quantity * Decimal("0.9"),
                "cumulative_dividend_tax_paid": quantity * Decimal("0.1"),
            }.items()
        ):
            raise RuntimeError("CHAIN_COMPARISON_TOTALS_DIFFERS_FROM_ORACLE")
    if Decimal(summary["excess_return"]) != Decimal("-0.0648"):
        raise RuntimeError("CHAIN_EXCESS_RETURN_DIFFERS_FROM_ORACLE")


def finish(connection, data, item):
    now = datetime.now(UTC)
    if (
        max(s.closes_at for s in data.frame.calendar.sessions if s.closes_at <= now)
        != data.closes[-1]
    ):
        raise RuntimeError("CHAIN_FINAL_CLOSE_CHANGED")
    with Session(connection) as session, session.begin():
        mark(session, data, item, 6, now)
        before = {role: financial_signature(session, item[f"{role}_account_id"]) for role in ROLES}
        with (
            action_inputs(data.frame, now, data.actions, paid=True),
            valuation_inputs({data.frame.identity.id: prepared_valuation(session, data, 6, now)}),
        ):
            for role in ROLES:
                result = corporate_service.refresh(
                    session, item[f"{role}_account_id"], test_scope=True
                )
                if result.get("status") == "blocked" or result["more_due"]:
                    raise RuntimeError("CHAIN_COMPLETED_ACTIONS_NOT_IDEMPOTENT")
            first = comparison_service.refresh(
                session, item["strategy_account_id"], test_scope=True
            )
            repeated = comparison_service.refresh(
                session, item["strategy_account_id"], test_scope=True
            )
        if first["status"] != "complete" or repeated != {**first, "created": False}:
            raise RuntimeError("CHAIN_COMPARISON_NOT_IDEMPOTENT")
        if any(
            financial_signature(session, item[f"{role}_account_id"]) != before[role]
            for role in ROLES
        ):
            raise RuntimeError("CHAIN_FINAL_READ_MODELS_CHANGED_FINANCIAL_FACTS")
        item["current_report_id"] = first["report_id"]
        assert_comparison(
            comparison_service.detail(
                session, item["strategy_account_id"], first["report_id"], scope="fixture"
            ),
            item,
        )
        item["export_hashes"] = exports(session, item)


def provider_free():
    if any(
        (
            resume_gate.PROVIDERS,
            resume_gate.TRUSTED_REGISTRY.approvals,
            resume_gate.TRUSTED_REGISTRY.known_cases,
            benchmark_sources.PROVIDERS,
            benchmark_sources.TRUSTED_REGISTRY.approvals,
            benchmark_sources.TRUSTED_REGISTRY.known_cases,
            corporate_sources.PROVIDERS,
            corporate_sources.TRUSTED_REGISTRY.approvals,
            corporate_sources.TRUSTED_REGISTRY.known_cases,
            corporate_sources.FINALIZATION_APPROVALS,
            valuation_sources.PROVIDERS,
            valuation_sources.TRUSTED_REGISTRY,
        )
    ):
        raise RuntimeError("CHAIN_PROVIDER_FREE_REQUIRED")


def seed(engine):
    check_target(engine)
    provider_free()
    if MANIFEST.exists() or BASELINE.exists():
        raise RuntimeError("CHAIN_PRIOR_ARTIFACTS_REFUSED")
    fresh = fingerprint(engine)
    assert_fresh(engine, fresh)
    data = scenario(datetime.now(UTC))
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": CONTRACT})
        if MANIFEST.exists() or BASELINE.exists():
            raise RuntimeError("CHAIN_PRIOR_ARTIFACTS_REFUSED")
        quote = connection.dialect.identifier_preparer.quote
        counts = {
            name: {"count": connection.scalar(text(f"SELECT count(*) FROM public.{quote(name)}"))}
            for name in fresh
            if name != "schema"
        }
        assert_fresh(connection, counts)
        item = prepare_history(connection, data)
        provider_free()
        finish(connection, data, item)
        provider_free()
    value = {
        "contract": CONTRACT,
        "database": DATABASE,
        "data_mode": "fixture",
        "historical_fixture_clock": True,
        "system_clock_final_reports": True,
        "system_clock_confirmation": False,
        "worker_started": False,
        "api_origin": "http://127.0.0.1:8037",
        "prepared_at": replay.encode(datetime.now(UTC)),
        "items": [item],
    }
    try:
        baseline = fingerprint(engine)
        value["fingerprint"] = replay.digest(baseline)
        validate_manifest(value)
        store_new(BASELINE, baseline)
        store_new(MANIFEST, value)
    except Exception as error:
        raise RuntimeError("CHAIN_COMMITTED_ARTIFACTS_INCOMPLETE") from error
    return value


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _stamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() != timedelta(0):
            raise ValueError
        return parsed
    except (ValueError, TypeError, AttributeError):
        raise RuntimeError("CHAIN_MANIFEST_TIME_INVALID") from None


def validate_manifest(value):
    if type(value) is not dict or any(
        type(value.get(name)) is not type(required) or value[name] != required
        for name, required in {
            "contract": CONTRACT,
            "database": DATABASE,
            "data_mode": "fixture",
            "historical_fixture_clock": True,
            "system_clock_final_reports": True,
            "system_clock_confirmation": False,
            "worker_started": False,
            "api_origin": "http://127.0.0.1:8037",
        }.items()
    ):
        raise RuntimeError("CHAIN_MANIFEST_INVALID")
    if not _hash(value.get("fingerprint")):
        raise RuntimeError("CHAIN_MANIFEST_FINGERPRINT_INVALID")
    prepared = _stamp(value.get("prepared_at"))
    items = value.get("items")
    if type(items) is not list or len(items) != 1 or type(items[0]) is not dict:
        raise RuntimeError("CHAIN_MANIFEST_ITEMS_INVALID")
    item = items[0]
    if (
        any(
            item.get(name) != required
            for name, required in {
                "key": "CNY-price-momentum",
                "algorithm_id": "price-momentum",
                "currency": "CNY",
                "action_ids": ACTION_IDS,
            }.items()
        )
        or type(item.get("instrument_id")) is not str
        or not re.fullmatch(r"TEST:CHAIN_[0-9A-F]{20}", item["instrument_id"])
    ):
        raise RuntimeError("CHAIN_MANIFEST_CONTEXT_INVALID")
    for field in ("release_id", "strategy_account_id", "benchmark_account_id"):
        if not _uuid(item.get(field)):
            raise RuntimeError("CHAIN_MANIFEST_IDENTIFIERS_INVALID")
    if item["strategy_account_id"] == item["benchmark_account_id"]:
        raise RuntimeError("CHAIN_MANIFEST_IDENTIFIERS_INVALID")
    for field in (
        "pair_id",
        "strategy_order_id",
        "benchmark_order_id",
        "registered_observation_id",
        "window_id",
        "current_report_id",
        "ledger_id",
        "state_hash",
        "binding_hash",
    ):
        if not _hash(item.get(field)):
            raise RuntimeError("CHAIN_MANIFEST_IDENTIFIERS_INVALID")
    if any(
        type(item.get(field)) is not int or item[field] < 1
        for field in ("release_version", "revision")
    ):
        raise RuntimeError("CHAIN_MANIFEST_REVISION_INVALID")
    stages = item.get("stages")
    if (
        type(stages) is not list
        or len(stages) != 7
        or any(type(stage) is not dict for stage in stages)
    ):
        raise RuntimeError("CHAIN_MANIFEST_STAGES_INVALID")
    previous, ids = None, set()
    for index, stage in enumerate(stages):
        at = _stamp(stage.get("as_of"))
        if (
            stage.get("stage") != STAGES[index]
            or at > prepared
            or (previous is not None and at - previous != timedelta(days=1))
        ):
            raise RuntimeError("CHAIN_MANIFEST_STAGES_INVALID")
        previous = at
        for role in ROLES:
            identifier = stage.get(f"{role}_valuation_report_id")
            if (
                not _hash(identifier)
                or identifier in ids
                or stage.get(role) != replay.encode(expected(STAGES[index], role))
            ):
                raise RuntimeError("CHAIN_MANIFEST_STAGE_ORACLE_INVALID")
            ids.add(identifier)
    for role, saved in (("strategy", item), ("benchmark", item.get("benchmark"))):
        if type(saved) is not dict or any(
            saved.get(name) != replay.encode(expected("final", role)[name])
            for name in ("cash", "fees", "quantity", "equity")
        ):
            raise RuntimeError("CHAIN_MANIFEST_FINAL_ORACLE_INVALID")
        if (
            any(not _hash(saved.get(name)) for name in ("state_hash", "binding_hash"))
            or type(saved.get("revision")) is not int
            or saved["revision"] < 1
        ):
            raise RuntimeError("CHAIN_MANIFEST_FINAL_REFERENCES_INVALID")
    hashes = item.get("export_hashes")
    if (
        type(hashes) is not dict
        or set(hashes) != {"strategy", "comparison"}
        or any(
            type(hashes[role]) is not dict
            or set(hashes[role]) != {"json", "csv"}
            or any(not _hash(digest) for digest in hashes[role].values())
            for role in ("strategy", "comparison")
        )
    ):
        raise RuntimeError("CHAIN_MANIFEST_EXPORTS_INVALID")
    return value


def read_json(path):
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise RuntimeError("CHAIN_ARTIFACT_DUPLICATE_KEY")
            result[name] = value
        return result

    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except (ValueError, OSError):
        raise RuntimeError("CHAIN_ARTIFACT_UNREADABLE") from None


def retained(engine, *, restored=False):
    check_target(engine, restored=restored)
    value = validate_manifest(read_json(MANIFEST))
    baseline = read_json(BASELINE)
    if replay.digest(baseline) != value["fingerprint"] or fingerprint(engine) != baseline:
        raise RuntimeError("CHAIN_RETAINED_DATABASE_CHANGED")
    return value, baseline


def audit(engine, *, restored=False):
    provider_free()
    value, baseline = retained(engine, restored=restored)
    item = value["items"][0]
    with guarded_reads(engine), Session(engine) as session, session.begin():
        actual_accounts = list(session.scalars(select(SimulationAccount)))
        if {row.id for row in actual_accounts} != {item[f"{role}_account_id"] for role in ROLES}:
            raise RuntimeError("CHAIN_ACTUAL_ACCOUNTS_INVALID")
        if session.scalar(select(text("count(*)")).select_from(SimulationBenchmarkPair)) != 1:
            raise RuntimeError("CHAIN_ACTUAL_PAIR_COUNT_INVALID")
        registered = session.scalars(select(StrategyObservation)).all()
        if (
            len(registered) != 1
            or registered[0].id != item["registered_observation_id"]
            or registered[0].kind != "formal"
            or registered[0].status != "valid"
        ):
            raise RuntimeError("CHAIN_ACTUAL_REGISTERED_OBSERVATION_INVALID")
        for role in ROLES:
            identifier = item[f"{role}_account_id"]
            account = accounts.read_account(session, identifier, test_scope=True)
            saved = item if role == "strategy" else item["benchmark"]
            if (
                any(
                    account[name] != saved[name]
                    for name in ("cash", "fees", "revision", "state_hash", "binding_hash")
                )
                or account["role"] != role
                or account["instrument_id"] != item["instrument_id"]
                or account["release_id"] != item["release_id"]
                or account["currency"] != "CNY"
                or account["data_mode"] != "fixture"
            ):
                raise RuntimeError("CHAIN_ACCOUNT_READBACK_CHANGED")
            if (
                len(account["orders"]) != 1
                or account["orders"][0]["id"] != item[f"{role}_order_id"]
                or account["orders"][0]["status"] != "filled"
            ):
                raise RuntimeError("CHAIN_ACTUAL_ORDER_INVALID")
            facts = list(
                session.scalars(
                    select(SimulationFact)
                    .where(SimulationFact.account_id == identifier)
                    .order_by(SimulationFact.sequence)
                )
            )
            actions = [fact for fact in facts if fact.operation == "action"]
            if [fact.payload["phase"] for fact in actions] != [
                "record",
                "accrue",
                "pay",
                "split",
            ] or any(
                fact.payload["action_key"]
                != ACTION_IDS["split" if fact.payload["phase"] == "split" else "dividend"]
                for fact in actions
            ):
                raise RuntimeError("CHAIN_ACTUAL_ACTION_PHASES_INVALID")
            if role == "strategy":
                submissions = [fact for fact in facts if fact.operation == "submit"]
                if (
                    len(submissions) != 1
                    or submissions[0].payload["provenance"]["registered_observation"]["id"]
                    != registered[0].id
                    or submissions[0].payload["provenance"]["decision_window_id"]
                    != item["window_id"]
                ):
                    raise RuntimeError("CHAIN_ACTUAL_REGISTERED_CHAIN_INVALID")
            views = corporate_views.detail(session, identifier, scope="fixture")
            if {entry["action_id"]: entry["financial_stage"] for entry in views["items"]} != {
                ACTION_IDS["dividend"]: "paid",
                ACTION_IDS["split"]: "applied",
            }:
                raise RuntimeError("CHAIN_ACTION_READBACK_CHANGED")
        marks = list(session.scalars(select(SimulationValuationReport)))
        expected_ids = {
            stage[f"{role}_valuation_report_id"] for stage in item["stages"] for role in ROLES
        }
        if len(marks) != 14 or {report.id for report in marks} != expected_ids:
            raise RuntimeError("CHAIN_ACTUAL_VALUATION_COUNT_INVALID")
        for stage in item["stages"]:
            for role in ROLES:
                report = session.get(
                    SimulationValuationReport, stage[f"{role}_valuation_report_id"]
                )
                if (
                    report.account_id != item[f"{role}_account_id"]
                    or replay.encode(report.as_of) != stage["as_of"]
                ):
                    raise RuntimeError("CHAIN_VALUATION_REFERENCE_CHANGED")
                valuation_audit.verify(session, report.account_id, report.id, test_scope=True)
                assert_valuation(report.payload, stage["stage"], role)
        comparisons = list(session.scalars(select(SimulationComparisonReport)))
        if len(comparisons) != 1 or comparisons[0].id != item["current_report_id"]:
            raise RuntimeError("CHAIN_ACTUAL_COMPARISON_COUNT_INVALID")
        assert_comparison(
            comparison_service.detail(
                session, item["strategy_account_id"], item["current_report_id"], scope="fixture"
            ),
            item,
        )
        exported = json.loads(json.dumps(item))
        if exports(session, exported) != item["export_hashes"] or exported != item:
            raise RuntimeError("CHAIN_FIXED_EXPORT_CHANGED")
    if fingerprint(engine) != baseline:
        raise RuntimeError("CHAIN_AUDIT_WROTE_DATABASE")
    return {
        "contract": CONTRACT,
        "database": RESTORE_DATABASE if restored else DATABASE,
        "source_database": DATABASE,
        "data_mode": "fixture",
        "accounts": 2,
        "registered_submissions": 1,
        "action_facts": 8,
        "valuations": 14,
        "comparisons": 1,
        "historical_fixture_clock": True,
        "system_clock_confirmation": False,
        "system_clock_final_reports": True,
        "worker_started": False,
        "rows_schema_and_sequences_unchanged": True,
        "fingerprint": value["fingerprint"],
    }


def trigger_states(engine):
    """Definitions are fingerprinted; require every protection normally enabled."""
    with guarded_reads(engine), engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname,t.tgname,t.tgenabled FROM pg_trigger t "
                "JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname"
            )
        ).all()
    if len(rows) != 44 or any(row[2] != "O" for row in rows):
        raise RuntimeError("CHAIN_IMMUTABLE_TRIGGERS_NOT_ENABLED")
    return len(rows)


def verify_restore(source, restored):
    """Read an existing exact clone; never create/drop/dump/migrate a database."""
    check_target(source)
    check_target(restored, restored=True)
    provider_free()
    original, clone = audit(source), audit(restored, restored=True)
    source_triggers, clone_triggers = trigger_states(source), trigger_states(restored)
    if (
        fingerprint(source) != fingerprint(restored)
        or original["fingerprint"] != clone["fingerprint"]
    ):
        raise RuntimeError("CHAIN_RESTORE_FINGERPRINT_MISMATCH")
    return {
        "contract": "current-account-chain-restore/v1",
        "source_database": DATABASE,
        "restored_database": RESTORE_DATABASE,
        "data_mode": "fixture",
        "source": original,
        "restored": clone,
        "triggers": source_triggers,
        "restored_triggers": clone_triggers,
        "rows_schema_and_sequences_unchanged": True,
        "worker_started": False,
    }


def create_preview():
    provider_free()
    settings = Settings(
        static_dir=ROOT / "frontend" / "dist",
        market_collection_enabled=False,
        fund_distributions_enabled=False,
    )
    if not (settings.static_dir / "index.html").is_file():
        raise RuntimeError("CHAIN_BUILT_ASSETS_REQUIRED")
    engine = checked_engine(settings)
    try:
        audit(engine)
    finally:
        engine.dispose()
    return read_only_app(settings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seed", "audit"))
    parser.add_argument(
        "--restored", action="store_true", help="audit the exact restored clone only"
    )
    args = parser.parse_args()
    if args.restored and args.action != "audit":
        raise RuntimeError("CHAIN_RESTORE_SEED_FORBIDDEN")
    engine = checked_engine(Settings(), restored=args.restored)
    try:
        print(
            json.dumps(
                seed(engine) if args.action == "seed" else audit(engine, restored=args.restored),
                ensure_ascii=False,
            )
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        code = (
            str(error)
            if isinstance(error, RuntimeError) and re.fullmatch(r"CHAIN_[A-Z_]{1,80}", str(error))
            else "CHAIN_ACCEPTANCE_FAILED"
        )
        print(f"Current chain acceptance failed ({type(error).__name__}, {code}).", file=sys.stderr)
        sys.exit(1)
