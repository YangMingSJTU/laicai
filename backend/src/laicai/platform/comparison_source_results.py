"""Captured pair checks reproduced from fixed heads, watermarks and inputs.

Verified incomplete reports retain their actual gaps and invalid points. They
are not ready or recovery. Original valuation reports use their own revision
and knowledge clock; later economic facts invalidate comparison points without
rewriting the original reports. No live jobs, account locks or sources are read.
"""

from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

from pydantic import ValidationError
from sqlalchemy import select

from laicai.execution import (
    accounts,
    comparison,
    comparison_service,
    comparison_sources,
    replay,
    subjects,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.models import SimulationCommand
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.platform import account_prefix_proof as prefix
from laicai.platform import immutable_valuation_proof as immutable
from laicai.platform.comparison_source_contract import (
    VALUATION_ANCHOR_FIELDS,
    ComparisonSourceEvent,
    stable_context,
)
from laicai.platform.comparison_transition_contract import (
    ComparisonFaultReference,
    ComparisonPublicReportReference,
    ComparisonQualitySummary,
    ComparisonResultProof,
    ComparisonVerifiedSide,
    head_fingerprint,
    reference_change,
    valuation_fingerprint,
)
from laicai.platform.task_source_contract import MAX_SAFE

SIDES = ("strategy", "benchmark")
MAX_EVENTS = 10_000
MAX_SELECTED = 10_000
_REPORT_FIELDS = tuple(column.name for column in SimulationComparisonReport.__table__.columns)
_PAIR_FIELDS = tuple(column.name for column in SimulationBenchmarkPair.__table__.columns)
_REPORT_TIMES = ("start_at", "end_at", "known_at", "recorded_at")


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        prefix._reject("IDENTITY_MISMATCH")
    return value.astimezone(UTC)


def _proof(reason, source=None, **anchors):
    result = dict.fromkeys(
        (
            "outcome",
            "source_checked_at",
            "reference_change",
            "strategy",
            "benchmark",
            "report",
            "quality",
        )
    )
    result.update(
        status="verified" if reason == "VERIFIED" else "unverified",
        reason=reason,
        source_event_id=source.id if source is not None else None,
        verification="captured_check_reproduced_comparison_and_valuations",
    )
    result.update(anchors)
    return ComparisonResultProof(**result)


def _source(events, checked):
    if not isinstance(events, (list, tuple)) or not 1 <= len(events) <= MAX_EVENTS:
        prefix._reject("SOURCE_UNRECOGNIZED")
    values = [
        ComparisonSourceEvent.model_validate(
            value.model_dump(mode="python") if isinstance(value, ComparisonSourceEvent) else value
        )
        for value in events
    ]
    first = values[0]
    if any(
        value.run_id != first.run_id
        or stable_context(value.context) != stable_context(first.context)
        or _time(value.captured_at) > checked
        for value in values
    ) or any(
        old.id >= new.id or old.captured_at > new.captured_at or old.after != new.before
        for old, new in zip(values, values[1:], strict=False)
    ):
        prefix._reject("IDENTITY_MISMATCH")
    heads, marks = {side: {} for side in SIDES}, {side: {} for side in SIDES}
    previous = None
    for source in values:
        for side in SIDES:
            witness = getattr(source.context, side)
            head = witness.head_revision
            mark = witness.valuation_sequence
            head_anchor = witness.head_state_hash, witness.head_fact_id
            mark_anchor = tuple(getattr(witness, field) for field in VALUATION_ANCHOR_FIELDS)
            if (
                head in heads[side]
                and heads[side][head] != head_anchor
                or mark in marks[side]
                and marks[side][mark] != mark_anchor
                or previous is not None
                and (
                    head < getattr(previous.context, side).head_revision
                    or mark < getattr(previous.context, side).valuation_sequence
                )
            ):
                prefix._reject("IDENTITY_MISMATCH")
            heads[side][head], marks[side][mark] = head_anchor, mark_anchor
        previous = source
    return values[-1]


def _read(session, model, names, identifier):
    row = (
        session.execute(
            select(*(getattr(model, name) for name in names)).where(model.id == identifier)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        prefix._reject("MISSING_REFERENCE")
    return SimpleNamespace(**deepcopy(dict(row)))


def _command_types(session, row, initial, facts):
    """Close JSON anchor types without reenacting every business operation."""
    openings = list(
        session.scalars(
            select(SimulationCommand)
            .where(SimulationCommand.account_id == row.id, SimulationCommand.operation == "open")
            .limit(2)
        )
    )
    if len(openings) != 1:
        prefix._reject("MISSING_REFERENCE")
    expected = accounts._summary(
        SimpleNamespace(
            **vars(row), revision=0, state_hash=replay.account_hash(initial), archived=False
        ),
        initial,
        row.created_at,
    )
    response = openings[0].response
    if (
        type(response) is not dict
        or set(response)
        not in (set(expected), set(expected) | {"strategy_account", "benchmark_account", "pair_id"})
        or replay.digest({key: response[key] for key in expected}) != replay.digest(expected)
    ):
        prefix._reject("HASH_MISMATCH")
    keys = {fact.command_key for fact in facts}
    commands = (
        list(
            session.scalars(
                select(SimulationCommand)
                .where(SimulationCommand.key.in_(keys))
                .limit(MAX_SELECTED + 1)
            )
        )
        if keys
        else []
    )
    for command in commands:
        response = command.response
        if (
            type(response) is not dict
            or type(response.get("revision")) is not int
            or type(response.get("state_hash")) is not str
        ):
            prefix._reject("HASH_MISMATCH")


def _pair_and_prefixes(session, source, checked):
    context = source.context
    pair = _read(session, SimulationBenchmarkPair, _PAIR_FIELDS, context.pair_id)
    pair.created_at = _time(pair.created_at)
    if (
        pair.id != context.pair_id
        or pair.strategy_account_id != context.strategy_account_id
        or pair.benchmark_account_id != context.benchmark_account_id
        or pair.policy_hash != context.policy_hash
        or pair.policy_hash != replay.digest(pair.policy)
        or pair.created_at != _time(context.created_at)
    ):
        prefix._reject("IDENTITY_MISMATCH")
    rows, facts, views = {}, {}, {}
    for side in SIDES:
        witness = getattr(context, side)
        identifier = getattr(context, side + "_account_id")
        row = prefix._account(session, identifier)
        if row.created_at != pair.created_at:
            prefix._reject("IDENTITY_MISMATCH")
        prefix._binding(
            session,
            row,
            SimpleNamespace(
                account_id=identifier,
                visible_account_id=context.strategy_account_id,
                account_role=side,
                binding_hash=getattr(context, side + "_binding_hash"),
                pair_id=pair.id if side == "benchmark" else None,
                instrument_id=context.instrument_id,
                currency=context.currency,
                data_mode=context.data_mode,
            ),
        )
        head = witness.head_revision
        if type(head) is not int or not 0 <= head <= prefix.MAX_FACTS:
            prefix._reject("PREFIX_UNAVAILABLE")
        saved_facts = prefix._facts(session, row.id, head) if head else []
        initial, current = prefix._prefix(
            session, row, saved_facts, recorded_through=min(source.captured_at, checked)
        )
        _command_types(session, row, initial, saved_facts)
        if (
            replay.account_hash(current) != witness.head_state_hash
            or (saved_facts[-1].id if saved_facts else None) != witness.head_fact_id
            or any(_time(fact.processed_at) > source.after.last_checked_at for fact in saved_facts)
        ):
            prefix._reject("HASH_MISMATCH")
        row.revision = head
        rows[side], facts[side] = row, saved_facts
        views[side] = ComparisonVerifiedSide(
            head_revision=head,
            head_fingerprint=head_fingerprint(source, side),
            valuation_sequence=witness.valuation_sequence,
            valuation_fingerprint=valuation_fingerprint(source, side),
            prefix_fingerprint=replay.digest(
                {
                    "contract": "comparison-financial-prefix/v1",
                    "account_id": row.id,
                    "binding_hash": row.binding_hash,
                    "head_revision": head,
                    "facts": [
                        {"id": fact.id, "command_key": fact.command_key, **accounts.fact_dict(fact)}
                        for fact in saved_facts
                    ],
                }
            ),
        )
    return pair, rows, facts, views


def _watermarks(session, source, rows, facts, checked, reports):
    for side in SIDES:
        witness = getattr(source.context, side)
        if witness.valuation_sequence == 0:
            continue
        report = immutable.read_valuation_report(session, witness.valuation_report_id)
        if (
            report.account_id != rows[side].id
            or report.sequence != witness.valuation_sequence
            or report.recorded_at > source.after.last_checked_at
            or any(
                getattr(report, field.removeprefix("valuation_")) != getattr(witness, field)
                for field in VALUATION_ANCHOR_FIELDS
                if field != "valuation_report_id"
            )
        ):
            prefix._reject("IDENTITY_MISMATCH")
        immutable.reproduce_valuation_report(
            session,
            rows[side],
            facts[side],
            report,
            recorded_through=min(source.captured_at, checked),
        )
        reports[report.id] = report


def _bounded_selection(session, rows, marks, start, end):
    """Bound the immutable DISTINCT selection before the frozen builder reads it."""
    for side in SIDES:
        if marks[side] == 0:
            continue
        selected = list(
            session.scalars(
                select(SimulationValuationReport.id)
                .where(
                    SimulationValuationReport.account_id == rows[side].id,
                    SimulationValuationReport.sequence <= marks[side],
                    SimulationValuationReport.as_of > start,
                    SimulationValuationReport.as_of <= end,
                )
                .distinct(SimulationValuationReport.as_of)
                .order_by(
                    SimulationValuationReport.as_of, SimulationValuationReport.sequence.desc()
                )
                .limit(MAX_SELECTED + 1)
            )
        )
        if len(selected) > MAX_SELECTED:
            prefix._reject("PREFIX_UNAVAILABLE")


def _quality(payload):
    points = payload["points"]
    return ComparisonQualitySummary(
        point_count=len(points),
        comparable_points=sum(point["comparable"] is True for point in points),
        price_mismatch_points=sum(
            "COMPARISON_PRICE_MISMATCH" in point["reasons"] for point in points
        ),
        **{
            side: {
                status: sum(point[side]["status"] == status for point in points)
                for status in ("complete", "missing", "incomplete", "invalid")
            }
            for side in SIDES
        },
    )


def _verify(session, source, checked):
    context, job = source.context, source.after
    source_checked = _time(job.last_checked_at)
    if not _time(context.created_at) < source_checked <= source.captured_at <= checked:
        prefix._reject("IDENTITY_MISMATCH")
    subjects.require_subject(session, context.instrument_id, context.data_mode)
    pair, rows, facts, views = _pair_and_prefixes(session, source, checked)
    report = _read(session, SimulationComparisonReport, _REPORT_FIELDS, job.last_report_id)
    for name in _REPORT_TIMES:
        setattr(report, name, _time(getattr(report, name)))
    if (
        report.id != job.last_report_id
        or report.input_hash != job.last_input_hash
        or type(report.sequence) is not int
        or not 1 <= report.sequence <= MAX_SAFE
        or any(
            type(getattr(report, side + "_watermark")) is not int
            or not 0 <= getattr(report, side + "_watermark") <= MAX_SAFE
            for side in SIDES
        )
        or report.pair_id != pair.id
        or report.status != ("complete" if job.status == "ready" else "incomplete")
        or not pair.created_at == report.start_at < report.end_at <= report.known_at
        or not report.known_at <= report.recorded_at <= source_checked
    ):
        prefix._reject("IDENTITY_MISMATCH")
    immutable._bounded_wire(report.inputs)
    heads = {
        side: {
            "revision": getattr(context, side).head_revision,
            "state_hash": getattr(context, side).head_state_hash,
        }
        for side in SIDES
    }
    marks = {side: getattr(context, side).valuation_sequence for side in SIDES}
    if (
        replay.digest(report.inputs["heads"]) != replay.digest(heads)
        or replay.digest(report.inputs["watermarks"]) != replay.digest(marks)
        or any(getattr(report, side + "_watermark") != marks[side] for side in SIDES)
        or report.inputs["calendar"]["identity"]["timezone"] != context.timezone
    ):
        prefix._reject("IDENTITY_MISMATCH")
    _bounded_selection(session, rows, marks, report.start_at, report.end_at)
    reports = {}
    _watermarks(session, source, rows, facts, checked, reports)
    try:
        saved = comparison_service.verify_report(session, pair, rows, facts, report, reproduce=True)
    except accounts.AccountConflict as error:
        prefix._reject(
            "RUNTIME_UNAVAILABLE"
            if error.code == "COMPARISON_RUNTIME_UNAVAILABLE"
            else "HASH_MISMATCH"
        )
    if replay.digest(report.manifest) != replay.digest(comparison_service.manifest()):
        prefix._reject("RUNTIME_UNAVAILABLE")
    for point in report.inputs["points"]:
        for side in SIDES:
            reference = point[side]
            if reference is None:
                continue
            identifier = reference["report_id"]
            if identifier in reports:
                continue
            original = immutable.read_valuation_report(session, identifier)
            if original.account_id != rows[side].id or original.sequence > marks[side]:
                prefix._reject("IDENTITY_MISMATCH")
            immutable.reproduce_valuation_report(
                session,
                rows[side],
                facts[side],
                original,
                recorded_through=min(source.captured_at, checked),
            )
            reports[identifier] = original
    blocks = {
        side: None
        if getattr(context, side).valuation_block is None
        else replay.encode(getattr(context, side).valuation_block.model_dump(mode="python"))
        for side in SIDES
    }
    try:
        current = comparison_service._build_inputs(
            session,
            pair,
            rows,
            facts,
            heads,
            marks,
            report.inputs["calendar"],
            blocks,
            known_at=source_checked,
        )
    except (accounts.AccountConflict, comparison_sources.SourceRejected):
        prefix._reject("INPUT_UNVERIFIED")
    if replay.digest(current) != replay.digest(report.inputs):
        prefix._reject("INPUT_UNVERIFIED")
    reproduced = comparison.evaluate(
        report.inputs, expected_mode=context.data_mode, expected_instrument_id=context.instrument_id
    )
    original = {
        key: value
        for key, value in saved.items()
        if key not in {"report_id", "known_at", "published_at"}
    }
    if replay.digest(reproduced) != replay.digest(original):
        prefix._reject("HASH_MISMATCH")
    return dict(
        outcome="complete_report" if report.status == "complete" else "incomplete_report",
        source_checked_at=source_checked,
        reference_change=reference_change(source),
        **views,
        report=ComparisonPublicReportReference(
            report_id=report.id,
            sequence=report.sequence,
            status=report.status,
            **{side + "_revision": heads[side]["revision"] for side in SIDES},
            **{side + "_valuation_sequence": marks[side] for side in SIDES},
            **{
                name: getattr(report, name)
                for name in ("input_hash", "manifest_hash", "payload_hash", *_REPORT_TIMES)
            },
        ),
        quality=_quality(reproduced),
    )


def prove_comparison_result(session, delivered_events, *, fault=None, checked_at):
    """Produce only allowlisted public commitments, never raw errors or identities."""
    source = None
    try:
        checked = _time(checked_at)
        if fault is not None:
            fault = ComparisonFaultReference.model_validate(
                fault.model_dump(mode="python")
                if isinstance(fault, ComparisonFaultReference)
                else fault
            )
        source = _source(delivered_events, checked)
        job = source.after
        if (
            job.status not in {"ready", "incomplete"}
            or job.reason_code != (None if job.status == "ready" else "COMPARISON_INCOMPLETE")
            or job.last_checked_at is None
        ):
            return _proof("INCOMPLETE_RESULT", source)
        if fault is not None and (
            job.last_checked_at < fault.occurred_at
            or job.status == "ready"
            and job.last_checked_at == fault.occurred_at
            or fault.source_event_id is not None
            and fault.source_event_id >= source.id
            or any(
                (value := getattr(fault, f"{side}_{field}")) is not None
                and getattr(job, f"last_{side}_{field}") < value
                for side in SIDES
                for field in ("revision", "valuation_sequence")
            )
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
    except (comparison.ComparisonRejected, comparison_sources.SourceRejected):
        return _proof("INPUT_UNVERIFIED", source)
    except accounts.AccountConflict:
        return _proof("IDENTITY_MISMATCH", source)
    except Exception:
        return _proof("PREFIX_UNAVAILABLE", source)
