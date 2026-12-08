"""Deterministic v4 corporate-action accounting, without source or clock access.

The service must authorize immutable coverage receipts and order competing
actions. This layer binds their exact terms, validates time and share units, and
never alters the legacy kernel's trade-fee or historical calculation contract.
"""

from dataclasses import fields, replace
from datetime import datetime
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext

from laicai.execution import kernel, replay
from laicai.execution.readiness import SplitEvent


class ActionRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def decode_action(value: dict) -> kernel.Dividend | SplitEvent:
    """Decode a strict tagged action; no floats, inferred tax or unknown fields."""
    try:
        if type(value) is not dict:
            raise ValueError("object required")
        cls = {"cash_dividend": kernel.Dividend, "split": SplitEvent}.get(value.get("kind"))
        if cls is None:
            raise ValueError("unsupported action")
        names = {field.name for field in fields(cls)}
        replay._object(value, names | {"kind"}, "action")
        decimals = {"gross_per_share", "withholding_rate", "money_quantum", "ratio"}
        decoded = {
            name: replay._timestamp(value[name])
            if name.endswith("_at")
            else replay._decimal(value[name])
            if name in decimals
            else replay._text(value[name], name)
            for name in names
        }
        # Decimal validation itself must not inherit ambient traps/precision.
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            result = cls(**decoded)
            if cls is SplitEvent:
                kernel._decimal(result.ratio, "split ratio", positive=True)
        return result
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise ActionRejected("ACTION_INPUT_INVALID") from None


def action_payload(event: kernel.Dividend | SplitEvent) -> dict:
    if type(event) is kernel.Dividend:
        kind = "cash_dividend"
    elif type(event) is SplitEvent:
        kind = "split"
    else:
        raise ActionRejected("ACTION_INPUT_INVALID")
    try:
        result = {"kind": kind, **replay.encode(event)}
        decode_action(result)
        return result
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise ActionRejected("ACTION_INPUT_INVALID") from None


def terms_hash(event: kernel.Dividend | SplitEvent) -> str:
    return replay.digest(action_payload(event))


def _event_id(event, phase):
    return f"split:{event.action_id}" if phase == "split" else f"dividend:{event.action_id}:{phase}"


def _binding(account, event):
    """An action key belongs to one kind and exact normalized terms forever."""
    entitlements = [
        item for item in account.entitlements if item.dividend.action_id == event.action_id
    ]
    split = next(
        (item for item in account.events if item.event_id == _event_id(event, "split")), None
    )
    dividend_events = [
        item
        for item in account.events
        if item.event_id in {_event_id(event, phase) for phase in ("record", "accrue", "pay")}
    ]
    if isinstance(event, kernel.Dividend):
        if (
            split
            or len(entitlements) > 1
            or (entitlements and terms_hash(entitlements[0].dividend) != terms_hash(event))
        ):
            return "ACTION_TERMS_CONFLICT"
        if bool(entitlements) != bool(dividend_events):
            return "ACTION_HISTORY_INVALID"
    else:
        if (
            entitlements
            or dividend_events
            or (
                split
                and (
                    split.kind != "split"
                    or split.instrument_id != event.instrument_id
                    or split.effective_at != event.effective_at
                    or split.reason != f"terms_hash={terms_hash(event)}"
                )
            )
        ):
            return "ACTION_TERMS_CONFLICT"
    return None


def coverage_status(account: kernel.Account, events) -> list[str]:
    """Check bound action identities before any lifecycle/time filtering.

    A revised source cannot hide an existing claim or unit conversion by moving
    its effective date outside the account's life or the requested report date.
    This checks continuity only, not source authority or due phase completion.
    """
    if not isinstance(account, kernel.Account) or type(events) not in (tuple, list):
        return ["ACTION_INPUT_INVALID"]
    reasons, current = [], {}
    for event in events:
        if type(event) not in (kernel.Dividend, SplitEvent):
            reasons.append("ACTION_UNSUPPORTED")
            continue
        try:
            event = decode_action(action_payload(event))
        except ActionRejected:
            reasons.append("ACTION_INPUT_INVALID")
            continue
        if event.action_id in current:
            reasons.append("ACTION_DUPLICATE_KEY")
        current[event.action_id] = event
    try:
        bound = {item.dividend.action_id for item in account.entitlements}
        for item in account.events:
            if item.kind == "split":
                if not item.event_id.startswith("split:"):
                    reasons.append("ACTION_HISTORY_INVALID")
                else:
                    bound.add(item.event_id.removeprefix("split:"))
        for action_id in sorted(bound):
            event = current.get(action_id)
            if event is None:
                reasons.append("ACTION_HISTORY_OMITTED")
            else:
                conflict = _binding(account, event)
                if conflict:
                    reasons.append(conflict)
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        reasons.append("ACTION_HISTORY_INVALID")
    return list(dict.fromkeys(reasons))


def phase_status(
    account: kernel.Account, event: kernel.Dividend | SplitEvent, as_of: datetime
) -> dict:
    """Describe stages due at economic time, not future scheduled payments.

    Complete concerns this action only. Full source coverage, prices, pending
    executions and receipt authorization remain independent service checks.
    """
    try:
        event = decode_action(action_payload(event))
        as_of = replay._aware(as_of)
        if not isinstance(account, kernel.Account) or as_of < account.created_at:
            raise ValueError("invalid account time")
        kernel.project(account)
        if event.currency != account.currency:
            raise ActionRejected("ACTION_CURRENCY_MISMATCH")
        dividend = isinstance(event, kernel.Dividend)
        milestones = (
            (("record", event.record_at), ("accrue", event.ex_at), ("pay", event.pay_at))
            if dividend
            else (("split", event.effective_at),)
        )
        # An account created strictly after the entitlement/unit change has no
        # retroactive asset to receive. Do not append pre-creation events.
        relevant = milestones[0][1] >= account.created_at
        due = [phase for phase, stamp in milestones if relevant and stamp <= as_of]
        completed = [
            phase
            for phase, stamp in milestones
            if stamp <= as_of
            and any(item.event_id == _event_id(event, phase) for item in account.events)
        ]
        conflict = _binding(account, event)
        codes = {
            "record": "ACTION_RECORD_MISSING",
            "accrue": "ACTION_ACCRUAL_MISSING",
            "pay": "ACTION_PAYMENT_UNCONFIRMED",
            "split": "ACTION_SPLIT_MISSING",
        }
        reasons = (
            [conflict] if conflict else [codes[phase] for phase in due if phase not in completed]
        )
        return {
            "action_key": event.action_id,
            "kind": "cash_dividend" if dividend else "split",
            "terms_hash": terms_hash(event),
            "required_phase": due[-1] if due else None,
            "completed_phase": completed[-1] if completed else None,
            "complete": not reasons,
            "reasons": reasons,
        }
    except ActionRejected:
        raise
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise ActionRejected("ACTION_INPUT_INVALID") from None


def _receipt(value, event, phase, at):
    value = replay._object(
        value,
        {
            "id",
            "source_id",
            "input_hash",
            "available_at",
            "recorded_at",
            "finalized_at",
            "payment_confirmed_at",
        },
        "action receipt",
    )
    replay._text(value["source_id"], "source_id")
    for name in ("id", "input_hash"):
        if type(value[name]) is not str or replay._HASH.fullmatch(value[name]) is None:
            raise ActionRejected("ACTION_RECEIPT_INVALID")
    stamps = {
        name: replay._timestamp(value[name]) if value[name] is not None else None
        for name in ("available_at", "recorded_at", "finalized_at", "payment_confirmed_at")
    }
    if stamps["available_at"] is None or stamps["recorded_at"] is None:
        raise ActionRejected("ACTION_RECEIPT_INVALID")
    if not stamps["available_at"] <= stamps["recorded_at"] <= at:
        raise ActionRejected("ACTION_RECEIPT_FROM_FUTURE")
    finalized = stamps["finalized_at"]
    if finalized is None:
        raise ActionRejected("ACTION_TERMS_NOT_FINAL")
    if not event.available_at <= finalized <= stamps["recorded_at"]:
        raise ActionRejected("ACTION_FINALIZATION_INVALID")
    confirmed = stamps["payment_confirmed_at"]
    if confirmed is not None:
        if (
            not isinstance(event, kernel.Dividend)
            or not event.pay_at <= confirmed <= stamps["recorded_at"]
        ):
            raise ActionRejected("ACTION_PAYMENT_CONFIRMATION_INVALID")
    if phase == "pay" and confirmed is None:
        raise ActionRejected("ACTION_PAYMENT_UNCONFIRMED")


def _register(account, event, at):
    if at < event.record_at:
        raise ActionRejected("ACTION_NOT_DUE")
    if any(
        order.status in ("accepted", "pending")
        and order.request.instrument_id == event.instrument_id
        and order.session.opens_at <= event.record_at
        for order in account.orders
    ):
        raise ActionRejected("ACTION_EXECUTION_UNRESOLVED")
    quantity = sum(
        (
            item.quantity
            for item in account.events
            if item.instrument_id == event.instrument_id and item.effective_at <= event.record_at
        ),
        Decimal(0),
    )
    result = kernel._append(
        account,
        kernel.Event(
            _event_id(event, "record"),
            "dividend_record",
            event.record_at,
            at,
            instrument_id=event.instrument_id,
        ),
    )
    return replace(result, entitlements=(*result.entitlements, kernel.Entitlement(event, quantity)))


def _split(account, event, at):
    if at < event.effective_at:
        raise ActionRejected("ACTION_NOT_DUE")
    if any(
        item.status in ("accepted", "pending") and item.request.instrument_id == event.instrument_id
        for item in account.orders
    ):
        raise ActionRejected("ACTION_EXECUTION_UNRESOLVED")
    if any(
        item.instrument_id == event.instrument_id
        and item.quantity != 0
        and item.effective_at >= event.effective_at
        for item in account.events
    ) or any(
        item.dividend.instrument_id == event.instrument_id
        and item.dividend.record_at >= event.effective_at
        for item in account.entitlements
    ):
        raise ActionRejected("ACTION_SPLIT_ORDERING_CONFLICT")
    position = kernel.project(account).position(event.instrument_id)
    quantity = position.quantity * event.ratio
    if quantity % 1:
        raise ActionRejected("ACTION_FRACTIONAL_UNSUPPORTED")
    return kernel._append(
        account,
        kernel.Event(
            _event_id(event, "split"),
            "split",
            event.effective_at,
            at,
            instrument_id=event.instrument_id,
            quantity=quantity - position.quantity,
            reason=f"terms_hash={terms_hash(event)}",
        ),
    )


def apply(account: kernel.Account, payload: dict, at: datetime) -> kernel.Account:
    """Apply an independently authorized action using the actual booking clock."""
    try:
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            at = replay._aware(at)
            replay.account_payload(account)
            kernel.project(account)
            if at < account.created_at or any(at < item.booked_at for item in account.events):
                raise ActionRejected("ACTION_CLOCK_REGRESSED")
            payload = replay._object(
                payload,
                {"action_key", "phase", "terms_hash", "action", "receipt"},
                "action operation",
            )
            event = decode_action(payload["action"])
            if payload["action_key"] != event.action_id:
                raise ActionRejected("ACTION_KEY_MISMATCH")
            if payload["action"] != action_payload(event) or payload["terms_hash"] != terms_hash(
                event
            ):
                raise ActionRejected("ACTION_TERMS_HASH_MISMATCH")
            phase = payload["phase"]
            if phase not in (
                ("record", "accrue", "pay") if isinstance(event, kernel.Dividend) else ("split",)
            ):
                raise ActionRejected("ACTION_PHASE_INVALID")
            if event.currency != account.currency:
                raise ActionRejected("ACTION_CURRENCY_MISMATCH")
            first_at = event.record_at if isinstance(event, kernel.Dividend) else event.effective_at
            if first_at < account.created_at:
                raise ActionRejected("ACTION_BEFORE_ACCOUNT")
            _receipt(payload["receipt"], event, phase, at)
            conflict = _binding(account, event)
            if conflict:
                raise ActionRejected(conflict)
            if any(item.event_id == _event_id(event, phase) for item in account.events):
                return account
            if phase == "record":
                return _register(account, event, at)
            if phase == "split":
                return _split(account, event, at)
            if not any(item.dividend.action_id == event.action_id for item in account.entitlements):
                raise ActionRejected("ACTION_RECORD_MISSING")
            due = event.ex_at if phase == "accrue" else event.pay_at
            if at < due:
                raise ActionRejected("ACTION_NOT_DUE")
            if phase == "accrue":
                return kernel.accrue_dividend(account, event.action_id, at)
            if not any(item.event_id == _event_id(event, "accrue") for item in account.events):
                raise ActionRejected("ACTION_ACCRUAL_MISSING")
            return kernel.pay_dividend(account, event.action_id, at)
    except ActionRejected:
        raise
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise ActionRejected("ACTION_INPUT_INVALID") from None
