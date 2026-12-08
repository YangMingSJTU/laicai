"""Opt-in owned PG writer -> committed snapshots -> normal in-process HTTP reads.

Historical TEST input clocks are explicit, not a natural Worker/source run. The
normal application's TestClient uses its real engine and Session; no listener is
started. Default collection performs no database or artifact IO.
"""

import hashlib
import json
import os
import re
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from current_worker_restore_checks import snapshot as catalog_snapshot
from fastapi.testclient import TestClient
from httpx import Response as HttpResponse
from process_database_support import ProcessDatabaseError, isolated_process_database
from process_database_support import _settings as database_settings
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch

from laicai.market import catalog
from laicai.market.history import subtract_months
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.pipeline import CalendarSession, commit_observation, digest, prepare_batch

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_MARKET_ALL_RANGE_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_MARKET_ALL_RANGE_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_market_all_range_admin"
UNKNOWN = "MARKET_ALL_RANGE_CLEANUP_UNCONFIRMED"
DATABASE_ERROR_CODES = frozenset(
    {
        "PROCESS_DATABASE_ADMIN_IDENTITY_FAILED",
        "PROCESS_DATABASE_ADMIN_IDENTITY_MISMATCH",
        "PROCESS_DATABASE_CLOSE_FAILED",
        "PROCESS_DATABASE_CONNECT_FAILED",
        "PROCESS_DATABASE_CREATE_FAILED",
        "PROCESS_DATABASE_DROP_FAILED",
        "PROCESS_DATABASE_MARKER_FAILED",
        "PROCESS_DATABASE_MIGRATION_FAILED",
        "PROCESS_DATABASE_NAME_INVALID",
        "PROCESS_DATABASE_OWNERSHIP_MISMATCH",
        "PROCESS_DATABASE_OWNERSHIP_READ_FAILED",
        "PROCESS_DATABASE_RETENTION_INVALID",
        "PROCESS_DATABASE_SOURCE_INVALID",
        "PROCESS_DATABASE_TARGET_IDENTITY_FAILED",
        "PROCESS_DATABASE_TARGET_IDENTITY_MISMATCH",
    }
)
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
    }
)


class CleanupUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def _require(condition):
    if not condition:
        raise AssertionError("MARKET_ALL_RANGE_CHECK_FAILED")


def _bytes(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _save(output, name, value):
    raw = value if isinstance(value, bytes) else _bytes(value)
    with (output / name).open("xb") as handle:
        _require(handle.write(raw) == len(raw))
    return hashlib.sha256(raw).hexdigest()


def _output():
    supplied = os.environ.get("LAICAI_MARKET_ALL_RANGE_PG_OUTPUT")
    output = (
        Path(supplied)
        if supplied is not None
        else ROOT
        / "artifacts"
        / ("market-all-range-pg-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    _require(output.is_absolute())
    resolved = output.resolve()
    artifacts = (ROOT / "artifacts").resolve()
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


def _database_diagnostics(error):
    """At most 32 nodes/eight levels; never retain exception text or arbitrary codes."""
    pending, seen, result = [(error, 0)], set(), []
    while pending and len(seen) < 32:
        item, depth = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, ProcessDatabaseError):
            code, state = vars(item).get("code"), vars(item).get("sqlstate")
            if type(code) is str and code in DATABASE_ERROR_CODES:
                diagnostic = {
                    "code": code,
                    "sqlstate": state
                    if type(state) is str and re.fullmatch(r"[0-9A-Z]{5}", state, re.ASCII)
                    else None,
                }
                if diagnostic not in result:
                    result.append(diagnostic)
        if isinstance(item, BaseExceptionGroup) and depth < 8:
            pending.extend((child, depth + 1) for child in item.exceptions[: 32 - len(seen)])
    return result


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


def _identity():
    token = "ALL_RANGE_" + uuid4().hex[:22].upper()
    identity = catalog.candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token,
            "symbol": token,
            "venue": "TEST",
            "name": "明确合成的全部已接入快照验收",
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


def _batches(identifier, *, today=None):
    _require(identifier.startswith("TEST:"))
    today = today or datetime.now(UTC).date()
    start = today - timedelta(days=401)
    days = [start + timedelta(days=index) for index in range(430)]
    review = datetime.combine(start - timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    sessions = tuple(
        CalendarSession(
            trading_date=day,
            close_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=7),
        )
        for day in days
    )
    template = make_batch(identifier)
    source = template.source.model_copy(
        update={"reviewed_at": review, "covered_start": days[0], "covered_end": days[-1]}
    )
    calendar = template.calendar.model_copy(
        update={
            "as_of": review,
            "covered_start": days[0],
            "covered_end": days[-1],
            "sessions": sessions,
        }
    )
    bars = tuple(
        template.bars[0].model_copy(
            update={
                "trading_date": day,
                "open": Decimal(100 + index),
                "high": Decimal(102 + index),
                "low": Decimal(99 + index),
                "close": Decimal(101 + index),
                "completed_at": sessions[index].close_at,
                "received_at": sessions[index].close_at + timedelta(minutes=30),
                "raw_hash": hashlib.sha256(f"synthetic-all-range:{day}".encode()).hexdigest(),
            }
        )
        for index, day in enumerate(days[:401])
    )
    return tuple(
        template.model_copy(
            update={
                "decision_date": days[count - 1],
                "cutoff": sessions[count - 1].close_at + timedelta(hours=1),
                "source": source,
                "calendar": calendar,
                "bars": bars[:count],
            }
        )
        for count in (400, 401)
    )


def _shape(value):
    shape = value["protection_and_sequences"]
    _require(
        (
            shape["schema_revision"],
            shape["table_count"],
            shape["triggers"]["count"],
            shape["sequences"]["count"],
        )
        == ("0046_forward_simulation", 69, 106, 13)
    )


@contextmanager
def _select_only(engine):
    statements, violations = [], []

    def guard(_connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        relations = set(
            re.findall(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z0-9_]*)', normalized)
        )
        valid = (
            normalized.startswith(("SELECT ", "SHOW "))
            and not any(
                marker in normalized
                for marker in (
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
            and relations <= READ_TABLES
        )
        if not valid:
            violations.append("SQL_REJECTED")
            raise AssertionError("MARKET_ALL_RANGE_GET_SQL_REJECTED")
        statements.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)
        _require(not violations)


def _get(engine, client, output, receipt, path, *, query=None, status=200, code=None):
    before = catalog_snapshot(engine)
    _shape(before)
    attempts = []

    def forbidden(*_args, **_kwargs):
        attempts.append("OUTSIDE_IO_REJECTED")
        raise AssertionError("MARKET_ALL_RANGE_GET_OUTSIDE_IO_REJECTED")

    started = datetime.now(UTC).isoformat()
    with (
        _select_only(client.app.state.engine) as statements,
        patch("subprocess.Popen", side_effect=forbidden),
        patch("socket.create_connection", side_effect=forbidden),
        patch("socket.socket.connect", side_effect=forbidden),
    ):
        response = client.get(path, params=query or {})
    finished = datetime.now(UTC).isoformat()
    after = catalog_snapshot(engine)
    _require(len(response.content) <= 4 * 1024 * 1024)
    stem = f"http-{len(receipt['requests']) + 1:03d}"
    record = {
        "path": path,
        "query": query or {},
        "status": response.status_code,
        "started_at": started,
        "finished_at": finished,
        "headers": dict(response.headers),
        "body_sha256": _save(output, stem + "-body.json", response.content),
        "bytes": len(response.content),
        "catalog_before_sha256": _save(output, stem + "-catalog-before.json", before),
        "catalog_after_sha256": _save(output, stem + "-catalog-after.json", after),
        "sql": statements,
    }
    _save(output, stem + "-receipt.json", record)
    receipt["requests"].append(record)
    _require(before == after and not attempts)
    _require(response.status_code == status and response.headers.get("cache-control") == "no-store")
    body = response.json()
    if code is not None:
        _require(body["detail"]["code"] == code)
    return body


def _publish(engine, prepared):
    with Session(engine) as session, session.begin():
        result = commit_observation(
            session,
            prepared,
            run_id="test-all-range-" + uuid4().hex,
            attempt=1,
            observed_at=prepared.batch.cutoff + timedelta(seconds=1),
        )
    return result


def _decimal(value):
    text_value = format(value, "f")
    return text_value.rstrip("0").rstrip(".") if "." in text_value else text_value


def _assert_all(payload, prepared, publication):
    batch = prepared.batch
    _require(len(payload["items"]) == len(batch.bars))
    _require(payload["instrument_id"] == batch.instrument_id and payload["data_mode"] == "fixture")
    _require(payload["view_context"]["snapshot_id"] == publication.snapshot_id)
    _require(payload["view_context"]["strategy_result_id"] == publication.observation_id)
    _require(payload["as_of"] == batch.decision_date.isoformat() and payload["next_cursor"] is None)
    closes = []
    for item, bar, bar_hash in zip(payload["items"], batch.bars, prepared.bar_hashes, strict=True):
        _require(item["id"] == digest({"instrument": batch.instrument_id, "bar": bar_hash}))
        _require(item["trading_date"] == bar.trading_date.isoformat())
        for key in ("open", "high", "low", "close", "volume", "turnover"):
            _require(item[key] == _decimal(getattr(bar, key)))
        _require(item["raw_hash"] == bar.raw_hash and item["source_id"] == batch.source.source_id)
        closes.append(bar.close)
        with localcontext() as context:
            context.prec = 50
            for period in (5, 20):
                expected = _decimal(sum(closes[-period:], Decimal(0)) / period)
                _require(item[f"ma{period}"] == (expected if len(closes) >= period else None))


def _assert_subset(payload, full, interval, day):
    cutoff = subtract_months(day, {"1m": 1, "3m": 3, "6m": 6, "1y": 12}[interval])
    expected = [item for item in full["items"] if item["trading_date"] >= cutoff.isoformat()]
    _require(payload == {**full, "items": expected})
    _require(0 < len(expected) < len(full["items"]))


def _maintenance(source, statement, parameters):
    with psycopg.connect(
        database_settings(source, "postgres").psycopg_conninfo(),
        autocommit=True,
        connect_timeout=3,
    ) as connection:
        return connection.execute(statement, parameters).fetchone()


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
        _save(output, "owned-identity.json", owned)
        initial = catalog_snapshot(engine)
        _shape(initial)
        _save(output, "catalog-fresh.json", initial)
        receipt["stage"] = "register-and-publish-first"
        with Session(engine) as session, session.begin():
            session.add(Instrument(**identity.model_dump(mode="json")))
        first = _publish(engine, prepared[0])
        _save(output, "publication-first.json", asdict(first))
        _save(output, "catalog-first-committed.json", catalog_snapshot(engine))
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
        get = lambda suffix, **kwargs: _get(  # noqa: E731
            engine, client, output, receipt, root + suffix, **kwargs
        )
        receipt["stage"] = "first-committed-http"
        overview = get("/overview")
        old_context = overview["view_context"]["id"]
        full = get("/bars", query={"interval": "all", "view_context": old_context})
        _assert_all(full, prepared[0], first)
        _require(len(full["items"]) == 400 and full["items"][0]["ma20"] is None)
        for interval in (None, "1m", "3m", "6m", "1y"):
            query = {"view_context": old_context}
            if interval is not None:
                query["interval"] = interval
            _assert_subset(
                get("/bars", query=query), full, interval or "3m", prepared[0].batch.decision_date
            )
        receipt["stage"] = "publish-successor"
        second = _publish(engine, prepared[1])
        _save(output, "publication-second.json", asdict(second))
        _save(output, "catalog-second-committed.json", catalog_snapshot(engine))
        _require(
            second.snapshot_id != first.snapshot_id
            and second.observation_id != first.observation_id
        )
        receipt["stage"] = "old-anchor-and-latest-http"
        _require(get("/bars", query={"interval": "all", "view_context": old_context}) == full)
        latest = get("/bars", query={"interval": "all"})
        _assert_all(latest, prepared[1], second)
        _require(len(latest["items"]) == 401)
        receipt["stage"] = "invalid-anchor-http"
        for context in ("", " ", "broken", "v1:" + "f" * 64 + ":none:1"):
            get(
                "/bars",
                query={"interval": "all", "view_context": context},
                status=409,
                code="VIEW_CONTEXT_MISMATCH",
            )
        get(
            "/bars",
            query={"interval": "3m", "view_context": ""},
            status=409,
            code="VIEW_CONTEXT_MISMATCH",
        )
        get("/bars", query={"interval": "1d"}, status=422, code="REQUEST_VALIDATION_FAILED")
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
        _save(output, "catalog-research-disabled.json", final_catalog)
        receipt["stage"] = "quote-only-http"
        projected = get("/overview")["view_context"]
        _require(
            projected["snapshot_id"] == second.snapshot_id
            and projected["strategy_result_id"] is None
        )
        quote_only = get("/bars", query={"interval": "all", "view_context": projected["id"]})
        expected = {
            **latest,
            "view_context": projected,
            "items": [{**item, "ma5": None, "ma20": None} for item in latest["items"]],
        }
        _require(quote_only == expected)
        for context in (old_context, latest["view_context"]["id"]):
            get(
                "/bars",
                query={"interval": "all", "view_context": context},
                status=409,
                code="VIEW_CONTEXT_MISMATCH",
            )
        _require(get("/bars", query={"interval": "all"}) == quote_only)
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
                _save(output, "catalog-stopped.json", stopped)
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
        quiesced = _maintenance(
            source, "SELECT count(*) FROM pg_stat_activity WHERE datname=%s", (lease.name,)
        )
    except BaseException:
        raise CleanupUnconfirmed() from None
    if quiesced != (0,):
        raise CleanupUnconfirmed()


def test_all_range_fixture_preparation_is_bounded_and_preserves_shared_bar_receipts():
    first, second = (
        prepare_batch(item)
        for item in _batches("TEST:ALL_RANGE_ADMISSION", today=date(2026, 10, 22))
    )
    assert len(first.batch.bars) == 400 and len(second.batch.bars) == 401
    assert len(first.batch.calendar.sessions) == 430
    assert first.calendar_hash == second.calendar_hash
    assert first.bar_hashes == second.bar_hashes[:400]
    assert first.batch.bars == second.batch.bars[:400]
    assert first.batch.bars[0].trading_date < subtract_months(first.batch.decision_date, 12)
    assert first.result.ma20 == Decimal("490.5") and second.result.ma20 == Decimal("491.5")
    assert first.batch.cutoff < second.batch.cutoff < datetime.now(UTC)


def test_database_diagnostics_keep_only_helper_codes_and_valid_sqlstate():
    error = ExceptionGroup(
        "synthetic private text must not escape",
        [
            ProcessDatabaseError("PROCESS_DATABASE_CONNECT_FAILED", "28P01"),
            ExceptionGroup(
                "synthetic nested text",
                [ProcessDatabaseError("PROCESS_DATABASE_DROP_FAILED", "55006")],
            ),
            ProcessDatabaseError("UNRECOGNIZED_SYNTHETIC_CODE", "08001"),
            RuntimeError("synthetic driver text must not escape"),
        ],
    )
    assert _database_diagnostics(error) == [
        {"code": "PROCESS_DATABASE_DROP_FAILED", "sqlstate": "55006"},
        {"code": "PROCESS_DATABASE_CONNECT_FAILED", "sqlstate": "28P01"},
    ]


@pytest.mark.parametrize("state", ["2800", "280001", "28p01", "秘密", ["28P01"]])
def test_database_diagnostics_reject_nonclosed_sqlstate_even_on_helper_error(state):
    error = ProcessDatabaseError("PROCESS_DATABASE_CONNECT_FAILED")
    error.sqlstate = state
    assert _database_diagnostics(error) == [
        {"code": "PROCESS_DATABASE_CONNECT_FAILED", "sqlstate": None}
    ]


def test_database_diagnostics_are_bounded_and_do_not_replace_cleanup_unknown():
    root = ProcessDatabaseError("PROCESS_DATABASE_CREATE_FAILED", "42501")
    for _ in range(10):
        root = ExceptionGroup("synthetic nested group", [root])
    assert _database_diagnostics(root) == []
    primary = CleanupUnconfirmed()
    mixed = ExceptionGroup(
        "synthetic cleanup group",
        [primary, ProcessDatabaseError("PROCESS_DATABASE_CLOSE_FAILED", "08006")],
    )
    assert _unknown(mixed)
    assert _database_diagnostics(mixed) == [
        {"code": "PROCESS_DATABASE_CLOSE_FAILED", "sqlstate": "08006"}
    ]
    assert primary.code == UNKNOWN


@pytest.mark.parametrize("failure", ["status", "cache", "code"])
def test_helper_seals_failed_response_before_semantic_assertion(monkeypatch, tmp_path, failure):
    snapshot = {
        "protection_and_sequences": {
            "schema_revision": "0046_forward_simulation",
            "table_count": 69,
            "triggers": {"count": 106},
            "sequences": {"count": 13},
        },
        "logical": {"synthetic_helper_fixture": True},
    }
    raw = _bytes({"detail": {"code": "WRONG_CODE" if failure == "code" else "EXPECTED_CODE"}})
    headers = {"content-type": "application/json"}
    if failure != "cache":
        headers["cache-control"] = "no-store"
    response = HttpResponse(200 if failure == "status" else 409, content=raw, headers=headers)
    client = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(engine=object())),
        get=lambda *_args, **_kwargs: response,
    )
    monkeypatch.setitem(globals(), "catalog_snapshot", lambda _engine: snapshot)
    monkeypatch.setitem(globals(), "_select_only", lambda _engine: nullcontext([]))
    receipt = {"requests": []}
    with pytest.raises(AssertionError, match="MARKET_ALL_RANGE_CHECK_FAILED"):
        _get(
            object(),
            client,
            tmp_path,
            receipt,
            "/synthetic-helper-only",
            status=409,
            code="EXPECTED_CODE",
        )
    assert len(receipt["requests"]) == 1
    recorded = json.loads((tmp_path / "http-001-receipt.json").read_bytes())
    assert recorded["status"] == response.status_code
    assert recorded["headers"] == dict(response.headers)
    assert recorded["body_sha256"] == hashlib.sha256(raw).hexdigest()
    assert (tmp_path / "http-001-body.json").read_bytes() == raw
    for side in ("before", "after"):
        path = tmp_path / f"http-001-catalog-{side}.json"
        assert json.loads(path.read_bytes()) == snapshot
        assert recorded[f"catalog_{side}_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in FLAGS),
    reason="Explicit all-range PG and isolated owned TEST database flags required",
)
def test_owned_committed_all_range_http_preserves_frozen_context_and_full_catalog(
    monkeypatch, record_property
):
    receipt = {
        "contract": "market-all-range-pg/v1",
        "status": "not_completed",
        "stage": "settings",
        "started_at": datetime.now(UTC).isoformat(),
        "requests": [],
        "fixture": "explicit-historical-TEST-writer-not-real-source-or-natural-Worker",
    }
    output = None
    failure = None
    try:
        source = _settings()
        for gate in GATES:
            monkeypatch.setenv(gate, "0")
        identity = _identity()
        prepared = tuple(prepare_batch(item) for item in _batches(identity.id))
        output = _output()
        record_property("artifacts", str(output.relative_to(ROOT)))
        _save(output, "fixture-first-batch.json", prepared[0].batch.model_dump(mode="json"))
        _save(output, "fixture-second-batch.json", prepared[1].batch.model_dump(mode="json"))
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
        missing = _maintenance(
            source,
            "SELECT count(*) FROM pg_database WHERE datname=%s OR oid=%s",
            (owned["database"], owned["oid"]),
        )
        sessions = _maintenance(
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
        receipt["database_diagnostics"] = _database_diagnostics(error)
    finally:
        receipt["finished_at"] = datetime.now(UTC).isoformat()
        if output is not None:
            try:
                _save(output, "receipt.json", receipt)
            except BaseException:
                if failure is None:
                    failure = AssertionError("MARKET_ALL_RANGE_ARTIFACT_WRITE_FAILED")
    if failure is not None:
        message = (
            UNKNOWN
            if _unknown(failure)
            else ("MARKET_ALL_RANGE_FAILED_AT_" + receipt["stage"].upper().replace("-", "_"))
        )
        pytest.fail(message, pytrace=False)
