"""Private, opt-in cross-process dispatch acceptance with a controlled TEST clock.

Run ``prepare``, ``dispatch --account-id ...``, and ``readback --account-id ...``
as separate Python processes. Each checks both isolation flags and an exact
disposable database name. This is synthetic future-clock mechanism acceptance,
not a real-time worker or market demonstration. No HTTP endpoint is provided.
The second process reloads all financial/calendar/market inputs from PostgreSQL;
only this test helper explicitly approves a newly assembled fixture policy.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import replace
from datetime import timedelta
from types import MappingProxyType
from uuid import UUID, uuid4

import pytest
import resume_account_fixtures as fixtures
from resume_fixtures import approve_fixture, fixture_inputs
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import account_views, accounts, decision_jobs, readiness, replay, resume_gate
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationConfirmationRun,
    SimulationDecisionWindow,
    SimulationFact,
)
from laicai.market.models import BarRevision, DataSnapshot, Observation, SnapshotBar
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

DATABASES = frozenset({"laicai_test_resume_work20260920", "laicai_test_resume_dispatch20260920"})
ISOLATION_FLAGS = ("LAICAI_RESUME_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
KEY_PREFIX = "resume-dispatch-fixture-"
MARKER = "synthetic:cross-process-resume-dispatch/no-external-data"
CLOCK_NOTE = (
    "Controlled synthetic future clock: prepare uses decision close minus three hours; "
    "dispatch uses the persisted formal snapshot cutoff plus two seconds. "
    "This does not prove real-time scheduling or real market coverage."
)


def checked_engine(settings):
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("Both explicit resume acceptance isolation flags are required")
    engine = create_database_engine(settings)
    try:
        configured = engine.url.database
        if configured not in DATABASES:
            raise RuntimeError("An exact disposable resume dispatch database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != configured:
                raise RuntimeError("Connected database differs from the declared test database")
        if database_health(engine).status != "ready":
            raise RuntimeError("The isolated resume dispatch database must be migrated first")
        return engine
    except Exception:
        engine.dispose()
        raise


def _base(phase, account_id):
    return {
        "phase": phase,
        "process_id": os.getpid(),
        "account_id": account_id,
        "marker": MARKER,
        "data_mode": "fixture",
        "controlled_synthetic_clock": True,
        "system_clock": False,
        "clock_control_exposed": False,
        "fixture_clock_note": CLOCK_NOTE,
    }


def _owned(session, account_id):
    normalized = str(UUID(account_id))
    row = session.get(SimulationAccount, normalized)
    opening = session.scalar(
        select(SimulationCommand).where(
            SimulationCommand.account_id == normalized, SimulationCommand.operation == "open"
        )
    )
    if (
        row is None
        or row.data_mode != "fixture"
        or not row.instrument_id.startswith("TEST:")
        or opening is None
        or not opening.key.startswith(KEY_PREFIX)
    ):
        raise RuntimeError("Only accounts created by this private dispatch helper are accepted")
    # Verify immutable history and frozen source/environment before reconstructing approvals.
    accounts.read_account(session, row.id, test_scope=True)
    return row


def prepare(engine):
    with pytest.MonkeyPatch.context() as changes:
        changes.setattr(fixtures, "key", lambda: KEY_PREFIX + uuid4().hex)
        with Session(engine) as session, session.begin():
            item = fixtures.seed(session, changes)
            checked = account_views.resume_check(session, item.account_id, scope="fixture")
            if checked["status"] != "ready":
                raise RuntimeError("Synthetic readiness must succeed before future registration")
            resumed = accounts.resume_account(
                session,
                item.account_id,
                expected_revision=checked["revision"],
                check_id=checked["check_id"],
                key=KEY_PREFIX + uuid4().hex,
                test_scope=True,
            )
            fixtures.publish(session, item)
            window = session.scalar(
                select(SimulationDecisionWindow).where(
                    SimulationDecisionWindow.account_id == item.account_id
                )
            )
            if resumed["revision"] != 2 or resumed["orders"] or window.status != "waiting":
                raise RuntimeError(
                    "Prepare must persist only paused/resume facts and one future window"
                )
            result = {
                **_base("prepared", item.account_id),
                "instrument_id": item.instrument_id,
                "snapshot_id": item.snapshot_id,
                "window_id": window.id,
                "resume_epoch": window.resume_fact_id,
                "resume_at": replay.encode(item.clock.now),
                "dispatch_at": replay.encode(item.batch.cutoff + timedelta(seconds=2)),
                "decision": replay.encode(decision_jobs.decision_context(window)),
                "revision": resumed["revision"],
                "order_count": 0,
                "frozen_cash": "0",
            }
        return result


def _rebuild_inputs(session, row):
    epoch = decision_jobs.current_epoch(session, row.id)
    if epoch is None:
        raise RuntimeError("The helper account has no persisted resume receipt")
    window = session.scalar(
        select(SimulationDecisionWindow)
        .where(
            SimulationDecisionWindow.account_id == row.id,
            SimulationDecisionWindow.resume_fact_id == epoch.id,
        )
        .order_by(SimulationDecisionWindow.decision_close)
        .limit(1)
    )
    if window is None:
        raise RuntimeError("The helper account has no original decision window")
    if window.calendar != epoch.payload["proof"]["calendar"]:
        raise RuntimeError("The decision calendar does not match its immutable resume receipt")
    snapshot = session.scalar(
        select(DataSnapshot)
        .join(Observation, Observation.snapshot_id == DataSnapshot.id)
        .where(
            DataSnapshot.instrument_id == row.instrument_id,
            DataSnapshot.data_mode == "fixture",
            DataSnapshot.decision_date == window.decision_close.date(),
            DataSnapshot.cutoff >= window.decision_close,
            Observation.kind == "formal",
        )
        .order_by(Observation.observed_at, Observation.id)
        .limit(1)
    )
    if snapshot is None:
        raise RuntimeError("The original window has no persisted formal fixture snapshot")
    calendar = replay.decode_calendar(window.calendar)
    rules = replay.decode_rules(row.binding["rules"])
    at = snapshot.cutoff + timedelta(seconds=2)
    if not window.window_start <= at < window.window_end:
        raise RuntimeError("The controlled fixture dispatch clock is outside its original window")
    bars = list(
        session.scalars(
            select(BarRevision)
            .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    request, bundle, registry = fixture_inputs(
        row.instrument_id, now=at, rules=rules, calendar=calendar
    )
    opens = {item.closes_at: item.opens_at for item in calendar.sessions}
    bundle = replace(
        bundle,
        market=replace(
            bundle.market,
            samples=tuple(
                readiness.MarketSample(
                    opens[bar.completed_at],
                    bar.completed_at,
                    bar.open,
                    bar.close,
                    bar.volume,
                    bar.source_published_at or bar.received_at,
                    bar.received_at,
                    "tradable",
                )
                for bar in bars
            ),
        ),
    )
    # Approval is explicit test policy here, never code executed inside a provider.
    return window.id, at, request, bundle, approve_fixture(registry, bundle)


def readback(engine, account_id):
    with Session(engine) as session:
        row = _owned(session, account_id)
        result = accounts.read_account(session, row.id, test_scope=True)
        submits = list(
            session.scalars(
                select(SimulationFact).where(
                    SimulationFact.account_id == row.id, SimulationFact.operation == "submit"
                )
            )
        )
        runs = list(
            session.scalars(
                select(SimulationConfirmationRun).where(
                    SimulationConfirmationRun.account_id == row.id
                )
            )
        )
        windows = list(
            session.scalars(
                select(SimulationDecisionWindow)
                .where(SimulationDecisionWindow.account_id == row.id)
                .order_by(SimulationDecisionWindow.decision_close)
            )
        )
        if (
            result["revision"] != 3
            or len(result["orders"]) != 1
            or len(submits) != 1
            or len(runs) != 1
            or windows[0].status != "submitted"
            or windows[0].order_id != result["orders"][0]["id"]
            or runs[0].order_id != windows[0].order_id
            or runs[0].submit_fact_id != submits[0].id
            or result["cash"] != "100000"
            or result["frozen_cash"] != "90000"
            or result["available_cash"] != "10000"
        ):
            raise RuntimeError(
                "Cross-process dispatch must persist exactly one funded order "
                "and confirmation intent"
            )
        return {
            **_base("readback", row.id),
            "revision": result["revision"],
            "state_hash": result["state_hash"],
            "order_count": len(result["orders"]),
            "submit_fact_count": len(submits),
            "confirmation_count": len(runs),
            "order_id": windows[0].order_id,
            "window_id": windows[0].id,
            "window_status": windows[0].status,
            "window_reason_code": windows[0].reason_code,
            "confirmation_status": runs[0].status,
            "cash": result["cash"],
            "frozen_cash": result["frozen_cash"],
            "available_cash": result["available_cash"],
            "next_window_status": windows[1].status if len(windows) > 1 else None,
        }


def dispatch(engine, account_id):
    with Session(engine) as session:
        row = _owned(session, account_id)
        window_id, at, request, bundle, registry = _rebuild_inputs(session, row)
        instrument_id = row.instrument_id
    with pytest.MonkeyPatch.context() as changes:
        changes.setattr(accounts, "utc_now", lambda: at)
        changes.setattr(decision_jobs, "utc_now", lambda: at)
        changes.setattr(resume_gate, "TRUSTED_REGISTRY", registry)
        changes.setattr(
            resume_gate,
            "PROVIDERS",
            MappingProxyType({instrument_id: lambda *_: (request, bundle)}),
        )
        if not all(decision_jobs.dispatch(engine, window_id) for _ in range(2)):
            raise RuntimeError("One of the isolated production dispatch calls failed")
    return {
        **readback(engine, account_id),
        "phase": "dispatched",
        "dispatch_calls": 2,
        "dispatch_at": replay.encode(at),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "dispatch", "readback"))
    parser.add_argument("--account-id")
    args = parser.parse_args()
    if args.command != "prepare" and args.account_id is None:
        parser.error("--account-id is required for dispatch and readback")
    if args.command == "prepare" and args.account_id is not None:
        parser.error("prepare does not accept an account identifier")
    if args.account_id is not None:
        try:
            UUID(args.account_id)
        except ValueError:
            parser.error("--account-id must be a UUID")
    engine = None
    try:
        engine = checked_engine(Settings())
        result = (
            prepare(engine)
            if args.command == "prepare"
            else (
                dispatch(engine, args.account_id)
                if args.command == "dispatch"
                else readback(engine, args.account_id)
            )
        )
        print(json.dumps(result, ensure_ascii=True), flush=True)
        return 0
    except Exception as error:
        code = getattr(error, "code", None)
        safe_code = (
            code
            if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code)
            else "RESUME_DISPATCH_FIXTURE_FAILED"
        )
        # No URL, connection details, provider exception, or traceback is emitted.
        print(json.dumps({"error": safe_code, "type": type(error).__name__}), file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
