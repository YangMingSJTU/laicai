"""Read-only independent current Worker partial-fill, split, valuation and comparison oracles.

No adapters, clocks, report writers, locks or resources are installed on import.
The coordinator supplies a RR/read-only Session and separately owns its database.
"""

import hashlib
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import current_worker_confirmation_acceptance as common
import current_worker_partial_fixture as fixture
from sqlalchemy import select, text

from laicai.execution import (
    account_exports,
    account_views,
    accounts,
    benchmark_service,
    comparison_exports,
    comparison_service,
    comparison_sources,
    corporate_actions,
    kernel,
    replay,
    valuation,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonJob, SimulationComparisonReport
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
)
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport
from laicai.market.models import BarRevision, DataSnapshot, Instrument, Observation, SnapshotBar
from laicai.research.pipeline import digest as pipeline_digest
from laicai.research.pipeline import utc_string

CONTRACT = "current-worker-partial-checks/v1"
RAW_PRICE = "50.5"
SOURCE_MARKER = "synthetic:current-worker-partial/post-unit-no-market-data-or-real-performance"
MAX_REPORTS = 64
ROLES = ("strategy", "benchmark")
EXPECTED = {
    "strategy": {
        "cash": "70240",
        "quantity": "600",
        "cost": "30030",
        "fees": "30",
        "market_value": "30300",
        "equity": "100540",
        "nav": "1.0054",
        "cumulative_return": "0.0054",
        "dividend_net_paid": "270",
        "dividend_tax_paid": "30",
    },
    "benchmark": {
        "cash": "50400",
        "quantity": "1000",
        "cost": "50050",
        "fees": "50",
        "market_value": "50500",
        "equity": "100900",
        "nav": "1.009",
        "cumulative_return": "0.009",
        "dividend_net_paid": "450",
        "dividend_tax_paid": "50",
    },
}


class PartialChecksRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise PartialChecksRejected("CURRENT_PARTIAL_" + code)


def utc_now():
    return datetime.now(UTC)


INITIAL_QUANTITY = {"strategy": "300", "benchmark": "500"}
REQUESTED_QUANTITY = {"strategy": "300", "benchmark": "900"}
CANCELLED_QUANTITY = {"strategy": "0", "benchmark": "400"}
ORDER_STATUS = {"strategy": "filled", "benchmark": "partial_cancelled"}
CLAIMS = {
    "strategy": {"gross": "300", "tax": "30", "net": "270"},
    "benchmark": {"gross": "500", "tax": "50", "net": "450"},
}


def _reject_full(code):
    raise PartialChecksRejected(code)


def validate_amounts(account, role, order_id):
    wanted = EXPECTED[role]
    orders = account["orders"]
    if (
        account["data_mode"] != "fixture"
        or not account["instrument_id"].startswith("TEST:WORKER_PARTIAL_")
        or account["currency"] != "CNY"
        or len(orders) != 1
        or orders[0]["id"] != order_id
        or orders[0]["status"] != ORDER_STATUS[role]
        or Decimal(orders[0]["quantity"]) != Decimal(REQUESTED_QUANTITY[role])
        or Decimal(orders[0]["filled_quantity"]) != Decimal(INITIAL_QUANTITY[role])
        or Decimal(orders[0]["cancelled_quantity"]) != Decimal(CANCELLED_QUANTITY[role])
        or Decimal(orders[0]["liquidity_cap"]) != 500
        or Decimal(orders[0]["execution_price"]) != 100
        or orders[0]["reason"] != ("filled" if role == "strategy" else "budget_or_liquidity_limit")
        or any(Decimal(account[k]) != Decimal(wanted[k]) for k in ("cash", "fees"))
        or Decimal(account["frozen_cash"]) != 0
        or sum((Decimal(v["quantity"]) for v in account["positions"]), Decimal(0))
        != Decimal(wanted["quantity"])
        or sum((Decimal(v["cost"]) for v in account["positions"]), Decimal(0))
        != Decimal(wanted["cost"])
    ):
        _reject_full("CURRENT_PARTIAL_FINANCIAL_ORACLE_MISMATCH")


def validate_action_facts(facts, descriptor, *, started_at, observed_at, receipt_proof):
    actions = [f for f in facts if f.operation == "action"]
    if [f.payload["phase"] for f in actions] != ["record", "accrue", "pay", "split"]:
        _reject_full("CURRENT_PARTIAL_ACTION_FACT_INVALID")
    for fact in actions:
        payload = fact.payload
        split = payload["phase"] == "split"
        action_id = descriptor["split_id"] if split else descriptor["action_id"]
        terms = descriptor["split_terms_hash"] if split else descriptor["action_terms_hash"]
        original = descriptor["split_terms"] if split else descriptor["action_terms"]
        if (
            payload["action_key"] != action_id
            or payload["terms_hash"] != terms
            or payload["action"] != original
            or (split and payload["receipt"]["payment_confirmed_at"] is not None)
            # PostgreSQL recorded_at is the transaction start, whereas
            # processed_at is a later application clock in that transaction.
            or not started_at <= fact.processed_at <= observed_at
            or not started_at <= fact.recorded_at <= observed_at
            # The original source was sealed before processing; a restart must
            # not manufacture a fresh source clock to fit the new run window.
            or payload["receipt"]["recorded_at"] != receipt_proof["recorded_at"]
            or payload["receipt"]["available_at"] != receipt_proof["available_at"]
            or payload["receipt"]["source_id"] != receipt_proof["source_id"]
            or not replay._timestamp(receipt_proof["available_at"])
            <= replay._timestamp(receipt_proof["recorded_at"])
            <= started_at
            <= fact.processed_at
        ):
            _reject_full("CURRENT_PARTIAL_ACTION_TIME_INVALID")
    return actions


def validate_partial_events(account, role, order_id):
    """One fill and only the benchmark remainder event; neither releases cash twice."""
    order = next((item for item in account.orders if item.request.order_id == order_id), None)
    events = [item for item in account.events if item.event_id.startswith(f"order:{order_id}:")]
    fills = [item for item in events if item.kind == "fill"]
    cancelled = [item for item in events if item.kind == "remainder_cancelled"]
    if (
        order is None
        or order.request.historical_volume != 5000
        or order.liquidity_cap != 500
        or len(fills) != 1
        or fills[0].quantity != Decimal(INITIAL_QUANTITY[role])
        or fills[0].cash
        != -(Decimal(INITIAL_QUANTITY[role]) * 100 + Decimal(EXPECTED[role]["fees"]))
        or fills[0].frozen != -order.request.cash_budget
        or len(cancelled) != (1 if role == "benchmark" else 0)
        or any(
            getattr(event, field) != 0
            for event in cancelled
            for field in ("cash", "frozen", "quantity", "cost", "commission", "tax")
        )
    ):
        _reject("PARTIAL_EVENT_INVALID")


def validate_split_event(account, role, descriptor):
    events = [event for event in account.events if event.kind == "split"]
    original = corporate_actions.decode_action(descriptor["split_terms"])
    if (
        len(events) != 1
        or original.ratio != Decimal("2")
        or events[0].event_id != "split:" + descriptor["split_id"]
        or events[0].effective_at != original.effective_at
        or events[0].instrument_id != original.instrument_id
        or events[0].quantity != Decimal(INITIAL_QUANTITY[role])
        or any(
            getattr(events[0], field) != 0
            for field in (
                "cash",
                "frozen",
                "cost",
                "commission",
                "tax",
                "receivable",
                "payable",
                "realized_pnl",
            )
        )
        or events[0].reason != "terms_hash=" + descriptor["split_terms_hash"]
    ):
        _reject("SPLIT_EVENT_INVALID")


def validate_dividend_events(account, role, descriptor):
    wanted = CLAIMS[role]
    action_id = descriptor["action_id"]
    events = [e for e in account.events if e.event_id.startswith(f"dividend:{action_id}:")]
    entitlements = [e for e in account.entitlements if e.dividend.action_id == action_id]
    if (
        [e.kind for e in events] != ["dividend_record", "dividend_receivable", "dividend_payment"]
        or len(entitlements) != 1
        or entitlements[0].quantity != Decimal(INITIAL_QUANTITY[role])
        or events[0].quantity != 0
        or events[1].receivable != Decimal(wanted["gross"])
        or events[1].payable != Decimal(wanted["tax"])
        or events[2].cash != Decimal(wanted["net"])
        or events[2].receivable != -Decimal(wanted["gross"])
        or events[2].payable != -Decimal(wanted["tax"])
    ):
        _reject_full("CURRENT_PARTIAL_FINANCIAL_ORACLE_MISMATCH")
    projection = kernel.project(account)
    if any(v != 0 for _, v in (*projection.receivables, *projection.payables)):
        _reject_full("CURRENT_PARTIAL_FINANCIAL_ORACLE_MISMATCH")


def _actions_ready(session, descriptor):
    for role in ROLES:
        account_id = descriptor[f"{role}_account_id"]
        phases = session.scalars(
            text(
                "SELECT payload->>'phase' FROM simulation_facts "
                "WHERE account_id=:id AND operation='action' ORDER BY sequence"
            ),
            {"id": account_id},
        ).all()
        if phases != ["record", "accrue", "pay", "split"]:
            # A partial prefix is normal between bounded phase transactions.
            if phases != ["record", "accrue", "pay", "split"][: len(phases)]:
                _reject_full("CURRENT_PARTIAL_ACTION_FACT_INVALID")
            return False
        job = session.get(CorporateActionJob, account_id)
        if job is None or job.status != "ready":
            return False
    return True


def _financial_snapshot(session, descriptor, *, complete, started_at=None, corporate=None):
    result = {}
    observed_at = utc_now()
    for role in ROLES:
        row, rebuilt, facts, account = common._read_verified(session, descriptor, role)
        prepared = descriptor["prepared_accounts"][role]
        if account["binding_hash"] != prepared["binding_hash"]:
            _reject_full("CURRENT_PARTIAL_FINANCIAL_ORACLE_MISMATCH")
        actions = [f for f in facts if f.operation == "action"]
        confirms = [f for f in facts if f.operation == "confirm"]
        runs = session.scalars(
            select(SimulationConfirmationRun).where(SimulationConfirmationRun.account_id == row.id)
        ).all()
        if len(runs) != 1 or runs[0].order_id != descriptor[f"{role}_order_id"]:
            _reject_full("CURRENT_PARTIAL_CONFIRMATION_INVALID")
        run = runs[0]
        attempts = session.scalars(
            select(SimulationConfirmationAttempt)
            .where(SimulationConfirmationAttempt.run_id == run.id)
            .order_by(SimulationConfirmationAttempt.number)
        ).all()
        if complete:
            if row.revision != prepared["revision"] + 5:
                _reject("FINANCIAL_HEAD_CHANGED")
            validate_amounts(account, role, descriptor[f"{role}_order_id"])
            validate_partial_events(rebuilt, role, descriptor[f"{role}_order_id"])
            validate_action_facts(
                facts,
                descriptor,
                started_at=started_at,
                observed_at=observed_at,
                receipt_proof=corporate["supplied"]["evidence"]["proof"],
            )
            identifiers = {fact.payload["receipt"]["id"] for fact in actions}
            if len(identifiers) != 1:
                _reject("ACTION_RECEIPT_CHANGED")
            original = session.get(SimulationActionEvidence, next(iter(identifiers)))
            if original is None or any(
                original.payload[key] != corporate[key]
                for key in ("supplied", "registry", "finalization_approvals")
            ):
                _reject("ACTION_RECEIPT_CHANGED")
            validate_dividend_events(rebuilt, role, descriptor)
            validate_split_event(rebuilt, role, descriptor)
            if (
                len(confirms) != 1
                or not started_at <= confirms[0].processed_at <= observed_at
                or not started_at <= confirms[0].recorded_at <= observed_at
                or run.status != "succeeded"
                or run.last_evidence_id != descriptor["evidence_id"]
                or len(attempts) != 1
                or attempts[0].status != "succeeded"
                or attempts[0].evidence_id != descriptor["evidence_id"]
                or attempts[0].started_at is None
                or attempts[0].finished_at is None
                or not started_at
                <= attempts[0].started_at
                <= attempts[0].finished_at
                <= observed_at
                or confirms[0].sequence >= actions[0].sequence
            ):
                _reject_full("CURRENT_PARTIAL_CONFIRMATION_INVALID")
            job = session.get(CorporateActionJob, row.id)
            if (
                job is None
                or job.status != "ready"
                or job.reason_code is not None
                or job.last_seen_revision != row.revision
            ):
                _reject_full("CURRENT_PARTIAL_ACTION_JOB_INVALID")
        elif (
            actions
            or confirms
            or len(account["orders"]) != 1
            or account["orders"][0]["status"] != "accepted"
            or account["orders"][0]["id"] != descriptor[f"{role}_order_id"]
            or Decimal(account["cash"]) != 100000
            or Decimal(account["fees"]) != 0
            or account["positions"]
            or account["frozen_cash"] != prepared["frozen"]
            or any(account[k] != prepared[k] for k in ("revision", "state_hash"))
            or run.status != "waiting"
            or run.attempt != 0
            or attempts
        ):
            _reject_full("CURRENT_PARTIAL_PREPARATION_ALREADY_EXECUTED")
        receipts = session.scalars(
            select(SimulationActionEvidence)
            .where(SimulationActionEvidence.account_id == row.id)
            .order_by(SimulationActionEvidence.recorded_at, SimulationActionEvidence.id)
        ).all()
        commands = session.scalars(
            select(SimulationCommand)
            .where(SimulationCommand.account_id == row.id)
            .order_by(SimulationCommand.created_at, SimulationCommand.key)
        ).all()
        referenced_receipts = {f.payload["receipt"]["id"] for f in actions}
        referenced_receipts.update(
            guard["receipt_id"]
            for f in facts
            if (
                guard := (
                    f.payload.get("corporate_guard")
                    if f.operation == "confirm"
                    else f.payload.get("provenance", {}).get("corporate_guard")
                    if f.operation == "submit"
                    else None
                )
            )
            is not None
        )
        # Full reconstruction above verifies every immutable receipt/command.
        # Keep every financial fact column, not only the final cash total.
        result[role] = {
            "account": {
                k: account[k]
                for k in (
                    "id",
                    "revision",
                    "cash",
                    "fees",
                    "frozen_cash",
                    "available_cash",
                    "state_hash",
                    "binding_hash",
                    "positions",
                    "orders",
                )
            },
            "facts": replay.encode(
                [{c.name: getattr(fact, c.name) for c in fact.__table__.columns} for fact in facts]
            ),
            "run": replay.encode({c.name: getattr(run, c.name) for c in run.__table__.columns}),
            "attempts": replay.encode(
                [{c.name: getattr(a, c.name) for c in a.__table__.columns} for a in attempts]
            ),
            "commands": replay.encode(
                [
                    {c.name: getattr(command, c.name) for c in command.__table__.columns}
                    for command in commands
                ]
            ),
            # Scanner rechecks may append independent nonfinancial source
            # receipts; only fact-bound immutable receipts are fixed here.
            "fact_receipts": replay.encode(
                [
                    {c.name: getattr(r, c.name) for c in r.__table__.columns}
                    for r in receipts
                    if r.id in referenced_receipts
                ]
            ),
        }
        if complete and role == "strategy":
            document = account_exports.document(
                {**account, "name": account_views._name(session, row)}, rebuilt, facts
            )
            result[role]["export_hashes"] = {
                kind: hashlib.sha256(account_exports.render(document, kind).content).hexdigest()
                for kind in ("json", "csv")
            }
    return result


def financial_snapshot(session, descriptor, *, complete, started_at=None, corporate=None):
    """Reconstruct both original financial chains with four action phases."""
    try:
        with session.no_autoflush:
            return _financial_snapshot(
                session, descriptor, complete=complete, started_at=started_at, corporate=corporate
            )
    except PartialChecksRejected:
        raise
    except Exception:
        _reject("FINANCIAL_READ_INVALID")


def _sealed(descriptor):
    if (
        type(descriptor) is not dict
        or set(descriptor)
        != {
            "contract",
            "schema_revision",
            "database",
            "chain",
            "variant",
            "valuation",
            "corporate",
            "context_hash",
        }
        or descriptor.get("contract") != "current-worker-partial-fixture/v1"
        or descriptor.get("schema_revision") != "0048_stock_share_evidence"
        or descriptor.get("variant") != "priced"
        or type(descriptor.get("chain")) is not dict
        or descriptor["chain"].get("contract") != "current-worker-partial-chain-fixture/v1"
        or descriptor["chain"].get("database") != descriptor.get("database")
        or descriptor["chain"].get("context_hash")
        != replay.digest(
            {key: value for key, value in descriptor["chain"].items() if key != "context_hash"}
        )
        or descriptor.get("context_hash")
        != replay.digest({key: value for key, value in descriptor.items() if key != "context_hash"})
    ):
        _reject("SEALED_CONTEXT_INVALID")
    value = descriptor["valuation"]
    # Decode and independently reconstruct only the original source envelope.
    # Account UUIDs are separately admitted by the full fixture and DB replay.
    corporate = fixture._decode_corporate(descriptor)
    seal = replay._timestamp(value["supplied"]["calendar"]["recorded_at"])
    if corporate != fixture.corporate_for(fixture._frame(descriptor), seal):
        _reject("SEALED_CORPORATE_INVALID")
    if type(value) is not dict or set(value) != {"supplied", "registry", "price_publication"}:
        _reject("SEALED_CONTEXT_INVALID")
    supplied = value["supplied"]
    if set(supplied) != {"as_of", "calendar", "prices", "actions"}:
        _reject("SEALED_CONTEXT_INVALID")
    calendar = comparison_sources._receipt(supplied["calendar"])
    source = valuation_sources.ValuationInput(
        replay._timestamp(supplied["as_of"]),
        calendar,
        tuple(valuation_audit._price(item) for item in supplied["prices"]),
        valuation_audit._actions(supplied["actions"]),
    )
    registry = tuple(comparison_sources._approval(item) for item in value["registry"])
    if (
        len(source.prices) != 1
        or type(value["price_publication"]) is not dict
        or set(value["price_publication"]) != {"snapshot_id", "bar_id", "observation_id"}
        or source.prices[0].price.amount != Decimal(RAW_PRICE)
        or source.prices[0].price.basis != "raw"
        or source.prices[0].price.as_of != source.as_of
        or source.actions is None
        or not source.actions.complete
        or len(source.actions.events) != 2
        or [corporate_actions.action_payload(event) for event in source.actions.events]
        != [descriptor["chain"]["action_terms"], descriptor["chain"]["split_terms"]]
        or source.actions.events[1].ratio != Decimal("2")
        or source.actions.instrument_id != descriptor["chain"]["instrument_id"]
        or not source.actions.instrument_id.startswith("TEST:WORKER_PARTIAL_")
        or any(
            corporate_actions.terms_hash(event) != descriptor["chain"][key]
            or event.action_id != descriptor["chain"][identity]
            for event, key, identity in (
                (source.actions.events[0], "action_terms_hash", "action_id"),
                (source.actions.events[1], "split_terms_hash", "split_id"),
            )
        )
        or not source.actions.events[0].pay_at
        < source.actions.events[1].effective_at
        <= source.as_of
        or source.as_of
        != replay._timestamp(descriptor["chain"]["synthetic_times"]["last_completed_close"])
        or source.actions.events[0].pay_at != source.as_of - timedelta(hours=1)
        or source.actions.events[1].effective_at != source.as_of - timedelta(minutes=30)
        or replay.encode(source.actions.events[1].effective_at)
        != descriptor["chain"]["synthetic_times"]["split_at"]
    ):
        _reject("SEALED_CONTEXT_INVALID")
    return source, registry


def _reports(session, model, attribute, identity):
    values = list(
        session.scalars(
            select(model)
            .where(getattr(model, attribute) == identity)
            .order_by(model.sequence)
            .limit(MAX_REPORTS + 1)
        )
    )
    if len(values) > MAX_REPORTS:
        _reject("REPORT_LIMIT_EXCEEDED")
    return values


def _state(session, descriptor):
    _sealed(descriptor)
    original = descriptor["chain"]
    rows = {role: session.get(SimulationAccount, original[f"{role}_account_id"]) for role in ROLES}
    pair = session.get(SimulationBenchmarkPair, original["pair_id"])
    if pair is None or any(row is None for row in rows.values()):
        return None
    if (
        pair.strategy_account_id != rows["strategy"].id
        or pair.benchmark_account_id != rows["benchmark"].id
        or any(row.role != role or row.data_mode != "fixture" for role, row in rows.items())
    ):
        _reject("ACCOUNT_IDENTITY_INVALID")
    if not _actions_ready(session, original):
        return None
    reports, latest, marks, jobs = {}, {}, {}, {}
    for role, row in rows.items():
        revision = original["prepared_accounts"][role]["revision"] + 5
        if row.revision > revision:
            _reject("FINANCIAL_HEAD_CHANGED")
        if row.revision != revision:
            return None
        reports[role] = _reports(session, SimulationValuationReport, "account_id", row.id)
        if not reports[role]:
            return None
        latest[role] = reports[role][-1]
        marks[role] = latest[role].sequence
        report, job = latest[role], session.get(SimulationValuationJob, row.id)
        jobs[role] = job
        if (
            job is None
            or job.status != "ready"
            or job.last_seen_revision != row.revision
            or job.last_report_id != report.id
            or job.last_input_hash != report.input_hash
            or report.account_revision != row.revision
            or report.state_hash != row.state_hash
        ):
            return None
    comparisons = _reports(session, SimulationComparisonReport, "pair_id", pair.id)
    if not comparisons:
        return None
    current = comparisons[-1]
    job = session.get(SimulationComparisonJob, pair.id)
    heads = {
        role: {"revision": row.revision, "state_hash": row.state_hash} for role, row in rows.items()
    }
    if (
        job is None
        or job.status != "incomplete"
        or job.last_report_id != current.id
        or job.last_input_hash != current.input_hash
        or current.inputs["heads"] != heads
        or current.inputs["watermarks"] != marks
        or any(
            getattr(job, f"last_{role}_revision") != row.revision
            or getattr(job, f"last_{role}_valuation_sequence") != marks[role]
            or jobs[role].last_checked_at is None
            or job.last_checked_at is None
            or jobs[role].last_checked_at > job.last_checked_at
            for role, row in rows.items()
        )
        or any(
            current.inputs["points"][-1][role] is None
            or current.inputs["points"][-1][role]["report_id"] != latest[role].id
            for role in ROLES
        )
    ):
        return None
    if any(
        not any(report.account_revision < rows[role].revision for report in reports[role])
        for role in ROLES
    ):
        _reject("EARLY_REPORT_MISSING")
    return rows, pair, reports, latest, comparisons, current, marks


def ready_to_audit(session, descriptor):
    """False permits ordinary partial commits, never an older successful head."""
    try:
        with session.no_autoflush:
            return _state(session, descriptor) is not None
    except PartialChecksRejected:
        raise
    except Exception:
        raise PartialChecksRejected("CURRENT_PARTIAL_READ_INVALID") from None


def _columns(row):
    return replay.encode(
        {
            column.name: value.isoformat()
            if type(value := getattr(row, column.name)) is date
            else value
            for column in row.__table__.columns
        }
    )


def _source(session, descriptor, source, registry, *, started_at):
    original = descriptor["chain"]
    instrument = session.get(Instrument, original["instrument_id"])
    if (
        instrument is None
        or instrument.venue != "TEST"
        or instrument.verification_status != "fixture"
        or instrument.id != original["instrument_id"]
        or not instrument.id.startswith("TEST:WORKER_PARTIAL_")
        or instrument.currency != "CNY"
        or instrument.timezone != source.calendar.timezone
        or not source.calendar.recorded_at < started_at
        or not source.actions.recorded_at < started_at
        or any(approval.approved_at >= started_at for approval in registry)
    ):
        _reject("SOURCE_NOT_PRESEALED")
    anchor = descriptor["valuation"]["price_publication"]
    price = source.prices[0]
    snapshot = session.get(DataSnapshot, anchor["snapshot_id"])
    bar = session.get(BarRevision, anchor["bar_id"])
    observation = session.get(Observation, anchor["observation_id"])
    members = list(
        session.scalars(select(SnapshotBar).where(SnapshotBar.snapshot_id == anchor["snapshot_id"]))
    )
    if (
        snapshot is None
        or bar is None
        or observation is None
        or (price.snapshot_id, price.bar_id) != (snapshot.id, bar.id)
        or len(members) != 1
        or members[0].position != 0
        or members[0].bar_id != bar.id
        or observation.snapshot_id != snapshot.id
        or observation.instrument_id != instrument.id
        or observation.input_hash != snapshot.input_hash
        or observation.kind != "backfill"
        or observation.decision_date
        != source.as_of.astimezone(ZoneInfo(instrument.timezone)).date()
        or not source.as_of <= price.price.available_at <= price.recorded_at <= snapshot.cutoff
        or not snapshot.cutoff <= observation.observed_at < started_at
        or not price.recorded_at < started_at
        or bar.price_basis != "unadjusted"
        or bar.normalization_version != "test-partial-post-unit-price/v1"
        or bar.source_id != "worker-partial-price-" + instrument.symbol
        or bar.currency != "CNY"
        or bar.volume_unit != "share"
        or bar.volume != Decimal("100000")
        or bar.turnover != Decimal("5050000")
        or any(getattr(bar, key) != Decimal(RAW_PRICE) for key in ("open", "high", "low", "close"))
        or bar.raw_hash
        != replay.digest(
            [
                SOURCE_MARKER,
                instrument.id,
                replay.encode(source.as_of),
                replay.encode(price.recorded_at),
                RAW_PRICE,
                "post-split-2:1",
            ]
        )
        or bar.source_evidence["evidence_hash"]
        != replay.digest([SOURCE_MARKER, instrument.id, "terminal-price-50.5-post-split-2:1"])
        or type(bar.raw_hash) is not str
        or re.fullmatch(r"[0-9a-f]{64}", bar.raw_hash) is None
    ):
        _reject("PRICE_PUBLICATION_INVALID")
    content_hash = pipeline_digest(
        {
            "instrument_id": bar.instrument_id,
            "data_mode": bar.data_mode,
            "source_id": bar.source_id,
            "evidence_hash": bar.source_evidence["evidence_hash"],
            "normalization_version": bar.normalization_version,
            "currency": bar.currency,
            "volume_unit": bar.volume_unit,
            "price_basis": bar.price_basis,
            "trading_date": bar.trading_date.isoformat(),
            **{
                key: str(getattr(bar, key).normalize())
                for key in ("open", "high", "low", "close", "volume", "turnover")
            },
            "completed_at": utc_string(bar.completed_at),
        }
    )
    if bar.content_hash != content_hash or bar.id != pipeline_digest(
        {"instrument": bar.instrument_id, "bar": content_hash}
    ):
        _reject("PRICE_PUBLICATION_INVALID")
    return {
        "snapshot": _columns(snapshot),
        "bar": _columns(bar),
        "observation": _columns(observation),
        "member": _columns(members[0]),
    }


def _replay_valuation(row, report, facts):
    payload = valuation_service.verify_report(row, report, facts=facts)
    if report.manifest != valuation_service.manifest():
        _reject("VALUATION_RUNTIME_CHANGED")
    initial = kernel.Account(
        row.id,
        row.currency,
        row.initial_cash,
        row.created_at,
        desired_state=row.binding["initial_state"],
    )
    selected, revision, fact_id, fact_at = valuation.select_state(
        initial,
        [{"id": fact.id, **accounts.fact_dict(fact)} for fact in facts[: report.account_revision]],
        as_of=report.as_of,
        known_at=report.known_at,
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
    if (
        revision != report.account_revision
        or fact_id != report.last_fact_id
        or replay.account_payload(selected) != report.account_payload
        or replay.account_hash(selected) != report.state_hash
    ):
        _reject("VALUATION_REPLAY_MISMATCH")
    prices, actions, reasons = valuation_audit._inputs(report.inputs)
    reproduced = valuation.evaluate(
        selected,
        instrument_id=row.instrument_id,
        revision=revision,
        state_hash=report.state_hash,
        binding_hash=report.binding_hash,
        last_fact_at=fact_at,
        as_of=report.as_of,
        known_at=report.known_at,
        prices=prices,
        actions=actions,
        extra_reasons=reasons,
    )
    if reproduced != {
        k: v for k, v in payload.items() if k not in {"report_id", "data_mode", "published_at"}
    }:
        _reject("VALUATION_REPLAY_MISMATCH")
    return payload


def _report_inputs(session, descriptor, source, registry, row, report, *, started_at, observed_at):
    expected = descriptor["valuation"]
    if (
        report.as_of != source.as_of
        or not started_at <= report.known_at <= report.recorded_at <= observed_at
        or report.inputs["supplied"] != expected["supplied"]
        or report.inputs["registry"] != expected["registry"]
        or report.inputs["accepted_prices"] != expected["supplied"]["prices"]
        or report.inputs["accepted_actions"] != expected["supplied"]["actions"]
        or report.inputs["reasons"]
    ):
        _reject("VALUATION_SOURCE_CHANGED")
    identity = session.get(Instrument, row.instrument_id)
    completed = [
        day.closes_at
        for day in source.calendar.calendar.sessions
        if day.closes_at <= report.known_at
    ]
    if not completed or source.as_of != max(completed):
        _reject("CLOSE_MISMATCH")
    for category, receipt in (
        ("calendar", source.calendar),
        ("actions", source.actions),
        *(("market", price) for price in source.prices),
    ):
        if not valuation_sources._approved(
            registry, category, receipt, identity, source.as_of, report.known_at
        ):
            _reject("SOURCE_UNAPPROVED")
    for price in source.prices:
        if not valuation_sources._bar_matches(
            session, row, price, source.as_of, report.known_at, identity.timezone
        ):
            _reject("PRICE_PUBLICATION_INVALID")


def _latest_numbers(payload, role, variant):
    if variant != "priced":
        _reject("SEALED_CONTEXT_INVALID")
    wanted = EXPECTED[role]
    components = payload["components"]
    if (
        payload["status"] != "complete"
        or any(components[key] != wanted[key] for key in ("cash", "fees"))
        or components["available_cash"] != wanted["cash"]
        or any(components[key] != "0" for key in ("frozen_cash", "receivables", "payables"))
        or components["held_market_value"] != wanted["market_value"]
        or components["equity"] != wanted["equity"]
        or len(payload["positions"]) != 1
    ):
        _reject("VALUATION_AMOUNT_MISMATCH")
    position = payload["positions"][0]
    if (
        any(position[key] != wanted[key] for key in ("quantity", "cost"))
        or position["unit_price"] != RAW_PRICE
        or position["market_value"] != wanted["market_value"]
        or payload["reasons"]
        or position["source_ref"] is None
        or len(payload["sources"]) != 1
    ):
        _reject("VALUATION_AMOUNT_MISMATCH")


def _jobs(session, rows, pair, variant, *, started_at, observed_at):
    if variant != "priced":
        _reject("SEALED_CONTEXT_INVALID")
    for row in rows.values():
        job = session.get(SimulationValuationJob, row.id)
        if (
            job.reason_code is not None
            or not started_at <= job.last_checked_at <= observed_at
            or job.next_check_at <= job.last_checked_at
        ):
            _reject("CURRENT_JOB_INVALID")
    job = session.get(SimulationComparisonJob, pair.id)
    if (
        job.reason_code != "COMPARISON_INCOMPLETE"
        or not started_at <= job.last_checked_at <= observed_at
        or job.next_check_at <= job.last_checked_at
    ):
        _reject("CURRENT_JOB_INVALID")


def _comparison_numbers(payload, descriptor, latest, created_at):
    if descriptor["variant"] != "priced":
        _reject("SEALED_CONTEXT_INVALID")
    points, summary = payload["points"], payload["summary"]
    supplied = descriptor["valuation"]["supplied"]
    source = comparison_sources._receipt(supplied["calendar"])
    closes = [
        day.closes_at
        for day in source.calendar.sessions
        if created_at < day.closes_at <= replay._timestamp(supplied["as_of"])
    ]
    if (
        payload["status"] != "incomplete"
        or [point["as_of"] for point in points] != replay.encode([created_at, *closes])
        or len(closes) != 5
        or len(points) != 6
        or points[0]["kind"] != "inception"
        or not points[0]["comparable"]
        or any(point["comparable"] for point in points[1:-1])
        or summary["point_count"] != 6
        or summary["comparable_points"] != 2
        or summary["excess_return"] != "-0.0036"
        or points[-1]["comparable"] is not True
    ):
        _reject("COMPARISON_AMOUNT_MISMATCH")
    for role in ROLES:
        end, wanted = points[-1][role], EXPECTED[role]
        if (
            points[0][role]["equity"] != "100000"
            or points[0][role]["nav"] != "1"
            or points[0][role]["cumulative_return"] != "0"
            or any(
                points[0][role][key] != "0"
                for key in ("fees", "dividend_net_paid", "dividend_tax_paid")
            )
            or summary[role]["start_equity"] != "100000"
            or summary[role]["start_nav"] != "1"
            or any(point[role]["status"] != "missing" for point in points[1:-1])
            or end["valuation_report_id"] != latest[role].id
            or end["status"] != "complete"
            or any(
                end[key] != wanted[key]
                for key in ("fees", "dividend_net_paid", "dividend_tax_paid")
            )
            or any(end[key] != wanted[key] for key in ("equity", "nav", "cumulative_return"))
            or summary[role]["end_nav"] != end["nav"]
            or summary[role]["period_return"] != end["cumulative_return"]
        ):
            _reject("COMPARISON_AMOUNT_MISMATCH")


def snapshot(session, descriptor, *, started_at):
    """Freeze all immutable reports and two current comparison export hashes."""
    try:
        with session.no_autoflush:
            state = _state(session, descriptor)
            if state is None:
                _reject("NOT_READY")
            rows, pair, reports, latest, comparisons, current, marks = state
            source, registry = _sealed(descriptor)
            started_at, observed_at = replay._aware(started_at), utc_now()
            financial = financial_snapshot(
                session,
                descriptor["chain"],
                complete=True,
                started_at=started_at,
                corporate=descriptor["corporate"],
            )
            publication = _source(session, descriptor, source, registry, started_at=started_at)
            facts = {}
            for role, row in rows.items():
                _, _, facts[role], _ = common._read_verified(session, descriptor["chain"], role)
                for report in reports[role]:
                    _report_inputs(
                        session,
                        descriptor,
                        source,
                        registry,
                        row,
                        report,
                        started_at=started_at,
                        observed_at=observed_at,
                    )
                    _replay_valuation(row, report, facts[role])
                _latest_numbers(latest[role].payload, role, descriptor["variant"])
            benchmark_service.verify_pair(
                pair, rows["strategy"], rows["benchmark"], facts["benchmark"]
            )
            runtime = comparison_service.manifest()
            for report in comparisons:
                if (
                    report.manifest != runtime
                    or not started_at <= report.known_at <= report.recorded_at <= observed_at
                ):
                    _reject("COMPARISON_RUNTIME_CHANGED")
                comparison_service.verify_report(session, pair, rows, facts, report, reproduce=True)
            _comparison_numbers(current.payload, descriptor, latest, pair.created_at)
            _jobs(
                session,
                rows,
                pair,
                descriptor["variant"],
                started_at=started_at,
                observed_at=observed_at,
            )
            return {
                "contract": CONTRACT,
                "variant": descriptor["variant"],
                "context_hash": descriptor["context_hash"],
                "financial": financial,
                "valuation_reports": {
                    role: [_columns(report) for report in reports[role]] for role in ROLES
                },
                "comparison_reports": [_columns(report) for report in comparisons],
                "current": {
                    "valuation_report_ids": {role: latest[role].id for role in ROLES},
                    "comparison_report_id": current.id,
                    "watermarks": marks,
                },
                "comparison_export_hashes": {
                    kind: hashlib.sha256(
                        comparison_exports.render(current.payload, kind).content
                    ).hexdigest()
                    for kind in ("json", "csv")
                },
                "price_publication": publication,
            }
    except PartialChecksRejected:
        raise
    except Exception:
        raise PartialChecksRejected("CURRENT_PARTIAL_READ_INVALID") from None
