"""Read one precommitted passive account without creating or refreshing anything."""

from decimal import ROUND_HALF_UP, Context, Decimal, localcontext

from sqlalchemy import select

from laicai.execution import account_views, accounts, benchmark, benchmark_service, kernel, replay
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import SimulationAccount, SimulationConfirmationRun


def _confirmation(run):
    if run is None:
        return None
    return {
        "status": run.status,
        "reason_code": run.reason_code,
        "attempt": run.attempt,
        "next_attempt_at": replay.encode(run.next_attempt_at),
        "updated_at": replay.encode(run.updated_at),
    }


def _account(row, account, summary, runs):
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        zero = Decimal(0)
        balances = kernel.project(account)
        paid = [event for event in account.events if event.kind == "dividend_payment"]
        corporate = replay.encode(
            {
                "receivables": sum((value for _, value in balances.receivables), zero),
                "payables": sum((value for _, value in balances.payables), zero),
                "net_dividend_paid": sum((event.cash for event in paid), zero),
                "dividend_tax_paid": sum((-event.payable for event in paid), zero),
            }
        )
    return {
        **{
            key: summary[key]
            for key in (
                "id",
                "binding_hash",
                "revision",
                "state_hash",
                "initial_cash",
                "cash",
                "available_cash",
                "frozen_cash",
                "fees",
                "positions",
            )
        },
        "orders": [
            {
                **{
                    key: order[key]
                    for key in (
                        "id",
                        "status",
                        "quantity",
                        "filled_quantity",
                        "tax",
                        "opens_at",
                        "reason",
                    )
                },
                "fees": order["commission"],
                "closes_at": order["confirmation_due_at"],
                "confirmation": _confirmation(runs.get(order["id"])),
            }
            for order in summary["orders"]
        ],
        "corporate": corporate,
    }


def detail(session, account_id, *, scope):
    """Read under deterministic two-account locks; no provider or worker is called."""
    with session.no_autoflush:
        strategy = session.get(SimulationAccount, account_id)
        if strategy is None:
            raise accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
        account_views.require_scope(session, scope, strategy)
        account_views.require_strategy(strategy)
        pair = session.scalar(
            select(SimulationBenchmarkPair).where(
                SimulationBenchmarkPair.strategy_account_id == account_id
            )
        )
        identifiers = sorted({account_id, *([pair.benchmark_account_id] if pair else [])})
        rows = {identifier: accounts._row(session, identifier) for identifier in identifiers}
        strategy = rows[account_id]
        _, strategy_facts, _ = accounts._reconstruct(session, strategy)
        last_at = strategy_facts[-1].processed_at if strategy_facts else strategy.created_at
        base = {
            "contract": "account-benchmark/v1",
            "strategy_account_id": strategy.id,
            "instrument_id": strategy.instrument_id,
            "currency": strategy.currency,
            "data_mode": strategy.data_mode,
            "current_revision": strategy.revision,
            "current_state_hash": strategy.state_hash,
        }
        if pair is None:
            if strategy.binding.get("pair_id") is not None:
                raise accounts.AccountConflict("BENCHMARK_PAIR_INVALID")
            return {
                **base,
                "checked_at": replay.encode(accounts._clock(last_at)),
                "status": "not_configured",
                "pair": None,
            }
        passive = rows[pair.benchmark_account_id]
        account_views.require_scope(session, scope, passive)
        account, facts, _ = accounts._reconstruct(session, passive)
        plan = benchmark_service.verify_pair(pair, strategy, passive, facts)
        now = accounts._clock(max(last_at, facts[-1].processed_at if facts else passive.created_at))
        if plan is None and pair.policy.get("contract") == "benchmark-pair/v1":
            plan = pair.policy["plan"]
        initial_order = account.orders[0] if account.orders else None
        if plan is not None and initial_order is None:
            raise accounts.AccountConflict("BENCHMARK_PAIR_INVALID")
        runs = {
            run.order_id: run
            for run in session.scalars(
                select(SimulationConfirmationRun).where(
                    SimulationConfirmationRun.account_id == passive.id
                )
            )
        }
        return {
            **base,
            "checked_at": replay.encode(now),
            "status": "linked",
            "pair": {
                "id": pair.id,
                "created_at": replay.encode(pair.created_at),
                "policy": benchmark.POLICY if plan is None else plan["policy"],
                "plan": None
                if plan is None
                else {
                    "opens_at": plan["opens_at"],
                    "closes_at": plan["closes_at"],
                    "submitted_at": replay.encode(initial_order.request.submitted_at),
                    "quantity": plan["quantity"],
                    "budget": plan["cash_budget"],
                    "reference_close": plan["reference"]["close"],
                    "history_volume": plan["reference"]["volume"],
                },
                "account": _account(
                    passive, account, accounts._summary(passive, account, now), runs
                ),
            },
        }
