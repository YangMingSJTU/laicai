"""Offline UI-API boundary tests; no socket, database, source or child process."""

import ast
import hashlib
import inspect
import json
import logging
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import current_worker_ui_preview as preview
import pytest
import test_current_worker_valuation_fixture as previous
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from laicai.execution import comparison_service, replay
from laicai.execution.models import SimulationAccount
from laicai.platform import alert_pages, incident_pages

NOW = previous.ANCHOR + timedelta(seconds=60)


def hashed(number):
    return f"{number:064x}"


@pytest.fixture
def prepared(monkeypatch, tmp_path):
    for key in list(preview.os.environ):
        if key.upper().startswith(("LAICAI_", "PG")) or key.upper().endswith("_PROXY"):
            monkeypatch.delenv(key)
    for key in preview.FLAGS:
        monkeypatch.setenv(key, "1")
    for gate in preview.GATES:
        monkeypatch.setenv("LAICAI_" + gate.upper(), "0")
    monkeypatch.setenv("LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED", "0")
    monkeypatch.setattr(preview, "ROOT", tmp_path)
    monkeypatch.setattr(preview, "utc_now", lambda: NOW)
    directory = tmp_path / "frontend" / "dist"
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text("<html>current TEST frontend</html>", encoding="utf-8")
    (directory / "assets" / "app.js").write_text("'built-test-asset'", encoding="utf-8")
    fixture = previous.descriptor()
    monkeypatch.setenv(
        "LAICAI_DATABASE_URL",
        "postgresql+psycopg://laicai:synthetic-password@127.0.0.1:15432/" + fixture["database"],
    )
    runtime = {
        key: {"contract": key, "hash": hashed(2)}
        for key in ("financial_environment", "valuation_environment", "comparison_environment")
    }
    monkeypatch.setattr(preview.coordinator, "runtime_environments", lambda: deepcopy(runtime))
    current = {
        "valuation_report_ids": {"strategy": hashed(3), "benchmark": hashed(4)},
        "comparison_report_id": hashed(5),
        "watermarks": {"strategy": 2, "benchmark": 3},
    }
    exports = {"json": hashed(6), "csv": hashed(7)}
    final = {
        "current": current,
        "financial": {"strategy": {"export_hashes": exports}},
        "comparison_export_hashes": deepcopy(exports),
    }
    value = {
        "contract": preview.CONTRACT,
        "schema_revision": preview.HEAD,
        "created_at": replay.encode(NOW),
        "api_origin": preview.ORIGIN,
        "identity": {
            "database": fixture["database"],
            "oid": 123,
            "owner": "laicai",
            "marker": "laicai-process-smoke-owner:" + "a" * 32,
            "schema_revision": preview.HEAD,
            "table_count": 72,
            "trigger_count": 112,
            "trigger_hash": hashed(8),
        },
        "fixture": fixture,
        "worker_started_after": replay.encode(previous.ANCHOR + timedelta(seconds=10)),
        "final_snapshot_hash": replay.digest(final),
        "assets": preview.asset_manifest(),
        "expected": {
            **{
                key: fixture["dividend"][key]
                for key in ("strategy_account_id", "benchmark_account_id", "pair_id")
            },
            "current": current,
            "export_hashes": {"strategy": deepcopy(exports), "comparison": deepcopy(exports)},
        },
        **runtime,
    }
    path = tmp_path / "ui-manifest.json"

    def save(new=None, *, raw=None):
        content = json.dumps(value if new is None else new).encode() if raw is None else raw
        path.write_bytes(content)
        monkeypatch.setenv(preview.HASH_VARIABLE, hashlib.sha256(content).hexdigest())
        return path

    save()
    return SimpleNamespace(value=value, path=path, save=save, final=final, directory=directory)


def fake_database(monkeypatch, prepared):
    calls, sessions, listeners = [], [], []
    engine = SimpleNamespace(dispose=lambda: calls.append("dispose"))
    monkeypatch.setattr(preview, "create_database_engine", lambda settings: engine)
    monkeypatch.setattr(
        preview, "event", SimpleNamespace(listen=lambda *args: listeners.append(args))
    )

    def identity(actual_engine, expected):
        assert actual_engine is engine
        assert listeners[0][:2] == (engine, "before_cursor_execute")
        assert expected == prepared.value["identity"]
        calls.append("identity")
        return expected

    @contextmanager
    def read_session(actual_engine):
        assert actual_engine is engine
        session = SimpleNamespace(closed=False)
        sessions.append(session)
        try:
            yield session
        finally:
            session.closed = True

    def retained(session, descriptor, now):
        assert not session.closed and now == NOW
        assert descriptor == prepared.value["fixture"]
        calls.append("retained")

    def snapshot(session, descriptor, *, started_at):
        assert not session.closed and descriptor == prepared.value["fixture"]
        assert started_at == previous.ANCHOR + timedelta(seconds=10)
        calls.append("snapshot")
        return deepcopy(prepared.final)

    monkeypatch.setattr(preview.coordinator, "identity", identity)
    monkeypatch.setattr(preview.coordinator, "read_session", read_session)
    monkeypatch.setattr(preview.fixture, "retained", retained)
    monkeypatch.setattr(preview.checks, "snapshot", snapshot)
    return SimpleNamespace(calls=calls, sessions=sessions, listeners=listeners, engine=engine)


def test_complete_manifest_is_bound_to_current_assets_descriptor_and_runtime(prepared):
    assert preview.load_manifest(prepared.path) == prepared.value
    assert set(prepared.value) == preview.KEYS and len(preview.KEYS) == 13
    assert set(preview.asset_manifest()) == {"index.html", "assets/app.js"}


@pytest.mark.parametrize("flag", preview.FLAGS)
def test_default_off_before_manifest_or_engine_io(monkeypatch, prepared, flag):
    monkeypatch.delenv(flag)
    with pytest.raises(preview.PreviewRejected, match="OPT_IN_REQUIRED"):
        preview.load_manifest(prepared.path.parent / "missing")


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.update(contract="current-worker-valuation/v1"),
        lambda v: v.update(schema_revision="0033_stock_profiles"),
        lambda v: v.update(api_origin="http://0.0.0.0:8043"),
        lambda v: v.update(created_at="2099-01-01T00:00:00Z"),
        lambda v: v.update(worker_started_after="2026-10-21T00:00:00Z"),
        lambda v: v.update(created_at="2026-10-20T16:00:00"),
        lambda v: v.update(extra="no"),
        lambda v: v["identity"].update(oid=True),
        lambda v: v["identity"].update(table_count=53),
        lambda v: v["identity"].update(trigger_count=70),
        lambda v: v["identity"].update(owner="postgres"),
        lambda v: v["identity"].update(database="laicai_local_20261020"),
        lambda v: v["identity"].update(marker="unowned"),
        lambda v: v.update(fixture=previous.descriptor("missing")),
        lambda v: v["expected"].update(strategy_account_id=v["expected"]["benchmark_account_id"]),
        lambda v: v["expected"]["current"]["watermarks"].update(strategy=True),
        lambda v: v["expected"]["current"].update(comparison_report_id="bad"),
        lambda v: v["expected"]["export_hashes"]["strategy"].update(csv="bad"),
        lambda v: v["financial_environment"].update(hash=hashed(90)),
        lambda v: v["assets"].update({"extra.js": hashed(1)}),
        lambda v: v["assets"].pop("index.html"),
    ],
)
def test_manifest_rejects_precise_contract_and_binding_changes(prepared, change):
    value = deepcopy(prepared.value)
    change(value)
    with pytest.raises(preview.PreviewRejected):
        preview.load_manifest(prepared.save(value))


@pytest.mark.parametrize(
    "raw",
    [
        b'{"contract":1,"contract":2}',
        b'{"value":NaN}',
        b'{"value":1.5}',
        b"x" * (preview.MAX_MANIFEST_BYTES + 1),
        b"",
        b"not-json",
    ],
    ids=["duplicate", "nonfinite", "float", "oversize", "empty", "invalid"],
)
def test_manifest_parser_is_bounded_and_not_coercing(prepared, raw):
    with pytest.raises(preview.PreviewRejected, match="MANIFEST_INVALID"):
        preview.load_manifest(prepared.save(raw=raw))


def test_manifest_hash_and_path_are_required(monkeypatch, prepared):
    monkeypatch.setenv(preview.HASH_VARIABLE, hashed(90))
    with pytest.raises(preview.PreviewRejected):
        preview.load_manifest(prepared.path)
    with pytest.raises(preview.PreviewRejected):
        preview.load_manifest("ui-manifest.json")


def test_asset_content_or_full_inventory_change_rejects(prepared):
    (prepared.directory / "assets" / "app.js").write_text("changed", encoding="utf-8")
    with pytest.raises(preview.PreviewRejected):
        preview.load_manifest(prepared.path)


def test_manifest_symlink_is_not_read(monkeypatch, prepared):
    original = preview.Path.is_symlink
    monkeypatch.setattr(
        preview.Path, "is_symlink", lambda path: path == prepared.path or original(path)
    )
    with pytest.raises(preview.PreviewRejected, match="MANIFEST_INVALID"):
        preview.load_manifest(prepared.path)


def test_dist_link_is_not_hashed(monkeypatch, prepared):
    original = preview.Path.is_junction
    monkeypatch.setattr(
        preview.Path,
        "is_junction",
        lambda path: path == prepared.directory / "assets" or original(path),
    )
    with pytest.raises(preview.PreviewRejected, match="ASSETS_INVALID"):
        preview.asset_manifest()


@pytest.mark.parametrize(
    "setting,value",
    [
        ("LAICAI_MARKET_COLLECTION_ENABLED", "1"),
        ("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "1"),
        ("LAICAI_FUND_PROFILES_ENABLED", "1"),
        ("LAICAI_STOCK_PROFILES_ENABLED", "1"),
        ("LAICAI_INCIDENT_MONITOR_ENABLED", "1"),
        ("LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED", "1"),
        ("PGOPTIONS", "-c search_path=public"),
        ("HTTPS_PROXY", "synthetic-proxy"),
        ("LAICAI_DATABASE_URL", "postgresql+psycopg://laicai:fake@127.0.0.1:15432/daily"),
        ("LAICAI_DATABASE_URL", "postgresql+psycopg://laicai:fake@127.0.0.1:5432/test"),
    ],
)
def test_ambient_sources_or_wrong_database_refused_before_engine(
    monkeypatch, prepared, setting, value
):
    monkeypatch.setenv(setting, value)
    with pytest.raises(preview.PreviewRejected, match="SETTINGS_INVALID"):
        preview.preview_settings(prepared.value)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "SELECT current_database()",
        "SHOW transaction_isolation",
        "SET TRANSACTION READ ONLY",
        "SELECT count(*) FROM public.simulation_accounts",
        "SELECT pg_catalog.to_regclass('public.simulation_accounts')",
        "SELECT a.id FROM simulation_accounts a FOR UPDATE",
        "SELECT a.id FROM simulation_accounts a FOR NO KEY UPDATE NOWAIT",
        "SELECT a.id FROM simulation_accounts a FOR SHARE",
        "SELECT EXISTS (SELECT 1 FROM accounts WHERE id IN (%(id_1)s))",
        "SELECT CAST(%(value)s AS JSONB)",
    ],
)
def test_normal_static_reads_and_financial_row_locks_remain(sql):
    preview.validate_sql(sql)


def test_actual_sqlalchemy_financial_lock_query_is_not_rewritten():
    sql = str(
        select(SimulationAccount)
        .where(SimulationAccount.id == "test")
        .with_for_update()
        .compile(dialect=postgresql.dialect())
    )
    assert "FOR UPDATE" in sql
    preview.validate_sql(sql)


def test_real_comparison_selected_queries_allow_distinct_on_without_rewriting():
    queries = []
    report = SimpleNamespace(recorded_at=NOW, as_of=NOW)

    def capture(statement):
        queries.append(str(statement.compile(dialect=postgresql.dialect())))

    def scalar(statement):
        capture(statement)
        return report

    def scalars(statement):
        capture(statement)
        return [report]

    selected = comparison_service._selected(
        SimpleNamespace(scalar=scalar, scalars=scalars),
        SimpleNamespace(id="00000000-0000-0000-0000-000000000002"),
        3,
        start_at=NOW - timedelta(days=5),
        end_at=NOW,
        known_at=NOW,
    )
    assert selected == {NOW: report} and len(queries) == 2
    assert queries[0].startswith("SELECT ") and "DISTINCT ON (" in queries[1]
    original = tuple(queries)
    for query in queries:
        preview.validate_sql(query)
    assert tuple(queries) == original


@pytest.mark.parametrize("module", [alert_pages, incident_pages], ids=["alerts", "incidents"])
def test_real_platform_database_identity_queries_are_pure_reads(module):
    database = "laicai_test_process_" + "a" * 32
    statements = []

    def capture(statement):
        sql = str(statement.compile(dialect=postgresql.dialect()))
        statements.append(sql)
        preview.validate_sql(sql)

    def scalar(statement):
        capture(statement)
        return database

    def execute(statement):
        capture(statement)
        return SimpleNamespace(one=lambda: (database, "laicai", "127.0.0.1", 15432))

    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database=database, username="laicai"))
        ),
        scalar=scalar,
        execute=execute,
    )
    result = module.database_identity(session, scope="fixture")
    assert preview._hash(result) and result != database
    assert statements == [
        "SELECT current_database()",
        "SELECT current_database(), current_user, host(inet_server_addr()), inet_server_port()",
    ]


def test_platform_literal_read_inventory_keeps_writer_and_lock_statements_denied():
    statements = []

    def visit(node, file, function="module"):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "text"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and type(node.args[0].value) is str
        ):
            sql = " ".join(node.args[0].value.split())
            if sql.split()[0].upper() in {"SELECT", "SHOW", "SET"}:
                statements.append((file, function, sql))
        for child in ast.iter_child_nodes(node):
            visit(child, file, function)

    for path in sorted((preview.ROOT / "backend/src/laicai/platform").rglob("*.py")):
        visit(ast.parse(path.read_text(encoding="utf-8")), path.name)
    # The shared database gate moved from incident_store to execution.subjects;
    # every remaining platform literal still passes the same closed inventory.
    # Current0050 adds two identity reads and four transaction settings. The
    # three new timeout/lock settings remain denied by the unchanged guard.
    assert len(statements) == 49
    operation_audit = {
        (file, function, sql)
        for file, function, sql in statements
        if file.startswith("operation_audit_")
    }
    assert operation_audit == {
        (
            "operation_audit_pages.py",
            "database_identity",
            "SELECT current_database(), current_user, "
            "(SELECT oid FROM pg_database WHERE datname=current_database()), "
            "host(inet_server_addr()), inet_server_port(), "
            "(SELECT version_num FROM public.alembic_version)",
        ),
        ("operation_audit_routes.py", "_read_call", "SET TRANSACTION READ ONLY"),
        ("operation_audit_routes.py", "_read_call", "SET LOCAL statement_timeout = '1500ms'"),
    }
    sensitive_access = {
        (file, function, sql)
        for file, function, sql in statements
        if file.startswith("sensitive_access_")
    }
    assert sensitive_access == {
        (
            "sensitive_access_pages.py",
            "database_identity",
            "SELECT current_database(), current_user, "
            "(SELECT oid FROM pg_database WHERE datname=current_database()), "
            "host(inet_server_addr()), inet_server_port(), "
            "(SELECT version_num FROM public.alembic_version)",
        ),
        ("sensitive_access_routes.py", "_read_call", "SET TRANSACTION READ ONLY"),
        ("sensitive_access_routes.py", "_read_call", "SET LOCAL statement_timeout = '1500ms'"),
        (
            "sensitive_access_store.py",
            "database_identity",
            "SELECT current_database(), current_user, "
            "(SELECT oid FROM pg_database WHERE datname=current_database()), "
            "host(inet_server_addr()), inet_server_port(), "
            "(SELECT version_num FROM public.alembic_version)",
        ),
        ("sensitive_access_store.py", "persist_event", "SET LOCAL statement_timeout = '500ms'"),
        ("sensitive_access_store.py", "persist_event", "SET LOCAL lock_timeout = '100ms'"),
    }
    denied = set()
    for file, function, sql in statements:
        try:
            preview.validate_sql(sql)
        except preview.PreviewRejected:
            denied.add((file, function, sql))
    expected = {
        ("operation_audit_routes.py", "_read_call", "SET LOCAL statement_timeout = '1500ms'"),
        ("incident_collection.py", "publish_once", "SET LOCAL statement_timeout = '10s'"),
        ("incident_collection.py", "publish_once", "SET LOCAL search_path = public"),
        (
            "incident_collection.py",
            "publish_once",
            "SELECT pg_try_advisory_xact_lock(91817, 20261016)",
        ),
        ("incident_routes.py", "acknowledge_incident", "SET LOCAL statement_timeout = '10s'"),
        ("incident_store.py", "_lock", "SELECT pg_advisory_xact_lock(:class_id, :object_id)"),
        (
            "security_audit_routes.py",
            "get_security_audit",
            "SET LOCAL statement_timeout = '1500ms'",
        ),
        (
            "security_audit_store.py",
            "append_event",
            "SELECT pg_advisory_xact_lock(:class_id,:object_id)",
        ),
        ("security_audit_store.py", "persist_event", "SET LOCAL statement_timeout = '1500ms'"),
        ("security_audit_store.py", "persist_event", "SET LOCAL lock_timeout = '250ms'"),
        ("sensitive_access_routes.py", "_read_call", "SET LOCAL statement_timeout = '1500ms'"),
        ("sensitive_access_store.py", "persist_event", "SET LOCAL statement_timeout = '500ms'"),
        ("sensitive_access_store.py", "persist_event", "SET LOCAL lock_timeout = '100ms'"),
        ("task_source_delivery.py", "consume_once", "SET LOCAL statement_timeout = '10s'"),
        ("task_source_delivery.py", "consume_once", "SET LOCAL search_path = public"),
        (
            "task_source_delivery.py",
            "consume_once",
            "SELECT pg_try_advisory_xact_lock(91817,20261016)",
        ),
    }
    assert denied == expected
    # Every current normal HTTP read family is represented, not just one alert query.
    assert {
        ("alert_pages.py", "database_identity"),
        ("alert_routes.py", "get_alerts"),
        ("health.py", "database_health"),
        ("incident_pages.py", "database_identity"),
        ("incident_routes.py", "get_incidents"),
        ("incident_monitor_routes.py", "get_incident_monitor"),
        ("incident_timeline_routes.py", "get_incident_events"),
        ("scan_routes.py", "get_scans"),
        ("scans.py", "load_scans"),
        ("security_audit_routes.py", "get_security_audit"),
        ("security_audit_store.py", "database_identity"),
    }.issubset({(file, function) for file, function, _ in statements})


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT public.host(inet_server_addr())",
        "SELECT host(pg_sleep(1))",
        "SELECT host(unknown_writer())",
        "SELECT inet_server_port(); DELETE FROM accounts",
    ],
)
def test_pure_connection_metadata_functions_do_not_allow_nested_writes(sql):
    with pytest.raises(preview.PreviewRejected, match="SQL_REFUSED"):
        preview.validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT ON (id) FROM reports",
        "SELECT DISTINCT public.on(id) FROM reports",
        "SELECT DISTINCT ON (pg_sleep(1)) id FROM reports",
        "SELECT DISTINCT ON (write_financial_fact()) id FROM reports",
        "SELECT DISTINCT ON (id) write_financial_fact() FROM reports",
        "SELECT DISTINCT ON (id) id INTO copied FROM reports",
    ],
)
def test_distinct_on_does_not_admit_unknown_functions_or_write_side_effects(sql):
    assert "on" not in preview._FUNCTIONS | preview._SYNTAX
    with pytest.raises(preview.PreviewRejected, match="SQL_REFUSED"):
        preview.validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO a VALUES (1)",
        "UPDATE a SET value=1",
        "DELETE FROM a",
        "DROP TABLE a",
        "SELECT * INTO copied FROM a",
        "SELECT nextval('seq')",
        "SELECT setval('seq',1)",
        "SELECT pg_advisory_xact_lock(1)",
        "SELECT pg_sleep(1)",
        "SELECT set_config('search_path','public',false)",
        "SELECT pg_terminate_backend(1)",
        "SELECT write_financial_fact()",
        "SELECT public.count(*)",
        'SELECT "writer"()',
        "SELECT 1; DELETE FROM a",
        "SELECT 1;;",
        "SELECT 1 -- hidden",
        "SELECT /*x*/ 1",
        "WITH changed AS (DELETE FROM a RETURNING *) SELECT * FROM changed",
        "SET search_path=public",
        "SELECT dblink_exec('x','x')",
        "SELECT $$unsafe$$",
    ],
)
def test_write_and_side_effect_attempts_fail_closed(sql):
    with pytest.raises(preview.PreviewRejected, match="SQL_REFUSED"):
        preview.validate_sql(sql)


def test_sql_counter_contains_no_sql_or_file_sink():
    boundary = preview.SQLBoundary()
    boundary(None, None, "SELECT 1")
    with pytest.raises(preview.PreviewRejected):
        boundary(None, None, "SELECT pg_sleep(1)")
    assert boundary.counters() == {"write_attempts": 1, "sql_statements": 2}
    assert not hasattr(boundary, "statements")


def test_normal_app_has_only_test_diagnostic_and_readonly_method_boundary(monkeypatch, prepared):
    fake = fake_database(monkeypatch, prepared)
    app = preview.create_preview(prepared.path)
    assert fake.calls == ["identity", "retained", "snapshot"]
    assert all(session.closed for session in fake.sessions)
    expected_sha = preview.os.environ[preview.HASH_VARIABLE]
    monkeypatch.setenv(preview.HASH_VARIABLE, hashed(90))
    with TestClient(app) as client:
        assert app.state.engine is fake.engine
        assert app.state.settings.market_collection_enabled is False
        assert app.state.incident_monitor_runtime.enabled is False
        response = client.get("/__acceptance/current-worker-ui")
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "contract": preview.CONTRACT,
            "manifest_sha256": expected_sha,
            "database": prepared.value["identity"]["database"],
            "oid": 123,
            "snapshot_hash": prepared.value["final_snapshot_hash"],
            "write_attempts": 0,
            "sql_statements": 0,
        }
        assert "current TEST frontend" in client.get("/").text
        assert "built-test-asset" in client.get("/assets/app.js").text
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            result = client.request(method, "/api/v1/simulation/accounts")
            assert result.status_code == 405 and result.headers["allow"] == "GET, HEAD"
        assert client.get("/api/v1/unknown").status_code == 404
        paths = set(app.openapi()["paths"])
        assert any("valuation" in path for path in paths)
        assert any("comparison" in path for path in paths)
    assert fake.calls[-1] == "dispose"
    app.state.acceptance_dispose()
    assert fake.calls.count("dispose") == 1
    assert logging.getLogger("sqlalchemy.engine").level == logging.WARNING


@pytest.mark.parametrize("failing", ["identity", "retained", "snapshot"])
def test_preflight_failure_disposes_and_never_constructs_app(monkeypatch, prepared, failing):
    fake = fake_database(monkeypatch, prepared)
    module = {
        "identity": preview.coordinator,
        "retained": preview.fixture,
        "snapshot": preview.checks,
    }[failing]

    def fail(*args, **kwargs):
        raise ValueError("SENSITIVE synthetic exception not printed")

    monkeypatch.setattr(module, failing, fail)
    with pytest.raises(preview.PreviewRejected, match="^CURRENT_UI_PREFLIGHT_FAILED$"):
        preview.create_preview(prepared.path)
    assert fake.calls[-1] == "dispose"


def test_actual_snapshot_change_is_not_adopted(monkeypatch, prepared):
    fake = fake_database(monkeypatch, prepared)
    prepared.final["changed"] = True
    with pytest.raises(preview.PreviewRejected, match="SNAPSHOT_CHANGED"):
        preview.create_preview(prepared.path)
    assert fake.calls[-1] == "dispose"


def test_asset_drift_during_preflight_is_rechecked(monkeypatch, prepared):
    fake = fake_database(monkeypatch, prepared)
    original = preview.checks.snapshot

    def change(*args, **kwargs):
        result = original(*args, **kwargs)
        (prepared.directory / "extra.js").write_text("changed", encoding="utf-8")
        return result

    monkeypatch.setattr(preview.checks, "snapshot", change)
    with pytest.raises(preview.PreviewRejected, match="ASSETS_INVALID"):
        preview.create_preview(prepared.path)
    assert fake.calls[-1] == "dispose"


def test_unknown_disposal_is_not_success(monkeypatch, prepared):
    fake = fake_database(monkeypatch, prepared)

    def fail():
        raise RuntimeError("not-safe")

    fake.engine.dispose = fail
    monkeypatch.setattr(preview.coordinator, "identity", lambda *a: fail())
    with pytest.raises(preview.PreviewRejected, match="ENGINE_CLEANUP_UNCONFIRMED"):
        preview.create_preview(prepared.path)


def test_server_is_fixed_loopback_and_disposes_even_before_startup(monkeypatch):
    import uvicorn

    calls = []
    app = SimpleNamespace(state=SimpleNamespace(acceptance_dispose=lambda: calls.append("dispose")))
    monkeypatch.setattr(preview, "create_preview", lambda path: app)

    def config(application, **kwargs):
        assert application is app
        assert kwargs == {
            "host": "127.0.0.1",
            "port": 8043,
            "log_config": None,
            "log_level": None,
            "access_log": False,
            "proxy_headers": False,
            "lifespan": "on",
            "ws": "none",
        }
        return app

    def server(config):
        return SimpleNamespace(started=False, lifespan=SimpleNamespace(), run=lambda: None)

    monkeypatch.setattr(uvicorn, "Config", config)
    monkeypatch.setattr(uvicorn, "Server", server)
    with pytest.raises(preview.PreviewRejected, match="SERVER_FAILED"):
        preview.serve("unused")
    assert calls == ["dispose"]


def test_server_constructor_failure_disposes_before_any_listen(monkeypatch):
    import uvicorn

    calls = []
    app = SimpleNamespace(state=SimpleNamespace(acceptance_dispose=lambda: calls.append("dispose")))
    monkeypatch.setattr(preview, "create_preview", lambda path: app)

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic server configuration failure")

    monkeypatch.setattr(uvicorn, "Config", fail)
    with pytest.raises(RuntimeError):
        preview.serve("unused")
    assert calls == ["dispose"]


def test_explicit_cli_only_and_safe_failure(monkeypatch, capsys):
    assert preview.main([]) == 2
    monkeypatch.setattr(preview, "configure_safe_logging", lambda: None)

    def fail(path):
        raise RuntimeError("SENSITIVE exception")

    monkeypatch.setattr(preview, "serve", fail)
    assert preview.main(["--ui-manifest", "absolute-by-parent"]) == 1
    assert "SENSITIVE" not in capsys.readouterr().err


def test_main_preserves_unknown_preflight_original_type_and_six_safe_locations(
    monkeypatch, prepared, capsys
):
    fake = fake_database(monkeypatch, prepared)
    monkeypatch.setattr(preview, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(preview, "serve", preview.create_preview)

    def original_identity_failure(*args, **kwargs):
        raise ValueError("postgresql://user:SECRET@remote/db SELECT secret FROM private")

    monkeypatch.setattr(preview.coordinator, "identity", original_identity_failure)
    assert preview.main(["--ui-manifest", str(prepared.path)]) == 1
    raw = capsys.readouterr().err
    assert all(secret not in raw for secret in ("SECRET", "postgresql://", "SELECT", "private"))
    value = json.loads(raw)
    assert value["contract"] == "current-worker-ui-failure/v1"
    failure = value["failure"]
    assert failure["code"] == "CURRENT_UI_PREFLIGHT_FAILED"
    assert failure["type"] == "value_error" and failure["stage"] == "identity"
    assert 1 <= len(failure["locations"]) <= 6
    assert failure["locations"][-1]["function"] == "original_identity_failure"
    for location in failure["locations"]:
        assert set(location) == {"file", "function", "line"}
        assert location["file"].startswith("backend/tests/")
        assert type(location["line"]) is int and location["line"] > 0
    assert fake.calls[-1] == "dispose"


def test_sql_refusal_origin_survives_an_outer_generic_snapshot_exception(
    monkeypatch, prepared, capsys
):
    fake = fake_database(monkeypatch, prepared)
    monkeypatch.setattr(preview, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(preview, "serve", preview.create_preview)

    def outer_snapshot(*args, **kwargs):
        try:
            fake.listeners[0][2](None, None, "SELECT nextval('SECRET_SEQUENCE')")
        except preview.PreviewRejected:
            raise RuntimeError("hidden original SQL and SECRET_SEQUENCE") from None

    monkeypatch.setattr(preview.checks, "snapshot", outer_snapshot)
    assert preview.main(["--ui-manifest", str(prepared.path)]) == 1
    raw = capsys.readouterr().err
    assert "SECRET_SEQUENCE" not in raw and "SELECT" not in raw
    failure = json.loads(raw)["failure"]
    assert failure["stage"] == "final_snapshot"
    assert failure["code"] == "CURRENT_UI_PREFLIGHT_FAILED"
    assert failure["source_code"] == "CURRENT_UI_SQL_REFUSED"
    assert any(item["function"] == "validate_sql" for item in failure["locations"])
    assert len(failure["locations"]) <= 6


def test_diagnostic_never_formats_custom_exception_names_arguments_or_locals():
    class SECRET_CUSTOM_EXCEPTION(RuntimeError):
        def __str__(self):
            raise AssertionError("exception formatting is forbidden")

    try:
        raise SECRET_CUSTOM_EXCEPTION("SECRET argument", {"url": "SECRET_URL"})
    except SECRET_CUSTOM_EXCEPTION as error:
        error.code = "SECRET_CODE"
        error._safe_origin = {"type": "SECRET_METADATA"}
        value = preview.safe_failure(error)
    raw = json.dumps(value)
    assert "SECRET" not in raw
    assert value["type"] == "runtime_error"
    assert "code" not in value and value["stage"] == "entry"


def test_safe_locations_are_capped_even_for_deep_project_tracebacks():
    def descend(depth):
        if depth:
            return descend(depth - 1)
        raise KeyError("SECRET_KEY")

    try:
        descend(20)
    except KeyError as error:
        value = preview.safe_failure(error)
    assert value["type"] == "key_error" and len(value["locations"]) == 6
    assert "SECRET_KEY" not in json.dumps(value)


def test_diagnostic_failure_cannot_skip_owned_engine_cleanup(monkeypatch, prepared):
    fake = fake_database(monkeypatch, prepared)

    def original_failure(*args, **kwargs):
        raise ValueError("SECRET original failure")

    def diagnostic_failure(*args, **kwargs):
        raise RuntimeError("SECRET diagnostic failure")

    monkeypatch.setattr(preview.coordinator, "identity", original_failure)
    monkeypatch.setattr(preview, "_diagnostic_origin", diagnostic_failure)
    with pytest.raises(preview.PreviewRejected, match="CURRENT_UI_PREFLIGHT_FAILED") as caught:
        preview.create_preview(prepared.path)
    assert fake.calls[-1] == "dispose"
    assert preview.safe_failure(caught.value) == {
        "type": "unexpected",
        "locations": [],
        "stage": "identity",
        "code": "CURRENT_UI_PREFLIGHT_FAILED",
    }


def test_unknown_cleanup_wins_over_diagnostic_failure(monkeypatch, prepared):
    fake = fake_database(monkeypatch, prepared)

    def fail(*args, **kwargs):
        raise RuntimeError("SECRET error must not be formatted")

    monkeypatch.setattr(preview.coordinator, "identity", fail)
    monkeypatch.setattr(preview, "_diagnostic_origin", fail)
    fake.engine.dispose = fail
    with pytest.raises(preview.PreviewRejected, match="ENGINE_CLEANUP_UNCONFIRMED"):
        preview.create_preview(prepared.path)


def test_preview_never_starts_worker_collects_or_rewrites_financial_handlers():
    tree = ast.parse(inspect.getsource(preview))
    text = inspect.getsource(preview)
    calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert not any("Popen" in call or "worker.main" in call or "collect" in call for call in calls)
    assert "patch(" not in text and "default_transaction_read_only" not in text
    assert "with_for_update" not in text
