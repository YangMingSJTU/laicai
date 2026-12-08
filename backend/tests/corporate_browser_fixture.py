"""Explicit TEST-only real corporate-action browser acceptance on port 8020.

Only creation/submission/confirmation fixtures use a historical clock. Two
independent spawned worker helpers dispatch with system UTC and persist results.
The HTTP app has no clock, approval, evidence, or dispatch controls.
"""

import argparse
import multiprocessing
import os
import socket
import sys
from copy import deepcopy
from dataclasses import fields, is_dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

import corporate_fixtures
import pytest
import test_execution_accounts_postgres as account_fixtures
import uvicorn
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.execution import (
    account_views,
    accounts,
    corporate_jobs,
    corporate_service,
    corporate_sources,
    corporate_views,
    readiness,
)
from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.models import Instrument
from laicai.market.schemas import Capability, InstrumentSummary
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.strategies import service as strategies

DATABASE = "laicai_test_actions_accepted_final20260921"
PORT = 8020
ISOLATION_FLAGS = ("LAICAI_CORPORATE_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
MARKER = "synthetic:corporate-browser-acceptance/no-external-data"
MODES = ("paid", "unpaid", "fractional", "missing")


def checked_engine(settings):
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit corporate acceptance isolation flags are required")
    engine = create_database_engine(settings)
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the exact dedicated corporate acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database differs from isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate isolated corporate database before acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def _providers(supplied):
    return MappingProxyType(
        {instrument: (lambda *_args, value=value: value) for instrument, value in supplied.items()}
    )


def _portable(value):
    """Drop the local historical datetime subclass before Windows spawn pickling."""
    if isinstance(value, datetime):
        return datetime.fromisoformat(value.isoformat())
    if is_dataclass(value) and not isinstance(value, type):
        return replace(
            value, **{field.name: _portable(getattr(value, field.name)) for field in fields(value)}
        )
    if isinstance(value, tuple):
        return tuple(_portable(item) for item in value)
    if isinstance(value, dict):
        return {key: _portable(item) for key, item in value.items()}
    return value


def _dispatch_worker(connection, identifiers, supplied, registry, final_approvals):
    """Fresh spawned interpreter, TEST source policy only; no patched clocks."""
    engine = None
    try:
        started = datetime.now(UTC)
        for clock in (accounts.utc_now, corporate_service.utc_now, corporate_jobs.utc_now):
            before = datetime.now(UTC)
            sampled = clock()
            if not before <= sampled <= datetime.now(UTC):
                raise RuntimeError("independent worker is not using system UTC")
        engine = checked_engine(Settings())
        with (
            patch.object(corporate_sources, "PROVIDERS", _providers(supplied)),
            patch.object(corporate_sources, "TRUSTED_REGISTRY", registry),
            patch.object(corporate_sources, "FINALIZATION_APPROVALS", final_approvals),
        ):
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
                "outcomes": outcomes,
            }
        )
    except Exception as error:
        # No credential-bearing exception text is sent to browser artifacts.
        connection.send({"error_type": type(error).__name__})
    finally:
        if engine is not None:
            engine.dispose()
        connection.close()


def run_worker(identifiers, supplied, registry, final_approvals):
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    process = context.Process(
        target=_dispatch_worker,
        args=(
            writer,
            identifiers,
            _portable(supplied),
            _portable(registry),
            _portable(final_approvals),
        ),
        daemon=True,
    )
    try:
        process.start()
        writer.close()
        if not reader.poll(50):
            raise RuntimeError("isolated corporate worker timed out")
        result = reader.recv()
        process.join(5)
        if process.exitcode != 0 or "error_type" in result:
            raise RuntimeError("isolated corporate worker failed")
        if not all(result["outcomes"].values()):
            raise RuntimeError("isolated corporate worker did not finish dispatch")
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
        key: detail[key]
        for key in (
            "revision",
            "state_hash",
            "cash",
            "available_cash",
            "frozen_cash",
            "fees",
            "positions",
            "orders",
            "events",
        )
    }


def seed(settings):
    engine = checked_engine(settings)
    prepared = datetime.now(UTC)
    historical = prepared - timedelta(days=5)
    labels = {
        "paid": "分红到账与拆股",
        "unpaid": "分红待支付",
        "fractional": "碎股阻断",
        "missing": "缺少行动依据",
    }
    items, identities, approvals, final_approvals = {}, [], [], []
    templates = strategies.templates

    class HistoricalDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return historical.replace(tzinfo=None) if tz is None else historical.astimezone(tz)

    try:
        with (
            Session(engine) as session,
            session.begin(),
            pytest.MonkeyPatch.context() as seed_patch,
        ):
            seed_patch.setattr(account_fixtures, "datetime", HistoricalDateTime)
            seed_patch.setattr(strategies, "datetime", HistoricalDateTime)
            known_cases = ()
            for mode, label in labels.items():
                configured = deepcopy(templates())
                configured[0]["default_config"]["name"] = label + " · 合成公司行动验收"
                seed_patch.setattr(strategies, "templates", lambda values=configured: values)
                item = corporate_fixtures.seed(
                    session, seed_patch, paid=mode != "unpaid", split=mode in ("paid", "fractional")
                )
                revision = accounts.read_account(session, item.account_id, test_scope=True)[
                    "revision"
                ]
                accounts.set_state(
                    session,
                    item.account_id,
                    state="paused",
                    expected_revision=revision,
                    key=account_fixtures.key(),
                    test_scope=True,
                )
                if mode == "fractional":
                    item.actions = (replace(item.actions[-1], ratio=Decimal("0.003")),)
                # Explicit fixture policy renewal at system-prepared time. This is
                # not a provider automatically approving its own production data.
                item.clock.now = prepared
                corporate_fixtures.install(item, seed_patch, paid=mode != "unpaid")
                if mode != "missing":
                    approvals.extend(item.corporate_registry.approvals)
                    final_approvals.extend(item.corporate_final_approvals)
                    known_cases = item.corporate_registry.known_cases
                items[mode] = item
                row = session.get(Instrument, item.instrument_id)
                identity = InstrumentSummary(
                    id=row.id,
                    symbol=row.symbol,
                    venue="TEST",
                    name=label + " ETF（合成数据）",
                    asset_type="etf",
                    currency="CNY",
                    timezone="UTC",
                    verification_status="fixture",
                    capabilities={
                        name: Capability(
                            status="disabled",
                            reason_code="SYNTHETIC_CORPORATE_ACCEPTANCE",
                            reason="隔离合成公司行动验收，不是真实行情、分红或投资收益。",
                        )
                        for name in (
                            "daily_bars",
                            "research",
                            "profile",
                            "distributions",
                            "simulation",
                        )
                    },
                )
                row.name, row.capabilities = (
                    identity.name,
                    identity.model_dump(mode="json")["capabilities"],
                )
                identities.append(identity)
        # Every account/service/job/strategy clock patch has ended here.
        supplied = {
            item.instrument_id: item.corporate_input
            for mode, item in items.items()
            if mode != "missing"
        }
        registry = readiness.TrustedRegistry(tuple(approvals), known_cases)
        final_approvals = tuple(final_approvals)
        identifiers = tuple(item.account_id for item in items.values())
        first_worker = run_worker(identifiers, supplied, registry, final_approvals)
        with Session(engine) as session:
            first = {
                mode: _financial(account_views.detail(session, item.account_id, scope="fixture"))
                for mode, item in items.items()
            }
        second_worker = run_worker(identifiers, supplied, registry, final_approvals)
        with Session(engine) as session:
            details = {
                mode: account_views.detail(session, item.account_id, scope="fixture")
                for mode, item in items.items()
            }
            reports = {
                mode: corporate_views.detail(session, item.account_id, scope="fixture")
                for mode, item in items.items()
            }
            for mode in MODES:
                if first[mode] != _financial(details[mode]):
                    raise RuntimeError("repeat corporate dispatch changed financial facts")
            paid, unpaid, fractional, missing = (reports[mode] for mode in MODES)
            if (
                details["paid"]["cash"] != "80160"
                or details["paid"]["fees"] != "20"
                or details["paid"]["positions"][0]["quantity"] != "400"
                or details["paid"]["positions"][0]["cost"] != "20020"
                or paid["totals"]["gross_dividend_accrued"] != "200"
                or paid["totals"]["dividend_tax_paid"] != "20"
                or paid["totals"]["net_dividend_paid"] != "180"
                or paid["totals"]["receivables"] != "0"
                or paid["totals"]["payables"] != "0"
                or unpaid["totals"]["receivables"] != "200"
                or unpaid["totals"]["payables"] != "20"
                or unpaid["totals"]["net_dividend_paid"] != "0"
                or details["unpaid"]["cash"] != "79980"
                or fractional["job"]["reason_code"] != "ACTION_FRACTIONAL_UNSUPPORTED"
                or details["fractional"]["positions"][0]["quantity"] != "200"
                or missing["items"]
                or missing["coverage"]["status"] != "blocked"
                or missing["job"]["reason_code"] != "CORPORATE_EVIDENCE_MISSING"
            ):
                raise RuntimeError("corporate fixture financial expectations differ")
            visible = account_views.list_accounts(
                session, scope="fixture", include_archived=False, limit=50
            )
            if not set(identifiers) <= {item["id"] for item in visible["items"]}:
                raise RuntimeError("acceptance accounts are not in the first bounded list")
        manifest = {
            "data_mode": "fixture",
            "marker": MARKER,
            "system_clock": True,
            "historical_fixture_clock": True,
            "clock_control_exposed": False,
            "prepared_at_utc": prepared.isoformat(),
            "fixture_created_at_utc": historical.isoformat(),
            "fixture_clock_note": (
                "TEST-only historical seed; HTTP and independent corporate dispatch use system UTC"
            ),
            "provider_policy": (
                "Explicit TEST-only static fixture approvals; "
                "no external source or HTTP approval controls"
            ),
            "instrument_ids": [identity.id for identity in identities],
            "workers": [first_worker, second_worker],
            "repeat_dispatch_unchanged": True,
        }
        for mode in MODES:
            manifest[mode + "_account_id"] = items[mode].account_id
            manifest[mode + "_account_name"] = details[mode]["name"]
            manifest[mode + "_financial"] = {
                key: value
                for key, value in _financial(details[mode]).items()
                if key not in ("orders", "events")
            }
        return identities, manifest, supplied, registry, final_approvals
    finally:
        engine.dispose()


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[PORT], default=PORT)
    args = parser.parse_args()
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit corporate acceptance isolation flags are required")
    directory = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (directory / "index.html").is_file():
        raise RuntimeError("build frontend before static corporate acceptance")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        settings = Settings(static_dir=directory)
        identities, manifest, supplied, registry, finals = seed(settings)
        original = catalog.configured_instruments

        def fixture_catalog():
            return [*identities, *original()]

        with (
            patch.object(catalog, "configured_instruments", fixture_catalog),
            patch.object(routes, "configured_instruments", fixture_catalog),
            patch.object(corporate_sources, "PROVIDERS", _providers(supplied)),
            patch.object(corporate_sources, "TRUSTED_REGISTRY", registry),
            patch.object(corporate_sources, "FINALIZATION_APPROVALS", finals),
        ):
            print("LAICAI_CORPORATE_FIXTURE=" + json.dumps(manifest), flush=True)
            uvicorn.Server(
                uvicorn.Config(create_app(settings), host="127.0.0.1", port=PORT, access_log=False)
            ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Corporate fixture failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
