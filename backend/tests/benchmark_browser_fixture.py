"""Explicit TEST-only independent benchmark acceptance on localhost port 8021.

Only the private opening fixture uses a historical clock. Spawned workers consume
real queued confirmations and dispatch company actions using system UTC. The
normal HTTP application exposes no fixture clock, evidence or approval controls.
Immutable synthetic financial evidence is retained in the exact acceptance DB.
"""

import argparse
import asyncio
import json
import multiprocessing
import os
import re
import socket
import sys
import traceback
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import benchmark_fixtures
import corporate_fixtures
import pytest
import uvicorn
from corporate_browser_fixture import _portable, _providers
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    account_views,
    accounts,
    benchmark_views,
    confirmation_jobs,
    corporate_jobs,
    corporate_service,
    corporate_sources,
    evidence,
    kernel,
    readiness,
    replay,
)
from laicai.execution.models import SimulationConfirmationRun
from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.models import Instrument
from laicai.market.schemas import Capability
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.tasks import create_task_app
from laicai.research.strategies import service as strategies

DATABASE = "laicai_test_benchmark_accepted_final2_20260921"
PORT = 8021
ISOLATION_FLAGS = ("LAICAI_BENCHMARK_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
MARKER = "synthetic:benchmark-browser-acceptance/no-external-data"
MODES = ("paid", "pending", "blocked")
EXPECTED = {
    "requested_quantity": "500",
    "initial_cash": "100000",
    "reference_close": "170",
    "historical_volume": "2000",
    "paid": {
        "cash": "80160",
        "available_cash": "80160",
        "frozen_cash": "0",
        "fees": "20",
        "quantity": "400",
        "cost": "20020",
        "filled_quantity": "200",
        "cancelled_quantity": "300",
        "net_dividend_paid": "180",
        "dividend_tax_paid": "20",
    },
    "pending": {"cash": "100000", "available_cash": "0", "frozen_cash": "100000"},
    "blocked": {"cash": "100000", "available_cash": "0", "frozen_cash": "100000"},
}


def safe_error(error, *, stage):
    """Retain useful failure locations without exception text, locals or SQL."""
    result = {
        "error_type": type(error).__name__,
        "stage": stage,
        "trace": [
            {"file": Path(frame.filename).name, "function": frame.name, "lineno": frame.lineno}
            for frame in traceback.extract_tb(error.__traceback__)
        ],
    }
    seen, current, causes = {id(error)}, error, []
    for _ in range(5):
        current = current.__cause__ or current.__context__
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        state = getattr(current, "sqlstate", None)
        causes.append(
            {
                "error_type": type(current).__name__,
                "sqlstate": state
                if isinstance(state, str) and re.fullmatch(r"[0-9A-Z]{5}", state)
                else None,
            }
        )
    result["causes"] = causes
    return result


def checked_engine(settings):
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit benchmark acceptance isolation flags are required")
    engine = create_database_engine(settings)
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the exact dedicated benchmark acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database differs from isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate isolated benchmark database before acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def confirmation_queue(children):
    # Procrastinate NOTIFY prepends "procrastinate_queue_v1#". PostgreSQL
    # limits the complete channel to 63 bytes, including that library prefix.
    return "bm_" + replay.digest(list(children))[:24]


def _enqueue_owned(engine, task, identifiers):
    """Use the production atomic queue path without sweeping unrelated fixture runs."""
    count = 0
    with Session(engine) as session, session.begin():
        for identifier in identifiers:
            run = session.scalar(
                select(SimulationConfirmationRun)
                .where(SimulationConfirmationRun.account_id == identifier)
                .with_for_update()
            )
            if run is None:
                raise RuntimeError("benchmark confirmation intent is missing")
            now = confirmation_jobs.utc_now()
            if (
                run.status in ("waiting", "waiting_evidence", "retry_wait")
                and run.due_at <= now
                and run.next_attempt_at is not None
                and run.next_attempt_at <= now
            ):
                confirmation_jobs._enqueue(session, run, task, now)
                count += 1
    return count


def _consume_queue(settings, queue):
    """Run the registered production task, including claim/lease/publication fences."""
    app = create_task_app(settings)

    async def consume():
        async with app.open_async():
            await app.run_worker_async(
                queues=[queue],
                concurrency=1,
                wait=False,
                install_signal_handlers=False,
            )

    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        runner.run(consume())


def _dispatch_worker(connection, identifiers, children, supplied, registry, finals, queue):
    """Fresh interpreter with explicit fixture approvals, but no patched clock."""
    engine = None
    stage = "clock"
    try:
        started = datetime.now(UTC)
        for clock in (
            accounts.utc_now,
            confirmation_jobs.utc_now,
            corporate_service.utc_now,
            corporate_jobs.utc_now,
            evidence.utc_now,
        ):
            before = datetime.now(UTC)
            if not before <= clock() <= datetime.now(UTC):
                raise RuntimeError("independent benchmark worker is not using system UTC")
        settings = Settings()
        stage = "database_gate"
        engine = checked_engine(settings)
        stage = "task_setup"
        enqueue_app = create_task_app(settings, synchronous=True)
        with (
            patch.object(corporate_sources, "PROVIDERS", _providers(supplied)),
            patch.object(corporate_sources, "TRUSTED_REGISTRY", registry),
            patch.object(corporate_sources, "FINALIZATION_APPROVALS", finals),
        ):
            # This unique queue holds only the owned benchmark runs. Financial
            # execution still uses the registered simulation.confirm handler.
            task = enqueue_app.tasks["simulation.confirm"]
            task.queue = queue
            stage = "enqueue"
            queued = _enqueue_owned(engine, task, children)
            stage = "consume"
            _consume_queue(settings, queue)
            stage = "actions"
            outcomes = {
                identifier: corporate_jobs.dispatch(engine, identifier)
                for identifier in identifiers
            }
        connection.send(
            {
                "pid": os.getpid(),
                "system_clock": True,
                "started_at": started.isoformat(),
                "finished_at": datetime.now(UTC).isoformat(),
                "confirmations_queued": queued,
                "outcomes": outcomes,
            }
        )
    except Exception as error:
        # Deliberately omit exception messages and settings/connection strings.
        connection.send(safe_error(error, stage=stage))
    finally:
        if engine is not None:
            engine.dispose()
        connection.close()


def run_worker(identifiers, children, supplied, registry, finals, queue):
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    process = context.Process(
        target=_dispatch_worker,
        args=(
            writer,
            identifiers,
            children,
            _portable(supplied),
            _portable(registry),
            _portable(finals),
            queue,
        ),
        daemon=True,
    )
    try:
        process.start()
        writer.close()
        if not reader.poll(55):
            raise RuntimeError("isolated benchmark worker timed out")
        result = reader.recv()
        process.join(5)
        if process.exitcode != 0 or "error_type" in result:
            print("LAICAI_BENCHMARK_DIAGNOSTIC=" + json.dumps(result), flush=True)
            raise RuntimeError("isolated benchmark worker failed")
        if not result.get("system_clock") or not all(result["outcomes"].values()):
            raise RuntimeError("isolated benchmark worker did not finish dispatch")
        return result
    finally:
        reader.close()
        writer.close()
        if process.is_alive():
            process.terminate()
            process.join(5)
        if process.is_alive():
            process.kill()
            process.join(5)
        process.close()


def _financial(detail):
    return {
        name: detail[name]
        for name in (
            "revision",
            "state_hash",
            "cash",
            "available_cash",
            "frozen_cash",
            "fees",
            "positions",
            "orders",
            "event_count",
        )
    }


def _inspect(engine, items):
    with Session(engine) as session:
        financial = {
            identifier: _financial(accounts.read_account(session, identifier, test_scope=True))
            for item in items.values()
            for identifier in (item.strategy_account_id, item.benchmark_account_id)
        }
        reports = {
            mode: benchmark_views.detail(session, item.strategy_account_id, scope="fixture")
            for mode, item in items.items()
        }
        parents = {
            mode: account_views.detail(session, item.strategy_account_id, scope="fixture")
            for mode, item in items.items()
        }
        return financial, reports, parents


def _assert_outcomes(reports, parents):
    for mode in MODES:
        child, parent = reports[mode]["pair"]["account"], parents[mode]
        if parent["desired_state"] != "paused" or parent["cash"] != "100000" or parent["orders"]:
            raise RuntimeError("parent lifecycle or independent balance differs")
        for name in ("cash", "available_cash", "frozen_cash"):
            if child[name] != EXPECTED[mode][name]:
                raise RuntimeError("benchmark cash expectation differs")
    paid = reports["paid"]["pair"]["account"]
    if (
        paid["fees"] != "20"
        or paid["positions"]
        != [{"instrument_id": reports["paid"]["instrument_id"], "quantity": "400", "cost": "20020"}]
        or paid["orders"][0]["status"] != "partial_cancelled"
        or paid["orders"][0]["quantity"] != "500"
        or paid["orders"][0]["filled_quantity"] != "200"
        or paid["corporate"]["net_dividend_paid"] != "180"
        or paid["corporate"]["dividend_tax_paid"] != "20"
        or paid["corporate"]["receivables"] != "0"
        or paid["corporate"]["payables"] != "0"
    ):
        raise RuntimeError("benchmark partial fill, dividend or split differs")
    for mode, status, reason in (
        ("pending", "pending", "OPEN_EVIDENCE_MISSING"),
        ("blocked", "accepted", "CORPORATE_EVIDENCE_MISSING"),
    ):
        child = reports[mode]["pair"]["account"]
        if (
            child["orders"][0]["status"] != status
            or child["orders"][0]["confirmation"]["status"] != "waiting_evidence"
            or child["orders"][0]["confirmation"]["reason_code"] != reason
            or child["positions"]
            or child["fees"] != "0"
        ):
            raise RuntimeError("benchmark missing-evidence outcome differs")


def seed(settings):
    engine = checked_engine(settings)
    prepared = datetime.now(UTC)
    historical = (prepared - timedelta(days=5)).replace(hour=16, minute=0, second=0, microsecond=0)
    labels = {
        "paid": "基准独立成交与分红",
        "pending": "基准缺少开盘",
        "blocked": "基准缺少行动证明",
    }
    items, identities, approvals, finals = {}, [], [], []
    templates = strategies.templates
    try:
        with Session(engine) as session, session.begin(), pytest.MonkeyPatch.context() as patches:
            known_cases = ()
            for mode, label in labels.items():
                configured = deepcopy(templates())
                configured[0]["default_config"]["name"] = label + " · 合成基准验收"
                patches.setattr(strategies, "templates", lambda values=configured: values)
                item = benchmark_fixtures.seed(session, patches, now=historical)
                accounts.set_state(
                    session,
                    item.strategy_account_id,
                    state="paused",
                    expected_revision=0,
                    key=benchmark_fixtures.key(),
                    test_scope=True,
                )
                item.clock.now = prepared
                item.actions = ()
                if mode == "paid":
                    item.actions = (
                        kernel.Dividend(
                            "benchmark-dividend",
                            item.instrument_id,
                            "CNY",
                            prepared - timedelta(minutes=40),
                            prepared - timedelta(minutes=30),
                            prepared - timedelta(minutes=20),
                            prepared - timedelta(days=1),
                            Decimal("1"),
                            Decimal("0.1"),
                            Decimal("0.01"),
                        ),
                        readiness.SplitEvent(
                            "benchmark-split",
                            item.instrument_id,
                            "CNY",
                            prepared - timedelta(minutes=10),
                            prepared - timedelta(days=1),
                            Decimal("2"),
                        ),
                    )
                corporate_fixtures.install(item, patches)
                if mode != "blocked":
                    approvals.extend(item.corporate_registry.approvals)
                    finals.extend(item.corporate_final_approvals)
                    known_cases = item.corporate_registry.known_cases
                identity = item.identity.model_copy(
                    update={
                        "name": label + " ETF（合成数据）",
                        "capabilities": {
                            category: Capability(
                                status="disabled",
                                reason_code="SYNTHETIC_BENCHMARK_ACCEPTANCE",
                                reason="隔离合成基准机制验收，不是真实交易或投资收益。",
                            )
                            for category in (
                                "daily_bars",
                                "research",
                                "profile",
                                "distributions",
                                "simulation",
                            )
                        },
                    }
                )
                row = session.get(Instrument, item.instrument_id)
                row.name = identity.name
                row.capabilities = identity.model_dump(mode="json")["capabilities"]
                identities.append(identity)
                items[mode] = item
        # No account/provider/strategy clock patch survives the seed context.
        with Session(engine) as session, session.begin():
            for mode in ("paid", "blocked"):
                item = items[mode]
                evidence.register_evidence(
                    session,
                    kernel.OpenEvidence(
                        benchmark_fixtures.key(),
                        item.instrument_id,
                        item.opens_at,
                        prepared - timedelta(seconds=1),
                        "tradable",
                        Decimal("100"),
                    ),
                    test_scope=True,
                )
        marker = {"data_mode": "fixture", "marker": MARKER}
        for mode, item in items.items():
            marker[mode + "_strategy_account_id"] = item.strategy_account_id
            marker[mode + "_benchmark_account_id"] = item.benchmark_account_id
            marker[mode + "_pair_id"] = item.pair_id
        print("LAICAI_BENCHMARK_SEEDED=" + json.dumps(marker), flush=True)
        supplied = {
            item.instrument_id: item.corporate_input
            for mode, item in items.items()
            if mode != "blocked"
        }
        registry, finals = readiness.TrustedRegistry(tuple(approvals), known_cases), tuple(finals)
        identifiers = tuple(
            identifier
            for item in items.values()
            for identifier in (item.strategy_account_id, item.benchmark_account_id)
        )
        children = tuple(item.benchmark_account_id for item in items.values())
        queue = confirmation_queue(children)
        first_worker = run_worker(identifiers, children, supplied, registry, finals, queue)
        first, _, _ = _inspect(engine, items)
        second_worker = run_worker(identifiers, children, supplied, registry, finals, queue)
        second, reports, parents = _inspect(engine, items)
        if first != second:
            raise RuntimeError("repeat benchmark dispatch changed financial facts")
        if first_worker["confirmations_queued"] != 3 or second_worker["confirmations_queued"] != 0:
            raise RuntimeError("benchmark durable confirmation scheduling differs")
        _assert_outcomes(reports, parents)
        with Session(engine) as session:
            visible = account_views.list_accounts(
                session, scope="fixture", include_archived=False, limit=50
            )
            if not {item.strategy_account_id for item in items.values()} <= {
                item["id"] for item in visible["items"]
            }:
                raise RuntimeError("acceptance accounts are not in the first bounded list")
        manifest = {
            **marker,
            "system_clock": True,
            "historical_fixture_clock": True,
            "clock_control_exposed": False,
            "prepared_at_utc": prepared.isoformat(),
            "fixture_created_at_utc": historical.isoformat(),
            "fixture_clock_note": (
                "TEST-only historical opening; HTTP and independent queue/action workers use UTC"
            ),
            "provider_policy": "Explicit TEST-only approvals; no external data or HTTP controls",
            "instrument_ids": [identity.id for identity in identities],
            "workers": [first_worker, second_worker],
            "worker_pids": [first_worker["pid"], second_worker["pid"]],
            "repeat_dispatch_unchanged": True,
            "expected": EXPECTED,
        }
        for mode, item in items.items():
            manifest[mode + "_strategy_name"] = parents[mode]["name"]
            manifest[mode + "_financial"] = {
                name: value
                for name, value in second[item.benchmark_account_id].items()
                if name not in ("orders", "events")
            }
        return identities, manifest
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[PORT], default=PORT)
    args = parser.parse_args()
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit benchmark acceptance isolation flags are required")
    directory = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (directory / "index.html").is_file():
        raise RuntimeError("build frontend before static benchmark acceptance")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        settings = Settings(static_dir=directory)
        identities, manifest = seed(settings)
        original = catalog.configured_instruments

        def fixture_catalog():
            return [*identities, *original()]

        with (
            patch.object(catalog, "configured_instruments", fixture_catalog),
            patch.object(routes, "configured_instruments", fixture_catalog),
        ):
            print("LAICAI_BENCHMARK_FIXTURE=" + json.dumps(manifest), flush=True)
            uvicorn.Server(
                uvicorn.Config(create_app(settings), host="127.0.0.1", port=PORT, access_log=False)
            ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            "LAICAI_BENCHMARK_DIAGNOSTIC=" + json.dumps(safe_error(error, stage="main")), flush=True
        )
        print(f"Benchmark fixture failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
