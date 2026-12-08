"""Read-only same-account financial stages, separate from worker diagnostics."""

from dataclasses import replace
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext

from sqlalchemy import select

from laicai.execution import (
    account_views,
    accounts,
    corporate_actions,
    corporate_service,
    kernel,
    replay,
)
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence


def _source(receipt):
    if receipt is None:
        return None
    return {
        "source_id": receipt.source_id,
        "receipt_id": receipt.id,
        "input_hash": receipt.input_hash,
        "available_at": replay.encode(receipt.available_at),
        "recorded_at": replay.encode(receipt.recorded_at),
    }


def _item(account, action, receipt, now, reason=None):
    dividend = isinstance(action, kernel.Dividend)
    by_id = {event.event_id: event for event in account.events}
    stages = []
    events = {}
    for phase, effective in corporate_service._phases(action):
        identifier = (
            f"dividend:{action.action_id}:{phase}" if dividend else f"split:{action.action_id}"
        )
        event = by_id.get(identifier)
        if event is not None:
            events[phase] = event
        stages.append(
            {
                "stage": phase,
                "event_id": identifier if event else None,
                "effective_at": replay.encode(effective),
                "booked_at": replay.encode(event.booked_at) if event else None,
            }
        )
    status = corporate_actions.phase_status(account, action, now)
    reason = reason or next(iter(status["reasons"]), None)
    # A planned future stage is not an outstanding failure. Existing confirmed
    # amounts are kept even when a subsequent due phase is blocked.
    stage = (
        "blocked"
        if reason
        else {"record": "recorded", "accrue": "accrued", "pay": "paid", "split": "applied"}.get(
            status["completed_phase"], "scheduled"
        )
    )
    data = {
        "action_id": action.action_id,
        "kind": status["kind"],
        "terms_hash": corporate_actions.terms_hash(action),
        "financial_stage": stage,
        "reason_code": reason,
        "source": _source(receipt),
        "stages": stages,
        "dividend": None,
        "split": None,
    }
    if dividend:
        entitlement = next(
            (item for item in account.entitlements if item.dividend.action_id == action.action_id),
            None,
        )
        accrued, paid = events.get("accrue"), events.get("pay")
        data["dividend"] = {
            "record_at": replay.encode(action.record_at),
            "ex_at": replay.encode(action.ex_at),
            "pay_at": replay.encode(action.pay_at),
            "entitlement_quantity": replay.encode(entitlement.quantity) if entitlement else None,
            "gross_per_share": replay.encode(action.gross_per_share),
            "withholding_rate": replay.encode(action.withholding_rate),
            "gross_receivable": replay.encode(accrued.receivable if paid is None else Decimal(0))
            if accrued
            else None,
            "tax_payable": replay.encode(accrued.payable if paid is None else Decimal(0))
            if accrued
            else None,
            "net_cash_paid": replay.encode(paid.cash) if paid else None,
            "claim_id": f"dividend:{action.action_id}",
        }
    else:
        applied = events.get("split")
        before = after = None
        if applied:
            index = account.events.index(applied)
            before = kernel.project(replace(account, events=account.events[:index])).position(
                action.instrument_id
            )
            after = kernel.project(replace(account, events=account.events[: index + 1])).position(
                action.instrument_id
            )
        data["split"] = {
            "ratio": replay.encode(action.ratio),
            "effective_at": replay.encode(action.effective_at),
            "quantity_before": replay.encode(before.quantity) if before else None,
            "quantity_after": replay.encode(after.quantity) if after else None,
            "cost_before": replay.encode(before.cost) if before else None,
            "cost_after": replay.encode(after.cost) if after else None,
            "fractional_status": "none"
            if applied
            else "unsupported"
            if reason == "ACTION_FRACTIONAL_UNSUPPORTED"
            else "unknown",
        }
    return data


def detail(session, account_id, *, scope):
    row = accounts._row(session, account_id)
    account_views.require_scope(session, scope, row)
    try:
        account, facts, _ = accounts._reconstruct(session, row)
        now = accounts._clock(facts[-1].processed_at if facts else row.created_at)
        job = session.get(CorporateActionJob, account_id)
        receipt = (
            session.scalar(
                select(SimulationActionEvidence).where(
                    SimulationActionEvidence.account_id == account_id,
                    SimulationActionEvidence.input_hash == job.last_input_hash,
                )
            )
            if job and job.last_input_hash
            else None
        )
        if receipt:
            corporate_service._validate_receipt(row, receipt)
        current = (
            {action.action_id: action for action in corporate_service._events(receipt)}
            if receipt
            else {}
        )
        items = {
            key: (action, receipt, None)
            for key, action in current.items()
            if corporate_service._phases(action)[0][1] >= account.created_at
        }
        # Display the actual booked terms even if a later source contradicts or
        # omits them. A revised source never replaces past financial facts.
        for fact in facts:
            if fact.operation != "action":
                continue
            action = corporate_actions.decode_action(fact.payload["action"])
            latest = current.get(action.action_id)
            reason = (
                "ACTION_HISTORY_OMITTED"
                if latest is None
                else "ACTION_TERMS_CONFLICT"
                if corporate_actions.terms_hash(latest) != fact.payload["terms_hash"]
                else None
            )
            bound_receipt = session.get(SimulationActionEvidence, fact.payload["receipt"]["id"])
            items[action.action_id] = (action, receipt if reason is None else bound_receipt, reason)
        reason = job.reason_code if job and job.status == "blocked" else None
        stale = receipt is not None and now >= replay._timestamp(receipt.payload["valid_until"])
        coverage_status = (
            "unknown"
            if receipt is None and job is None
            else "blocked"
            if (receipt is None or stale or (job and job.status == "blocked"))
            else "ready"
        )
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            balances = kernel.project(account)
            zero = Decimal(0)
            accrued = [event for event in account.events if event.kind == "dividend_receivable"]
            paid = [event for event in account.events if event.kind == "dividend_payment"]
            totals = {
                "receivables": sum((value for _, value in balances.receivables), zero),
                "payables": sum((value for _, value in balances.payables), zero),
                "gross_dividend_accrued": sum((event.receivable for event in accrued), zero),
                "dividend_tax_accrued": sum((event.payable for event in accrued), zero),
                "net_dividend_paid": sum((event.cash for event in paid), zero),
                "dividend_tax_paid": sum((-event.payable for event in paid), zero),
            }
            displayed = [
                _item(
                    account,
                    action,
                    source,
                    now,
                    item_reason
                    or (
                        reason
                        if job
                        and job.status == "blocked"
                        and not corporate_actions.phase_status(account, action, now)["complete"]
                        else None
                    ),
                )
                for action, source, item_reason in sorted(
                    items.values(),
                    key=lambda value: (
                        corporate_service._phases(value[0])[0][1],
                        value[0].action_id,
                    ),
                    reverse=True,
                )
            ]
        return {
            "contract": "account-corporate-actions/v1",
            "account_id": row.id,
            "instrument_id": row.instrument_id,
            "currency": row.currency,
            "data_mode": row.data_mode,
            "account_revision": row.revision,
            "account_state_hash": row.state_hash,
            "checked_at": replay.encode(job.last_checked_at) if job else None,
            "coverage": {
                "status": coverage_status,
                "covered_from": replay.encode(receipt.covered_from) if receipt else None,
                "covered_through": replay.encode(receipt.covered_through) if receipt else None,
                "reason_code": "CORPORATE_APPROVAL_EXPIRED" if stale else reason,
            },
            "job": {
                "status": job.status,
                "reason_code": job.reason_code,
                "last_checked_at": replay.encode(job.last_checked_at),
                "next_check_at": replay.encode(job.next_check_at),
            }
            if job
            else None,
            "totals": replay.encode(totals),
            "items": displayed,
        }
    except corporate_actions.ActionRejected as error:
        raise accounts.AccountConflict(error.code) from error
