"""Fixed, append-only comparisons over two independently verified valuation ledgers.

No prices, orders or financial facts are produced here. Account locks are always
taken in sorted order before either valuation watermark is captured. Historical
reads use the saved heads, watermarks and calendar, never today's source registry.
"""

import hashlib
import sys
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from pathlib import Path

from sqlalchemy import func, select

from laicai.execution import (
    account_views,
    accounts,
    benchmark_service,
    comparison,
    comparison_sources,
    kernel,
    replay,
    valuation,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonJob, SimulationComparisonReport
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport

SIDES = ("strategy", "benchmark")
_MODULES = (comparison, comparison_sources, valuation_audit, sys.modules[__name__])


def _hashes():
    return {
        module.__name__: hashlib.sha256(
            Path(module.__file__).read_text(encoding="utf-8").encode()
        ).hexdigest()
        for module in _MODULES
    }


_LOADED_HASHES = _hashes()


def utc_now():
    return datetime.now(UTC)


def _clock(after):
    now = utc_now()
    if not isinstance(now, datetime) or now.utcoffset() is None or now < after:
        raise accounts.AccountConflict("COMPARISON_CLOCK_REGRESSED")
    return now


def manifest():
    hashes = _hashes()
    if hashes != _LOADED_HASHES:
        raise accounts.AccountConflict("COMPARISON_ARTIFACT_MISMATCH")
    return {
        "contract": "comparison-runtime/v1",
        "source_hashes": hashes,
        "valuation_runtime": valuation_service.manifest(),
    }


def lock_pair(session, account_id, *, scope):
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
    if pair is None:
        raise accounts.AccountConflict("BENCHMARK_NOT_CONFIGURED", 409)
    locked = {
        identifier: accounts._row(session, identifier)
        for identifier in sorted((pair.strategy_account_id, pair.benchmark_account_id))
    }
    rows = {
        "strategy": locked[pair.strategy_account_id],
        "benchmark": locked[pair.benchmark_account_id],
    }
    facts = {}
    for side, row in rows.items():
        account_views.require_scope(session, scope, row)
        _, facts[side], _ = accounts._reconstruct(session, row)
    benchmark_service.verify_pair(pair, rows["strategy"], rows["benchmark"], facts["benchmark"])
    return pair, rows, facts


def _pair_input(pair, rows):
    row = rows["strategy"]
    return {
        "id": pair.id,
        "strategy_account_id": row.id,
        "benchmark_account_id": rows["benchmark"].id,
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "initial_cash": replay.encode(row.initial_cash),
        "created_at": replay.encode(pair.created_at),
        "strategy_binding_hash": row.binding_hash,
        "benchmark_binding_hash": rows["benchmark"].binding_hash,
        "policy_hash": pair.policy_hash,
    }


def watermarks(session, rows):
    return {
        side: session.scalar(
            select(func.coalesce(func.max(SimulationValuationReport.sequence), 0)).where(
                SimulationValuationReport.account_id == rows[side].id
            )
        )
        for side in SIDES
    }


def _heads(rows):
    return {
        side: {"revision": row.revision, "state_hash": row.state_hash} for side, row in rows.items()
    }


def _blocks(session, rows):
    result = {}
    for side, row in rows.items():
        job = session.get(SimulationValuationJob, row.id, populate_existing=True)
        result[side] = (
            None
            if job is None or job.status != "blocked"
            else {
                "status": "blocked",
                "reason_code": job.reason_code,
                "last_checked_at": replay.encode(job.last_checked_at),
                "last_seen_revision": job.last_seen_revision,
                "last_report_id": job.last_report_id,
            }
        )
    return result


def _validate_blocks(session, blocks, rows, heads, marks, *, known_at):
    replay._object(blocks, set(SIDES), "valuation blocks")
    for side, value in blocks.items():
        if value is None:
            continue
        replay._object(
            value,
            {"status", "reason_code", "last_checked_at", "last_seen_revision", "last_report_id"},
            "blocked valuation",
        )
        if (
            value["status"] != "blocked"
            or type(value["last_seen_revision"]) is not int
            or not 0 <= value["last_seen_revision"] <= heads[side]["revision"]
            or not rows[side].created_at <= replay._timestamp(value["last_checked_at"]) <= known_at
            or (
                value["reason_code"] is not None
                and (type(value["reason_code"]) is not str or len(value["reason_code"]) > 64)
            )
        ):
            raise accounts.AccountConflict("COMPARISON_VALUATION_BLOCK_INVALID")
        if value["last_report_id"] is not None:
            previous = session.get(SimulationValuationReport, value["last_report_id"])
            if (
                previous is None
                or previous.account_id != rows[side].id
                or previous.sequence > marks[side]
                or previous.account_revision > value["last_seen_revision"]
                or (previous.recorded_at > replay._timestamp(value["last_checked_at"]))
            ):
                raise accounts.AccountConflict("COMPARISON_VALUATION_BLOCK_INVALID")


def _selected(session, row, watermark, *, start_at, end_at, known_at):
    if type(watermark) is not int or watermark < 0:
        raise accounts.AccountConflict("COMPARISON_WATERMARK_INVALID")
    if watermark == 0:
        return {}
    anchor = session.scalar(
        select(SimulationValuationReport).where(
            SimulationValuationReport.account_id == row.id,
            SimulationValuationReport.sequence == watermark,
        )
    )
    if anchor is None or anchor.recorded_at > known_at:
        raise accounts.AccountConflict("COMPARISON_WATERMARK_INVALID")
    # DISTINCT ON chooses newest first, including incomplete revisions. Filtering
    # on complete here would silently resurrect a superseded complete price.
    reports = session.scalars(
        select(SimulationValuationReport)
        .where(
            SimulationValuationReport.account_id == row.id,
            SimulationValuationReport.sequence <= watermark,
            SimulationValuationReport.as_of > start_at,
            SimulationValuationReport.as_of <= end_at,
        )
        .distinct(SimulationValuationReport.as_of)
        .order_by(SimulationValuationReport.as_of, SimulationValuationReport.sequence.desc())
    )
    return {report.as_of: report for report in reports}


def _reference(session, row, facts, report, calendar_session, timezone, *, known_at):
    payload = valuation_service.verify_report(row, report, facts=facts)
    if report.recorded_at > known_at or report.account_revision > len(facts):
        raise accounts.AccountConflict("COMPARISON_REFERENCE_FROM_FUTURE")
    invalid = []
    old_session, old_timezone = comparison_sources.point_session(report.inputs, report.as_of)
    if old_timezone != timezone or old_session != calendar_session:
        invalid.append("COMPARISON_CALENDAR_CHANGED")
    # Later knowledge of an earlier economic event invalidates that historical
    # point. Do not trim a fact or recompute the old report using today's ledger.
    if any(
        at <= report.as_of
        for fact in facts[report.account_revision :]
        for at in valuation._financial_times(accounts.fact_dict(fact))
    ):
        invalid.append("COMPARISON_HISTORICAL_FACTS_CHANGED")
    prices, _, _ = valuation_audit._inputs(report.inputs)
    price_key = None
    positions = payload["positions"]
    if len(positions) > 1:
        raise accounts.AccountConflict("COMPARISON_PRICE_CORRUPT")
    for position in positions:
        if replay._decimal(position["quantity"]) <= 0:
            raise accounts.AccountConflict("COMPARISON_PRICE_CORRUPT")
        used = [value for value in prices if value.bar_id == position["source_ref"]]
        if position["unit_price"] is None:
            continue
        if len(used) != 1:
            raise accounts.AccountConflict("COMPARISON_PRICE_CORRUPT")
        receipt = used[0]
        if (
            not valuation_sources._bar_matches(
                session, row, receipt, report.as_of, report.known_at, old_timezone
            )
            or receipt.price.amount != replay._decimal(position["unit_price"])
            or receipt.price.instrument_id != position["instrument_id"]
            or receipt.price.as_of != report.as_of
            or receipt.price.basis != "raw"
        ):
            raise accounts.AccountConflict("COMPARISON_PRICE_CORRUPT")
        price_key = replay.encode(
            {
                "instrument_id": row.instrument_id,
                "currency": row.currency,
                "basis": "raw",
                "bar_id": receipt.bar_id,
                "source_id": receipt.source_id,
                "price_as_of": receipt.price.as_of,
                "unit_price": receipt.price.amount,
            }
        )
    paid = [e for e in report.account_payload["events"] if e["kind"] == "dividend_payment"]
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        net = sum((replay._decimal(e["cash"]) for e in paid), Decimal(0))
        tax = sum((-replay._decimal(e["payable"]) for e in paid), Decimal(0))
    return {
        "report_id": report.id,
        "sequence": report.sequence,
        "account_id": row.id,
        "account_revision": report.account_revision,
        "state_hash": report.state_hash,
        "binding_hash": report.binding_hash,
        "last_fact_id": report.last_fact_id,
        "as_of": replay.encode(report.as_of),
        "known_at": replay.encode(report.known_at),
        "recorded_at": replay.encode(report.recorded_at),
        "input_hash": report.input_hash,
        "manifest_hash": report.manifest_hash,
        "payload_hash": report.payload_hash,
        "valuation": payload,
        "dividend_net_paid": replay.encode(net),
        "dividend_tax_paid": replay.encode(tax),
        "invalid_reasons": invalid,
        "price_key": price_key,
    }


def _build_inputs(session, pair, rows, facts, heads, marks, proof, blocks, *, known_at):
    strategy = rows["strategy"]
    calendar = comparison_sources.validate(
        proof,
        instrument_id=strategy.instrument_id,
        currency=strategy.currency,
        created_at=pair.created_at,
        known_at=known_at,
        expected_mode=strategy.data_mode,
    )
    sessions = [s for s in calendar.sessions if pair.created_at < s.closes_at <= known_at]
    if not sessions:
        raise accounts.AccountConflict("COMPARISON_NO_COMPLETED_SESSION")
    _validate_blocks(session, blocks, rows, heads, marks, known_at=known_at)
    selected, prefixes = {}, {}
    for side in SIDES:
        head = heads[side]
        revision = head["revision"]
        if type(revision) is not int or not 0 <= revision <= rows[side].revision:
            raise accounts.AccountConflict("COMPARISON_HEAD_INVALID")
        expected = (
            facts[side][revision - 1].result_hash
            if revision
            else replay.account_hash(
                kernel.Account(
                    rows[side].id,
                    rows[side].currency,
                    rows[side].initial_cash,
                    pair.created_at,
                    desired_state=rows[side].binding["initial_state"],
                )
            )
        )
        prefixes[side] = facts[side][:revision]
        if expected != head["state_hash"] or any(
            fact.processed_at > known_at for fact in prefixes[side]
        ):
            raise accounts.AccountConflict("COMPARISON_HEAD_INVALID")
        selected[side] = _selected(
            session,
            rows[side],
            marks[side],
            start_at=pair.created_at,
            end_at=sessions[-1].closes_at,
            known_at=known_at,
        )
    points = []
    for day in sessions:
        point = {"as_of": replay.encode(day.closes_at)}
        for side in SIDES:
            report = selected[side].get(day.closes_at)
            point[side] = (
                None
                if report is None
                else _reference(
                    session,
                    rows[side],
                    prefixes[side],
                    report,
                    day,
                    proof["identity"]["timezone"],
                    known_at=known_at,
                )
            )
        points.append(point)
    for side in SIDES:
        block = blocks[side]
        if block is None:
            continue
        # Historical/action identity failures cannot safely be confined to the
        # newest endpoint. Range cropping must not hide an unresolved history.
        historical = any(
            word in (block["reason_code"] or "")
            for word in ("ACTION", "HISTOR", "IDENTITY", "SNAPSHOT", "REPORT", "MISMATCH")
        )
        for point in points if historical else points[-1:]:
            ref = point[side]
            if ref is not None and (
                replay._timestamp(block["last_checked_at"]) >= replay._timestamp(ref["recorded_at"])
                and block["last_seen_revision"] >= ref["account_revision"]
            ):
                ref["invalid_reasons"].append("COMPARISON_VALUATION_BLOCKED")
    _action_consistency(points, selected, created_at=pair.created_at)
    return {
        "contract": "comparison-input/v1",
        "pair": _pair_input(pair, rows),
        "heads": heads,
        "watermarks": marks,
        "valuation_blocks": blocks,
        "calendar": proof,
        "points": points,
    }


def _action_consistency(points, selected, *, created_at):
    """Late/corrected action coverage cannot silently splice old and new curves.

    Compare economic terms, not receipt publication time. A cash-only account
    without any historical position has no corporate-action price dependency.
    """
    variants = {}
    for point in points:
        for side in SIDES:
            if point[side] is None:
                continue
            report = selected[side][replay._timestamp(point["as_of"])]
            coverage = report.inputs["accepted_actions"]
            if coverage is None:
                continue
            for event in coverage["events"]:
                terms = {k: v for k, v in event.items() if k != "available_at"}
                variants.setdefault(event["action_id"], {})[replay.digest(terms)] = terms
    for point in points:
        at = replay._timestamp(point["as_of"])
        for side in SIDES:
            ref = point[side]
            if ref is None:
                continue
            report = selected[side][at]
            if not any(replay._decimal(e["quantity"]) for e in report.account_payload["events"]):
                continue
            coverage = report.inputs["accepted_actions"]
            present = set() if coverage is None else {e["action_id"] for e in coverage["events"]}
            for identifier, versions in variants.items():
                effective = min(
                    replay._timestamp(e["record_at"] if "record_at" in e else e["effective_at"])
                    for e in versions.values()
                )
                if all(
                    replay._timestamp(e["record_at"] if "record_at" in e else e["effective_at"])
                    < created_at
                    for e in versions.values()
                ):
                    continue
                if effective <= at and (len(versions) != 1 or identifier not in present):
                    code = "COMPARISON_ACTION_TERMS_CHANGED"
                    if code not in ref["invalid_reasons"]:
                        ref["invalid_reasons"].append(code)


def _identifier(pair_id, input_hash, manifest_hash):
    return replay.digest(
        {"pair_id": pair_id, "input_hash": input_hash, "manifest_hash": manifest_hash}
    )


def refresh(session, account_id, *, test_scope=False):
    from laicai.execution.comparison_jobs import locked_job, update_job

    pair, rows, facts = lock_pair(session, account_id, scope="fixture" if test_scope else "real")
    accounts.account_gate(session, rows["strategy"], test_scope=test_scope)
    if any(
        row.binding["initial_state"] == "created"
        and not any(f.operation in ("resume", "submit") for f in facts[side])
        for side, row in rows.items()
    ):
        return {
            "status": "not_started",
            "reason_code": "SIMULATION_NOT_ACTIVATED",
            "report_id": None,
        }
    known_at = _clock(max([pair.created_at, *(f[-1].processed_at for f in facts.values() if f)]))
    heads, marks = _heads(rows), watermarks(session, rows)
    blocks = _blocks(session, rows)
    job = locked_job(session, pair.id, now=known_at)
    runtime = manifest()
    try:
        proof = comparison_sources.load(session, rows["strategy"], now=known_at)
        inputs = _build_inputs(
            session, pair, rows, facts, heads, marks, proof, blocks, known_at=known_at
        )
        payload = comparison.evaluate(
            inputs,
            expected_mode=rows["strategy"].data_mode,
            expected_instrument_id=rows["strategy"].instrument_id,
        )
        finished_at = _clock(known_at)
        # Long-running providers/calculations may cross expiry or a new close.
        comparison_sources.validate(
            proof,
            instrument_id=rows["strategy"].instrument_id,
            currency=rows["strategy"].currency,
            created_at=pair.created_at,
            known_at=finished_at,
            expected_mode=rows["strategy"].data_mode,
        )
    except (comparison_sources.SourceRejected, comparison.ComparisonRejected) as error:
        update_job(
            session,
            job,
            now=_clock(known_at),
            heads=heads,
            watermarks=marks,
            status="blocked",
            reason_code=error.code,
        )
        return {"status": "blocked", "reason_code": error.code, "report_id": None}
    input_hash, manifest_hash = replay.digest(inputs), replay.digest(runtime)
    identifier = _identifier(pair.id, input_hash, manifest_hash)
    report = session.get(SimulationComparisonReport, identifier)
    created = report is None
    if created:
        payload = {
            **payload,
            "report_id": identifier,
            "known_at": replay.encode(known_at),
            "published_at": replay.encode(finished_at),
        }
        report = SimulationComparisonReport(
            id=identifier,
            pair_id=pair.id,
            strategy_watermark=marks["strategy"],
            benchmark_watermark=marks["benchmark"],
            start_at=pair.created_at,
            end_at=replay._timestamp(payload["end_at"]),
            known_at=known_at,
            recorded_at=finished_at,
            inputs=inputs,
            input_hash=input_hash,
            manifest=runtime,
            manifest_hash=manifest_hash,
            payload=payload,
            payload_hash=replay.digest(payload),
            status=payload["status"],
        )
        session.add(report)
        session.flush()
    else:
        verify_report(session, pair, rows, facts, report)
    update_job(
        session,
        job,
        now=finished_at,
        heads=heads,
        watermarks=marks,
        status="ready" if report.status == "complete" else "incomplete",
        reason_code=None if report.status == "complete" else "COMPARISON_INCOMPLETE",
        input_hash=input_hash,
        report_id=identifier,
    )
    return {"status": report.status, "report_id": identifier, "created": created}


def verify_report(session, pair, rows, facts, report, *, reproduce=False):
    """Validate original references; reproduction is explicit and runtime-bound."""
    try:
        payload, inputs = report.payload, report.inputs
        if (
            report.pair_id != pair.id
            or report.start_at != pair.created_at
            or report.end_at != replay._timestamp(inputs["calendar"]["as_of"])
            or not report.start_at <= report.end_at <= report.known_at <= report.recorded_at
            or replay.digest(inputs) != report.input_hash
            or replay.digest(report.manifest) != report.manifest_hash
            or replay.digest(payload) != report.payload_hash
            or report.id != _identifier(pair.id, report.input_hash, report.manifest_hash)
            or inputs["watermarks"]
            != {"strategy": report.strategy_watermark, "benchmark": report.benchmark_watermark}
            or any(
                payload.get(k) != v
                for k, v in {
                    "contract": "account-comparison/v1",
                    "pair_id": pair.id,
                    "currency": rows["strategy"].currency,
                    "data_mode": rows["strategy"].data_mode,
                    "report_id": report.id,
                    "start_at": replay.encode(report.start_at),
                    "end_at": replay.encode(report.end_at),
                    "status": report.status,
                    "known_at": replay.encode(report.known_at),
                    "published_at": replay.encode(report.recorded_at),
                }.items()
            )
        ):
            raise ValueError("report metadata mismatch")
        expected = _build_inputs(
            session,
            pair,
            rows,
            facts,
            inputs["heads"],
            inputs["watermarks"],
            inputs["calendar"],
            inputs["valuation_blocks"],
            known_at=report.known_at,
        )
        if expected != inputs:
            raise ValueError("frozen references mismatch")
        if reproduce:
            if manifest() != report.manifest:
                raise accounts.AccountConflict("COMPARISON_RUNTIME_UNAVAILABLE")
            reproduced = comparison.evaluate(
                inputs,
                expected_mode=rows["strategy"].data_mode,
                expected_instrument_id=rows["strategy"].instrument_id,
            )
            if reproduced != {
                k: v
                for k, v in payload.items()
                if k not in {"report_id", "known_at", "published_at"}
            }:
                raise ValueError("report reproduction mismatch")
    except accounts.AccountConflict:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise accounts.AccountConflict("COMPARISON_REPORT_INVALID") from None
    return payload


def history(session, account_id, *, scope, limit=20, cursor=None):
    with session.no_autoflush:
        pair, rows, facts = lock_pair(session, account_id, scope=scope)
        query = select(SimulationComparisonReport).where(
            SimulationComparisonReport.pair_id == pair.id
        )
        before = None
        if cursor is None:
            latest = session.scalar(
                query.order_by(SimulationComparisonReport.sequence.desc()).limit(1)
            )
            watermark = latest.sequence if latest else 0
        else:
            watermark, before = valuation_service._decode_cursor(cursor, pair.id, scope)
            latest = session.scalar(query.where(SimulationComparisonReport.sequence == watermark))
            previous = session.scalar(query.where(SimulationComparisonReport.sequence == before))
            if latest is None or previous is None:
                raise accounts.AccountConflict("INVALID_COMPARISON_CURSOR", 422)
        query = query.where(SimulationComparisonReport.sequence <= watermark)
        if before is not None:
            query = query.where(SimulationComparisonReport.sequence < before)
        reports = list(
            session.scalars(
                query.order_by(SimulationComparisonReport.sequence.desc()).limit(limit + 1)
            )
        )
        job = session.get(SimulationComparisonJob, pair.id)
        current_status, current_id = _current_selection(session, rows, job)
        if current_id is not None:
            chosen = session.get(SimulationComparisonReport, current_id)
            if chosen is None or chosen.pair_id != pair.id:
                raise accounts.AccountConflict("COMPARISON_JOB_REFERENCE_INVALID")
            if current_status != ("ready" if chosen.status == "complete" else "incomplete"):
                raise accounts.AccountConflict("COMPARISON_JOB_REFERENCE_INVALID")
            verify_report(session, pair, rows, facts, chosen)
        return {
            "account_id": account_id,
            "pair_id": pair.id,
            "data_mode": rows["strategy"].data_mode,
            "currency": rows["strategy"].currency,
            "latest_report_id": latest.id if latest else None,
            # Live selection is separate from this page's fixed history cursor.
            "current_report_id": current_id,
            "current_status": current_status,
            "items": [verify_report(session, pair, rows, facts, r) for r in reports[:limit]],
            "has_more": len(reports) > limit,
            "next_cursor": valuation_service._cursor(
                pair.id, scope, watermark, reports[limit - 1].sequence
            )
            if len(reports) > limit
            else None,
            "job": None
            if job is None
            else {
                "status": job.status,
                "reason_code": job.reason_code,
                "last_checked_at": replay.encode(job.last_checked_at),
                "next_check_at": replay.encode(job.next_check_at),
            },
        }


def _current_selection(session, rows, job):
    if job is None:
        return "waiting", None
    if job.status in ("blocked", "waiting"):
        return job.status, None
    marks = watermarks(session, rows)
    for side in SIDES:
        if (
            getattr(job, "last_" + side + "_revision") != rows[side].revision
            or getattr(job, "last_" + side + "_valuation_sequence") != marks[side]
        ):
            return "pending", None
        source = session.get(SimulationValuationJob, rows[side].id, populate_existing=True)
        if (
            source is not None
            and source.last_checked_at is not None
            and (job.last_checked_at is None or source.last_checked_at > job.last_checked_at)
        ):
            return "pending", None
    return job.status, job.last_report_id


def detail(session, account_id, report_id, *, scope, start_at=None, end_at=None):
    with session.no_autoflush:
        pair, rows, facts = lock_pair(session, account_id, scope=scope)
        report = session.get(SimulationComparisonReport, report_id)
        if report is None or report.pair_id != pair.id:
            raise accounts.AccountConflict("COMPARISON_REPORT_NOT_FOUND", 404)
        payload = verify_report(session, pair, rows, facts, report)
        if start_at is None and end_at is None:
            return payload
        try:
            return comparison.select_range(payload, start_at=start_at, end_at=end_at)
        except comparison.ComparisonRejected as error:
            raise accounts.AccountConflict(error.code, 422) from None
