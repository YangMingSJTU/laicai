"""Explicit, retained TEST history plus fresh-process/system-clock report acceptance.

This is a private acceptance executable, not an HTTP fixture endpoint. Only seed
uses a historical clock. Each worker and the API run in a new Python process.
The provider receives a previously captured, independently approved calendar;
it neither approves itself nor supplies prices or modifies account history.
"""

import argparse
import json
import os
import subprocess
import sys
import traceback
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from types import MappingProxyType

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    comparison_jobs,
    comparison_service,
    comparison_sources,
    replay,
    valuation_service,
    valuation_sources,
)
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.resume_gate import registry_payload
from laicai.main import create_app
from laicai.market.catalog import candidate_instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

DATABASE = "laicai_test_comparison_acceptance20260921"
FLAGS = ("LAICAI_COMPARISON_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
MARKER = "synthetic:comparison-acceptance/historical-TEST-only"
ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_ROOT = ROOT / "frontend" / "artifacts"
MODES = ("complete", "missing")


def check_flags():
    if any(os.environ.get(name) != "1" for name in FLAGS):
        raise RuntimeError("both explicit comparison acceptance isolation flags are required")


def checked_engine(settings):
    check_flags()
    engine = create_database_engine(settings)
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the exact dedicated comparison acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database differs from configured database")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate isolated comparison database before acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def fingerprint(settings):
    # Separate read-only connection: never reuse the API's account-locking session.
    from scripts.verify_restore import fingerprint as read_fingerprint

    with psycopg.connect(settings.psycopg_conninfo()) as connection:
        return read_fingerprint(connection)


def assert_empty(snapshot, *, bootstrap_validated=False):
    allowed = {"schema", "alembic_version"}
    if bootstrap_validated:
        allowed.update({"instruments", "platform_metadata"})
    nonempty = [name for name, value in snapshot.items() if name not in allowed and value["count"]]
    if nonempty:
        raise RuntimeError(
            "acceptance seed requires an empty migrated database; retained data refused"
        )


def validate_bootstrap(instruments, metadata):
    if instruments != [candidate_instrument().model_dump(mode="json")] or metadata != [
        {"key": "queue_schema_version", "value": version("procrastinate")}
    ]:
        raise RuntimeError("only exact immutable migration bootstrap rows may preexist")


def assert_fresh(engine, snapshot):
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION READ ONLY"))
        instruments = list(connection.scalars(text("SELECT to_jsonb(i) FROM instruments i")))
        metadata = list(connection.scalars(text("SELECT to_jsonb(m) FROM platform_metadata m")))
    validate_bootstrap(instruments, metadata)
    assert_empty(snapshot, bootstrap_validated=True)


def financial(snapshot):
    return {
        name: value
        for name, value in snapshot.items()
        if name not in {"schema", "account_comparisons", "comparison_jobs"}
    }


def compact(snapshot):
    return {
        "all_fingerprint": replay.digest(snapshot),
        "financial_fingerprint": replay.digest(financial(snapshot)),
        "schema_fingerprint": snapshot["schema"]["sha256"],
        "table_count": len(snapshot) - 1,
        "counts": {
            name: snapshot[name]["count"]
            for name in (
                "simulation_accounts",
                "simulation_facts",
                "simulation_commands",
                "simulation_benchmark_pairs",
                "account_valuations",
                "account_comparisons",
                "comparison_jobs",
            )
        },
    }


def seed(settings, engine):
    import benchmark_fixtures
    import test_benchmark_valuation_postgres as prepared

    before = fingerprint(settings)
    assert_fresh(engine, before)
    now = datetime.now(UTC)
    created = (now - timedelta(days=1)).replace(hour=16, minute=0, second=0, microsecond=0)
    # The real comparison clock must already know the fixture's published close.
    if created + timedelta(days=1, seconds=10) >= now:
        raise RuntimeError("run this historical acceptance after 16:00:10 UTC")
    items = []
    with pytest.MonkeyPatch.context() as patch, Session(engine) as session, session.begin():
        patch.setattr(
            prepared,
            "seed",
            lambda session, monkeypatch: benchmark_fixtures.seed(session, monkeypatch, now=created),
        )
        for mode in MODES:
            item = prepared.prepared_pair(session, patch, mode=mode)
            if item.clock.now > now:
                raise RuntimeError("historical fixture contains future publication")
            results = {}
            for side in ("strategy", "benchmark"):
                identifier = getattr(item, side + "_account_id")
                results[side] = valuation_service.refresh(session, identifier, test_scope=True)
                expected = "incomplete" if mode == "missing" and side == "benchmark" else "complete"
                if results[side]["status"] != expected:
                    raise RuntimeError("historical fixture valuation did not match acceptance case")
            approval = next(
                a for a in valuation_sources.TRUSTED_REGISTRY if a.category == "calendar"
            )
            row = {
                "mode": mode,
                "instrument_id": item.instrument_id,
                "strategy_account_id": item.strategy_account_id,
                "benchmark_account_id": item.benchmark_account_id,
                "pair_id": item.result["pair_id"],
                "created_at": replay.encode(created),
                "as_of": replay.encode(item.valuation_input.as_of),
                "fixture_publication_at": replay.encode(item.clock.now),
                "calendar_receipt": replay.encode(item.valuation_input.calendar),
                "calendar_approval": registry_payload(approval),
                "valuations": results,
            }
            proof = {
                "contract": "comparison-calendar/v1",
                "identity": {
                    "instrument_id": item.instrument_id,
                    "currency": "CNY",
                    "timezone": "UTC",
                    "data_mode": "fixture",
                },
                "receipt": row["calendar_receipt"],
                "receipt_hash": valuation_sources.input_digest(item.valuation_input.calendar),
                "approval": row["calendar_approval"],
                "created_at": row["created_at"],
                "as_of": row["as_of"],
            }
            comparison_sources.validate(
                proof,
                instrument_id=item.instrument_id,
                currency="CNY",
                created_at=created,
                known_at=now,
            )
            items.append(row)
    return {
        "contract": "comparison-acceptance-fixture/v1",
        "marker": MARKER,
        "database": DATABASE,
        "data_mode": "fixture",
        "pid": os.getpid(),
        "prepared_at_utc": replay.encode(now),
        "seed_clock": "historical fixture only",
        "worker_clock": "unmodified system UTC",
        "items": items,
        "after": compact(fingerprint(settings)),
    }


def install_calendars(manifest):
    if (
        manifest.get("contract") != "comparison-acceptance-fixture/v1"
        or manifest.get("database") != DATABASE
        or manifest.get("marker") != MARKER
    ):
        raise RuntimeError("unrecognized acceptance fixture manifest")
    providers, approvals = {}, []
    for item in manifest["items"]:
        if not item["instrument_id"].startswith("TEST:"):
            raise RuntimeError("only isolated TEST identities are permitted")
        receipt = comparison_sources._receipt(item["calendar_receipt"])
        approval = comparison_sources._approval(item["calendar_approval"])
        supplied = valuation_sources.ValuationInput(replay._timestamp(item["as_of"]), receipt)
        providers[item["instrument_id"]] = lambda *_args, value=supplied: value
        approvals.append(approval)
    # Explicit immutable approval registration occurs before any provider is invoked.
    valuation_sources.TRUSTED_REGISTRY = tuple(approvals)
    valuation_sources.PROVIDERS = MappingProxyType(providers)


def report_rows(engine):
    with Session(engine) as session:
        return [
            {
                "report_id": row.id,
                "pair_id": row.pair_id,
                "sequence": row.sequence,
                "status": row.status,
                "payload_hash": row.payload_hash,
                "input_hash": row.input_hash,
                "manifest_hash": row.manifest_hash,
                "watermarks": {
                    "strategy": row.strategy_watermark,
                    "benchmark": row.benchmark_watermark,
                },
                "known_at": replay.encode(row.known_at),
                "published_at": replay.encode(row.recorded_at),
                "summary": row.payload["summary"],
            }
            for row in session.scalars(
                select(SimulationComparisonReport).order_by(SimulationComparisonReport.sequence)
            )
        ]


def worker(settings, engine, manifest, *, repeat):
    install_calendars(manifest)
    before = fingerprint(settings)
    old_reports = report_rows(engine)
    started = datetime.now(UTC)
    scan = comparison_jobs.scan(engine)
    expected = {"checked": 0 if repeat else len(manifest["items"]), "failed": 0}
    if scan != expected:
        raise RuntimeError("production comparison scan did not match expected work")
    dispatched = []
    if repeat:
        for item in manifest["items"]:
            if not comparison_jobs.dispatch(engine, item["strategy_account_id"]):
                raise RuntimeError("second-process explicit dispatch failed")
            dispatched.append(item["pair_id"])
    reports = report_rows(engine)
    if len(reports) != len(manifest["items"]) or (repeat and reports != old_reports):
        raise RuntimeError("fixed input should create exactly one immutable report per pair")
    for item in manifest["items"]:
        report = next(row for row in reports if row["pair_id"] == item["pair_id"])
        if report["status"] != ("complete" if item["mode"] == "complete" else "incomplete"):
            raise RuntimeError("persisted comparison status mismatched fixture")
        if not repeat and not started <= replay._timestamp(report["known_at"]) <= datetime.now(UTC):
            raise RuntimeError("comparison did not use the actual system clock")
    after = fingerprint(settings)
    if financial(before) != financial(after):
        raise RuntimeError("comparison worker changed financial or source data")
    if repeat and before["account_comparisons"] != after["account_comparisons"]:
        raise RuntimeError("idempotent dispatch altered immutable reports")
    return {
        "stage": "repeat-dispatch" if repeat else "first-scan",
        "pid": os.getpid(),
        "clock": "unmodified system UTC",
        "started_at": replay.encode(started),
        "finished_at": replay.encode(datetime.now(UTC)),
        "scan": scan,
        "dispatched_pairs": dispatched,
        "reports": reports,
        "financial_unchanged": True,
        "before": compact(before),
        "after": compact(after),
    }


def read_api(settings, engine, manifest):
    before = fingerprint(settings)
    statements, readbacks = [], []
    if valuation_sources.PROVIDERS or valuation_sources.TRUSTED_REGISTRY:
        raise RuntimeError("read-only API process must start with no configured providers")

    def forbidden(*_args, **_kwargs):
        raise RuntimeError("GET must not contact providers or refresh a report")

    def capture(_connection, _cursor, statement, *_args):
        token = statement.lstrip().split()[0].upper()
        statements.append(token)
        if token not in {"SELECT", "SHOW", "SET"}:
            raise RuntimeError("read-only acceptance observed a SQL write")

    with pytest.MonkeyPatch.context() as patch, TestClient(create_app(settings)) as client:
        patch.setattr(comparison_service, "refresh", forbidden)
        patch.setattr(comparison_sources, "load", forbidden)
        patch.setattr(valuation_service, "refresh", forbidden)
        event.listen(client.app.state.engine, "before_cursor_execute", capture)
        try:
            for item in manifest["items"]:
                base = (
                    f"/api/v1/simulations/accounts/{item['strategy_account_id']}/comparison-reports"
                )
                history = client.get(base, params={"scope": "fixture"})
                if history.status_code != 200 or history.headers.get("cache-control") != "no-store":
                    raise RuntimeError("fixture comparison history API failed")
                body = history.json()
                if len(body["items"]) != 1 or body["current_report_id"] != body["latest_report_id"]:
                    raise RuntimeError("API did not return the single persisted report")
                identifier = body["latest_report_id"]
                full = client.get(base + "/" + identifier, params={"scope": "fixture"})
                if full.status_code != 200 or full.json() != body["items"][0]:
                    raise RuntimeError("report detail differs from fixed history bytes")
                value = full.json()
                selected = client.get(
                    base + "/" + identifier,
                    params={"scope": "fixture", "start_at": item["as_of"], "end_at": item["as_of"]},
                )
                if selected.status_code != 200 or len(selected.json()["points"]) != 1:
                    raise RuntimeError("exact fixed-point range request failed")
                invalid = client.get(
                    base + "/" + identifier,
                    params={
                        "scope": "fixture",
                        "start_at": replay.encode(
                            replay._timestamp(item["created_at"]) + timedelta(seconds=1)
                        ),
                    },
                )
                if (
                    invalid.status_code != 422
                    or client.get(base, params={"scope": "real"}).status_code != 403
                ):
                    raise RuntimeError("range or fixture/real isolation boundary failed")
                summary = value["summary"]
                if item["mode"] == "complete":
                    if not (
                        summary["benchmark"]["end_equity"] == "114160"
                        and summary["benchmark"]["end_nav"] == "1.1416"
                        and summary["excess_return"] == "-0.1416"
                    ):
                        raise RuntimeError(
                            "complete financial summary mismatched immutable valuation"
                        )
                elif (
                    summary["benchmark"]["end_nav"] is not None
                    or summary["excess_return"] is not None
                ):
                    raise RuntimeError("missing price became a return or a zero")
                readbacks.append(
                    {
                        "mode": item["mode"],
                        "history": body,
                        "range": selected.json(),
                        "range_invalid_status": invalid.status_code,
                    }
                )
        finally:
            event.remove(client.app.state.engine, "before_cursor_execute", capture)
    after = fingerprint(settings)
    if before != after:
        raise RuntimeError("HTTP GET changed database rows or schema")
    return {
        "stage": "api-readback",
        "pid": os.getpid(),
        "clock": "unmodified system UTC",
        "readbacks": readbacks,
        "sql_statement_count": len(statements),
        "sql_verbs": sorted(set(statements)),
        "rows_and_schema_unchanged": True,
        "before": compact(before),
        "after": compact(after),
    }


def output_path(value):
    path = Path(value).resolve()
    if not path.is_relative_to(ARTIFACT_ROOT.resolve()) or path == ARTIFACT_ROOT.resolve():
        raise RuntimeError("acceptance artifacts must be under frontend/artifacts")
    return path


def write_json(path, value):
    if path.exists():
        raise RuntimeError("refusing to overwrite an existing acceptance artifact")
    path.write_text(
        json.dumps(replay.encode(value), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def run(args):
    check_flags()
    destination = output_path(args.output)
    settings = Settings()
    engine = checked_engine(settings)
    try:
        if args.stage == "all":
            if destination.exists():
                raise RuntimeError(
                    "choose a new artifact directory; no acceptance rerun over existing data"
                )
            assert_fresh(engine, fingerprint(settings))
            destination.mkdir(parents=True)
            outputs = {}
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
                if completed.returncode != 0:
                    # Child error reports contain only types/stage/codes, not SQL/credentials.
                    raise RuntimeError("acceptance child failed: " + stage)
                outputs[stage] = json.loads(
                    (destination / (stage + ".json")).read_text(encoding="utf-8")
                )
            pids = {value["pid"] for value in outputs.values()}
            if len(pids) != 4 or os.getpid() in pids:
                raise RuntimeError("acceptance stages did not run in independent processes")
            result = {
                "contract": "comparison-acceptance/v1",
                "marker": MARKER,
                "database": DATABASE,
                "orchestrator_pid": os.getpid(),
                "child_pids": {stage: value["pid"] for stage, value in outputs.items()},
                "passed": True,
                "artifacts": [stage + ".json" for stage in outputs],
                "final": outputs["read"]["after"],
                "limitations": (
                    "Historical synthetic TEST history; real-clock comparison workers only. "
                    "No live price/source or genuine forward-trading claim."
                ),
            }
            write_json(destination / "acceptance.json", result)
            return result
        if not destination.is_dir():
            raise RuntimeError("orchestrator must create the dedicated artifact directory")
        if args.stage == "seed":
            result = seed(settings, engine)
        else:
            manifest = json.loads((destination / "seed.json").read_text(encoding="utf-8"))
            if args.stage in ("scan", "repeat"):
                result = worker(settings, engine, manifest, repeat=args.stage == "repeat")
            else:
                result = read_api(settings, engine, manifest)
        write_json(destination / (args.stage + ".json"), result)
        return {"stage": args.stage, "pid": os.getpid(), "passed": True}
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("all", "seed", "scan", "repeat", "read"), default="all")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        result = run(args)
    except Exception as error:
        # Never print exception text/locals: driver exceptions may contain a DSN.
        safe = {
            "stage": args.stage,
            "error_type": type(error).__name__,
            "code": getattr(error, "code", None),
            "trace": [
                {"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
                for frame in traceback.extract_tb(error.__traceback__)
            ],
        }
        try:
            target = output_path(args.output)
            if target.is_dir() and not (target / (args.stage + "-failure.json")).exists():
                write_json(target / (args.stage + "-failure.json"), safe)
        except Exception:
            pass
        print(json.dumps(safe))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
