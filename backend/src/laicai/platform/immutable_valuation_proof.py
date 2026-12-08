"""No-lock reproduction of complete and incomplete immutable valuation reports.

The caller supplies an independently verified fixed account prefix. Original
source acceptance is reconstructed at the report's own knowledge time; rejected
inputs are not silently promoted to approved inputs. Later facts remain the
comparison layer's invalidation evidence, not a rewrite of this original report.
"""

from copy import deepcopy
from dataclasses import fields
from datetime import UTC, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import select

from laicai.execution import (
    accounts,
    comparison_sources,
    kernel,
    replay,
    subjects,
    valuation,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.resume_gate import registry_payload
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.platform import account_prefix_proof as prefix
from laicai.platform.task_source_contract import MAX_SAFE

MAX_INPUT_ROWS = 10_000
MAX_WIRE_NODES = 200_000
MAX_WIRE_DEPTH = 32
_REPORT_FIELDS = tuple(column.name for column in SimulationValuationReport.__table__.columns)
_TIMES = ("as_of", "known_at", "recorded_at")


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        prefix._reject("IDENTITY_MISMATCH")
    return value.astimezone(UTC)


def _bounded_wire(value):
    """Bound even the original wire values of softly rejected action input."""
    pending, visited = [(value, 0)], 0
    while pending:
        item, depth = pending.pop()
        visited += 1
        if visited > MAX_WIRE_NODES or depth > MAX_WIRE_DEPTH:
            raise replay.ReplayError("bounded valuation input required")
        if type(item) is dict:
            if len(item) > MAX_INPUT_ROWS or any(type(key) is not str for key in item):
                raise replay.ReplayError("bounded object required")
            pending.extend((child, depth + 1) for child in item.values())
        elif type(item) is list:
            if len(item) > MAX_INPUT_ROWS:
                raise replay.ReplayError("bounded array required")
            pending.extend((child, depth + 1) for child in item)
        elif item is not None and type(item) not in (str, bool, int):
            raise replay.ReplayError("lossless JSON input required")


def _copy_report(value):
    result = SimpleNamespace(**{name: deepcopy(getattr(value, name)) for name in _REPORT_FIELDS})
    for name in _TIMES:
        setattr(result, name, _time(getattr(result, name)))
    return result


def read_valuation_report(session, identifier):
    """Select one exact immutable report, detached and normalized to UTC."""
    try:
        if type(identifier) is not str or not replay._HASH.fullmatch(identifier):
            prefix._reject("MISSING_REFERENCE")
        with session.no_autoflush:
            value = (
                session.execute(
                    select(
                        *(getattr(SimulationValuationReport, name) for name in _REPORT_FIELDS)
                    ).where(SimulationValuationReport.id == identifier)
                )
                .mappings()
                .one_or_none()
            )
        if value is None:
            prefix._reject("MISSING_REFERENCE")
        return _copy_report(SimpleNamespace(**dict(value)))
    except prefix._Rejected:
        raise
    except Exception:
        prefix._reject("PREFIX_UNAVAILABLE")


def _calendar(value):
    value = replay._object(
        value, {field.name for field in fields(valuation_sources.CalendarReceipt)}, "calendar"
    )
    if type(value["input_hash"]) is not str or not replay._HASH.fullmatch(value["input_hash"]):
        raise replay.ReplayError("calendar hash required")
    timezone = replay._text(value["timezone"], "timezone")
    ZoneInfo(timezone)
    return valuation_sources.CalendarReceipt(
        replay._text(value["source_id"], "source"),
        value["input_hash"],
        replay.decode_calendar(value["calendar"]),
        replay._timestamp(value["recorded_at"]),
        timezone,
    )


def _action_candidate(value):
    """Reconstruct the approval candidate without validating rejected economics.

    The normal loader checks ActionCoverage's type before approval, but checks
    its economic fields only after accepting it. In particular a rejected
    ``complete=1`` must not become accepted, nor make a faithful rejection
    impossible to reproduce. All original wire fields remain hash-bound.
    """
    value = replay._object(
        value, {field.name for field in fields(valuation.ActionCoverage)}, "action candidate"
    )
    values = deepcopy(value)
    recorded = values["recorded_at"]
    try:
        parsed = replay._timestamp(recorded)
    except (ValueError, TypeError):
        # _approved applies this clock only after its prior policy predicates.
        # Invalid rejected clocks remain raw, preserving that short-circuit.
        pass
    else:
        if replay.encode(parsed) == recorded:
            values["recorded_at"] = parsed
    result = valuation.ActionCoverage(**values)
    if replay.digest(registry_payload(result)) != replay.digest(value):
        raise replay.ReplayError("original action candidate changed")
    return result


def _input_closure(session, row, report):
    """Mirror the original loader's hard gates and ordered soft rejections."""
    try:
        inputs = report.inputs
        _bounded_wire(inputs)
        saved_prices, saved_actions, saved_reasons = valuation_audit._inputs(inputs)
        supplied = replay._object(
            inputs["supplied"],
            {field.name for field in fields(valuation_sources.ValuationInput)},
            "supplied valuation",
        )
        if type(supplied["prices"]) is not list:
            raise replay.ReplayError("supplied price array required")
        as_of = replay._timestamp(supplied["as_of"])
        receipt = _calendar(supplied["calendar"])
        original_prices = tuple(valuation_audit._price(value) for value in supplied["prices"])
        policies = tuple(comparison_sources._approval(value) for value in inputs["registry"])
        original_wire = {
            "as_of": replay.encode(as_of),
            "calendar": replay.encode(receipt),
            "prices": replay.encode(original_prices),
            "actions": deepcopy(supplied["actions"]),
        }
        if (
            replay.digest(original_wire) != replay.digest(supplied)
            or replay.digest(registry_payload(policies)) != replay.digest(inputs["registry"])
            or as_of != report.as_of
        ):
            raise replay.ReplayError("original input encoding changed")
        identity = SimpleNamespace(
            id=row.instrument_id, currency=row.currency, timezone=receipt.timezone
        )
        if subjects.frozen_subject(row)["timezone"] != receipt.timezone:
            raise replay.ReplayError("original calendar timezone changed")
        calendar, known = receipt.calendar, report.known_at
        if (
            not valuation_sources._approved(policies, "calendar", receipt, identity, as_of, known)
            or receipt.recorded_at < calendar.available_at
            or not row.created_at <= as_of <= known <= calendar.covers_through
            or not calendar.covers_from <= as_of
        ):
            raise replay.ReplayError("original calendar gate rejected")
        completed = [value.closes_at for value in calendar.sessions if value.closes_at <= known]
        if not completed or as_of != max(completed):
            raise replay.ReplayError("original completed close changed")
        if len({price.price.instrument_id for price in original_prices}) != len(original_prices):
            raise replay.ReplayError("duplicate original price")
        prices, reasons = [], []
        for price in original_prices:
            # A source/snapshot mismatch is a hard failure even for a price that
            # will subsequently be rejected by independent market approval.
            if not valuation_sources._bar_matches(
                session, row, price, as_of, known, receipt.timezone
            ):
                raise replay.ReplayError("original snapshot price rejected")
            if valuation_sources._approved(policies, "market", price, identity, as_of, known):
                prices.append(price)
            else:
                reasons.append("VALUATION_MARKET_UNAPPROVED")
        actions = None
        if supplied["actions"] is not None:
            candidate = _action_candidate(supplied["actions"])
            if valuation_sources._approved(policies, "actions", candidate, identity, as_of, known):
                # Only accepted economics use the strict typed decoder. Their
                # semantic validation is then repeated by valuation.evaluate.
                actions = valuation_audit._actions(supplied["actions"])
            else:
                reasons.append("VALUATION_ACTIONS_UNAPPROVED")
        reasons = tuple(dict.fromkeys(reasons))
        rebuilt = {
            "contract": "valuation-input/v1",
            "supplied": original_wire,
            "registry": registry_payload(policies),
            "accepted_prices": replay.encode(tuple(prices)),
            "accepted_actions": replay.encode(actions),
            "reasons": list(reasons),
        }
        if (
            replay.digest(rebuilt) != replay.digest(inputs)
            or replay.digest(replay.encode(saved_prices))
            != replay.digest(rebuilt["accepted_prices"])
            or replay.digest(replay.encode(saved_actions))
            != replay.digest(rebuilt["accepted_actions"])
            or saved_reasons != reasons
        ):
            raise replay.ReplayError("accepted inputs or reasons changed")
        return tuple(prices), actions, reasons
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        prefix._reject("INPUT_UNVERIFIED")


def _anchors(row, facts, report, through):
    try:
        subjects.require_mode(row.instrument_id, row.data_mode)
    except subjects.SubjectRejected:
        prefix._reject("IDENTITY_MISMATCH")
    if (
        type(row.revision) is not int
        or not 0 <= row.revision <= prefix.MAX_FACTS
        or not isinstance(facts, (list, tuple))
        or len(facts) != row.revision
        or type(report.sequence) is not int
        or not 1 <= report.sequence <= MAX_SAFE
        or type(report.account_revision) is not int
        or not 0 <= report.account_revision <= row.revision
        or report.status not in {"complete", "incomplete"}
        or report.account_id != row.id
        or report.binding_hash != row.binding_hash
        or not _time(row.created_at)
        <= report.as_of
        <= report.known_at
        <= report.recorded_at
        <= through
    ):
        prefix._reject("IDENTITY_MISMATCH")
    for index, fact in enumerate(facts, 1):
        if (
            fact.account_id != row.id
            or type(fact.sequence) is not int
            or fact.sequence != index
            or _time(fact.recorded_at) > through
        ):
            prefix._reject("PREFIX_UNAVAILABLE")


def reproduce_valuation_report(session, row, facts, report, *, recorded_through):
    """Return a detached saved payload only after exact original reproduction.

    ``facts`` is the caller's verified captured H. Only the original report R is
    selected at the original knowledge clock; no suffix is reinterpreted as
    part of that report, even if a later fact has an equal business timestamp.
    """
    try:
        through = _time(recorded_through)
        saved_report = _copy_report(report)
        _anchors(row, facts, saved_report, through)
        with session.no_autoflush:
            try:
                saved = valuation_service.verify_report(row, saved_report, facts=facts)
            except accounts.AccountConflict:
                prefix._reject("HASH_MISMATCH")
            try:
                if saved_report.manifest != valuation_service.manifest():
                    prefix._reject("RUNTIME_UNAVAILABLE")
            except (accounts.AccountConflict, OSError):
                prefix._reject("RUNTIME_UNAVAILABLE")
            initial = kernel.Account(
                row.id,
                row.currency,
                row.initial_cash,
                row.created_at,
                desired_state=row.binding["initial_state"],
            )
            original_facts = facts[: saved_report.account_revision]
            account, revision, fact_id, fact_at = valuation.select_state(
                initial,
                [{"id": fact.id, **accounts.fact_dict(fact)} for fact in original_facts],
                as_of=saved_report.as_of,
                known_at=saved_report.known_at,
                expected_mode=row.data_mode,
                expected_instrument_id=row.instrument_id,
            )
            if (
                revision != saved_report.account_revision
                or fact_id != saved_report.last_fact_id
                or replay.digest(replay.account_payload(account))
                != replay.digest(saved_report.account_payload)
                or replay.account_hash(account) != saved_report.state_hash
            ):
                prefix._reject("HASH_MISMATCH")
            prices, actions, reasons = _input_closure(session, row, saved_report)
            reproduced = valuation.evaluate(
                account,
                instrument_id=row.instrument_id,
                revision=revision,
                state_hash=saved_report.state_hash,
                binding_hash=row.binding_hash,
                last_fact_at=fact_at,
                as_of=saved_report.as_of,
                known_at=saved_report.known_at,
                prices=prices,
                actions=actions,
                extra_reasons=reasons,
            )
            original = {
                key: value
                for key, value in saved.items()
                if key not in {"report_id", "data_mode", "published_at"}
            }
            if replay.digest(reproduced) != replay.digest(original):
                prefix._reject("HASH_MISMATCH")
        return deepcopy(saved)
    except prefix._Rejected:
        raise
    except replay.ReplayError:
        prefix._reject("HASH_MISMATCH")
    except valuation.ValuationRejected:
        prefix._reject("INPUT_UNVERIFIED")
    except Exception:
        prefix._reject("PREFIX_UNAVAILABLE")
