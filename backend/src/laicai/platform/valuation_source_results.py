"""Captured valuation checks proved from immutable reports and fixed prefixes.

The original report is reproduced at its original knowledge time. A later ready
check may legitimately reuse it; its finish time is not a new input-load time.
No current job/head, account lock, provider, registry, write or flush is used.
"""

from copy import deepcopy
from dataclasses import fields
from datetime import UTC, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select

from laicai.execution import (
    accounts,
    comparison_sources,
    evidence,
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
from laicai.platform.valuation_source_contract import ValuationSourceEvent, stable_context
from laicai.platform.valuation_transition_contract import (
    ValuationFaultReference,
    ValuationPublicReportReference,
    ValuationResultProof,
    head_fingerprint,
    reference_change,
)

MAX_EVENTS = 10_000
MAX_INPUT_ROWS = 10_000
_REPORT_FIELDS = tuple(column.name for column in SimulationValuationReport.__table__.columns)


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        prefix._reject("IDENTITY_MISMATCH")
    return value.astimezone(UTC)


def _proof(reason, source=None, **anchors):
    result = dict(
        status="verified" if reason == "VERIFIED" else "unverified",
        reason=reason,
        source_event_id=source.id if source is not None else None,
        outcome=None,
        source_checked_at=None,
        checked_revision=None,
        reference_change=None,
        report=None,
        head_fingerprint=None,
        prefix_fingerprint=None,
        verification="captured_check_and_reproduced_report",
    )
    result.update(anchors)
    return ValuationResultProof(**result)


def _source(events, checked):
    if not isinstance(events, (list, tuple)) or not 1 <= len(events) <= MAX_EVENTS:
        prefix._reject("SOURCE_UNRECOGNIZED")
    values = [
        ValuationSourceEvent.model_validate(
            value.model_dump(mode="python") if isinstance(value, ValuationSourceEvent) else value
        )
        for value in events
    ]
    first = values[0]
    if any(
        value.run_id != first.run_id
        or stable_context(value.context) != stable_context(first.context)
        or _time(value.captured_at) > checked
        for value in values
    ):
        prefix._reject("IDENTITY_MISMATCH")
    if any(
        old.id >= new.id
        or old.captured_at > new.captured_at
        or old.after != new.before
        or old.context.head_revision > new.context.head_revision
        for old, new in zip(values, values[1:], strict=False)
    ):
        prefix._reject("IDENTITY_MISMATCH")
    witnessed = {}
    for value in values:
        context = value.context
        anchor = context.head_state_hash, context.head_fact_id
        if context.head_revision in witnessed and witnessed[context.head_revision] != anchor:
            prefix._reject("IDENTITY_MISMATCH")
        witnessed[context.head_revision] = anchor
    return values[-1]


def _report(session, identifier):
    value = (
        session.execute(
            select(*(getattr(SimulationValuationReport, name) for name in _REPORT_FIELDS)).where(
                SimulationValuationReport.id == identifier
            )
        )
        .mappings()
        .one_or_none()
    )
    if value is None:
        prefix._reject("MISSING_REFERENCE")
    return SimpleNamespace(**deepcopy(dict(value)))


def _calendar(value):
    value = replay._object(
        value, {field.name for field in fields(valuation_sources.CalendarReceipt)}, "calendar"
    )
    if type(value["input_hash"]) is not str or not replay._HASH.fullmatch(value["input_hash"]):
        raise replay.ReplayError("calendar hash required")
    timezone = replay._text(value["timezone"], "timezone")
    ZoneInfo(timezone)
    if (
        type(value["calendar"]) is not dict
        or type(value["calendar"].get("sessions")) is not list
        or len(value["calendar"]["sessions"]) > MAX_INPUT_ROWS
    ):
        raise replay.ReplayError("bounded calendar required")
    return valuation_sources.CalendarReceipt(
        replay._text(value["source_id"], "source"),
        value["input_hash"],
        replay.decode_calendar(value["calendar"]),
        replay._timestamp(value["recorded_at"]),
        timezone,
    )


def _input_closure(session, row, report):
    """Reproduce the frozen original source gate, never today's source approval."""
    try:
        inputs = report.inputs
        if type(inputs) is not dict or any(
            type(inputs.get(key)) is not list or len(inputs[key]) > MAX_INPUT_ROWS
            for key in ("accepted_prices", "registry", "reasons")
        ):
            raise replay.ReplayError("bounded inputs required")
        supplied = replay._object(
            inputs["supplied"],
            {field.name for field in fields(valuation_sources.ValuationInput)},
            "supplied",
        )
        if (
            type(supplied["prices"]) is not list
            or len(supplied["prices"]) > MAX_INPUT_ROWS
            or len(inputs["registry"]) > MAX_INPUT_ROWS
        ):
            raise replay.ReplayError("bounded inputs required")
        for coverage in (supplied["actions"], inputs["accepted_actions"]):
            if coverage is not None and (
                type(coverage) is not dict
                or type(coverage.get("events")) is not list
                or len(coverage["events"]) > MAX_INPUT_ROWS
            ):
                raise replay.ReplayError("bounded actions required")
        prices, actions, reasons = valuation_audit._inputs(inputs)
        original = valuation_sources.ValuationInput(
            replay._timestamp(supplied["as_of"]),
            _calendar(supplied["calendar"]),
            tuple(valuation_audit._price(value) for value in supplied["prices"]),
            valuation_audit._actions(supplied["actions"]),
        )
        registry = tuple(comparison_sources._approval(value) for value in inputs["registry"])
        receipt, calendar = original.calendar, original.calendar.calendar
        identity = SimpleNamespace(
            id=row.instrument_id, currency=row.currency, timezone=receipt.timezone
        )
        if (
            replay.encode(original) != inputs["supplied"]
            or registry_payload(registry) != inputs["registry"]
            or original.as_of != report.as_of
            or prices != original.prices
            or actions != original.actions
            or inputs["accepted_prices"] != replay.encode(original.prices)
            or inputs["accepted_actions"] != replay.encode(original.actions)
            or reasons
            or receipt.recorded_at < calendar.available_at
            or not calendar.covers_from <= report.as_of
            or not row.created_at <= report.as_of <= report.known_at <= calendar.covers_through
            or len(calendar.sessions) > MAX_INPUT_ROWS
        ):
            raise replay.ReplayError("frozen inputs not closed")
        completed = [
            value.closes_at for value in calendar.sessions if value.closes_at <= report.known_at
        ]
        if not completed or report.as_of != max(completed):
            raise replay.ReplayError("original close mismatch")
        required = [("calendar", receipt), *[("market", price) for price in original.prices]]
        if original.actions is not None:
            required.append(("actions", original.actions))
        if any(
            not valuation_sources._approved(
                registry, category, value, identity, report.as_of, report.known_at
            )
            for category, value in required
        ) or any(
            not valuation_sources._bar_matches(
                session, row, price, report.as_of, report.known_at, receipt.timezone
            )
            for price in original.prices
        ):
            raise replay.ReplayError("original source not verified")
        return prices, actions, reasons
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        prefix._reject("INPUT_UNVERIFIED")


def _verify(session, source, checked):
    context, job = source.context, source.after
    subjects.require_subject(session, context.instrument_id, context.data_mode)
    row = prefix._account(session, context.account_id)
    prefix._binding(session, row, context)
    head = context.head_revision
    if type(head) is not int or not 0 <= head <= prefix.MAX_FACTS:
        prefix._reject("PREFIX_UNAVAILABLE")
    if job.last_seen_revision != head:
        prefix._reject("IDENTITY_MISMATCH")
    source_checked = _time(job.last_checked_at)
    if not _time(row.created_at) <= source_checked <= source.captured_at <= checked:
        prefix._reject("IDENTITY_MISMATCH")
    facts = prefix._facts(session, row.id, head) if head else []
    initial, current = prefix._prefix(
        session, row, facts, recorded_through=min(source.captured_at, checked)
    )
    if (
        replay.account_hash(current) != context.head_state_hash
        or (facts[-1].id if facts else None) != context.head_fact_id
        or any(_time(fact.processed_at) > source_checked for fact in facts)
    ):
        prefix._reject("HASH_MISMATCH")
    report = _report(session, job.last_report_id)
    if (
        type(report.account_revision) is not int
        or not 0 <= report.account_revision <= head
        or type(report.sequence) is not int
        or not 1 <= report.sequence <= MAX_SAFE
        or report.id != job.last_report_id
        or report.account_id != row.id
        or report.input_hash != job.last_input_hash
        or report.binding_hash != row.binding_hash
    ):
        prefix._reject("IDENTITY_MISMATCH")
    for name in ("as_of", "known_at", "recorded_at"):
        setattr(report, name, _time(getattr(report, name)))
    if (
        not row.created_at
        <= report.as_of
        <= report.known_at
        <= report.recorded_at
        <= source_checked
    ):
        prefix._reject("IDENTITY_MISMATCH")
    if report.status != "complete" or report.payload.get("reasons") != []:
        prefix._reject("INCOMPLETE_RESULT")
    view = SimpleNamespace(**vars(row), revision=head)
    saved = valuation_service.verify_report(view, report, facts=facts)
    try:
        if report.manifest != valuation_service.manifest():
            prefix._reject("RUNTIME_UNAVAILABLE")
    except (accounts.AccountConflict, OSError):
        prefix._reject("RUNTIME_UNAVAILABLE")
    raw = [{"id": fact.id, **accounts.fact_dict(fact)} for fact in facts]
    # The fixed captured H suffix may not silently contain earlier financial
    # effects omitted by R. Never read a newer head to answer this question.
    selected, revision, fact_id, _ = valuation.select_state(
        initial,
        raw,
        as_of=report.as_of,
        known_at=source_checked,
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
    if (
        revision != report.account_revision
        or fact_id != report.last_fact_id
        or replay.account_payload(selected) != report.account_payload
    ):
        prefix._reject("HASH_MISMATCH")
    account, revision, fact_id, fact_at = valuation.select_state(
        initial,
        raw[: report.account_revision],
        as_of=report.as_of,
        known_at=report.known_at,
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
    if (
        revision != report.account_revision
        or fact_id != report.last_fact_id
        or replay.account_payload(account) != report.account_payload
        or replay.account_hash(account) != report.state_hash
    ):
        prefix._reject("HASH_MISMATCH")
    prices, actions, reasons = _input_closure(session, row, report)
    reproduced = valuation.evaluate(
        account,
        instrument_id=row.instrument_id,
        revision=revision,
        state_hash=report.state_hash,
        binding_hash=row.binding_hash,
        last_fact_at=fact_at,
        as_of=report.as_of,
        known_at=report.known_at,
        prices=prices,
        actions=actions,
        extra_reasons=reasons,
    )
    if reproduced != {
        key: value
        for key, value in saved.items()
        if key not in {"report_id", "data_mode", "published_at"}
    }:
        prefix._reject("HASH_MISMATCH")
    return dict(
        outcome="ready_report",
        source_checked_at=source_checked,
        checked_revision=head,
        reference_change=reference_change(source),
        report=ValuationPublicReportReference(
            report_id=report.id,
            **{
                name: getattr(report, name)
                for name in ValuationPublicReportReference.model_fields
                if name != "report_id"
            },
        ),
        head_fingerprint=head_fingerprint(source),
        prefix_fingerprint=replay.digest(
            {
                "contract": "valuation-financial-prefix/v1",
                "account_id": row.id,
                "binding_hash": row.binding_hash,
                "head_revision": head,
                "report_revision": revision,
                "facts": [
                    {"id": fact.id, "command_key": fact.command_key, **accounts.fact_dict(fact)}
                    for fact in facts
                ],
            }
        ),
    )


def prove_valuation_result(session, delivered_events, *, fault=None, checked_at):
    """Return a closed public proof; never raw source, financial data or errors."""
    source = None
    try:
        checked = _time(checked_at)
        if fault is not None:
            fault = ValuationFaultReference.model_validate(
                fault.model_dump(mode="python")
                if isinstance(fault, ValuationFaultReference)
                else fault
            )
        source = _source(delivered_events, checked)
        job = source.after
        if job.status != "ready" or job.reason_code is not None or job.last_checked_at is None:
            return _proof("INCOMPLETE_RESULT", source)
        if fault is not None and (
            job.last_checked_at <= _time(fault.occurred_at)
            or fault.source_event_id is not None
            and fault.source_event_id >= source.id
            or fault.checked_revision is not None
            and source.context.head_revision < fault.checked_revision
            or fault.head_revision is not None
            and source.context.head_revision < fault.head_revision
        ):
            return _proof("CHECK_NOT_AFTER_REFERENCE", source)
        with session.no_autoflush:
            anchors = _verify(session, source, checked)
        return _proof("VERIFIED", source, **anchors)
    except prefix._Rejected as error:
        return _proof(error.reason, source)
    except ValidationError:
        return _proof("SOURCE_UNRECOGNIZED", source)
    except replay.ReplayError:
        return _proof("HASH_MISMATCH", source)
    except valuation.ValuationRejected:
        return _proof("PREFIX_UNAVAILABLE", source)
    except (accounts.AccountConflict, evidence.EvidenceRejected):
        return _proof("IDENTITY_MISMATCH", source)
    except Exception:
        return _proof("PREFIX_UNAVAILABLE", source)
