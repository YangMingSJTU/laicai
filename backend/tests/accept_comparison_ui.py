"""Retained C3 TEST curves: historical preparation, real-clock reports, read-only UI.

Only this private executable controls synthetic historical clocks. No HTTP
price, approval, clock or refresh endpoint is added. Existing acceptance data
is never reseeded, overwritten or removed.
"""

import argparse
import csv
import io
import json
import os
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

import pytest
import uvicorn
from accept_comparison import (
    ROOT,
    assert_fresh,
    compact,
    financial,
    fingerprint,
    output_path,
    report_rows,
    write_json,
)
from benchmark_browser_fixture import safe_error
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    comparison_jobs,
    comparison_service,
    comparison_sources,
    kernel,
    replay,
    valuation,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.resume_gate import registry_payload
from laicai.main import create_app
from laicai.market.models import BarRevision, DataSnapshot, SnapshotBar
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.pipeline import commit_observation, prepare_batch

DATABASE = "laicai_test_comparison_ui20260922"
PORT = 8022
FLAGS = ("LAICAI_COMPARISON_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
MARKER = "synthetic:comparison-ui/historical-TEST-calendar-not-exchange-days"
CONTRACT = "comparison-ui-fixture/v1"
MODES = ("complete", "missing")
PRICES = ("85", "83", "86")
EQUITIES = ("114160", "113360", "114560")


def check_flags():
    if any(os.environ.get(name) != "1" for name in FLAGS):
        raise RuntimeError("both explicit comparison UI isolation flags are required")


def checked_engine(settings):
    check_flags()
    engine = create_database_engine(settings)
    try:
        if (engine.url.host, engine.url.port, engine.url.database) != (
            "127.0.0.1",
            15434,
            DATABASE,
        ):
            raise RuntimeError("exact loopback comparison UI database required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("configured and connected database differ")
        if database_health(engine).status != "ready":
            raise RuntimeError("isolated comparison schema is not ready")
        return engine
    except Exception:
        engine.dispose()
        raise


def historical_schedule(now):
    now = replay._aware(now).astimezone(UTC)
    last = now.replace(hour=15, minute=0, second=0, microsecond=0)
    if now < last:
        last -= timedelta(days=1)
    if now <= last + timedelta(hours=1, seconds=10):
        raise RuntimeError("wait until the synthetic close publication is actually in the past")
    created = (last - timedelta(days=3)).replace(hour=16)
    return created, tuple(last - timedelta(days=i) for i in (2, 1, 0))


def expanded_calendar(calendar, closes):
    """New explicit TEST receipt, preserving each existing session exactly."""
    sessions = {item.closes_at: item for item in calendar.sessions}
    for close in (*closes, closes[-1] + timedelta(days=1)):
        sessions.setdefault(close, kernel.Session(close - timedelta(hours=6), close))
    return replace(
        calendar,
        sessions=tuple(sessions[key] for key in sorted(sessions)),
        covers_through=(closes[-1] + timedelta(days=2)).replace(hour=23, minute=59),
    )


def publish_close(session, item, close, amount):
    """A one-day backfill snapshot is price evidence, not a strategy signal."""
    from laicai.research.pipeline import CalendarSession

    original = item.batch
    amount = Decimal(amount)
    bar = original.bars[-1].model_copy(
        update={
            "trading_date": close.date(),
            "completed_at": close,
            "received_at": close + timedelta(minutes=2),
            "open": amount,
            "close": amount,
            "high": amount + 1,
            "low": amount - 1,
            "raw_hash": replay.digest(
                {"marker": MARKER, "close": replay.encode(close), "price": str(amount)}
            ),
        }
    )
    calendar = original.calendar.model_copy(
        update={
            "covered_start": item.calendar.covers_from.date(),
            "covered_end": item.calendar.covers_through.date(),
            "sessions": tuple(
                CalendarSession(trading_date=value.closes_at.date(), close_at=value.closes_at)
                for value in item.calendar.sessions
            ),
        }
    )
    batch = original.model_copy(
        update={
            "kind": "backfill",
            "decision_date": close.date(),
            "cutoff": close + timedelta(hours=1),
            "bars": (bar,),
            "calendar": calendar,
            "source": original.source.model_copy(update={"covered_end": calendar.covered_end}),
        }
    )
    publication = commit_observation(
        session,
        prepare_batch(batch),
        run_id="comparison-ui-" + os.urandom(12).hex(),
        attempt=1,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )
    snapshot = session.get(DataSnapshot, publication.snapshot_id)
    stored = session.scalar(
        select(BarRevision).join(SnapshotBar).where(SnapshotBar.snapshot_id == snapshot.id)
    )
    return valuation.PriceReceipt(
        stored.source_id,
        snapshot.id,
        stored.id,
        snapshot.input_hash,
        kernel.Price(item.instrument_id, "CNY", stored.close, close, stored.received_at, "raw"),
        stored.received_at,
    )


def seed(settings, engine):
    import benchmark_fixtures
    import test_benchmark_valuation_postgres as prepared
    from valuation_fixtures import approve

    assert_fresh(engine, fingerprint(settings))
    now = datetime.now(UTC)
    created, closes = historical_schedule(now)
    items = []
    with pytest.MonkeyPatch.context() as patch, Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": MARKER})
        # Concurrent private seed processes must recheck freshness after the lock.
        assert_fresh(engine, fingerprint(settings))
        patch.setattr(prepared, "seed", lambda s, p: benchmark_fixtures.seed(s, p, now=created))
        for mode in MODES:
            item = prepared.prepared_pair(session, patch, mode="complete")
            if item.closes_at != closes[0]:
                raise RuntimeError("fixture original execution day differs from planned schedule")
            item.calendar = expanded_calendar(item.calendar, closes)
            item.valuation_input = replace(
                item.valuation_input,
                calendar=replace(item.valuation_input.calendar, calendar=item.calendar),
                actions=replace(
                    item.valuation_input.actions, covered_through=item.calendar.covers_through
                ),
            )
            saved = []
            for index, close in enumerate(closes):
                price = (
                    item.price if index == 0 else publish_close(session, item, close, PRICES[index])
                )
                item.clock.now = close + timedelta(hours=1, seconds=2)
                if item.clock.now > now:
                    raise RuntimeError(
                        "historical publication cannot exceed actual preparation time"
                    )
                item.valuation_input = replace(item.valuation_input, as_of=close, prices=(price,))
                approve(item, patch)
                day = {"as_of": replay.encode(close), "strategy": None, "benchmark": None}
                for side in ("strategy", "benchmark"):
                    if mode == "missing" and side == "benchmark" and index == 1:
                        # Absent record, never a fabricated zero-valued report.
                        continue
                    account_id = getattr(item, side + "_account_id")
                    result = valuation_service.refresh(session, account_id, test_scope=True)
                    if result["status"] != "complete":
                        raise RuntimeError("synthetic daily valuation was not complete")
                    valuation_audit.verify(
                        session, account_id, result["report_id"], test_scope=True
                    )
                    day[side] = result["report_id"]
                saved.append(day)
            approval = next(
                a for a in valuation_sources.TRUSTED_REGISTRY if a.category == "calendar"
            )
            row = {
                "mode": mode,
                "instrument_id": item.instrument_id,
                "strategy_account_id": item.strategy_account_id,
                "benchmark_account_id": item.benchmark_account_id,
                "pair_id": item.pair_id,
                "created_at": replay.encode(created),
                "as_of": replay.encode(closes[-1]),
                "fixture_publication_at": replay.encode(item.clock.now),
                "calendar_receipt": replay.encode(item.valuation_input.calendar),
                "calendar_approval": registry_payload(approval),
                "valuations": saved,
            }
            proof = calendar_proof(row)
            comparison_sources.validate(
                proof,
                instrument_id=item.instrument_id,
                currency="CNY",
                created_at=created,
                known_at=now,
            )
            items.append(row)
    return {
        "contract": CONTRACT,
        "marker": MARKER,
        "database": DATABASE,
        "data_mode": "fixture",
        "pid": os.getpid(),
        "prepared_at_utc": replay.encode(now),
        "items": items,
        "historical_fixture_clock": True,
        "clock_control_exposed": False,
        "worker_clock": "unmodified system UTC",
        "expected": {
            "point_count": 4,
            "prices": list(PRICES),
            "benchmark_equities": list(EQUITIES),
            "strategy_equity": "100000",
            "end_nav": "1.1456",
            "excess_return": "-0.1456",
            "missing_index": 2,
            "valuation_count": 11,
        },
        "after": compact(fingerprint(settings)),
    }


def calendar_proof(item):
    receipt = comparison_sources._receipt(item["calendar_receipt"])
    return {
        "contract": "comparison-calendar/v1",
        "identity": {
            "instrument_id": item["instrument_id"],
            "currency": "CNY",
            "timezone": "UTC",
            "data_mode": "fixture",
        },
        "receipt": item["calendar_receipt"],
        "receipt_hash": valuation_sources.input_digest(receipt),
        "approval": item["calendar_approval"],
        "created_at": item["created_at"],
        "as_of": item["as_of"],
    }


def validate_manifest(manifest):
    if any(
        manifest.get(key) != expected
        for key, expected in (
            ("contract", CONTRACT),
            ("database", DATABASE),
            ("marker", MARKER),
            ("data_mode", "fixture"),
        )
    ) or [item.get("mode") for item in manifest.get("items", [])] != list(MODES):
        raise RuntimeError("unrecognized comparison UI manifest")
    if any(not item["instrument_id"].startswith("TEST:") for item in manifest["items"]):
        raise RuntimeError("only independent TEST identities are permitted")
    if len({item["pair_id"] for item in manifest["items"]}) != len(MODES):
        raise RuntimeError("fixture pairs must be distinct")


def install_calendars(manifest):
    validate_manifest(manifest)
    providers, approvals = {}, []
    for item in manifest["items"]:
        receipt = comparison_sources._receipt(item["calendar_receipt"])
        value = valuation_sources.ValuationInput(replay._timestamp(item["as_of"]), receipt)
        providers[item["instrument_id"]] = lambda *_args, value=value: value
        approvals.append(comparison_sources._approval(item["calendar_approval"]))
    valuation_sources.TRUSTED_REGISTRY = tuple(approvals)
    valuation_sources.PROVIDERS = MappingProxyType(providers)


def assert_report(payload, mode):
    points = payload["points"]
    if len(points) != 4 or payload["status"] != (
        "complete" if mode == "complete" else "incomplete"
    ):
        raise RuntimeError("four-point complete/gap report differs from retained valuations")
    if payload["summary"]["excess_return"] != "-0.1456":
        raise RuntimeError("endpoint return must preserve the exact selected original endpoints")
    for index, point in enumerate(points):
        if mode == "missing" and index == 2:
            if point["benchmark"]["status"] != "missing" or point["benchmark"]["nav"] is not None:
                raise RuntimeError("middle missing valuation was filled or converted to zero")
        elif point["benchmark"]["equity"] != ("100000" if index == 0 else EQUITIES[index - 1]):
            raise RuntimeError("curve point differs from its immutable valuation")


def worker(settings, engine, manifest, *, repeat):
    install_calendars(manifest)
    before, old = fingerprint(settings), report_rows(engine)
    started = datetime.now(UTC)
    scan = comparison_jobs.scan(engine)
    if scan != {"checked": 0 if repeat else 2, "failed": 0}:
        raise RuntimeError("comparison scan did not discover exactly the intended pairs")
    if repeat:
        for item in manifest["items"]:
            if not comparison_jobs.dispatch(engine, item["strategy_account_id"]):
                raise RuntimeError("independent repeated dispatch failed")
    reports = report_rows(engine)
    if len(reports) != 2 or (repeat and reports != old):
        raise RuntimeError("comparison versions were duplicated or changed")
    with Session(engine) as session:
        for item in manifest["items"]:
            report = next(row for row in reports if row["pair_id"] == item["pair_id"])
            value = comparison_service.detail(
                session, item["strategy_account_id"], report["report_id"], scope="fixture"
            )
            assert_report(value, item["mode"])
            if not repeat and not started <= replay._timestamp(report["known_at"]) <= datetime.now(
                UTC
            ):
                raise RuntimeError("comparison reporting used a non-system clock")
    after = fingerprint(settings)
    if financial(before) != financial(after):
        raise RuntimeError("report worker changed financial or source history")
    return {
        "stage": "repeat" if repeat else "scan",
        "pid": os.getpid(),
        "system_clock": True,
        "started_at": replay.encode(started),
        "finished_at": replay.encode(datetime.now(UTC)),
        "scan": scan,
        "reports": reports,
        "financial_unchanged": True,
        "repeat_reports_unchanged": reports == old if repeat else None,
        "before": compact(before),
        "after": compact(after),
    }


def read_api(settings, engine, manifest):
    validate_manifest(manifest)
    if valuation_sources.PROVIDERS or valuation_sources.TRUSTED_REGISTRY:
        raise RuntimeError("API read process must have no providers or approvals")
    before, verbs, readbacks = fingerprint(settings), [], []

    def forbidden(*_args, **_kwargs):
        raise RuntimeError("fixed GET attempted a source load or refresh")

    def capture(_connection, _cursor, statement, *_args):
        verb = statement.lstrip().split()[0].upper()
        verbs.append(verb)
        if verb not in {"SELECT", "SHOW", "SET"}:
            raise RuntimeError("read-only comparison/export wrote to the database")

    with pytest.MonkeyPatch.context() as patch, TestClient(create_app(settings)) as client:
        for module, name in (
            (comparison_service, "refresh"),
            (comparison_sources, "load"),
            (valuation_service, "refresh"),
            (valuation_sources, "load"),
        ):
            patch.setattr(module, name, forbidden)
        event.listen(client.app.state.engine, "before_cursor_execute", capture)
        try:
            for item in manifest["items"]:
                base = (
                    f"/api/v1/simulations/accounts/{item['strategy_account_id']}/comparison-reports"
                )
                history = client.get(base, params={"scope": "fixture"})
                if history.status_code != 200:
                    raise RuntimeError("comparison history failed")
                body = history.json()
                if len(body["items"]) != 1 or body["current_report_id"] != body["latest_report_id"]:
                    raise RuntimeError("API current selection differs from stored report")
                identifier = body["current_report_id"]
                path = base + "/" + identifier
                full = client.get(path, params={"scope": "fixture"}).json()
                assert_report(full, item["mode"])
                for selected in (
                    {},
                    {"start_at": full["points"][1]["as_of"], "end_at": full["end_at"]},
                ):
                    query = {"scope": "fixture", **selected}
                    fixed = client.get(path, params=query)
                    exported = client.get(path + "/export", params={**query, "format": "json"})
                    csv_response = client.get(path + "/export", params={**query, "format": "csv"})
                    if any(
                        response.status_code != 200 for response in (fixed, exported, csv_response)
                    ):
                        raise RuntimeError("exact-range detail/export failed")
                    value = fixed.json()
                    for field in (
                        "report_id",
                        "pair_id",
                        "start_at",
                        "end_at",
                        "summary",
                        "points",
                    ):
                        if exported.json()[field] != value[field]:
                            raise RuntimeError("JSON export differs from selected fixed report")
                    rows = list(
                        csv.DictReader(io.StringIO(csv_response.content.decode("utf-8-sig")))
                    )
                    if len(rows) != len(value["points"]):
                        raise RuntimeError("CSV changed the number of fixed points")
                    for row, point in zip(rows, value["points"], strict=True):
                        if row["point_as_of"] != point["as_of"] or row["point_benchmark_nav"] != (
                            point["benchmark"]["nav"] or ""
                        ):
                            raise RuntimeError("CSV changed point times or missing NAV")
                if client.get(path + "/export").status_code != 403:
                    raise RuntimeError("default real scope is not closed")
                account_path = f"/api/v1/simulations/accounts/{item['strategy_account_id']}"
                account = client.get(account_path, params={"scope": "fixture"})
                if account.status_code != 200:
                    raise RuntimeError("strategy account detail failed")
                readbacks.append(
                    {
                        "mode": item["mode"],
                        "report_id": identifier,
                        "payload": full,
                        "strategy_name": account.json()["name"],
                    }
                )
        finally:
            event.remove(client.app.state.engine, "before_cursor_execute", capture)
    after = fingerprint(settings)
    if before != after:
        raise RuntimeError("provider-free API or export modified database rows/schema")
    return {
        "stage": "read",
        "pid": os.getpid(),
        "provider_free": True,
        "readbacks": readbacks,
        "sql_verbs": sorted(set(verbs)),
        "sql_statement_count": len(verbs),
        "rows_and_schema_unchanged": True,
        "before": compact(before),
        "after": compact(after),
    }


def guard_sql(_connection, _cursor, statement, *_args):
    normalized = " ".join(statement.strip().split()).upper()
    if ";" in normalized.rstrip(";"):
        raise RuntimeError("comparison UI multiple SQL statements refused")
    verb = normalized.split()[0] if normalized else ""
    if verb not in {"SELECT", "SHOW"} and normalized not in {
        "SET TRANSACTION READ ONLY",
        "SET TRANSACTION READ ONLY;",
    }:
        raise RuntimeError("comparison UI SQL mutation refused")


def read_only_app(settings):
    if valuation_sources.PROVIDERS or valuation_sources.TRUSTED_REGISTRY:
        raise RuntimeError("read-only UI cannot install providers or approvals")
    application = create_app(settings)
    original_lifespan = application.router.lifespan_context

    def forbidden(*_args, **_kwargs):
        raise RuntimeError("read-only comparison UI cannot load providers or refresh reports")

    @asynccontextmanager
    async def lifespan(app):
        with pytest.MonkeyPatch.context() as patch:
            for module, name in (
                (comparison_service, "refresh"),
                (comparison_sources, "load"),
                (valuation_service, "refresh"),
                (valuation_sources, "load"),
            ):
                patch.setattr(module, name, forbidden)
            async with original_lifespan(app):
                engine = app.state.engine
                if engine is not None:
                    event.listen(engine, "before_cursor_execute", guard_sql)
                try:
                    yield
                finally:
                    if engine is not None:
                        event.remove(engine, "before_cursor_execute", guard_sql)

    application.router.lifespan_context = lifespan

    @application.middleware("http")
    async def methods(request, call_next):
        if request.method not in {"GET", "HEAD"}:
            return JSONResponse(
                {"detail": {"code": "ACCEPTANCE_READ_ONLY"}},
                status_code=405,
                headers={"Allow": "GET, HEAD", "Cache-Control": "no-store"},
            )
        return await call_next(request)

    return application


def read_only_safety(settings, engine, manifest):
    validate_manifest(manifest)
    before = fingerprint(settings)
    responses = []
    application = read_only_app(settings)

    # This probe is only on this in-process test app, never the served application.
    @application.get("/__private_guard_probe")
    def induced_write():
        with application.state.engine.begin() as connection:
            connection.execute(text("UPDATE comparison_jobs SET status = status WHERE false"))
        return {"unexpected_write_allowed": True}

    with TestClient(application, raise_server_exceptions=False) as client:
        dml_status = client.get("/__private_guard_probe").status_code
        if dml_status != 500:
            raise RuntimeError("SQL guard did not refuse a GET-induced mutation")
        if client.get("/api/v1/ready").status_code != 200:
            raise RuntimeError("read-only API health failed")
        for item in manifest["items"]:
            base = f"/api/v1/simulations/accounts/{item['strategy_account_id']}"
            for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
                response = client.request(
                    method, base + "/state?scope=fixture", json={"state": "stopped"}
                )
                if response.status_code != 405:
                    raise RuntimeError("non-read HTTP method was not refused")
                responses.append({"method": method, "status": response.status_code})
            history = client.get(base + "/comparison-reports?scope=fixture")
            if history.status_code != 200:
                raise RuntimeError("read-only account/report locks failed")
            identifier = history.json()["current_report_id"]
            exported = client.get(
                base + f"/comparison-reports/{identifier}/export?scope=fixture&format=json"
            )
            if exported.status_code != 200:
                raise RuntimeError("read-only fixed export failed")
    after = fingerprint(settings)
    if before != after:
        raise RuntimeError("read-only method guard test changed retained data")
    return {
        "stage": "safety",
        "get_induced_dml_rejected": dml_status == 500,
        "pid": os.getpid(),
        "responses": responses,
        "rows_and_schema_unchanged": True,
        "before": compact(before),
        "after": compact(after),
    }


def serve(settings, engine, manifest):
    validate_manifest(manifest)
    directory = ROOT / "frontend" / "dist"
    if not (directory / "index.html").is_file():
        raise RuntimeError("build static assets before explicitly starting the UI API")
    if valuation_sources.PROVIDERS or valuation_sources.TRUSTED_REGISTRY:
        raise RuntimeError("UI API cannot start with providers installed")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", PORT))
        listener.listen(128)
        listener.setblocking(False)
        print(
            "LAICAI_COMPARISON_UI_READY="
            + json.dumps(
                {
                    "port": PORT,
                    "pid": os.getpid(),
                    "marker": MARKER,
                    "items": manifest["items"],
                    "reports": report_rows(engine),
                    "provider_free": True,
                }
            ),
            flush=True,
        )
        uvicorn.Server(
            uvicorn.Config(
                read_only_app(settings.model_copy(update={"static_dir": directory})),
                host="127.0.0.1",
                port=PORT,
                access_log=False,
            )
        ).run(sockets=[listener])


def run(args):
    check_flags()
    destination = output_path(args.output)
    settings = Settings()
    engine = checked_engine(settings)
    try:
        if args.stage == "all":
            if destination.exists():
                raise RuntimeError("a new artifact directory is required")
            assert_fresh(engine, fingerprint(settings))
            historical_schedule(datetime.now(UTC))
            destination.mkdir(parents=True)
            results = {}
            for stage in ("seed", "scan", "repeat", "read"):
                completed = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "--stage",
                        stage,
                        "--output",
                        str(destination),
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=90,
                    check=False,
                )
                if completed.returncode:
                    raise RuntimeError("comparison UI acceptance stage failed: " + stage)
                results[stage] = json.loads(
                    (destination / (stage + ".json")).read_text(encoding="utf-8")
                )
            if len({row["pid"] for row in results.values()}) != 4:
                raise RuntimeError("acceptance stages were not independent processes")
            result = {
                "contract": "comparison-ui-acceptance/v1",
                "database": DATABASE,
                "marker": MARKER,
                "passed": True,
                "orchestrator_pid": os.getpid(),
                "child_pids": {name: row["pid"] for name, row in results.items()},
                "final": results["read"]["after"],
                "api_started": False,
            }
            browser = {
                "contract": CONTRACT,
                "database": DATABASE,
                "marker": MARKER,
                "data_mode": "fixture",
                "api_origin": f"http://127.0.0.1:{PORT}",
                "system_clock": True,
                "prepared_at_utc": results["seed"]["prepared_at_utc"],
                "historical_fixture_clock": True,
                "clock_control_exposed": False,
                "provider_free": True,
                "expected": results["seed"]["expected"],
                "items": [
                    {
                        **item,
                        **next(
                            row
                            for row in results["read"]["readbacks"]
                            if row["mode"] == item["mode"]
                        ),
                        "strategy_account_name": next(
                            row["strategy_name"]
                            for row in results["read"]["readbacks"]
                            if row["mode"] == item["mode"]
                        ),
                        "current_report_id": next(
                            row["report_id"]
                            for row in results["read"]["readbacks"]
                            if row["mode"] == item["mode"]
                        ),
                    }
                    for item in results["seed"]["items"]
                ],
            }
            write_json(destination / "ui.json", browser)
            write_json(destination / "acceptance.json", result)
            return result
        if not destination.is_dir():
            raise RuntimeError("orchestrator must first create a new artifact directory")
        if args.stage != "serve" and any(
            (destination / (args.stage + suffix)).exists() for suffix in (".json", "-failure.json")
        ):
            raise RuntimeError("stage evidence exists; no mutation or blind retry is permitted")
        if args.stage == "seed":
            result = seed(settings, engine)
        else:
            manifest = json.loads((destination / "seed.json").read_text(encoding="utf-8"))
            if args.stage == "serve":
                serve(settings, engine, manifest)
                return {"stage": "serve", "stopped": True}
            result = (
                read_only_safety(settings, engine, manifest)
                if args.stage == "safety"
                else (
                    worker(settings, engine, manifest, repeat=args.stage == "repeat")
                    if args.stage in ("scan", "repeat")
                    else read_api(settings, engine, manifest)
                )
            )
        write_json(destination / (args.stage + ".json"), result)
        return {"stage": args.stage, "pid": os.getpid(), "passed": True}
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stage",
        choices=("all", "seed", "scan", "repeat", "read", "safety", "serve"),
        default="all",
    )
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        result = run(args)
    except Exception as error:
        diagnostic = safe_error(error, stage=args.stage)
        try:
            destination = output_path(args.output)
            if destination.is_dir():
                write_json(destination / (args.stage + "-failure.json"), diagnostic)
        except Exception:
            pass
        print(json.dumps(diagnostic))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
