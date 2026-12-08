"""Opt-in owned PG + ASGI baseline, not TCP/browser or full capacity acceptance."""

import hashlib
import math
import os
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter_ns
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from current_worker_restore_checks import snapshot as catalog_snapshot
from fastapi.testclient import TestClient
from market_seal_performance_support import long_batch
from process_database_support import _settings as database_settings
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_market_all_range_pg import _bytes, _shape
from test_market_coverage_pg import GATES, _identity, _readonly

from laicai.market import catalog
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.pipeline import commit_observation, prepare_batch

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_MARKET_SEAL_PERFORMANCE_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_MARKET_SEAL_PERFORMANCE_TEST_ADMIN_URL"
PLACEHOLDER = "laicai_test_market_seal_performance_admin"
OUTPUT = "LAICAI_MARKET_SEAL_PERFORMANCE_PG_OUTPUT"
UNKNOWN = "MARKET_SEAL_PERFORMANCE_CLEANUP_UNCONFIRMED"
WARMUPS = 3
SAMPLES = 20
MEMBERS = 1250
MAX_HTTP = 4 * 1024 * 1024


class CleanupUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


class RequestFailed(RuntimeError):
    def __init__(self, elapsed_ns):
        self.elapsed_ns = elapsed_ns
        super().__init__("MARKET_SEAL_PERFORMANCE_REQUEST_FAILED")


def _require(condition):
    if not condition:
        raise AssertionError("MARKET_SEAL_PERFORMANCE_CHECK_FAILED")


def _unknown(error, seen=None):
    if error is None:
        return False
    seen = set() if seen is None else seen
    if id(error) in seen or len(seen) >= 64:
        return True
    seen.add(id(error))
    if isinstance(error, CleanupUnconfirmed):
        return True
    children = error.exceptions if isinstance(error, BaseExceptionGroup) else ()
    return any(_unknown(item, seen) for item in (*children, error.__cause__, error.__context__))


def _final_error(primary, cleanup_failed):
    if _unknown(primary):
        return primary if isinstance(primary, CleanupUnconfirmed) else CleanupUnconfirmed()
    return CleanupUnconfirmed() if cleanup_failed else primary


def _save(output, name, value):
    raw = value if type(value) is bytes else _bytes(value)
    with (output / name).open("xb") as stream:
        _require(stream.write(raw) == len(raw))
    return hashlib.sha256(raw).hexdigest()


def _output():
    output = (
        Path(os.environ[OUTPUT])
        if OUTPUT in os.environ
        else ROOT
        / "artifacts"
        / (
            "market-seal-performance-pg-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-")
            + uuid4().hex
        )
    )
    _require(output.is_absolute() and output.parent.is_dir() and not output.exists())
    _require(output.resolve().is_relative_to((ROOT / "artifacts").resolve()))
    for parent in (output.parent, *output.parent.parents):
        _require(not parent.is_symlink() and not parent.is_junction())
    output.mkdir(exist_ok=False)
    return output


def _settings():
    _require(all(os.environ.get(flag) == "1" for flag in FLAGS))
    _require(not any(key.upper().startswith("PG") for key in os.environ))
    try:
        url = make_url(os.environ.get(ADMIN, ""))
        valid = (
            (url.drivername, url.host, url.port, url.username, url.database)
            == ("postgresql+psycopg", "127.0.0.1", 15432, "laicai", PLACEHOLDER)
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    _require(valid)
    return Settings(
        database_url=SecretStr(os.environ[ADMIN]),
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


def _statistics(samples):
    _require(len(samples) == SAMPLES)
    values = [item["elapsed_ns"] for item in samples]
    _require(all(type(value) is int and value > 0 for value in values))
    ordered = sorted(values)
    rank = math.ceil(0.95 * len(values))
    return {
        "samples": len(values),
        "quantile": "nearest-rank-no-interpolation",
        "p95_rank": rank,
        "p95_ns": ordered[rank - 1],
        "p50_ns": ordered[math.ceil(0.5 * len(values)) - 1],
        "min_ns": ordered[0],
        "max_ns": ordered[-1],
    }


@contextmanager
def _count_sql(engine):
    """Passive event capture only: no SHOW, FP or extra SQL in measured requests."""
    statements = []

    def count(_connection, _cursor, statement, _parameters, *_args):
        statements.append(" ".join(statement.upper().split()))

    event.listen(engine, "before_cursor_execute", count)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", count)


def _timed(client, path, query):
    start = perf_counter_ns()
    try:
        response = client.get(path, params=query)
        raw = response.content
    except Exception:
        raise RequestFailed(perf_counter_ns() - start) from None
    elapsed = perf_counter_ns() - start
    return response, raw, elapsed


def _request(env, group, number, *, warmup=False, guarded=False):
    path, query = env.endpoints[group]
    leaf = f"{group}-{'guard' if guarded else 'warmup' if warmup else 'sample'}-{number:02d}"
    started = datetime.now(UTC).isoformat()
    # SQL witnesses intentionally use a separate untimed representative request.
    capture = _readonly if guarded else _count_sql
    try:
        with capture(env.api_engine) as statements:
            response, raw, elapsed = _timed(env.client, path, query)
    except RequestFailed as error:
        record = {
            "group": group,
            "path": path,
            "query": query,
            "warmup": warmup,
            "guarded_untimed": guarded,
            "started_at": started,
            "finished_at": datetime.now(UTC).isoformat(),
            "elapsed_ns": error.elapsed_ns,
            "status": None,
            "reason_code": "MARKET_SEAL_PERFORMANCE_REQUEST_FAILED",
            "sql_count": len(statements),
        }
        env.receipt["requests"].append(record)
        _save(env.output, leaf + "-receipt.json", record)
        raise
    _require(type(raw) is bytes and len(raw) <= MAX_HTTP)
    body_hash = _save(env.output, leaf + "-body.json", raw)
    record = {
        "group": group,
        "path": path,
        "query": query,
        "warmup": warmup,
        "guarded_untimed": guarded,
        "started_at": started,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_ns": elapsed,
        "status": response.status_code,
        "headers": dict(response.headers),
        "bytes": len(raw),
        "body_file": leaf + "-body.json",
        "body_sha256": body_hash,
        "sql_count": len(statements),
        "sql_fingerprints": dict(
            sorted(Counter(hashlib.sha256(sql.encode()).hexdigest() for sql in statements).items())
        ),
    }
    if guarded:
        record["sql"] = statements
    env.receipt["requests"].append(record)
    _save(env.output, leaf + "-receipt.json", record)
    # Capture raw failures before semantic assertions; never discard slow/error samples.
    _require(response.status_code == 200)
    _require(response.headers.get("cache-control") == "no-store")
    body = response.json()
    context = body["view_context"]
    _require(context == env.view_context)
    _require(context["snapshot_id"] == env.publication.snapshot_id)
    if group == "overview":
        _require(body["quote"]["raw_hash"] == env.prepared.batch.bars[-1].raw_hash)
        _require(body["provenance"]["calendar_id"] == env.prepared.calendar_hash)
    else:
        _require(body["coverage"]["anchor"] == {"kind": "etf", "view_context": context})
        _require(body["coverage"]["range"]["observed_count"] == MEMBERS)
        _require(body["coverage"]["range"]["expected_count"] == MEMBERS)
        expected = env.prepared.batch.bars
        if group == "3m":
            from laicai.market.history import subtract_months

            first = subtract_months(env.prepared.batch.decision_date, 3)
            expected = [bar for bar in expected if bar.trading_date >= first]
        _require([row["raw_hash"] for row in body["items"]] == [bar.raw_hash for bar in expected])
    return body, record


def _maintenance(source, statement, parameters):
    with psycopg.connect(
        database_settings(source, "postgres").psycopg_conninfo(), connect_timeout=3
    ) as connection:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")
            return connection.execute(statement, parameters).fetchone()


def _exercise(lease, output, receipt, monkeypatch):
    from laicai.main import create_app

    engine = create_database_engine(lease.settings)
    env = SimpleNamespace(engine=engine, output=output, receipt=receipt)
    context, entered, primary, api_pool = None, False, None, None
    before = None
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
        _require(owned["database"] == lease.name and owned["owner"] == "laicai")
        receipt["owned"] = owned
        _save(output, "owned-identity.json", owned)
        identity = _identity()
        monkeypatch.setattr(catalog, "configured_instruments", lambda: [identity])
        prepared = prepare_batch(long_batch(identity.id, count=MEMBERS))
        with Session(engine) as session, session.begin():
            session.add(Instrument(**identity.model_dump(mode="json")))
            session.flush()
            publication = commit_observation(
                session,
                prepared,
                run_id="test-seal-performance-" + uuid4().hex,
                attempt=1,
                observed_at=prepared.batch.cutoff + timedelta(seconds=1),
            )
        env.prepared, env.publication = prepared, publication
        _save(output, "original-batch.json", prepared.batch.model_dump(mode="json"))
        receipt["snapshot_id"] = publication.snapshot_id
        receipt["calendar_id"] = prepared.calendar_hash
        receipt["instrument_id"] = identity.id
        before = catalog_snapshot(engine)
        _shape(before)
        _save(output, "catalog-before.json", before)
        context = TestClient(create_app(lease.settings))
        try:
            env.client = context.__enter__()
        except BaseException:
            raise CleanupUnconfirmed() from None
        entered = True
        env.api_engine = env.client.app.state.engine
        api_pool = env.api_engine.pool
        root = f"/api/v1/instruments/{identity.id}"
        # Capture a context before timed samples, not a fabricated public token.
        first = env.client.get(root + "/overview")
        _save(output, "initial-overview.json", first.content)
        _require(first.status_code == 200 and first.headers.get("cache-control") == "no-store")
        context_id = first.json()["view_context"]["id"]
        env.view_context = first.json()["view_context"]
        env.endpoints = {
            "all": (root + "/bars", {"interval": "all", "view_context": context_id}),
            "3m": (root + "/bars", {"interval": "3m", "view_context": context_id}),
            "overview": (root + "/overview", {}),
        }
        receipt["groups"] = {}
        for group in env.endpoints:
            for number in range(WARMUPS):
                _request(env, group, number, warmup=True)
            samples = [_request(env, group, number)[1] for number in range(SAMPLES)]
            receipt["groups"][group] = {
                **_statistics(samples),
                "sql_counts": [row["sql_count"] for row in samples],
                "response_bytes": [row["bytes"] for row in samples],
                "passive_sql_capture_overhead_included": True,
            }
            _request(env, group, 0, guarded=True)
        _require(catalog_snapshot(engine) == before)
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
        if before is not None:
            try:
                after = catalog_snapshot(engine)
                _save(output, "catalog-after.json", after)
                _require(after == before)
            except BaseException as error:
                if primary is None:
                    primary = error
        try:
            _require(engine.pool.checkedout() == 0)
            engine.dispose()
            receipt["engine_disposed"] = True
        except BaseException:
            cleanup_failed = True
        primary = _final_error(primary, cleanup_failed)
        if primary is not None:
            raise primary


@pytest.mark.parametrize(
    "bad",
    [[], [{"elapsed_ns": 1}] * 19, [{"elapsed_ns": 0}] * 20, [{"elapsed_ns": float("nan")}] * 20],
)
def test_performance_statistics_reject_missing_or_nonpositive_samples(bad):
    with pytest.raises(AssertionError, match="MARKET_SEAL_PERFORMANCE_CHECK_FAILED"):
        _statistics(bad)


def test_performance_p95_uses_twentieth_sample_set_nineteenth_rank_not_interpolation():
    samples = [{"elapsed_ns": number} for number in range(20, 0, -1)]
    result = _statistics(samples)
    assert result["p95_rank"] == result["p95_ns"] == 19
    assert result["p50_ns"] == 10 and result["max_ns"] == 20
    assert samples[0]["elapsed_ns"] == 20


def test_performance_timer_includes_complete_content_not_json_hash_or_disk(monkeypatch):
    events, ticks = [], iter([100, 170])

    class Response:
        @property
        def content(self):
            events.append("complete-content")
            return b"{}"

    def get(*_args, **_kwargs):
        events.append("client-get")
        return Response()

    def clock():
        events.append("monotonic-clock")
        return next(ticks)

    monkeypatch.setitem(globals(), "perf_counter_ns", clock)
    _, raw, elapsed = _timed(SimpleNamespace(get=get), "/bounded", {})
    assert raw == b"{}" and elapsed == 70
    assert events == ["monotonic-clock", "client-get", "complete-content", "monotonic-clock"]


def test_performance_cleanup_unknown_dominates_secondary_or_nested_failures():
    unknown = CleanupUnconfirmed()
    assert _final_error(unknown, True) is unknown
    assert isinstance(_final_error(ExceptionGroup("closed", [unknown]), False), CleanupUnconfirmed)
    assert isinstance(_final_error(ValueError("not-rendered"), True), CleanupUnconfirmed)


def test_performance_failed_request_keeps_elapsed_sample_without_private_exception(monkeypatch):
    saved = []

    @contextmanager
    def capture(_engine):
        yield ["SELECT 1"]

    def fail(*_args):
        raise RequestFailed(57)

    monkeypatch.setitem(globals(), "_count_sql", capture)
    monkeypatch.setitem(globals(), "_timed", fail)
    monkeypatch.setitem(globals(), "_save", lambda _out, name, value: saved.append((name, value)))
    env = SimpleNamespace(
        endpoints={"all": ("/bounded", {})},
        api_engine=None,
        client=None,
        output=None,
        receipt={"requests": []},
    )
    with pytest.raises(RequestFailed, match="MARKET_SEAL_PERFORMANCE_REQUEST_FAILED"):
        _request(env, "all", 0)
    assert saved[0][0] == "all-sample-00-receipt.json"
    assert env.receipt["requests"] == [saved[0][1]]
    assert saved[0][1]["elapsed_ns"] == 57 and saved[0][1]["status"] is None


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in FLAGS),
    reason="Explicit seal-performance PG and isolated owned TEST flags required",
)
def test_owned_market_seal_asgi_baseline_has_complete_inputs_and_no_read_writes(
    monkeypatch, record_property
):
    receipt = {
        "contract": "market-seal-performance-pg/v1",
        "status": "not_completed",
        "started_at": datetime.now(UTC).isoformat(),
        "requests": [],
        "members": MEMBERS,
        "clock": "normal-read-clock-historical-synthetic-publication",
        "transport": "in-process-TestClient-ASGI-not-TCP-or-browser",
        "fixture": "one-TEST-ETF-natural-day-sessions-not-real-trading-history",
        "resource_limits": {"cpu_enforced": False, "memory_enforced": False},
        "scope": "baseline-not-P95-SLA-or-50-instruments-10-strategies-10-accounts",
    }
    output, failure = None, None
    try:
        source = _settings()
        for gate in GATES:
            monkeypatch.setenv(gate, "0")
        output = _output()
        record_property("artifacts", str(output.relative_to(ROOT)))
        with isolated_process_database(
            source, preserve_on_error_codes=frozenset({UNKNOWN})
        ) as lease:
            _exercise(lease, output, receipt, monkeypatch)
            try:
                _require(
                    _maintenance(
                        source,
                        "SELECT count(*) FROM pg_stat_activity WHERE datname=%s",
                        (lease.name,),
                    )
                    == (0,)
                )
            except BaseException:
                raise CleanupUnconfirmed() from None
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
        receipt.update(status="passed", database_removed=True, cleanup_confirmed=True)
    except BaseException as error:
        failure = error
        receipt.update(
            status="unconfirmed" if _unknown(error) else "failed",
            reason_code=UNKNOWN if _unknown(error) else "MARKET_SEAL_PERFORMANCE_FAILED",
        )
    finally:
        receipt["finished_at"] = datetime.now(UTC).isoformat()
        if output is not None:
            _save(output, "receipt.json", receipt)
    if failure is not None:
        raise failure
