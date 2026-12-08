"""Read-only current TEST fault/recovery oracle; never installs a writer or clock."""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID

import current_worker_partial_checks as partial
from sqlalchemy import select

from laicai.execution import (
    account_exports,
    account_views,
    benchmark_service,
    comparison_exports,
    comparison_service,
    replay,
)
from laicai.execution.corporate_models import SimulationActionEvidence
from laicai.execution.models import (
    SimulationCommand,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
)

CONTRACT = "worker-alert-recovery-checks/v1"


class CheckRejected(ValueError):
    code = "WORKER_ALERT_EVIDENCE_INVALID"


def require(condition):
    if not condition:
        raise CheckRejected() from None


def clock(value):
    try:
        result = datetime.fromisoformat(value) if type(value) is str else value
        require(type(result) is datetime and result.utcoffset() == timedelta(0))
        return result.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        raise CheckRejected() from None


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _confirmation(run, attempts, chain, role, *, started_at, observed_at):
    """The injected failure is a genuine original attempt, not another order."""
    require(role in partial.ROLES and type(run) is dict and type(attempts) is list)
    count = 2 if role == "strategy" else 1
    require(
        len(attempts) == count
        and run["account_id"] == chain[f"{role}_account_id"]
        and run["order_id"] == chain[f"{role}_order_id"]
        and run["status"] == "succeeded"
        and type(run["attempt"]) is int
        and run["attempt"] == count
        and run["last_evidence_id"] == chain["evidence_id"]
        and run["lease_until"] is None
        and run["next_attempt_at"] is None
        and run["reason_code"] is None
        and clock(run["due_at"]) == clock(chain["synthetic_times"]["execution_close"])
    )
    previous = clock(started_at)
    tokens = set()
    for number, attempt in enumerate(attempts, 1):
        failed = role == "strategy" and number == 1
        require(
            type(attempt) is dict
            and attempt["run_id"] == run["id"]
            and type(attempt["number"]) is int
            and attempt["number"] == number
            and _uuid(attempt["token"])
            and attempt["token"] not in tokens
            and attempt["status"] == ("failed" if failed else "succeeded")
            and attempt["reason_code"] == ("CONFIRMATION_TRANSIENT_FAILURE" if failed else None)
            and attempt["evidence_id"] == (None if failed else chain["evidence_id"])
            and previous
            <= clock(attempt["queued_at"])
            <= clock(attempt["started_at"])
            <= clock(attempt["finished_at"])
            <= clock(observed_at)
            and clock(run["due_at"]) <= clock(attempt["queued_at"])
        )
        previous = clock(attempt["finished_at"])
        tokens.add(attempt["token"])
    require(
        run["token"] == attempts[-1]["token"]
        and clock(run["updated_at"]) == clock(attempts[-1]["finished_at"])
    )
    if role == "strategy":
        require(
            clock(attempts[1]["queued_at"])
            >= clock(attempts[0]["finished_at"]) + timedelta(minutes=1)
        )
    return f"confirm:{run['id']}:{count}"


def confirmation(run, attempts, chain, role, *, started_at, observed_at):
    try:
        return _confirmation(
            run, attempts, chain, role, started_at=started_at, observed_at=observed_at
        )
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
        raise CheckRejected() from None


def financial(session, descriptor, *, started_at):
    """Replay both ledgers, with strict failed/succeeded attempt and command binding."""
    chain = descriptor["chain"]
    observed_at = datetime.now(UTC)
    result = {}
    for role in partial.ROLES:
        row, rebuilt, facts, account = partial.common._read_verified(session, chain, role)
        require(row.revision == chain["prepared_accounts"][role]["revision"] + 5)
        partial.validate_amounts(account, role, chain[f"{role}_order_id"])
        partial.validate_partial_events(rebuilt, role, chain[f"{role}_order_id"])
        partial.validate_dividend_events(rebuilt, role, chain)
        partial.validate_split_event(rebuilt, role, chain)
        partial.validate_action_facts(
            facts,
            chain,
            started_at=started_at,
            observed_at=observed_at,
            receipt_proof=descriptor["corporate"]["supplied"]["evidence"]["proof"],
        )
        actions = [fact for fact in facts if fact.operation == "action"]
        confirms = [fact for fact in facts if fact.operation == "confirm"]
        require(
            len(confirms) == 1
            and len(actions) == 4
            and confirms[0].sequence < actions[0].sequence
            and started_at <= confirms[0].processed_at <= observed_at
            and started_at <= confirms[0].recorded_at <= observed_at
            and len({fact.payload["receipt"]["id"] for fact in actions}) == 1
        )
        receipt = session.get(SimulationActionEvidence, actions[0].payload["receipt"]["id"])
        require(
            receipt is not None
            and all(
                receipt.payload[key] == descriptor["corporate"][key]
                for key in ("supplied", "registry", "finalization_approvals")
            )
        )
        runs = session.scalars(
            select(SimulationConfirmationRun).where(SimulationConfirmationRun.account_id == row.id)
        ).all()
        require(len(runs) == 1)
        attempts = session.scalars(
            select(SimulationConfirmationAttempt)
            .where(SimulationConfirmationAttempt.run_id == runs[0].id)
            .order_by(SimulationConfirmationAttempt.number)
        ).all()
        encoded_run = partial._columns(runs[0])
        encoded_attempts = [partial._columns(item) for item in attempts]
        key = confirmation(
            encoded_run,
            encoded_attempts,
            chain,
            role,
            started_at=started_at,
            observed_at=observed_at,
        )
        commands = session.scalars(
            select(SimulationCommand)
            .where(SimulationCommand.account_id == row.id)
            .order_by(SimulationCommand.created_at, SimulationCommand.key)
        ).all()
        confirmations = [item for item in commands if item.operation == "confirm"]
        require(len(confirmations) == 1 and confirmations[0].key == key)
        referenced_receipts = {fact.payload["receipt"]["id"] for fact in actions}
        for fact in facts:
            guard = (
                fact.payload.get("corporate_guard")
                if fact.operation == "confirm"
                else fact.payload.get("provenance", {}).get("corporate_guard")
                if fact.operation == "submit"
                else None
            )
            if guard is not None:
                referenced_receipts.add(guard["receipt_id"])
        receipts = session.scalars(
            select(SimulationActionEvidence)
            .where(SimulationActionEvidence.account_id == row.id)
            .order_by(SimulationActionEvidence.recorded_at, SimulationActionEvidence.id)
        ).all()
        bound_receipts = [item for item in receipts if item.id in referenced_receipts]
        require({item.id for item in bound_receipts} == referenced_receipts)
        result[role] = {
            "account": {
                key: account[key]
                for key in (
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
            "facts": [partial._columns(item) for item in facts],
            "commands": [partial._columns(item) for item in commands],
            "run": encoded_run,
            "attempts": encoded_attempts,
            "action_receipt": partial._columns(receipt),
            "fact_receipts": [partial._columns(item) for item in bound_receipts],
        }
        # The public ledger statement is a strategy-only document. A hidden
        # benchmark keeps its original benchmark submission provenance and its
        # complete verified facts/commands/receipts above, not a forged strategy
        # source reference or an unsupported independent statement.
        if role == "strategy":
            document = account_exports.document(
                {**account, "name": account_views._name(session, row)}, rebuilt, facts
            )
            result[role]["export_hashes"] = {
                kind: hashlib.sha256(account_exports.render(document, kind).content).hexdigest()
                for kind in ("json", "csv")
            }
    return replay.encode(result)


def snapshot(session, descriptor, *, started_at):
    """Keep original prices, four historical gaps, reports and their real provenance."""
    with session.no_autoflush:
        state = partial._state(session, descriptor)
        require(state is not None)
        rows, pair, reports, latest, comparisons, current, marks = state
        source, registry = partial._sealed(descriptor)
        observed_at = datetime.now(UTC)
        ledger = financial(session, descriptor, started_at=started_at)
        publication = partial._source(session, descriptor, source, registry, started_at=started_at)
        facts = {}
        for role, row in rows.items():
            _, _, facts[role], _ = partial.common._read_verified(session, descriptor["chain"], role)
            for report in reports[role]:
                partial._report_inputs(
                    session,
                    descriptor,
                    source,
                    registry,
                    row,
                    report,
                    started_at=started_at,
                    observed_at=observed_at,
                )
                partial._replay_valuation(row, report, facts[role])
            partial._latest_numbers(latest[role].payload, role, "priced")
        benchmark_service.verify_pair(pair, rows["strategy"], rows["benchmark"], facts["benchmark"])
        for report in comparisons:
            require(
                report.manifest == comparison_service.manifest()
                and started_at <= report.known_at <= report.recorded_at <= observed_at
            )
            comparison_service.verify_report(session, pair, rows, facts, report, reproduce=True)
        partial._comparison_numbers(current.payload, descriptor, latest, pair.created_at)
        partial._jobs(session, rows, pair, "priced", started_at=started_at, observed_at=observed_at)
        return {
            "contract": CONTRACT,
            "context_hash": descriptor["context_hash"],
            "financial": ledger,
            "valuation_reports": {
                role: [partial._columns(report) for report in reports[role]]
                for role in partial.ROLES
            },
            "comparison_reports": [partial._columns(report) for report in comparisons],
            "current": {
                "valuation_report_ids": {role: latest[role].id for role in partial.ROLES},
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
