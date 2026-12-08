"""Explicit TEST weekdays over five years, committed writer -> normal ASGI reads.

Only the final opt-in case creates a new owned database. Pure cases and default
collection use no database, source, Worker, listener or browser. Historical TEST
publication clocks are not patched HTTP clocks or natural collection evidence.
"""

import os
import re
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
import test_market_all_range_pg as owned_http
from current_worker_restore_checks import snapshot as catalog_snapshot
from fastapi.testclient import TestClient
from httpx import Response as HttpResponse
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch

from laicai.market import catalog
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.pipeline import (
    CalendarSession,
    PipelineRejected,
    commit_observation,
    digest,
    prepare_batch,
)

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_MARKET_LONG_HISTORY_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_MARKET_LONG_HISTORY_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_market_long_history_admin"
OUTPUT_VARIABLE = "LAICAI_MARKET_LONG_HISTORY_PG_OUTPUT"
UNKNOWN = "MARKET_LONG_HISTORY_CLEANUP_UNCONFIRMED"
FIRST_COUNT = 1305
LAST_DATE = date(2026, 10, 22)
CALENDAR_THROUGH = date(2026, 11, 6)
SOURCE_ID = "TEST:long-history-nonlinear-cents/v2"


class CleanupUnconfirmed(owned_http.CleanupUnconfirmed):
    def __init__(self):
        self.code = UNKNOWN
        RuntimeError.__init__(self, UNKNOWN)


def _unknown(error, ancestry=None):
    """Bounded local classification: shared DAG nodes are not ancestor cycles.

    More than 32 visits/eight ancestor levels is conservatively unknown. No
    exception text, arbitrary code or external cleanup authority is inferred.
    """
    remaining = 32

    def walk(item, path):
        nonlocal remaining
        if item is None:
            return False
        if isinstance(item, owned_http.CleanupUnconfirmed):
            return True
        if id(item) in path or len(path) >= 8 or remaining <= 0:
            return True
        remaining -= 1
        children = item.exceptions if isinstance(item, BaseExceptionGroup) else ()
        if len(children) > 32:
            return True
        branch = path | {id(item)}
        return any(walk(child, branch) for child in (*children, item.__cause__, item.__context__))

    return walk(error, frozenset() if ancestry is None else frozenset(ancestry))


def _require(condition):
    if not condition:
        raise AssertionError("MARKET_LONG_HISTORY_CHECK_FAILED")


def _sql_admitted(statement):
    normalized = " ".join(statement.upper().split())
    relations = set(re.findall(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z0-9_]*)', normalized))
    return (
        ";" not in normalized
        and (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        and not re.search(r"\bFOR\s+(?:NO\s+KEY\s+UPDATE|KEY\s+SHARE|UPDATE|SHARE)\b", normalized)
        and "PG_ADVISORY" not in normalized
        and not re.search(r"\b(?:NEXTVAL|SETVAL|PG_NOTIFY|PG_SLEEP)\s*\(", normalized)
        and relations <= owned_http.READ_TABLES
    )


@contextmanager
def _select_only(engine):
    observed = {"statements": [], "violations": []}

    def guard(_connection, _cursor, statement, _parameters, *_args):
        if not _sql_admitted(statement):
            observed["violations"].append("SQL_REJECTED")
            raise AssertionError("MARKET_LONG_HISTORY_GET_SQL_REJECTED")
        observed["statements"].append(" ".join(statement.upper().split()))

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield observed
    finally:
        # Rejection is checked by _get only after saving any actual response.
        event.remove(engine, "before_cursor_execute", guard)


def _get(engine, client, output, receipt, path, *, query=None, status=200, code=None):
    before = catalog_snapshot(engine)
    owned_http._shape(before)
    attempts = []

    def forbidden(*_args, **_kwargs):
        attempts.append("OUTSIDE_IO_REJECTED")
        raise AssertionError("MARKET_LONG_HISTORY_GET_OUTSIDE_IO_REJECTED")

    observed = {"statements": [], "violations": []}
    response, request_failed = None, False
    captured_failures = []
    started = datetime.now(UTC).isoformat()
    try:
        with (
            _select_only(client.app.state.engine) as observed,
            patch("subprocess.Popen", side_effect=forbidden),
            patch("socket.create_connection", side_effect=forbidden),
            patch("socket.socket.connect", side_effect=forbidden),
        ):
            response = client.get(path, params=query or {})
    except BaseException as error:
        request_failed = True
        captured_failures.append(error)
    finished = datetime.now(UTC).isoformat()
    stem = f"http-{len(receipt['requests']) + 1:03d}"
    record = {
        "path": path,
        "query": query or {},
        "started_at": started,
        "finished_at": finished,
        "status": response.status_code if response is not None else None,
        "headers": dict(response.headers) if response is not None else None,
        "response_capture": "no_response",
        "body_sha256": None,
        "bytes": None,
        "request_failed": request_failed,
        "sql": observed["statements"],
        "sql_violations": observed["violations"],
        "outside_io_attempts": attempts,
        "catalog_before_sha256": owned_http._save(output, stem + "-catalog-before.json", before),
        "catalog_after_sha256": None,
    }
    # Never invent a response. Returned non-success bytes are saved before SQL,
    # catalog or semantic assertions; absent/unreadable/oversize bodies stay explicit.
    if response is not None:
        try:
            raw = response.content
        except BaseException as error:
            record["response_capture"] = "body_unreadable"
            captured_failures.append(error)
        else:
            record["bytes"] = len(raw)
            if len(raw) <= 4 * 1024 * 1024:
                record["body_sha256"] = owned_http._save(output, stem + "-body.json", raw)
                record["response_capture"] = "actual_bytes"
            else:
                record["response_capture"] = "body_exceeds_limit_uncollected"
    after = None
    try:
        after = catalog_snapshot(engine)
        owned_http._shape(after)
        record["catalog_after_sha256"] = owned_http._save(
            output, stem + "-catalog-after.json", after
        )
    except BaseException as error:
        after = None
        record["catalog_after_capture"] = "unconfirmed"
        captured_failures.append(error)
    owned_http._save(output, stem + "-receipt.json", record)
    receipt["requests"].append(record)
    if any(_unknown(error) for error in captured_failures):
        raise CleanupUnconfirmed() from None
    _require(
        record["response_capture"] == "actual_bytes"
        and not request_failed
        and record["catalog_after_sha256"] is not None
        and before == after
        and not attempts
        and not observed["violations"]
    )
    _require(response.status_code == status and response.headers.get("cache-control") == "no-store")
    result = response.json()
    if code is not None:
        _require(result["detail"]["code"] == code)
    return result


def _cents(index):
    # Deliberate deterministic ups and downs, not an affine line or random prices.
    return 200 + 2 * index + 2 * ((index * 17) % 43 - (index * 7) % 29 + (index // 97 % 2) * 11)


def _batches(identifier, *, first_count=FIRST_COUNT, calendar_through=CALENDAR_THROUGH):
    _require(
        identifier.startswith("TEST:")
        and type(first_count) is int
        and 20 <= first_count <= 5000
        and calendar_through >= LAST_DATE
    )
    # Enumerated weekdays are this fixture's declared calendar, not a guess about
    # exchange holidays. Its first two publications have fixed historical clocks.
    reversed_days = []
    day = LAST_DATE
    while len(reversed_days) < first_count + 1:
        if day.weekday() < 5:
            reversed_days.append(day)
        day -= timedelta(days=1)
    days = list(reversed(reversed_days))
    calendar_days = []
    day = days[0]
    while day <= calendar_through:
        if day.weekday() < 5:
            calendar_days.append(day)
        day += timedelta(days=1)
    reviewed = datetime.combine(days[0] - timedelta(days=1), time(), UTC)
    sessions = tuple(
        CalendarSession(trading_date=day, close_at=datetime.combine(day, time(9), UTC))
        for day in calendar_days
    )
    template = make_batch(identifier)
    source = template.source.model_copy(
        update={
            "source_id": SOURCE_ID,
            "evidence_hash": digest({"explicit_TEST_source": SOURCE_ID}),
            "normalization_version": "test-long-history/v2",
            "reviewed_at": reviewed,
            "covered_start": days[0],
            "covered_end": calendar_through,
            "evidence_refs": ("Explicit TEST integer cents; no real source or financial use",),
        }
    )
    calendar = template.calendar.model_copy(
        update={
            "calendar_id": "TEST:explicit-weekdays-long-history/v1",
            "evidence_hash": digest(
                {"explicit_TEST_calendar": [str(day) for day in calendar_days]}
            ),
            "as_of": reviewed,
            "covered_start": days[0],
            "covered_end": calendar_through,
            "sessions": sessions,
            "evidence_refs": ("TEST weekdays only; close09:00UTC; completed09:30UTC",),
        }
    )
    bars = []
    for index, day in enumerate(days):
        close = Decimal(_cents(index)) / 100
        completion = datetime.combine(day, time(9, 30), UTC)
        volume = Decimal(10000 + index)
        bars.append(
            template.bars[0].model_copy(
                update={
                    "trading_date": day,
                    "open": close - Decimal("0.02"),
                    "high": close + Decimal("0.04"),
                    "low": close - Decimal("0.06"),
                    "close": close,
                    "volume": volume,
                    "turnover": close * volume,
                    "completed_at": completion,
                    "received_at": completion,
                    "raw_hash": digest({"TEST_source": SOURCE_ID, "date": str(day), "i": index}),
                }
            )
        )
    return tuple(
        template.model_copy(
            update={
                "decision_date": days[count - 1],
                "cutoff": datetime.combine(days[count - 1], time(9, 30), UTC),
                "source": source,
                "calendar": calendar,
                "bars": tuple(bars[:count]),
            }
        )
        for count in (first_count, first_count + 1)
    )


def _identity():
    token = "LONG_HISTORY_" + uuid4().hex[:19].upper()
    identity = catalog.candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token,
            "symbol": token,
            "venue": "TEST",
            "name": "明确合成的五年工作日日线验收",
            "verification_status": "fixture",
        }
    )
    for key in ("daily_bars", "research"):
        identity.capabilities[key] = identity.capabilities[key].model_copy(
            update={
                "status": "available",
                "reason_code": "TEST_SNAPSHOT_ONLY",
                "reason": "仅自有TEST库历史输入，不是真实来源或用途许可。",
            }
        )
    return identity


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
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
        db_connect_timeout=3,
    )


def _output():
    value = os.environ.get(OUTPUT_VARIABLE)
    output = (
        Path(value)
        if value is not None
        else ROOT
        / "artifacts"
        / ("market-long-history-pg-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    _require(output.is_absolute())
    resolved, artifacts = output.resolve(), (ROOT / "artifacts").resolve()
    _require(output == resolved)
    _require(resolved != artifacts and resolved.is_relative_to(artifacts))
    _require(not output.exists() and output.parent.is_dir())
    ancestor = output.parent
    while ancestor != ROOT:
        details = ancestor.lstat()
        _require(
            not ancestor.is_symlink() and not getattr(details, "st_file_attributes", 0) & 0x400
        )
        ancestor = ancestor.parent
    output.mkdir(parents=False, exist_ok=False)
    return output


def _stamp(value):
    return value.isoformat().replace("+00:00", "Z")


def _datetime(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _facts(payload):
    return {key: value for key, value in payload.items() if key != "coverage"}


def _assert_coverage(payload, prepared, request):
    batch, value = prepared.batch, payload["coverage"]
    checked = _datetime(value["checked_at"])
    _require(_datetime(request["started_at"]) <= checked <= _datetime(request["finished_at"]))
    _require(checked >= batch.cutoff + timedelta(seconds=1))
    completions = [
        (row.trading_date, row.close_at + timedelta(minutes=30)) for row in batch.calendar.sessions
    ]
    completed = [day for day, at in completions if at <= checked]
    future = [at for _day, at in completions if at > checked]
    local_day = checked.astimezone(ZoneInfo(batch.calendar.timezone)).date()
    unknown = not batch.calendar.covered_start <= local_day <= batch.calendar.covered_end
    later = None if unknown else sum(day > batch.decision_date for day in completed)
    end = datetime.combine(
        batch.calendar.covered_end + timedelta(days=1), time(), ZoneInfo(batch.calendar.timezone)
    ).astimezone(UTC)
    expiry = min([checked + timedelta(seconds=60), *future, *([end] if end > checked else [])])
    _require(
        value
        == {
            "contract": "market-coverage/v1",
            "status": "calendar_unknown"
            if unknown
            else ("later_completed_sessions" if later else "complete"),
            "checked_at": _stamp(checked),
            "expires_at": _stamp(expiry),
            "completion": {
                "rule": "fixture_close_plus_30m",
                "last_bar_completed_at": _stamp(batch.cutoff),
                "next_session_completed_at": _stamp(min(future)) if future else None,
            },
            "later_completed_count": later,
            "latest_completed_date": None if unknown or not completed else str(completed[-1]),
            "anchor": {"kind": "etf", "view_context": payload["view_context"]},
            "calendar": {
                "calendar_id": batch.calendar.calendar_id,
                "evidence_hash": batch.calendar.evidence_hash,
                "sealed_hash": prepared.calendar_hash,
                "timezone": batch.calendar.timezone,
                "covered_start": str(batch.calendar.covered_start),
                "covered_end": str(batch.calendar.covered_end),
                "as_of": _stamp(batch.calendar.as_of),
            },
            "range": {
                "first_date": str(batch.bars[0].trading_date),
                "last_date": str(batch.decision_date),
                "observed_count": len(batch.bars),
                "expected_count": len(batch.bars),
            },
        }
    )


def _assert_rows(payload, prepared, publication):
    batch = prepared.batch
    _require(len(payload["items"]) == len(batch.bars))
    _require(payload["instrument_id"] == batch.instrument_id and payload["data_mode"] == "fixture")
    _require(payload["view_context"]["snapshot_id"] == publication.snapshot_id)
    _require(payload["view_context"]["strategy_result_id"] == publication.observation_id)
    _require(payload["as_of"] == str(batch.decision_date) and payload["next_cursor"] is None)
    for index, (item, bar, hashed) in enumerate(
        zip(payload["items"], batch.bars, prepared.bar_hashes, strict=True)
    ):
        _require(item["id"] == digest({"instrument": batch.instrument_id, "bar": hashed}))
        _require(item["trading_date"] == str(bar.trading_date))
        for key in ("open", "high", "low", "close", "volume", "turnover"):
            _require(item[key] == owned_http._decimal(getattr(bar, key)))
        _require(
            item["completed_at"] == bar.completed_at.isoformat()
            and item["received_at"] == bar.received_at.isoformat()
            and item["raw_hash"] == bar.raw_hash
            and item["source_id"] == SOURCE_ID
        )
        # Integer-cent sums are independent of the production MA implementation.
        for period in (5, 20):
            expected = (
                owned_http._decimal(
                    Decimal(sum(_cents(i) for i in range(index - period + 1, index + 1)))
                    / (100 * period)
                )
                if index + 1 >= period
                else None
            )
            _require(item[f"ma{period}"] == expected)


def _assert_subset(payload, full, interval, day):
    # Independent month arithmetic for fixed fixture endpoints, not the range helper under test.
    month_offset = {"3m": 3, "1y": 12}[interval]
    value = day.year * 12 + day.month - 1 - month_offset
    year, month_zero = divmod(value, 12)
    cutoff = date(year, month_zero + 1, day.day)
    expected = [row for row in full["items"] if row["trading_date"] >= str(cutoff)]
    _require(_facts(payload) == {**_facts(full), "items": expected})
    _require(0 < len(expected) < len(full["items"]))
    _require(expected[0]["ma5"] is not None and expected[0]["ma20"] is not None)


def _frozen_prefix(engine, publication, calendar_hash):
    queries = {
        "data_snapshots": ("id=:snapshot", "id"),
        "observations": ("id=:observation", "id"),
        "calendar_snapshots": ("id=:calendar", "id"),
        "snapshot_bars": ("snapshot_id=:snapshot", "position"),
        "bar_revisions": (
            "id IN (SELECT bar_id FROM snapshot_bars WHERE snapshot_id=:snapshot)",
            "id",
        ),
    }
    parameters = {
        "snapshot": publication.snapshot_id,
        "observation": publication.observation_id,
        "calendar": calendar_hash,
    }
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        # Closed table/order names above; JSON text retains database decimal digits.
        value = {
            table: list(
                connection.scalars(
                    text(
                        f"SELECT row_to_json(t)::text FROM {table} t WHERE {where} ORDER BY {order}"
                    ),
                    parameters,
                )
            )
            for table, (where, order) in queries.items()
        }
    _require(
        len(value["data_snapshots"])
        == len(value["observations"])
        == len(value["calendar_snapshots"])
        == 1
        and len(value["snapshot_bars"]) == len(value["bar_revisions"]) == FIRST_COUNT
    )
    _require(len(owned_http._bytes(value)) <= 8 * 1024 * 1024)
    return value


def _publish(engine, prepared):
    with Session(engine) as session, session.begin():
        result = commit_observation(
            session,
            prepared,
            run_id="test-long-history-" + uuid4().hex,
            attempt=1,
            observed_at=prepared.batch.cutoff + timedelta(seconds=1),
        )
    return result


def _exercise(lease, source, output, receipt, identity, prepared):
    from laicai.main import create_app

    engine = create_database_engine(lease.settings)
    client_context, api_pool, primary, final_catalog = None, None, None, None
    entered = False
    try:
        receipt["stage"] = "owned-identity"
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
        _require(owned["database"] == lease.name and owned["owner"] == "laicai")
        _require(type(owned["oid"]) is int and owned["oid"] > 0)
        _require(
            re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", owned["marker"]) is not None
        )
        receipt["owned"] = owned
        owned_http._save(output, "owned-identity.json", owned)
        fresh = catalog_snapshot(engine)
        owned_http._shape(fresh)
        owned_http._save(output, "catalog-fresh.json", fresh)
        receipt["stage"] = "register-identity"
        with Session(engine) as session, session.begin():
            session.add(Instrument(**identity.model_dump(mode="json")))
        receipt["stage"] = "commit-first"
        first = _publish(engine, prepared[0])
        receipt["stage"] = "capture-first-prefix"
        original = _frozen_prefix(engine, first, prepared[0].calendar_hash)
        owned_http._save(output, "publication-first.json", asdict(first))
        owned_http._save(output, "original-1305-prefix.json", original)
        receipt["stage"] = "normal-lifespan-entry"
        client_context = TestClient(create_app(lease.settings), base_url="http://127.0.0.1:8000")
        try:
            client = client_context.__enter__()
        except BaseException:
            raise CleanupUnconfirmed() from None
        entered = True
        api_pool = client.app.state.engine.pool
        _require(client.app.state.engine is not engine)
        root = f"/api/v1/instruments/{identity.id}"

        def get(suffix, *, batch=None, **kwargs):
            payload = _get(engine, client, output, receipt, root + suffix, **kwargs)
            if batch is not None:
                _assert_coverage(payload, batch, receipt["requests"][-1])
            return payload

        receipt["stage"] = "first-committed-http"
        first_overview = get("/overview")
        old_context = first_overview["view_context"]["id"]
        _require(
            first_overview["quote"]["close"] == "28.32"
            and first_overview["quote"]["trading_date"] == "2026-10-21"
            and first_overview["quote"]["completed_at"] == prepared[0].batch.cutoff.isoformat()
        )
        full = get(
            "/bars", query={"interval": "all", "view_context": old_context}, batch=prepared[0]
        )
        _assert_rows(full, prepared[0], first)
        for interval in (None, "3m", "1y"):
            query = {"view_context": old_context}
            if interval is not None:
                query["interval"] = interval
            _assert_subset(
                get("/bars", query=query, batch=prepared[0]),
                full,
                interval or "3m",
                prepared[0].batch.decision_date,
            )
        receipt["stage"] = "publish-successor"
        second = _publish(engine, prepared[1])
        _require(
            second.snapshot_id != first.snapshot_id
            and second.observation_id != first.observation_id
        )
        appended_prefix = _frozen_prefix(engine, first, prepared[0].calendar_hash)
        _require(appended_prefix == original)
        owned_http._save(output, "original-1305-prefix-after-publication.json", appended_prefix)
        owned_http._save(output, "publication-second.json", asdict(second))
        receipt["stage"] = "old-anchor-and-latest-http"
        old = get(
            "/bars", query={"interval": "all", "view_context": old_context}, batch=prepared[0]
        )
        _require(_facts(old) == _facts(full))
        latest = get("/bars", query={"interval": "all"}, batch=prepared[1])
        _assert_rows(latest, prepared[1], second)
        second_overview = get("/overview")
        _require(
            second_overview["view_context"] == latest["view_context"]
            and second_overview["quote"]["close"] == "29.12"
            and second_overview["quote"]["trading_date"] == "2026-10-22"
            and second_overview["quote"]["completed_at"] == prepared[1].batch.cutoff.isoformat()
        )
        _require(len(full["items"]) == FIRST_COUNT and len(latest["items"]) == FIRST_COUNT + 1)
        _require(full["items"] == latest["items"][:-1])
        for interval in (None, "3m", "1y"):
            _assert_subset(
                get(
                    "/bars",
                    query={} if interval is None else {"interval": interval},
                    batch=prepared[1],
                ),
                latest,
                interval or "3m",
                prepared[1].batch.decision_date,
            )
        receipt["stage"] = "invalid-anchor-http"
        # Structurally valid but impossible to reference the new publisher at H1.
        old_fields = old_context.split(":")
        wrong_prefix = f"v1:{second.snapshot_id}:{second.observation_id}:{old_fields[-1]}"
        for context in ("", " ", "broken", wrong_prefix):
            get(
                "/bars",
                query={"interval": "all", "view_context": context},
                status=409,
                code="VIEW_CONTEXT_MISMATCH",
            )
        before_withdrawal = catalog_snapshot(engine)
        receipt["stage"] = "disable-research-only"
        with Session(engine) as session, session.begin():
            stored = session.get(Instrument, identity.id)
            stored.capabilities = {
                **stored.capabilities,
                "research": {
                    "status": "disabled",
                    "reason_code": "RESEARCH_DISABLED",
                    "reason": "仅行情验收",
                },
            }
        final_catalog = catalog_snapshot(engine)
        _require(
            final_catalog["protection_and_sequences"]
            == before_withdrawal["protection_and_sequences"]
        )
        _require(
            {key: value for key, value in final_catalog["logical"].items() if key != "instruments"}
            == {
                key: value
                for key, value in before_withdrawal["logical"].items()
                if key != "instruments"
            }
        )
        owned_http._save(output, "catalog-research-disabled.json", final_catalog)
        receipt["stage"] = "quote-only-http"
        projected = get("/overview")["view_context"]
        _require(
            projected["snapshot_id"] == second.snapshot_id
            and projected["strategy_result_id"] is None
        )
        quote_only = get(
            "/bars", query={"interval": "all", "view_context": projected["id"]}, batch=prepared[1]
        )
        expected = {
            **_facts(latest),
            "view_context": projected,
            "items": [{**row, "ma5": None, "ma20": None} for row in latest["items"]],
        }
        _require(_facts(quote_only) == expected)
        for context in (old_context, latest["view_context"]["id"]):
            get(
                "/bars",
                query={"interval": "all", "view_context": context},
                status=409,
                code="VIEW_CONTEXT_MISMATCH",
            )
        _require(_facts(get("/bars", query={"interval": "all"}, batch=prepared[1])) == expected)
        final_prefix = _frozen_prefix(engine, first, prepared[0].calendar_hash)
        _require(final_prefix == original)
        owned_http._save(output, "original-1305-prefix-after.json", final_prefix)
        receipt["stage"] = "stopped-readers"
    except BaseException as error:
        primary = error
    finally:
        cleanup_failed = False
        if entered:
            try:
                client_context.__exit__(None, None, None)
                _require(api_pool.checkedout() == 0)
                receipt["lifespan_exit_confirmed"] = True
            except BaseException:
                cleanup_failed = True
        if primary is None and not cleanup_failed:
            try:
                stopped = catalog_snapshot(engine)
                _require(stopped == final_catalog)
                owned_http._save(output, "catalog-stopped.json", stopped)
            except BaseException as error:
                primary = error
        try:
            _require(engine.pool.checkedout() == 0)
            engine.dispose()
            receipt["engine_disposed"] = True
        except BaseException:
            cleanup_failed = True
        if cleanup_failed and not isinstance(primary, CleanupUnconfirmed):
            primary = CleanupUnconfirmed()
        if primary is not None:
            raise primary
    receipt["stage"] = "sessions-quiesced"
    try:
        sessions = owned_http._maintenance(
            source, "SELECT count(*) FROM pg_stat_activity WHERE datname=%s", (lease.name,)
        )
    except BaseException:
        raise CleanupUnconfirmed() from None
    if sessions != (0,):
        raise CleanupUnconfirmed()


def test_five_year_weekdays_preserve_nonlinear_shared_inputs_and_independent_ma():
    first, second = (prepare_batch(batch) for batch in _batches("TEST:LONG_HISTORY_ADMISSION"))
    assert len(first.batch.bars) == 1305 and len(second.batch.bars) == 1306
    assert first.batch.bars[0].trading_date == date(2021, 10, 21)
    assert first.batch.decision_date == date(2026, 10, 21)
    assert second.batch.decision_date == LAST_DATE
    assert all(row.trading_date.weekday() < 5 for row in first.batch.calendar.sessions)
    assert date(2024, 2, 29) in {row.trading_date for row in first.batch.calendar.sessions}
    assert first.calendar_hash == second.calendar_hash
    assert first.bar_hashes == second.bar_hashes[:-1]
    assert first.batch.bars == second.batch.bars[:-1]
    assert first.batch.bars[0].close == Decimal("2")
    assert first.batch.bars[-1].close == Decimal("28.32")
    assert second.batch.bars[-1].close == Decimal("29.12")
    assert (first.result.ma5, first.result.ma20) == (Decimal("28.452"), Decimal("28.252"))
    assert (second.result.ma5, second.result.ma20) == (Decimal("28.56"), Decimal("28.316"))
    assert any(
        right.close < left.close
        for left, right in zip(first.batch.bars, first.batch.bars[1:], strict=False)
    )
    for batch in (first.batch, second.batch):
        closes = {row.trading_date: row.close_at for row in batch.calendar.sessions}
        for bar in batch.bars:
            assert closes[bar.trading_date].time() == time(9)
            assert (
                bar.completed_at
                == bar.received_at
                == closes[bar.trading_date] + timedelta(minutes=30)
            )
        assert batch.cutoff == batch.bars[-1].received_at


def test_owned_identity_fits_actual_instrument_columns_and_explicit_test_batch():
    identity = _identity()
    for column in Instrument.__table__.columns:
        length = getattr(column.type, "length", None)
        if length is not None:
            value = getattr(identity, column.name)
            assert type(value) is str and 0 < len(value) <= length
    assert identity.id == "TEST:" + identity.symbol
    assert identity.venue == "TEST" and identity.verification_status == "fixture"
    for batch in _batches(identity.id):
        assert batch.instrument_id == identity.id and batch.data_mode == "fixture"
        assert batch.calendar.venue == identity.venue
        assert batch.calendar.timezone == identity.timezone
        assert batch.source.currency == identity.currency


def test_shared_ordinary_exception_cause_and_context_are_not_a_cycle():
    cause = RuntimeError("closed synthetic underlying error")
    error = ValueError("closed synthetic wrapper")
    error.__cause__ = error.__context__ = cause
    assert not _unknown(error)


def test_shared_ordinary_exception_group_members_are_not_unknown_cleanup():
    cause = RuntimeError("closed synthetic shared error")
    error = ExceptionGroup("closed synthetic group", [cause, cause])
    assert not _unknown(error)


def test_real_ancestor_cycles_and_known_cleanup_errors_remain_unknown():
    first = RuntimeError("closed synthetic cycle one")
    second = RuntimeError("closed synthetic cycle two")
    first.__cause__ = second
    second.__context__ = first
    assert _unknown(first)
    known = CleanupUnconfirmed()
    assert _unknown(known)
    assert _unknown(ExceptionGroup("closed synthetic shared cleanup", [known, known]))


def test_exception_graph_depth_is_bounded_conservatively():
    error = RuntimeError("closed synthetic leaf")
    for _ in range(10):
        error = ExceptionGroup("closed synthetic level", [error])
    assert _unknown(error)


def test_exception_graph_visit_budget_is_bounded_conservatively():
    error = ExceptionGroup(
        "closed synthetic wide group",
        [RuntimeError("closed synthetic member") for _ in range(33)],
    )
    assert _unknown(error)


@pytest.mark.parametrize(
    "statement",
    [
        "SET TRANSACTION READ ONLY",
        " set  transaction\nread only ",
        "SELECT 1",
        "SHOW statement_timeout",
        "SELECT id FROM instruments",
    ],
)
def test_local_read_guard_admits_only_expected_read_setup_and_closed_tables(statement):
    assert _sql_admitted(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "SET TRANSACTION READ WRITE",
        "SET statement_timeout=0",
        "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
        "SET TRANSACTION READ ONLY; SELECT 1",
        "SELECT 1; DELETE FROM instruments",
        "DELETE FROM instruments",
        "SELECT * FROM instruments FOR UPDATE",
        "SELECT * FROM instruments FOR KEY SHARE",
        "SELECT nextval('x')",
        "SELECT nextval ('x')",
        "SELECT id FROM account_commands",
        "SELECT pg_advisory_lock(1)",
    ],
)
def test_local_read_guard_rejects_writes_locks_multi_statements_and_unknown_tables(statement):
    assert not _sql_admitted(statement)


@pytest.mark.parametrize("failure", ["guard_after", "status", "transport"])
def test_local_http_capture_precedes_guard_and_semantic_rejection(monkeypatch, tmp_path, failure):
    snapshot = {
        "protection_and_sequences": {
            "schema_revision": "0046_forward_simulation",
            "table_count": 69,
            "triggers": {"count": 106},
            "sequences": {"count": 13},
        },
        "logical": {"closed_synthetic_test": True},
    }
    raw = b'{"detail":{"code":"CLOSED_SYNTHETIC_ERROR"}}'
    response = HttpResponse(500, content=raw, headers={"cache-control": "no-store"})

    @contextmanager
    def guard(_engine):
        yield {"statements": ["SELECT 1"], "violations": []}
        if failure == "guard_after":
            raise AssertionError("CLOSED_SYNTHETIC_GUARD_AFTER")

    def transport(*_args, **_kwargs):
        if failure == "transport":
            raise RuntimeError("PRIVATE_TRANSPORT_SENTINEL")
        return response

    client = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(engine=object())), get=transport
    )
    monkeypatch.setitem(globals(), "catalog_snapshot", lambda _engine: snapshot)
    monkeypatch.setattr(owned_http, "catalog_snapshot", lambda _engine: snapshot)
    monkeypatch.setattr(owned_http, "_select_only", guard)
    monkeypatch.setitem(globals(), "_select_only", guard)
    receipt = {"requests": []}
    started = datetime.now(UTC)
    with pytest.raises((AssertionError, RuntimeError)):
        _get(object(), client, tmp_path, receipt, "/closed-synthetic-only")
    finished = datetime.now(UTC)
    assert len(receipt["requests"]) == 1
    record = receipt["requests"][0]
    assert (
        started <= _datetime(record["started_at"]) <= _datetime(record["finished_at"]) <= finished
    )
    if failure == "transport":
        assert record["response_capture"] == "no_response"
        assert record["status"] is None and record["body_sha256"] is None
        assert not (tmp_path / "http-001-body.json").exists()
    else:
        assert record["response_capture"] == "actual_bytes"
        assert record["status"] == 500 and record["headers"] == dict(response.headers)
        assert (tmp_path / "http-001-body.json").read_bytes() == raw


def test_local_guard_rejects_before_driver_execution_and_detaches_without_losing_witness(
    monkeypatch,
):
    callbacks, removed = [], []
    engine = object()
    monkeypatch.setattr(event, "listen", lambda _engine, _name, guard: callbacks.append(guard))
    monkeypatch.setattr(event, "remove", lambda _engine, _name, guard: removed.append(guard))
    with _select_only(engine) as observed:
        callbacks[0](None, None, "SET TRANSACTION READ ONLY", None)
        with pytest.raises(AssertionError, match="^MARKET_LONG_HISTORY_GET_SQL_REJECTED$"):
            callbacks[0](None, None, "SET statement_timeout=0", None)
        assert observed == {
            "statements": ["SET TRANSACTION READ ONLY"],
            "violations": ["SQL_REJECTED"],
        }
    assert removed == callbacks


@pytest.mark.parametrize("phase", ["transport", "guard_teardown", "after_catalog", "body_read"])
@pytest.mark.parametrize("kind", ["known", "nested", "cycle", "depth", "ordinary"])
def test_local_get_bridges_captured_unknown_only_after_sealing_actual_attempt(
    monkeypatch, tmp_path, phase, kind
):
    snapshot = {
        "protection_and_sequences": {
            "schema_revision": "0046_forward_simulation",
            "table_count": 69,
            "triggers": {"count": 106},
            "sequences": {"count": 13},
        },
        "logical": {"closed_synthetic_attempt": True},
    }
    failure = RuntimeError("PRIVATE_CAPTURED_SENTINEL")
    if kind == "known":
        failure = CleanupUnconfirmed()
    elif kind == "nested":
        failure = ExceptionGroup("PRIVATE_CAPTURED_SENTINEL", [failure, CleanupUnconfirmed()])
    elif kind == "cycle":
        child = ValueError("PRIVATE_CAPTURED_SENTINEL")
        failure.__cause__ = child
        child.__context__ = failure
    elif kind == "depth":
        for _ in range(10):
            failure = ExceptionGroup("PRIVATE_CAPTURED_SENTINEL", [failure])
    calls = 0

    def capture(_engine):
        nonlocal calls
        calls += 1
        if phase == "after_catalog" and calls == 2:
            raise failure
        return snapshot

    @contextmanager
    def guard(_engine):
        yield {"statements": ["SELECT 1"], "violations": []}
        if phase == "guard_teardown":
            raise failure

    class Response:
        status_code = 200
        headers = {"cache-control": "no-store"}

        @property
        def content(self):
            if phase == "body_read":
                raise failure
            return b'{"closed_synthetic_attempt":true}'

        def json(self):
            return {"closed_synthetic_attempt": True}

    def request(*_args, **_kwargs):
        if phase == "transport":
            raise failure
        return Response()

    monkeypatch.setitem(globals(), "catalog_snapshot", capture)
    monkeypatch.setitem(globals(), "_select_only", guard)
    client = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(engine=object())), get=request
    )
    receipt = {"requests": []}
    expected = AssertionError if kind == "ordinary" else CleanupUnconfirmed
    with pytest.raises(expected) as caught:
        _get(object(), client, tmp_path, receipt, "/closed-synthetic-attempt")
    assert len(receipt["requests"]) == 1
    record = receipt["requests"][0]
    assert (tmp_path / "http-001-receipt.json").is_file()
    assert "PRIVATE_CAPTURED_SENTINEL" not in owned_http._bytes(record).decode()
    if phase in {"guard_teardown", "after_catalog"}:
        assert record["response_capture"] == "actual_bytes"
        assert (
            tmp_path / "http-001-body.json"
        ).read_bytes() == b'{"closed_synthetic_attempt":true}'
    else:
        assert record["response_capture"] == (
            "no_response" if phase == "transport" else "body_unreadable"
        )
        assert record["body_sha256"] is None and not (tmp_path / "http-001-body.json").exists()
    if kind != "ordinary":
        assert type(caught.value) is CleanupUnconfirmed
        assert str(caught.value) == UNKNOWN


def test_normal_prepare_admits_5000_members_and_rejects_5001_before_database():
    accepted, rejected = _batches("TEST:LONG_HISTORY_BOUNDARY", first_count=5000)
    prepared = prepare_batch(accepted)
    assert len(prepared.batch.bars) == len(prepared.bar_hashes) == 5000
    assert len(rejected.bars) == 5001
    with pytest.raises(PipelineRejected, match="^INVALID_BATCH$"):
        prepare_batch(rejected)


@pytest.mark.parametrize("index", [1, 650, 1290])
@pytest.mark.parametrize("missing", ["bar", "session"])
def test_full_five_year_admission_rejects_missing_members_anywhere(index, missing):
    batch = _batches("TEST:LONG_HISTORY_GAP")[0]
    if missing == "bar":
        batch = batch.model_copy(update={"bars": (*batch.bars[:index], *batch.bars[index + 1 :])})
    else:
        sessions = batch.calendar.sessions
        batch = batch.model_copy(
            update={
                "calendar": batch.calendar.model_copy(
                    update={"sessions": (*sessions[:index], *sessions[index + 1 :])}
                )
            }
        )
    with pytest.raises(PipelineRejected, match="^TRADING_DAY_GAP$"):
        prepare_batch(batch)


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in FLAGS),
    reason="Explicit long-history PG and isolated owned TEST database flags required",
)
def test_owned_five_year_committed_history_normal_http_and_projection(monkeypatch, record_property):
    receipt = {
        "contract": "market-long-history-pg/v1",
        "status": "not_completed",
        "stage": "settings",
        "started_at": datetime.now(UTC).isoformat(),
        "requests": [],
        "fixture": "explicit-five-year-TEST-weekdays-not-real-source-or-natural-Worker",
        "http_clock": "native-system-UTC-not-patched",
    }
    output, failure = None, None
    try:
        source = _settings()
        for gate in owned_http.GATES:
            monkeypatch.setenv(gate, "0")
        identity = _identity()
        through = max(
            CALENDAR_THROUGH,
            datetime.now(UTC).astimezone(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=14),
        )
        prepared = tuple(
            prepare_batch(batch) for batch in _batches(identity.id, calendar_through=through)
        )
        _require(prepared[1].batch.cutoff + timedelta(seconds=1) < datetime.now(UTC))
        output = _output()
        record_property("artifacts", str(output.relative_to(ROOT)))
        for name, item in zip(("first", "second"), prepared, strict=True):
            owned_http._save(
                output, f"fixture-{name}-batch.json", item.batch.model_dump(mode="json")
            )
        monkeypatch.setattr(catalog, "configured_instruments", lambda: [identity])
        receipt["stage"] = "owned-database-lease"
        with isolated_process_database(
            source, preserve_on_error_codes=frozenset({UNKNOWN})
        ) as lease:
            _exercise(lease, source, output, receipt, identity, prepared)
            record_property("database_name", lease.name)
            record_property("database_oid", receipt["owned"]["oid"])
            receipt["stage"] = "owned-lease-cleanup"
        receipt["stage"] = "post-drop-maintenance"
        owned = receipt["owned"]
        missing = owned_http._maintenance(
            source,
            "SELECT count(*) FROM pg_database WHERE datname=%s OR oid=%s",
            (owned["database"], owned["oid"]),
        )
        sessions = owned_http._maintenance(
            source,
            "SELECT count(*) FROM pg_stat_activity WHERE datname=%s OR datid=%s",
            (owned["database"], owned["oid"]),
        )
        _require(missing == sessions == (0,))
        receipt.update(
            status="passed", stage="complete", cleanup_confirmed=True, database_removed=True
        )
    except BaseException as error:
        failure = error
        receipt["status"] = "unconfirmed" if _unknown(error) else "failed"
        receipt["database_diagnostics"] = owned_http._database_diagnostics(error)
    finally:
        receipt["finished_at"] = datetime.now(UTC).isoformat()
        if output is not None:
            try:
                owned_http._save(output, "receipt.json", receipt)
            except BaseException:
                if failure is None:
                    failure = AssertionError("MARKET_LONG_HISTORY_ARTIFACT_WRITE_FAILED")
    if failure is not None:
        message = (
            UNKNOWN
            if _unknown(failure)
            else "MARKET_LONG_HISTORY_FAILED_AT_" + receipt["stage"].upper().replace("-", "_")
        )
        pytest.fail(message, pytrace=False)
