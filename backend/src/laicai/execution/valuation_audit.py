"""Explicit, read-only report replay for the matching installed valuation runtime.

This verifier is deliberately outside the report-producing manifest. Historical
GET reads remain hash/anchor checks; an audit never loads providers or updates
reports, jobs, commands or financial facts.
"""

from dataclasses import fields

from laicai.execution import (
    account_views,
    accounts,
    kernel,
    readiness,
    replay,
    valuation,
    valuation_service,
)
from laicai.execution.valuation_models import SimulationValuationReport


def _record(cls, value, *, times=(), decimals=()):
    value = replay._object(value, {field.name for field in fields(cls)}, cls.__name__)
    return replay._construct(
        cls,
        {
            name: replay._timestamp(item)
            if name in times
            else replay._decimal(item)
            if name in decimals
            else replay._text(item, name)
            for name, item in value.items()
        },
    )


def _price(value):
    value = replay._object(value, {field.name for field in fields(valuation.PriceReceipt)}, "price")
    return valuation.PriceReceipt(
        **{
            name: replay._text(value[name], name)
            for name in ("source_id", "snapshot_id", "bar_id", "input_hash")
        },
        price=_record(
            kernel.Price, value["price"], times=("as_of", "available_at"), decimals=("amount",)
        ),
        recorded_at=replay._timestamp(value["recorded_at"]),
    )


def _event(value):
    variants = (
        (
            kernel.Dividend,
            ("record_at", "ex_at", "pay_at", "available_at"),
            ("gross_per_share", "withholding_rate", "money_quantum"),
        ),
        (readiness.SplitEvent, ("effective_at", "available_at"), ("ratio",)),
        (readiness.UnsupportedAction, ("effective_at", "available_at"), ()),
    )
    for cls, times, decimals in variants:
        if type(value) is dict and set(value) == {field.name for field in fields(cls)}:
            return _record(cls, value, times=times, decimals=decimals)
    raise replay.ReplayError("unknown or ambiguous corporate-action fields")


def _actions(value):
    if value is None:
        return None
    value = replay._object(
        value, {field.name for field in fields(valuation.ActionCoverage)}, "action coverage"
    )
    if type(value["complete"]) is not bool or type(value["events"]) is not list:
        raise replay.ReplayError("action coverage requires a boolean and an event array")
    return valuation.ActionCoverage(
        **{
            name: replay._text(value[name], name)
            for name in ("source_id", "input_hash", "instrument_id", "currency")
        },
        **{
            name: replay._timestamp(value[name])
            for name in ("covered_from", "covered_through", "available_at", "recorded_at")
        },
        complete=value["complete"],
        events=tuple(_event(item) for item in value["events"]),
    )


def _inputs(value):
    value = replay._object(
        value,
        {"contract", "supplied", "registry", "accepted_prices", "accepted_actions", "reasons"},
        "valuation inputs",
    )
    if (
        value["contract"] != "valuation-input/v1"
        or type(value["supplied"]) is not dict
        or type(value["registry"]) is not list
        or type(value["accepted_prices"]) is not list
        or type(value["reasons"]) is not list
    ):
        raise replay.ReplayError("invalid valuation input envelope")
    return (
        tuple(_price(item) for item in value["accepted_prices"]),
        _actions(value["accepted_actions"]),
        tuple(replay._text(item, "reason") for item in value["reasons"]),
    )


def verify(session, account_id, report_id, *, test_scope=True):
    """Reproduce a saved report from its full fact prefix and accepted receipts.

    The caller owns the transaction. The account lock holds its verified history
    stable while auditing; no storage is changed and no source adapter is called.
    A newer account head is allowed, but no fact beyond the saved revision enters
    this report's replay, even if it was later booked at an equal timestamp.
    """
    with session.no_autoflush:
        row = accounts._row(session, account_id)
        accounts.account_gate(session, row, test_scope=test_scope)
        account_views.require_scope(session, row.data_mode, row)
        _, facts, _ = accounts._reconstruct(session, row)
        report = session.get(SimulationValuationReport, report_id)
        if report is None or report.account_id != account_id:
            raise accounts.AccountConflict("VALUATION_REPORT_NOT_FOUND", 404)
        saved = valuation_service.verify_report(row, report, facts=facts)
        try:
            runtime = valuation_service.manifest()
        except (accounts.AccountConflict, OSError):
            raise accounts.AccountConflict("VALUATION_RUNTIME_UNAVAILABLE") from None
        if runtime != report.manifest:
            raise accounts.AccountConflict("VALUATION_RUNTIME_UNAVAILABLE")
        try:
            prices, actions, reasons = _inputs(report.inputs)
            initial = kernel.Account(
                row.id,
                row.currency,
                row.initial_cash,
                row.created_at,
                desired_state=row.binding["initial_state"],
            )
            selected, revision, fact_id, fact_at = valuation.select_state(
                initial,
                [
                    {"id": fact.id, **accounts.fact_dict(fact)}
                    for fact in facts[: report.account_revision]
                ],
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
                raise accounts.AccountConflict("VALUATION_REPLAY_MISMATCH")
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
            original = {
                key: value
                for key, value in saved.items()
                if key not in {"report_id", "data_mode", "published_at"}
            }
            if reproduced != original or replay.digest(reproduced) != replay.digest(original):
                raise accounts.AccountConflict("VALUATION_REPLAY_MISMATCH")
        except accounts.AccountConflict:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
            raise accounts.AccountConflict("VALUATION_REPORT_INVALID") from None
        return {
            "status": "verified",
            "account_id": row.id,
            "report_id": report.id,
            "account_revision": report.account_revision,
            "state_hash": report.state_hash,
            "as_of": replay.encode(report.as_of),
            "known_at": replay.encode(report.known_at),
            "input_hash": report.input_hash,
            "manifest_hash": report.manifest_hash,
            "payload_hash": report.payload_hash,
        }
