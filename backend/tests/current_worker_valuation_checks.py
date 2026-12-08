"""Read-only, independent finite Worker valuation/comparison acceptance oracles.

No adapters, clocks, report writers, locks or resources are installed on import.
The coordinator supplies a RR/read-only Session and separately owns its database.
"""

import hashlib
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import current_worker_dividend_acceptance as dividend
from sqlalchemy import select

from laicai.execution import (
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
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport
from laicai.market.models import BarRevision, DataSnapshot, Instrument, Observation, SnapshotBar
from laicai.research.pipeline import digest as pipeline_digest
from laicai.research.pipeline import utc_string

CONTRACT = "current-worker-valuation-checks/v1"
RAW_PRICE = "101"
SOURCE_MARKER = "synthetic:current-worker-valuation/no-market-data-or-real-performance"
MAX_REPORTS = 64
ROLES = ("strategy", "benchmark")
EXPECTED = {
    "strategy": {
        "cash": "70240",
        "quantity": "300",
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
        "cash": "10720",
        "quantity": "900",
        "cost": "90090",
        "fees": "90",
        "market_value": "90900",
        "equity": "101620",
        "nav": "1.0162",
        "cumulative_return": "0.0162",
        "dividend_net_paid": "810",
        "dividend_tax_paid": "90",
    },
}


class ValuationChecksRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise ValuationChecksRejected("CURRENT_VALUATION_" + code)


def utc_now():
    return datetime.now(UTC)


def _sealed(descriptor):
    if (
        type(descriptor) is not dict
        or descriptor.get("variant") not in {"missing", "priced"}
        or descriptor.get("context_hash")
        != replay.digest({key: value for key, value in descriptor.items() if key != "context_hash"})
    ):
        _reject("SEALED_CONTEXT_INVALID")
    value = descriptor["valuation"]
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
        (
            descriptor["variant"] == "missing"
            and (source.prices or value["price_publication"] is not None)
        )
        or (
            descriptor["variant"] == "priced"
            and (
                len(source.prices) != 1
                or type(value["price_publication"]) is not dict
                or set(value["price_publication"]) != {"snapshot_id", "bar_id", "observation_id"}
                or source.prices[0].price.amount != Decimal(RAW_PRICE)
                or source.prices[0].price.basis != "raw"
                or source.prices[0].price.as_of != source.as_of
            )
        )
        or source.actions is None
        or not source.actions.complete
        or len(source.actions.events) != 1
        or corporate_actions.action_payload(source.actions.events[0])
        != descriptor["dividend"]["action_terms"]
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
    original = descriptor["dividend"]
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
    if not dividend.ready_to_audit(session, original):
        return None
    reports, latest, marks, jobs = {}, {}, {}, {}
    for role, row in rows.items():
        revision = original["prepared_accounts"][role]["revision"] + 4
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
        expected = "ready" if descriptor["variant"] == "priced" else "incomplete"
        if (
            job is None
            or job.status != expected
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
    return rows, pair, reports, latest, comparisons, current, marks


def ready_to_audit(session, descriptor):
    """False permits ordinary partial commits, never an older successful head."""
    try:
        with session.no_autoflush:
            return _state(session, descriptor) is not None
    except ValuationChecksRejected:
        raise
    except Exception:
        raise ValuationChecksRejected("CURRENT_VALUATION_READ_INVALID") from None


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
    original = descriptor["dividend"]
    instrument = session.get(Instrument, original["instrument_id"])
    if (
        instrument is None
        or instrument.venue != "TEST"
        or instrument.verification_status != "fixture"
        or instrument.id != original["instrument_id"]
        or instrument.currency != "CNY"
        or instrument.timezone != source.calendar.timezone
        or not source.calendar.recorded_at < started_at
        or not source.actions.recorded_at < started_at
        or any(approval.approved_at >= started_at for approval in registry)
    ):
        _reject("SOURCE_NOT_PRESEALED")
    if descriptor["variant"] == "missing":
        if list(
            session.scalars(
                select(BarRevision).where(
                    BarRevision.instrument_id == instrument.id,
                    BarRevision.completed_at == source.as_of,
                )
            )
        ):
            _reject("MISSING_PRICE_HAS_CURRENT_BAR")
        return None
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
        or any(getattr(bar, key) != Decimal(RAW_PRICE) for key in ("open", "high", "low", "close"))
        or bar.raw_hash
        != replay.digest(
            [
                SOURCE_MARKER,
                instrument.id,
                replay.encode(source.as_of),
                replay.encode(price.recorded_at),
                RAW_PRICE,
            ]
        )
        or bar.source_evidence["evidence_hash"]
        != replay.digest([SOURCE_MARKER, instrument.id, "terminal-price-101"])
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
    wanted, complete = EXPECTED[role], variant == "priced"
    components = payload["components"]
    if (
        payload["status"] != ("complete" if complete else "incomplete")
        or any(components[key] != wanted[key] for key in ("cash", "fees"))
        or components["available_cash"] != wanted["cash"]
        or any(components[key] != "0" for key in ("frozen_cash", "receivables", "payables"))
        or components["held_market_value"] != (wanted["market_value"] if complete else None)
        or components["equity"] != (wanted["equity"] if complete else None)
        or len(payload["positions"]) != 1
    ):
        _reject("VALUATION_AMOUNT_MISMATCH")
    position = payload["positions"][0]
    if (
        any(position[key] != wanted[key] for key in ("quantity", "cost"))
        or position["unit_price"] != (RAW_PRICE if complete else None)
        or position["market_value"] != (wanted["market_value"] if complete else None)
        or [item["code"] for item in payload["reasons"]] != ([] if complete else ["PRICE_MISSING"])
        or (complete and (position["source_ref"] is None or len(payload["sources"]) != 1))
        or (not complete and (position["source_ref"] is not None or payload["sources"]))
    ):
        _reject("VALUATION_AMOUNT_MISMATCH")


def _jobs(session, rows, pair, variant, *, started_at, observed_at):
    for row in rows.values():
        job = session.get(SimulationValuationJob, row.id)
        if (
            job.reason_code != (None if variant == "priced" else "PRICE_MISSING")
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
    priced = descriptor["variant"] == "priced"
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
        or summary["comparable_points"] != (2 if priced else 1)
        or summary["excess_return"] != ("-0.0108" if priced else None)
        or points[-1]["comparable"] is not priced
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
            or end["status"] != ("complete" if priced else "incomplete")
            or any(
                end[key] != wanted[key]
                for key in ("fees", "dividend_net_paid", "dividend_tax_paid")
            )
            or any(
                end[key] != (wanted[key] if priced else None)
                for key in ("equity", "nav", "cumulative_return")
            )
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
            financial = dividend.financial_snapshot(
                session, descriptor["dividend"], complete=True, started_at=started_at
            )
            publication = _source(session, descriptor, source, registry, started_at=started_at)
            facts = {}
            for role, row in rows.items():
                _, _, facts[role], _ = dividend.common._read_verified(
                    session, descriptor["dividend"], role
                )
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
    except ValuationChecksRejected:
        raise
    except Exception:
        raise ValuationChecksRejected("CURRENT_VALUATION_READ_INVALID") from None
