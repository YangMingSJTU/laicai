"""Owned 0040 normal writers and HTTP coverage reads; no source or Worker.

Read clocks below are explicit engineering clocks, not natural passage of time.
The ETF is TEST-only; real ETF 17:30 rules are not claimed as PG source evidence.
Default collection performs no database, artifact or credential IO.
"""

import hashlib
import os
import re
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from current_worker_restore_checks import snapshot as catalog_snapshot
from fastapi.testclient import TestClient
from process_database_support import _settings as database_settings
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from stock_daily_test_support import collection
from test_market_all_range_pg import _bytes, _database_diagnostics, _shape
from test_snapshot_pipeline import make_batch

from laicai.market import catalog, stock_dailies
from laicai.market.models import Instrument
from laicai.market.stock_daily_contract import admit, fact_digest, fact_payload, receipt_digest
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.pipeline import (
    CalendarSession,
    PipelineRejected,
    commit_observation,
    prepare_batch,
)

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_MARKET_COVERAGE_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_MARKET_COVERAGE_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_market_coverage_admin"
UNKNOWN = "MARKET_COVERAGE_CLEANUP_UNCONFIRMED"
GATES = (
    "LAICAI_MARKET_COLLECTION_ENABLED",
    "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
    "LAICAI_FUND_PROFILES_ENABLED",
    "LAICAI_FUND_CASH_SOURCES_ENABLED",
    "LAICAI_STOCK_PROFILES_ENABLED",
    "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
    "LAICAI_INCIDENT_MONITOR_ENABLED",
    "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
)
READ_TABLES = frozenset(
    {
        "ALEMBIC_VERSION",
        "PLATFORM_METADATA",
        "INSTRUMENTS",
        "OBSERVATIONS",
        "DATA_SNAPSHOTS",
        "CALENDAR_SNAPSHOTS",
        "SNAPSHOT_BARS",
        "BAR_REVISIONS",
        "STOCK_DAILY_SNAPSHOTS",
        "STOCK_DAILY_RECEIPTS",
    }
)
DAY = date(2026, 10, 22)
STOCK_STARTED = datetime(2026, 10, 21, 10, tzinfo=UTC)


class CleanupUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def _require(condition):
    if not condition:
        raise AssertionError("MARKET_COVERAGE_CHECK_FAILED")


def _unknown(error, seen=None):
    if error is None:
        return False
    seen = set() if seen is None else seen
    if id(error) in seen:
        return True
    seen.add(id(error))
    if isinstance(error, CleanupUnconfirmed):
        return True
    children = error.exceptions if isinstance(error, BaseExceptionGroup) else ()
    return any(_unknown(item, seen) for item in (*children, error.__cause__, error.__context__))


def _save(output, name, value):
    raw = value if isinstance(value, bytes) else _bytes(value)
    with (output / name).open("xb") as stream:
        _require(stream.write(raw) == len(raw))
    return hashlib.sha256(raw).hexdigest()


def _output():
    supplied = os.environ.get("LAICAI_MARKET_COVERAGE_PG_OUTPUT")
    output = (
        Path(supplied)
        if supplied is not None
        else ROOT
        / "artifacts"
        / ("market-coverage-pg-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    _require(output.is_absolute() and output.parent.is_dir() and not output.exists())
    _require(output.resolve().is_relative_to((ROOT / "artifacts").resolve()))
    current = output.parent
    while current != ROOT:
        _require(
            not current.is_symlink()
            and not getattr(current.lstat(), "st_file_attributes", 0) & 0x400
        )
        current = current.parent
    output.mkdir(exist_ok=False)
    return output


def _settings():
    _require(all(os.environ.get(flag) == "1" for flag in FLAGS))
    _require(not any(key.upper().startswith("PG") for key in os.environ))
    try:
        url = make_url(os.environ.get(ADMIN_VARIABLE, ""))
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", ADMIN_PLACEHOLDER)
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    _require(valid)
    return Settings(
        database_url=SecretStr(os.environ[ADMIN_VARIABLE]),
        static_dir=None,
        db_connect_timeout=3,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
    )


def _identity():
    token = "COVERAGE_" + uuid4().hex[:22].upper()
    identity = catalog.candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token,
            "symbol": token,
            "venue": "TEST",
            "verification_status": "fixture",
            "name": "明确合成的覆盖状态验收",
        }
    )
    for key in ("daily_bars", "research"):
        identity.capabilities[key] = identity.capabilities[key].model_copy(
            update={
                "status": "available",
                "reason_code": "TEST_SNAPSHOT_ONLY",
                "reason": "自有TEST合成输入，不是真实来源或用途许可。",
            }
        )
    return identity


def _batch(identifier, last_day=DAY - timedelta(days=1)):
    template = make_batch(identifier)
    days = [date(2026, 9, 1) + timedelta(days=index) for index in range(61)]
    trading = [day for day in days if day.weekday() < 5]
    sessions = tuple(
        CalendarSession(trading_date=day, close_at=datetime.combine(day, time(7), UTC))
        for day in trading
    )
    bars = tuple(
        template.bars[0].model_copy(
            update={
                "trading_date": day,
                "completed_at": datetime.combine(day, time(7), UTC),
                "received_at": datetime.combine(day, time(7, 10), UTC),
                "raw_hash": hashlib.sha256(f"synthetic-coverage:{day}".encode()).hexdigest(),
            }
        )
        for day in trading
        if day <= last_day
    )
    return template.model_copy(
        update={
            "kind": "backfill",
            "decision_date": last_day,
            "cutoff": datetime.combine(last_day, time(7, 15), UTC),
            "bars": bars,
            "source": template.source.model_copy(
                update={"covered_start": days[0], "covered_end": days[-1]}
            ),
            "calendar": template.calendar.model_copy(
                update={"covered_start": days[0], "covered_end": days[-1], "sessions": sessions}
            ),
        }
    )


def _publish_etf(engine, batch):
    prepared = prepare_batch(batch)
    with Session(engine) as session, session.begin():
        result = commit_observation(
            session,
            prepared,
            run_id="test-coverage-" + uuid4().hex,
            attempt=1,
            observed_at=batch.cutoff + timedelta(seconds=1),
        )
    return prepared, result


def _publish_stock(engine, raw):
    recorded = datetime.fromisoformat(raw["completed_at"]) + timedelta(seconds=1)
    with patch.object(stock_dailies, "utc_now", return_value=recorded):
        with Session(engine) as session, session.begin():
            return stock_dailies.publish(session, raw)


@contextmanager
def _readonly(engine):
    statements, violations = [], []
    checking = False

    def guard(connection, _cursor, statement, _parameters, *_args):
        nonlocal checking
        if checking:
            return
        normalized = " ".join(statement.upper().split())
        try:
            _require(
                normalized.startswith(("SELECT ", "SHOW "))
                or normalized == "SET TRANSACTION READ ONLY"
            )
            _require(
                not any(
                    value in normalized
                    for value in (
                        "FOR UPDATE",
                        "FOR SHARE",
                        "PG_ADVISORY",
                        "SKIP LOCKED",
                        "NEXTVAL(",
                        "SETVAL(",
                        "PG_NOTIFY(",
                        "PG_SLEEP(",
                    )
                )
            )
            relations = set(
                re.findall(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z0-9_]*)', normalized)
            )
            _require(relations <= READ_TABLES)
            health = (
                normalized == "SELECT 1"
                or normalized.startswith(
                    ("SELECT TO_REGCLASS(", "SELECT VERSION_NUM FROM ALEMBIC_VERSION")
                )
                or normalized
                == "SELECT VALUE FROM PLATFORM_METADATA WHERE KEY = 'QUEUE_SCHEMA_VERSION'"
            )
            if normalized.startswith("SELECT ") and not health:
                _require(connection.get_isolation_level() == "REPEATABLE READ")
                checking = True
                try:
                    _require(
                        connection.exec_driver_sql("SHOW transaction_read_only").scalar_one()
                        == "on"
                    )
                finally:
                    checking = False
            statements.append(normalized)
        except BaseException:
            violations.append("READONLY_SQL_GUARD_VIOLATION")
            raise

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)
        _require(not violations)


def _get(env, path, *, query=None, status=200, code=None):
    before = catalog_snapshot(env.engine)
    _shape(before)
    attempts = []

    def forbidden(*_args, **_kwargs):
        attempts.append("OUTSIDE_IO_REJECTED")
        raise AssertionError("MARKET_COVERAGE_OUTSIDE_IO_REJECTED")

    started = datetime.now(UTC).isoformat()
    with (
        _readonly(env.client.app.state.engine) as statements,
        patch("subprocess.Popen", side_effect=forbidden),
        patch("socket.create_connection", side_effect=forbidden),
        patch("socket.socket.connect", side_effect=forbidden),
    ):
        response = env.client.get(path, params=query or {})
    after = catalog_snapshot(env.engine)
    _require(len(response.content) <= 4 * 1024 * 1024)
    stem = f"http-{len(env.receipt['requests']) + 1:03d}"
    record = {
        "path": path,
        "query": query or {},
        "status": response.status_code,
        "started_at": started,
        "finished_at": datetime.now(UTC).isoformat(),
        "checked_at": env.clock.isoformat(),
        "headers": dict(response.headers),
        "bytes": len(response.content),
        "body_file": stem + "-body.json",
        "body_sha256": _save(env.output, stem + "-body.json", response.content),
        "catalog_before_sha256": _save(env.output, stem + "-catalog-before.json", before),
        "catalog_after_sha256": _save(env.output, stem + "-catalog-after.json", after),
        "sql": statements,
    }
    _save(env.output, stem + "-receipt.json", record)
    env.receipt["requests"].append(record)
    _require(before == after and not attempts)
    _require(response.status_code == status and response.headers.get("cache-control") == "no-store")
    result = response.json()
    if code is not None:
        _require(result["detail"]["code"] == code)
    return result


def _coverage(body, now, state, *, stock=False):
    value = body["coverage"]
    _require(
        set(value)
        == {
            "contract",
            "status",
            "checked_at",
            "expires_at",
            "anchor",
            "calendar",
            "completion",
            "range",
            "later_completed_count",
            "latest_completed_date",
        }
    )
    _require(value["contract"] == "market-coverage/v1" and value["status"] == state)
    checked = datetime.fromisoformat(value["checked_at"])
    expires = datetime.fromisoformat(value["expires_at"])
    _require(checked == now and checked < expires <= checked + timedelta(seconds=60))
    _require(
        set(value["calendar"])
        == {
            "calendar_id",
            "evidence_hash",
            "sealed_hash",
            "timezone",
            "covered_start",
            "covered_end",
            "as_of",
        }
    )
    _require(
        set(value["completion"]) == {"rule", "last_bar_completed_at", "next_session_completed_at"}
    )
    _require(set(value["range"]) == {"first_date", "last_date", "observed_count", "expected_count"})
    if stock:
        snapshot, receipt = body["snapshot"], body["receipt"]
        expected = {
            "kind": "stock",
            "instrument_id": stock_dailies.INSTRUMENT_ID,
            "snapshot_id": snapshot["id"],
            "receipt_id": receipt["id"],
            "receipt_ordinal": receipt["ordinal"],
        }
        rows = snapshot["fact"]["rows"]
        days = [row["date"] for row in rows]
        _require(value["calendar"]["sealed_hash"] == snapshot["fact"]["calendar"]["raw_hash"])
        _require(value["calendar"]["as_of"] == receipt["completed_at"])
        _require(value["completion"]["rule"] == "baostock_1730")
    else:
        expected = {"kind": "etf", "view_context": body["view_context"]}
        days = [row["trading_date"] for row in body["items"]]
        _require(value["completion"]["rule"] == "fixture_close_plus_30m")
    _require(value["anchor"] == expected)
    _require(
        value["range"]
        == {
            "first_date": days[0],
            "last_date": days[-1],
            "observed_count": len(days),
            "expected_count": len(days),
        }
    )
    if state == "calendar_unknown":
        _require(value["later_completed_count"] is None and value["latest_completed_date"] is None)
        _require("session_projection" in body and body["session_projection"] is None)
    else:
        count = value["later_completed_count"]
        _require(type(count) is int and (count == 0 if state == "complete" else count > 0))
        # This closed boundary scenario has exactly one later session at each
        # late read; the dates below are checked against its explicit schedule.
        _require(count in (0, 1))
        _require(
            body["session_projection"]
            == {
                "contract": "market-session-projection/v1",
                "missing_completed_dates": [] if count == 0 else [value["latest_completed_date"]],
            }
        )
    next_at = value["completion"]["next_session_completed_at"]
    if next_at is not None and datetime.fromisoformat(next_at) > checked:
        _require(expires <= datetime.fromisoformat(next_at))
    return value


def _maintenance(source, statement, parameters):
    with psycopg.connect(
        database_settings(source, "postgres").psycopg_conninfo(), autocommit=True, connect_timeout=3
    ) as connection:
        return connection.execute(statement, parameters).fetchone()


def _exercise(lease, output, receipt, monkeypatch):
    from laicai.main import create_app

    coverage = import_module("laicai.market.coverage")
    engine = create_database_engine(lease.settings)
    env = SimpleNamespace(
        engine=engine,
        output=output,
        receipt=receipt,
        clock=datetime(2026, 10, 22, 7, 29, 59, 999999, UTC),
    )
    identity = _identity()
    monkeypatch.setattr(
        catalog, "configured_instruments", lambda: [identity, catalog.stock_candidate_instrument()]
    )
    summaries = import_module("laicai.market.summaries")
    monkeypatch.setattr(
        summaries,
        "configured_instruments",
        lambda: [identity, catalog.stock_candidate_instrument()],
    )
    monkeypatch.setattr(coverage, "utc_now", lambda: env.clock)
    context, entered, primary, api_pool = None, False, None, None
    try:
        with engine.connect() as connection:
            owned = dict(
                connection.execute(
                    text(
                        "SELECT current_database() AS database,d.oid,"
                        "pg_get_userbyid(d.datdba) AS owner,"
                        "shobj_description(d.oid,'pg_database') AS marker "
                        "FROM pg_database d WHERE d.datname=current_database()"
                    )
                )
                .mappings()
                .one()
            )
        _require(
            owned["database"] == lease.name
            and type(owned["oid"]) is int
            and owned["owner"] == "laicai"
            and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", owned["marker"])
            is not None
        )
        receipt["owned"] = owned
        _save(output, "owned-identity.json", owned)
        _save(output, "catalog-fresh.json", catalog_snapshot(engine))
        with Session(engine) as session, session.begin():
            session.add(Instrument(**identity.model_dump(mode="json")))
        batch_a = _batch(identity.id)
        first, pub_a = _publish_etf(engine, batch_a)
        stock_a = collection(started_at=STOCK_STARTED)
        stock_pub_a = _publish_stock(engine, stock_a)
        for name, value in (
            ("etf-first-batch.json", batch_a.model_dump(mode="json")),
            ("etf-first-publication.json", asdict(pub_a)),
            ("stock-first-collection.json", stock_a),
            ("stock-first-publication.json", stock_pub_a),
        ):
            _save(output, name, value)
        context = TestClient(create_app(lease.settings))
        try:
            env.client = context.__enter__()
        except BaseException:
            raise CleanupUnconfirmed() from None
        entered = True
        api_pool = env.client.app.state.engine.pool
        root = f"/api/v1/instruments/{identity.id}"
        stock_path = f"/api/v1/instruments/{stock_dailies.INSTRUMENT_ID}/stock-daily"
        overview = _get(env, root + "/overview")
        old_context = overview["view_context"]["id"]
        query = {"interval": "all", "view_context": old_context}
        etf_a = _get(env, root + "/bars", query=query)
        _coverage(etf_a, env.clock, "complete")
        _require(etf_a["view_context"]["snapshot_id"] == pub_a.snapshot_id)
        _require(etf_a["coverage"]["calendar"]["sealed_hash"] == first.calendar_hash)
        _require(
            etf_a["coverage"]["calendar"]["evidence_hash"] == first.batch.calendar.evidence_hash
        )
        _require(
            datetime.fromisoformat(etf_a["coverage"]["calendar"]["as_of"])
            == first.batch.calendar.as_of
        )
        _require(
            datetime.fromisoformat(etf_a["coverage"]["completion"]["last_bar_completed_at"])
            == datetime(2026, 10, 21, 7, 30, tzinfo=UTC)
        )
        _require(
            datetime.fromisoformat(etf_a["coverage"]["expires_at"])
            == datetime(2026, 10, 22, 7, 30, tzinfo=UTC)
        )
        _require(
            [row["raw_hash"] for row in etf_a["items"]]
            == [bar.raw_hash for bar in first.batch.bars]
        )
        env.clock += timedelta(microseconds=1)
        etf_later = _get(env, root + "/bars", query=query)
        _require(
            _coverage(etf_later, env.clock, "later_completed_sessions")["later_completed_count"]
            == 1
        )
        _require(etf_later["session_projection"]["missing_completed_dates"] == ["2026-10-22"])
        _require(
            {k: v for k, v in etf_a.items() if k not in {"coverage", "session_projection"}}
            == {k: v for k, v in etf_later.items() if k not in {"coverage", "session_projection"}}
        )
        env.clock = datetime(2026, 10, 22, 9, 29, 59, 999999, UTC)
        stock_first = _get(env, stock_path)
        _coverage(stock_first, env.clock, "complete", stock=True)
        _require(
            datetime.fromisoformat(stock_first["coverage"]["completion"]["last_bar_completed_at"])
            == datetime(2026, 10, 21, 9, 30, tzinfo=UTC)
        )
        _require(
            datetime.fromisoformat(stock_first["coverage"]["expires_at"])
            == datetime(2026, 10, 22, 9, 30, tzinfo=UTC)
        )
        env.clock += timedelta(microseconds=1)
        stock_later = _get(env, stock_path)
        _require(
            _coverage(stock_later, env.clock, "later_completed_sessions", stock=True)[
                "later_completed_count"
            ]
            == 1
        )
        _require(stock_later["session_projection"]["missing_completed_dates"] == ["2026-10-22"])
        _require(
            {k: v for k, v in stock_first.items() if k not in {"coverage", "session_projection"}}
            == {k: v for k, v in stock_later.items() if k not in {"coverage", "session_projection"}}
        )
        env.clock = datetime(2026, 10, 22, 10, 0, 5, tzinfo=UTC)
        same_raw = collection(started_at=datetime(2026, 10, 22, 9, tzinfo=UTC))
        same = _publish_stock(engine, same_raw)
        _require(
            same["snapshot_id"] == stock_pub_a["snapshot_id"]
            and same["receipt_id"] != stock_pub_a["receipt_id"]
        )
        _save(output, "stock-same-fact-new-collection.json", same_raw)
        _save(output, "stock-same-fact-new-publication.json", same)
        same_read = _get(env, stock_path)
        _coverage(same_read, env.clock, "later_completed_sessions", stock=True)
        _require(
            same_read["snapshot"] == stock_first["snapshot"]
            and same_read["receipt"]["id"] == same["receipt_id"]
        )
        second, pub_b = _publish_etf(engine, _batch(identity.id, DAY))
        _save(output, "etf-second-batch.json", second.batch.model_dump(mode="json"))
        _save(output, "etf-second-publication.json", asdict(pub_b))
        stock_b_raw = collection(started_at=datetime(2026, 10, 22, 10, tzinfo=UTC))
        stock_b = _publish_stock(engine, stock_b_raw)
        _save(output, "stock-second-collection.json", stock_b_raw)
        _save(output, "stock-second-publication.json", stock_b)
        latest = _get(env, root + "/bars", query={"interval": "all"})
        latest_record = receipt["requests"][-1]
        _coverage(latest, env.clock, "complete")
        _require(latest["view_context"]["snapshot_id"] == pub_b.snapshot_id != pub_a.snapshot_id)
        latest_overview = _get(env, root + "/overview")
        overview_record = receipt["requests"][-1]
        _require(latest_overview["view_context"] == latest["view_context"])
        _require(
            latest_overview["provenance"]["calendar_id"]
            == latest["coverage"]["calendar"]["sealed_hash"]
        )
        _require(
            latest_overview["provenance"]["calendar_id"]
            != latest["coverage"]["calendar"]["calendar_id"]
        )
        old = _get(env, root + "/bars", query=query)
        _coverage(old, env.clock, "later_completed_sessions")
        _require(old["view_context"] == etf_a["view_context"] and old["items"] == etf_a["items"])
        old_pair = {
            "snapshot_id": stock_pub_a["snapshot_id"],
            "receipt_id": stock_pub_a["receipt_id"],
        }
        old_stock = _get(env, stock_path, query=old_pair)
        _coverage(old_stock, env.clock, "later_completed_sessions", stock=True)
        _require(old_stock["receipt"] == stock_first["receipt"])
        stock_current = _get(env, stock_path)
        stock_current_record = receipt["requests"][-1]
        _coverage(stock_current, env.clock, "complete", stock=True)
        _require(stock_current["receipt"]["id"] == stock_b["receipt_id"])
        _get(
            env,
            stock_path,
            query={"snapshot_id": stock_pub_a["snapshot_id"], "receipt_id": stock_b["receipt_id"]},
            status=409,
            code="STOCK_DAILY_CONTEXT_MISMATCH",
        )
        _get(
            env,
            root + "/bars",
            query={"interval": "all", "view_context": ""},
            status=409,
            code="VIEW_CONTEXT_MISMATCH",
        )
        env.clock = datetime(2026, 10, 24, 12, tzinfo=UTC)
        weekend = _get(env, root + "/bars", query={"interval": "all"})
        _require(
            _coverage(weekend, env.clock, "later_completed_sessions")["later_completed_count"] == 1
        )
        _require(weekend["session_projection"]["missing_completed_dates"] == ["2026-10-23"])
        env.clock = datetime(2026, 11, 1, tzinfo=UTC)
        _coverage(_get(env, root + "/bars", query=query), env.clock, "calendar_unknown")
        env.clock = datetime(2026, 12, 31, 16, tzinfo=UTC)
        _coverage(_get(env, stock_path, query=old_pair), env.clock, "calendar_unknown", stock=True)
        _save(
            output, "public-etf-coverage.json", (output / latest_record["body_file"]).read_bytes()
        )
        _save(
            output, "public-etf-overview.json", (output / overview_record["body_file"]).read_bytes()
        )
        _save(
            output,
            "public-stock-coverage.json",
            (output / stock_current_record["body_file"]).read_bytes(),
        )
        with Session(engine) as session, session.begin():
            instrument = session.get(Instrument, identity.id)
            instrument.capabilities = {
                **instrument.capabilities,
                "research": {
                    "status": "disabled",
                    "reason_code": "RESEARCH_DISABLED",
                    "reason": "仅行情验收",
                },
            }
        quote_only = _get(env, root + "/bars", query={"interval": "all"})
        _coverage(quote_only, env.clock, "calendar_unknown")
        _require(quote_only["view_context"]["snapshot_id"] == pub_b.snapshot_id)
        _require(all(row["ma5"] is row["ma20"] is None for row in quote_only["items"]))
        receipt["public_dtos"] = {
            "etf": {
                "file": "public-etf-coverage.json",
                "instrument_id": identity.id,
                "http_index": receipt["requests"].index(latest_record) + 1,
            },
            "stock": {
                "file": "public-stock-coverage.json",
                "instrument_id": stock_dailies.INSTRUMENT_ID,
                "http_index": receipt["requests"].index(stock_current_record) + 1,
            },
            "etf_overview": {
                "file": "public-etf-overview.json",
                "instrument_id": identity.id,
                "http_index": receipt["requests"].index(overview_record) + 1,
            },
        }
        for item in receipt["public_dtos"].values():
            item["sha256"] = hashlib.sha256((output / item["file"]).read_bytes()).hexdigest()
        receipt["stage"] = "stopped-readers"
        stopped_expected = catalog_snapshot(engine)
    except BaseException as error:
        primary = error
    finally:
        cleanup_failed = False
        if entered:
            try:
                context.__exit__(None, None, None)
                _require(api_pool.checkedout() == 0)
                receipt["lifespan_exit_confirmed"] = True
            except BaseException:
                cleanup_failed = True
        if primary is None and not cleanup_failed:
            try:
                stopped = catalog_snapshot(engine)
                _require(stopped == stopped_expected)
                _save(output, "catalog-stopped.json", stopped)
            except BaseException as error:
                primary = error
        try:
            _require(engine.pool.checkedout() == 0)
            engine.dispose()
            receipt["engine_disposed"] = True
        except BaseException:
            cleanup_failed = True
        if cleanup_failed and not _unknown(primary):
            primary = CleanupUnconfirmed()
        if primary is not None:
            if _unknown(primary) and not isinstance(primary, CleanupUnconfirmed):
                raise CleanupUnconfirmed() from None
            raise primary


def test_coverage_etf_fixture_has_exact_complete_members_not_sparse_ready():
    batch = _batch("TEST:COVERAGE_ADMISSION")
    prepared = prepare_batch(batch)
    days = [row.trading_date for row in prepared.batch.bars]
    assert days == [
        row.trading_date
        for row in batch.calendar.sessions
        if row.trading_date <= batch.decision_date
    ]
    assert len(days) >= 30 and any(day.weekday() >= 5 for day in (DAY + timedelta(days=2),))
    with pytest.raises(PipelineRejected, match="TRADING_DAY_GAP"):
        prepare_batch(batch.model_copy(update={"bars": batch.bars[:4] + batch.bars[5:]}))


def test_stock_fixture_keeps_fact_but_receipt_clock_changes_without_new_year_rows():
    a = admit(collection(started_at=STOCK_STARTED), now=STOCK_STARTED + timedelta(seconds=3))
    started_b = datetime(2026, 10, 22, 9, tzinfo=UTC)
    b = admit(collection(started_at=started_b), now=started_b + timedelta(seconds=3))
    assert fact_digest(fact_payload(a)) == fact_digest(fact_payload(b))
    assert receipt_digest(a) != receipt_digest(b)
    assert a.rows[-1].date == b.rows[-1].date == "2026-10-21"


@pytest.mark.parametrize(
    "stock", [False, True], ids=["fixture-rule-only", "stock-reviewed-calendar"]
)
def test_source_completion_rule_changes_only_at_its_exact_boundary(stock):
    from laicai.market.coverage import FIXTURE_DELAY, REAL_DELAY, completion_state
    from laicai.market.stock_daily_contract import _calendar

    if stock:
        batch = admit(
            collection(started_at=STOCK_STARTED), now=STOCK_STARTED + timedelta(seconds=3)
        )
        calendar, delay, hour = _calendar(batch), REAL_DELAY, 9
    else:
        calendar, delay, hour = _batch("TEST:COVERAGE_RULE").calendar, FIXTURE_DELAY, 7
    point = datetime(2026, 10, 22, hour, 30, tzinfo=UTC)
    previous = completion_state(
        calendar, DAY - timedelta(days=1), point - timedelta(microseconds=1), delay=delay
    )
    reached = completion_state(calendar, DAY - timedelta(days=1), point, delay=delay)
    assert previous["status"] == "complete" and previous["later_completed_count"] == 0
    assert datetime.fromisoformat(previous["expires_at"]) == point
    assert reached["status"] == "later_completed_sessions" and reached["later_completed_count"] == 1
    assert reached["latest_completed_date"] == DAY.isoformat()
    assert reached["completion"]["rule"] == ("baostock_1730" if stock else "fixture_close_plus_30m")


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in FLAGS),
    reason="Explicit coverage PG and isolated owned TEST flags required",
)
def test_owned_coverage_http_has_same_anchors_boundaries_and_no_read_writes(
    monkeypatch, record_property
):
    receipt = {
        "contract": "market-coverage-pg/v1",
        "status": "not_completed",
        "stage": "settings",
        "started_at": datetime.now(UTC).isoformat(),
        "clock": "explicit-engineering-read-clocks-not-natural-time",
        "fixture": "normal-TEST-ETF-and-synthetic-stock-writers-not-source-IO",
        "requests": [],
    }
    output, failure = None, None
    try:
        source = _settings()
        for gate in GATES:
            monkeypatch.setenv(gate, "0")
        output = _output()
        record_property("artifacts", str(output.relative_to(ROOT)))
        receipt["stage"] = "owned-database-lease"
        with isolated_process_database(
            source, preserve_on_error_codes=frozenset({UNKNOWN})
        ) as lease:
            receipt["stage"] = "normal-writers-and-http"
            _exercise(lease, output, receipt, monkeypatch)
            try:
                if _maintenance(
                    source, "SELECT count(*) FROM pg_stat_activity WHERE datname=%s", (lease.name,)
                ) != (0,):
                    raise CleanupUnconfirmed()
            except BaseException as error:
                if isinstance(error, CleanupUnconfirmed):
                    raise
                raise CleanupUnconfirmed() from None
            record_property("database_name", lease.name)
            record_property("database_oid", receipt["owned"]["oid"])
            record_property("market_coverage_public_dtos", str(output.relative_to(ROOT)))
        owned = receipt["owned"]
        _require(
            _maintenance(
                source,
                "SELECT count(*) FROM pg_database WHERE datname=%s OR oid=%s",
                (owned["database"], owned["oid"]),
            )
            == (0,)
        )
        _require(
            _maintenance(
                source,
                "SELECT count(*) FROM pg_stat_activity WHERE datname=%s OR datid=%s",
                (owned["database"], owned["oid"]),
            )
            == (0,)
        )
        receipt.update(
            status="passed", stage="complete", cleanup_confirmed=True, database_removed=True
        )
    except BaseException as error:
        failure = error
        receipt["status"] = "unconfirmed" if _unknown(error) else "failed"
        receipt["database_diagnostics"] = _database_diagnostics(error)
    finally:
        receipt["finished_at"] = datetime.now(UTC).isoformat()
        if output is not None:
            try:
                _save(output, "receipt.json", receipt)
            except BaseException:
                if failure is None:
                    failure = AssertionError("MARKET_COVERAGE_ARTIFACT_WRITE_FAILED")
    if failure is not None:
        pytest.fail(
            UNKNOWN
            if _unknown(failure)
            else "MARKET_COVERAGE_FAILED_AT_" + receipt["stage"].upper().replace("-", "_"),
            pytrace=False,
        )
