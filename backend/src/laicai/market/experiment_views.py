"""One-snapshot, read-only projections of explicitly selected forward experiments.

The original comparison payload remains authoritative. This module does not
produce reports, open accounts, mutate financial heads or select a latest report.
"""

import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from laicai.execution import (
    account_views,
    accounts,
    benchmark_service,
    comparison,
    comparison_service,
    replay,
    subjects,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.comparison_models import SimulationComparisonJob, SimulationComparisonReport
from laicai.execution.models import SimulationAccount
from laicai.market.models import Instrument
from laicai.research.strategies.models import StrategyRelease, StrategyReleaseVisibility

_SIDES = ("strategy", "benchmark")
_MISSING = {
    "not_configured": "BENCHMARK_NOT_CONFIGURED",
    "waiting": "COMPARISON_WAITING",
    "pending": "COMPARISON_PENDING",
    "blocked": "COMPARISON_BLOCKED",
}


def _reject(code, status=409):
    raise accounts.AccountConflict(code, status)


def storage_identity(session):
    """Bind pagination to the actual database, not a requested database label."""
    engine = session.get_bind().engine
    actual = session.scalar(text("SELECT current_database()"))
    if not isinstance(actual, str) or actual != engine.url.database:
        _reject("DATABASE_IDENTITY_MISMATCH", 503)
    oid = session.scalar(text("SELECT oid FROM pg_database WHERE datname = current_database()"))
    if type(oid) is not int or oid <= 0:
        _reject("DATABASE_IDENTITY_MISMATCH", 503)
    return replay.digest(
        {"host": engine.url.host, "port": engine.url.port, "database": actual, "oid": oid}
    )


def require_subject(session, instrument_id, scope):
    if scope not in ("real", "fixture"):
        _reject("INVALID_MARKET_EXPERIMENT_QUERY", 422)
    if scope == "fixture":
        accounts.fixture_gate(session, instrument_id, test_scope=True)
    elif instrument_id.startswith("TEST:"):
        _reject("ACCOUNT_SCOPE_MISMATCH", 403)
    identity = session.get(Instrument, instrument_id)
    if identity is None:
        _reject("INSTRUMENT_NOT_FOUND", 404)
    try:
        if (
            identity.id != instrument_id
            or not isinstance(identity.name, str)
            or not identity.name.strip()
            or not re.fullmatch(r"[A-Z]{3}", identity.currency)
            or (
                scope == "fixture"
                and (
                    identity.venue != "TEST"
                    or identity.symbol != instrument_id.removeprefix("TEST:")
                    or identity.verification_status != "fixture"
                )
            )
            or (scope == "real" and identity.venue == "TEST")
        ):
            raise ValueError
        ZoneInfo(identity.timezone)
    except (ValueError, TypeError, AttributeError, KeyError):
        _reject("CATALOG_UNAVAILABLE", 503)
    return identity


def _choice(session, row):
    """Check immutable directory anchors without claiming full financial replay."""
    release = session.get(StrategyRelease, row.release_id)
    frozen = account_views._strategy_release(session, row)
    try:
        subjects.frozen_subject(row)
        name = row.binding["name"]
        if (
            row.role != "strategy"
            or row.binding["data_mode"] != row.data_mode
            or type(name) is not str
            or not 1 <= len(name) <= 80
            or name != name.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
            or row.binding_hash != replay.digest(row.binding)
            or accounts.config_digest(row.binding["config"]) != row.binding["config_hash"]
            or row.binding["role"] != "strategy"
            or row.binding["instrument_id"] != row.instrument_id
            or row.binding["currency"] != row.currency
            or row.binding["initial_cash"] != replay.encode(row.initial_cash)
            or row.binding["created_at"] != replay.encode(row.created_at)
            or release.config.get("instrument_ids") != [row.instrument_id]
            or not isinstance(release.config.get("name"), str)
            or not release.config["name"].strip()
            or type(row.archived) is not bool
            or row.created_at > datetime.now(UTC)
        ):
            raise ValueError
        visibility = session.get(StrategyReleaseVisibility, row.release_id)
        archived = False if visibility is None else visibility.archived
        if type(archived) is not bool:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, subjects.SubjectRejected):
        _reject("FROZEN_BINDING_MISMATCH")
    return {
        "account_id": row.id,
        "name": name,
        "instrument_id": row.instrument_id,
        "scope": row.data_mode,
        "currency": row.currency,
        "created_at": replay.encode(row.created_at),
        "archived": row.archived,
        "release_archived": archived,
        "release": frozen,
    }


def _page(members, *, database, kind, identity, limit, context=None, cursor=None):
    """The full eligible set is fixed; additions/visibility changes require refresh."""
    if type(limit) is not int or not 1 <= limit <= 20:
        _reject("INVALID_MARKET_EXPERIMENT_CONTEXT", 422)
    if cursor is not None and context is None:
        _reject("INVALID_MARKET_EXPERIMENT_CURSOR", 422)
    expected = {
        "version": 1,
        "kind": kind,
        "database": database,
        "identity": identity,
        "limit": limit,
        "members_hash": replay.digest(members),
        "members_count": len(members),
    }
    if context is None:
        context = account_views._list_encode(expected)
    else:
        saved = account_views._list_decode(context, "INVALID_MARKET_EXPERIMENT_CONTEXT")
        if (
            set(saved) != set(expected)
            or any(
                saved.get(key) != expected[key]
                for key in ("version", "kind", "database", "identity", "limit")
            )
            or type(saved.get("version")) is not int
            or type(saved.get("limit")) is not int
            or type(saved.get("identity")) is not dict
            or account_views._list_encode(saved["identity"]) != account_views._list_encode(identity)
            or type(saved.get("members_count")) is not int
            or saved["members_count"] < 0
            or not isinstance(saved.get("members_hash"), str)
            or re.fullmatch(r"[a-f0-9]{64}", saved["members_hash"]) is None
        ):
            _reject("INVALID_MARKET_EXPERIMENT_CONTEXT", 422)
        if saved != expected:
            _reject("MARKET_EXPERIMENT_CONTEXT_CHANGED")
    offset = 0
    context_id = replay.digest(context)
    if cursor is not None:
        saved = account_views._list_decode(cursor, "INVALID_MARKET_EXPERIMENT_CURSOR")
        if (
            set(saved) != {"context_id", "offset"}
            or saved.get("context_id") != context_id
            or type(saved.get("offset")) is not int
            or not 0 < saved["offset"] < len(members)
            or saved["offset"] % limit
        ):
            _reject("INVALID_MARKET_EXPERIMENT_CURSOR", 422)
        offset = saved["offset"]
    stop = offset + limit
    return {
        "context": context,
        "total_count": len(members),
        "next_cursor": account_views._list_encode({"context_id": context_id, "offset": stop})
        if stop < len(members)
        else None,
    }, members[offset:stop]


def directory(
    session, *, instrument_id, scope, include_archived=False, limit=20, context=None, cursor=None
):
    database = storage_identity(session)
    require_subject(session, instrument_id, scope)
    if type(include_archived) is not bool:
        _reject("INVALID_MARKET_EXPERIMENT_QUERY", 422)
    rows = session.scalars(
        select(SimulationAccount)
        .where(
            SimulationAccount.instrument_id == instrument_id,
            SimulationAccount.data_mode == scope,
            SimulationAccount.role == "strategy",
        )
        .order_by(SimulationAccount.created_at.desc(), SimulationAccount.id.desc())
    )
    choices = [_choice(session, row) for row in rows]
    choices = [
        item
        for item in choices
        if include_archived or not (item["archived"] or item["release_archived"])
    ]
    page, items = _page(
        choices,
        database=database,
        kind="directory",
        identity={
            "scope": scope,
            "instrument_id": instrument_id,
            "include_archived": include_archived,
        },
        limit=limit,
        context=context,
        cursor=cursor,
    )
    return {
        "contract": "market-experiment-directory/v1",
        "scope": scope,
        "instrument_id": instrument_id,
        "include_archived": include_archived,
        "checked_at": replay.encode(datetime.now(UTC)),
        "simulation_enabled": False,
        "items": items,
        **page,
    }


def _selected(session, account_id, *, instrument_id, scope, release_id, include_archived):
    if type(include_archived) is not bool:
        _reject("INVALID_MARKET_EXPERIMENT_QUERY", 422)
    require_subject(session, instrument_id, scope)
    row = session.get(SimulationAccount, account_id)
    if row is None:
        _reject("ACCOUNT_NOT_FOUND", 404)
    account_views.require_scope(session, scope, row)
    account_views.require_strategy(row)
    if row.instrument_id != instrument_id or row.release_id != release_id:
        _reject("MARKET_EXPERIMENT_SELECTION_MISMATCH", 403)
    item = _choice(session, row)
    if not include_archived and (item["archived"] or item["release_archived"]):
        _reject("MARKET_EXPERIMENT_ARCHIVED", 403)
    _, strategy_facts, _ = accounts._reconstruct(session, row)
    pair = session.scalar(
        select(SimulationBenchmarkPair).where(
            SimulationBenchmarkPair.strategy_account_id == account_id
        )
    )
    if pair is None:
        if row.binding.get("pair_id") is not None or row.binding.get("benchmark") != {
            "kind": "buy_and_hold",
            "status": "not_configured",
        }:
            _reject("BENCHMARK_PAIR_INVALID")
        return item, None, {"strategy": row}, {"strategy": strategy_facts}
    benchmark = session.get(SimulationAccount, pair.benchmark_account_id)
    if benchmark is None:
        _reject("BENCHMARK_PAIR_INVALID")
    account_views.require_scope(session, scope, benchmark)
    _, benchmark_facts, _ = accounts._reconstruct(session, benchmark)
    benchmark_service.verify_pair(pair, row, benchmark, benchmark_facts)
    return (
        item,
        pair,
        {"strategy": row, "benchmark": benchmark},
        {"strategy": strategy_facts, "benchmark": benchmark_facts},
    )


def max_drawdown(report):
    result = {"basis": "selected_report_points", "strategy": None, "benchmark": None, "reasons": []}
    if report is None:
        result["reasons"] = ["REPORT_UNAVAILABLE"]
        return result
    try:
        points = report["points"]
        if (
            report["status"] != "complete"
            or not points
            or any(
                point["comparable"] is not True
                or any(point[side]["nav"] is None for side in _SIDES)
                for point in points
            )
        ):
            result["reasons"] = ["REPORT_POINTS_INCOMPLETE"]
            return result
        values = {
            side: [replay._decimal(point[side]["nav"]) for point in points] for side in _SIDES
        }
        if any(
            not value.is_finite() or value < 0 for series in values.values() for value in series
        ):
            raise ValueError
        if any(series[0] <= 0 for series in values.values()):
            result["reasons"] = ["REPORT_INITIAL_NAV_INVALID"]
            return result
        # Local precision is independent of a caller's ambient decimal context.
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            for side, series in values.items():
                peak, drawdown = series[0], Decimal(0)
                for value in series:
                    peak = max(peak, value)
                    drawdown = max(drawdown, (peak - value) / peak)
                result[side] = replay.encode(drawdown)
    except (KeyError, TypeError, ValueError, ArithmeticError):
        _reject("COMPARISON_REPORT_INVALID")
    return result


def summary(
    session,
    account_id,
    *,
    instrument_id,
    scope,
    release_id,
    include_archived=False,
    report_id=None,
    start_at=None,
    end_at=None,
):
    storage_identity(session)
    if (start_at is None) != (end_at is None) or (start_at is not None and report_id is None):
        _reject("INVALID_MARKET_EXPERIMENT_RANGE", 422)
    item, pair, rows, facts = _selected(
        session,
        account_id,
        instrument_id=instrument_id,
        scope=scope,
        release_id=release_id,
        include_archived=include_archived,
    )
    row = rows["strategy"]
    status, current_id = "not_configured", None
    payload = None
    if pair is not None:
        status, current_id = comparison_service._current_selection(
            session, rows, session.get(SimulationComparisonJob, pair.id)
        )
        if status not in ("waiting", "pending", "blocked", "ready", "incomplete") or (
            (status in ("ready", "incomplete")) != (current_id is not None)
        ):
            _reject("COMPARISON_JOB_REFERENCE_INVALID")
        current_payload = None
        if current_id is not None:
            current = session.get(SimulationComparisonReport, current_id)
            if (
                current is None
                or current.pair_id != pair.id
                or status != ("ready" if current.status == "complete" else "incomplete")
            ):
                _reject("COMPARISON_JOB_REFERENCE_INVALID")
            current_payload = comparison_service.verify_report(session, pair, rows, facts, current)
        if report_id is None:
            payload = current_payload
        elif report_id == current_id:
            payload = current_payload
        else:
            fixed = session.get(SimulationComparisonReport, report_id)
            if fixed is None or fixed.pair_id != pair.id:
                _reject("COMPARISON_REPORT_NOT_FOUND", 404)
            payload = comparison_service.verify_report(session, pair, rows, facts, fixed)
    elif report_id is not None:
        _reject("COMPARISON_REPORT_NOT_FOUND", 404)
    if start_at is not None:
        try:
            payload = comparison.select_range(payload, start_at=start_at, end_at=end_at)
        except comparison.ComparisonRejected as error:
            _reject(error.code, 422)
    checked = datetime.now(UTC)
    if payload is not None and replay._timestamp(payload["published_at"]) > checked:
        _reject("COMPARISON_REPORT_INVALID")
    return {
        "contract": "market-experiment-summary/v1",
        "scope": scope,
        "instrument_id": instrument_id,
        "checked_at": replay.encode(checked),
        "account": {
            **item,
            "initial_cash": replay.encode(row.initial_cash),
            "binding_hash": row.binding_hash,
            "revision": row.revision,
            "state_hash": row.state_hash,
        },
        "pair_id": pair.id if pair else None,
        "current_status": status,
        "current_report_id": current_id,
        "report_selection": "fixed" if report_id is not None else "current",
        "report": payload,
        "max_drawdown": max_drawdown(payload),
        "missing_reason": _MISSING.get(status) if payload is None else None,
    }


def reports(
    session,
    account_id,
    *,
    instrument_id,
    scope,
    release_id,
    include_archived=False,
    limit=20,
    context=None,
    cursor=None,
):
    database = storage_identity(session)
    _, pair, rows, facts = _selected(
        session,
        account_id,
        instrument_id=instrument_id,
        scope=scope,
        release_id=release_id,
        include_archived=include_archived,
    )
    saved = (
        []
        if pair is None
        else list(
            session.scalars(
                select(SimulationComparisonReport)
                .where(SimulationComparisonReport.pair_id == pair.id)
                .order_by(SimulationComparisonReport.sequence.desc())
            )
        )
    )
    members = [
        {
            "report_id": report.id,
            "sequence": report.sequence,
            "input_hash": report.input_hash,
            "payload_hash": report.payload_hash,
            "manifest_hash": report.manifest_hash,
            "start_at": replay.encode(report.start_at),
            "end_at": replay.encode(report.end_at),
            "known_at": replay.encode(report.known_at),
            "published_at": replay.encode(report.recorded_at),
            "status": report.status,
        }
        for report in saved
    ]
    page, selected = _page(
        members,
        database=database,
        kind="reports",
        identity={
            "scope": scope,
            "instrument_id": instrument_id,
            "account_id": account_id,
            "release_id": release_id,
            "include_archived": include_archived,
            "pair_id": pair.id if pair else None,
        },
        limit=limit,
        context=context,
        cursor=cursor,
    )
    by_id = {report.id: report for report in saved}
    for member in selected:
        comparison_service.verify_report(session, pair, rows, facts, by_id[member["report_id"]])
    return {
        "contract": "market-experiment-reports/v1",
        "scope": scope,
        "instrument_id": instrument_id,
        "account_id": account_id,
        "release_id": release_id,
        "pair_id": pair.id if pair else None,
        "checked_at": replay.encode(datetime.now(UTC)),
        "items": [
            {
                key: value
                for key, value in member.items()
                if key not in {"sequence", "input_hash", "payload_hash", "manifest_hash"}
            }
            for member in selected
        ],
        **page,
    }
