"""Pure/mock checks for the fixed normal-lifespan API child; no resources run."""

import asyncio
import copy
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import current_api_monitor_child as child
import current_api_monitor_process as process
import psycopg
import pytest
import uvicorn

from laicai.platform import database
from laicai.platform.incident_monitor_state import MonitorRuntime

PRIVATE = "private-child-error-never-print-this"
NAME = "laicai_test_process_" + "a" * 32


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    # CLI dispatch tests do not own process-global warning/logging hooks.
    monkeypatch.setattr(child, "configure_safe_logging", Mock())
    monkeypatch.setattr(process.socket, "socket", Mock(side_effect=AssertionError("socket")))
    monkeypatch.setattr(process.subprocess, "Popen", Mock(side_effect=AssertionError("Popen")))
    monkeypatch.setattr(psycopg, "connect", Mock(side_effect=AssertionError("DB")))
    monkeypatch.setattr(database, "create_database_engine", Mock(side_effect=AssertionError("DB")))
    monkeypatch.setattr(child, "create_database_engine", Mock(side_effect=AssertionError("DB")))

    # Async scheduling only: a selector without the usual socketpair wake pipe.
    # No network sockets, IO registrations, executor or subprocess is permitted.
    class PureLoop(asyncio.SelectorEventLoop):
        def __init__(self):
            super().__init__(
                selector=SimpleNamespace(
                    select=lambda timeout: [], close=lambda: None, get_map=lambda: {}
                )
            )

        def _make_self_pipe(self):
            pass

        def _close_self_pipe(self):
            pass

    original_run = asyncio.run
    monkeypatch.setattr(
        asyncio, "run", lambda coroutine: original_run(coroutine, loop_factory=PureLoop)
    )


@pytest.fixture
def manifest(tmp_path):
    value = {
        "contract": process.CONTRACT,
        "identity": {
            "database": NAME,
            "oid": 123,
            "owner": "laicai",
            "marker": "laicai-process-smoke-owner:" + "b" * 32,
            "schema_revision": process.HEAD,
            "table_count": 72,
            "trigger_count": 112,
            "trigger_hash": "c" * 64,
        },
        "api_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "stop_nonce": "d" * 64,
        "startup_catalog": {
            "logical": {"mock": "pure-shape-not-PG"},
            "protection_and_sequences": {
                "schema_revision": process.HEAD,
                "table_count": 72,
                "triggers": {"count": 112},
                "sequences": {"count": 13},
            },
        },
        "static_catalog": {"index.html": "e" * 64},
        "created_at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat(),
    }
    path = tmp_path / "api-manifest.json"
    path.write_bytes(process.json_bytes(value))
    return SimpleNamespace(path=path, value=value, digest=process.digest_bytes(path.read_bytes()))


@pytest.fixture
def environment(monkeypatch, manifest):
    class ChildEnvironment(dict):
        def __setitem__(self, key, value):
            # pytest updates its own current-test marker at test-call entry. It
            # is not part of the minimal real child environment under test.
            if key != "PYTEST_CURRENT_TEST":
                super().__setitem__(key, value)

    values = ChildEnvironment(
        {
            **dict.fromkeys(process.FLAGS, "1"),
            **dict.fromkeys(process.EXTERNAL_GATES, "0"),
            "LAICAI_DATABASE_URL": f"postgresql+psycopg://laicai:{PRIVATE}@127.0.0.1:15432/{NAME}",
            "LAICAI_TEST_DATABASE_URL": f"postgresql+psycopg://laicai:{PRIVATE}@127.0.0.1:15432/{NAME}",
            "LAICAI_INCIDENT_MONITOR_ENABLED": "1",
            "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED": "0",
            "LAICAI_DB_CONNECT_TIMEOUT": "3",
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            process.MANIFEST_HASH: manifest.digest,
        }
    )
    monkeypatch.setattr(child.os, "environ", values)
    return values


@pytest.fixture
def preflight(monkeypatch, manifest):
    engine, connection = MagicMock(), MagicMock()
    engine.connect.return_value.__enter__.return_value = connection
    identity = manifest.value["identity"]
    original_marker = identity["marker"]
    guards = [("table", "guard", "definition", "function")] * 112
    identity["trigger_hash"] = child.replay.digest([list(item) for item in guards])

    def execute(sql):
        statement = str(sql)
        result = Mock()
        if statement == child.IDENTITY_SQL:
            result.one.return_value = (NAME, 123, "laicai", "laicai", original_marker)
        elif statement == child.GUARDS_SQL:
            result.all.return_value = guards
        else:
            raise AssertionError(statement)
        return result

    connection.execute.side_effect = execute
    monkeypatch.setattr(child, "create_database_engine", Mock(return_value=engine))
    snapshot = Mock(return_value=copy.deepcopy(manifest.value["startup_catalog"]))
    monkeypatch.setattr(child.catalog, "_snapshot", snapshot)
    monkeypatch.setattr(child, "Session", MagicMock())
    monkeypatch.setattr(child, "database_context", Mock(return_value="f" * 64))
    return SimpleNamespace(engine=engine, connection=connection, snapshot=snapshot)


def test_import_and_help_do_not_open_resources(capsys):
    assert child.main(["--help"]) == 0
    assert "--manifest" in capsys.readouterr().out
    process.socket.socket.assert_not_called()
    process.subprocess.Popen.assert_not_called()
    child.create_database_engine.assert_not_called()


@pytest.mark.parametrize(
    "argv", [[], ["--manifest"], ["--unknown", PRIVATE], ["--manifest", PRIVATE, "--port", "8000"]]
)
def test_argument_errors_are_static(argv, capsys):
    assert child.main(argv) == 1
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err
    assert captured.err.strip() == "CURRENT_API_MONITOR_CHILD_FAILED"


def test_exact_child_environment_and_fixed_static(manifest, environment):
    settings = child._settings(manifest.value)
    assert settings.static_dir == child.DIST
    assert settings.incident_monitor_enabled is True
    assert all(getattr(settings, key) is False for key in process.SETTING_GATES[:-1])


@pytest.mark.parametrize(
    "key,value",
    [
        ("HTTP_PROXY", PRIVATE),
        ("LAICAI_STATIC_DIR", "C:/other"),
        ("LAICAI_MARKET_COLLECTION_ENABLED", "1"),
        ("LAICAI_INCIDENT_MONITOR_ENABLED", "0"),
        ("LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED", "1"),
        ("LAICAI_TEST_DATABASE_URL", "postgresql+psycopg://laicai:x@127.0.0.1:15432/other"),
    ],
)
def test_child_rejects_extra_or_wrong_environment(manifest, environment, key, value):
    environment[key] = value
    with pytest.raises(process.ApiProcessError, match="ENVIRONMENT_INVALID") as error:
        child._settings(manifest.value)
    assert PRIVATE not in str(error.value)


def test_static_catalog_pins_actual_bytes_and_only_normal_mounts(tmp_path, monkeypatch):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_bytes(b"<!doctype html>")
    (root / "assets" / "app.js").write_bytes(b"window.test=true")
    monkeypatch.setattr(child, "DIST", root)
    assert child.static_catalog() == {
        "assets/app.js": process.digest_bytes(b"window.test=true"),
        "index.html": process.digest_bytes(b"<!doctype html>"),
    }
    (root / "unmounted.txt").write_bytes(b"must not be invisible proof")
    with pytest.raises(process.ApiProcessError, match="PREFLIGHT_FAILED"):
        child.static_catalog()


def test_preflight_readonly_same_transaction_and_disposes(manifest, preflight):
    assert child.preflight(object(), manifest.value) == "f" * 64
    preflight.snapshot.assert_called_once_with(preflight.connection.connection.driver_connection)
    assert preflight.connection.execute.call_args_list[0].args[0].text == child.IDENTITY_SQL
    assert preflight.connection.execute.call_count == 2
    preflight.engine.dispose.assert_called_once_with()
    child.Session.assert_called_once_with(preflight.connection, autoflush=False)


@pytest.mark.parametrize(
    "part", ["catalog", "oid", "owner", "marker", "hash", "context", "sequence"]
)
def test_preflight_rejects_changed_identity_or_catalog_and_disposes(
    manifest, preflight, monkeypatch, part
):
    if part == "catalog":
        preflight.snapshot.return_value["logical"]["changed"] = True
    elif part in {"oid", "owner", "marker"}:
        manifest.value["identity"][part] = {"oid": 456, "owner": "intruder", "marker": "wrong"}[
            part
        ]
    elif part == "hash":
        manifest.value["identity"]["trigger_hash"] = "0" * 64
    elif part == "sequence":
        preflight.snapshot.return_value["protection_and_sequences"]["sequences"]["count"] = 12
        manifest.value["startup_catalog"] = copy.deepcopy(preflight.snapshot.return_value)
    else:
        monkeypatch.setattr(child, "database_context", Mock(return_value="bad-context"))
    with pytest.raises(process.ApiProcessError, match="PREFLIGHT_FAILED"):
        child.preflight(object(), manifest.value)
    preflight.engine.dispose.assert_called_once_with()


def test_dispose_failure_is_unknown_even_if_catalog_invalid(manifest, preflight):
    preflight.snapshot.side_effect = RuntimeError(PRIVATE)
    preflight.engine.dispose.side_effect = RuntimeError(PRIVATE)
    with pytest.raises(process.ApiProcessError, match="GRACEFUL_UNCONFIRMED") as error:
        child.preflight(object(), manifest.value)
    assert error.value.__context__ is None


def test_stop_requires_exact_nonce_manifest_pid_and_canonical_bytes(manifest):
    path = manifest.path.with_name("STOP")
    assert child._stop_document(path, manifest.value, manifest.digest, 123) is None
    value = process.control_value(manifest.value, manifest.digest, 123)
    path.write_bytes(process.json_bytes(value))
    assert child._stop_document(path, manifest.value, manifest.digest, 123) == process.digest_bytes(
        path.read_bytes()
    )
    for key in ("pid", "api_id", "manifest_sha256", "stop_nonce"):
        changed = dict(value)
        changed[key] = 999 if key == "pid" else "0" * 64
        path.write_bytes(process.json_bytes(changed))
        with pytest.raises(process.ApiProcessError, match="CONTROL_INVALID"):
            child._stop_document(path, manifest.value, manifest.digest, 123)
    path.write_text(json.dumps(value, indent=2))
    with pytest.raises(process.ApiProcessError, match="CONTROL_INVALID"):
        child._stop_document(path, manifest.value, manifest.digest, 123)


def test_stop_watch_only_sets_should_exit(manifest, monkeypatch):
    server = SimpleNamespace(should_exit=False, force_exit=False)
    path = manifest.path.with_name("STOP")
    value = process.control_value(manifest.value, manifest.digest, 123)
    path.write_bytes(process.json_bytes(value))
    result = asyncio.run(child._watch_stop(server, path, manifest.value, manifest.digest, 123))
    assert server.should_exit is True and server.force_exit is False
    assert result["stop_sha256"] == process.digest_bytes(path.read_bytes())
    assert process.utc(result["stop_requested_at"]) <= datetime.now(UTC)


def test_invalid_stop_still_requests_cleanup_but_cannot_produce_checkpoint(manifest):
    server = SimpleNamespace(should_exit=False)
    path = manifest.path.with_name("STOP")
    path.write_bytes(b"{}")
    with pytest.raises(process.ApiProcessError, match="CONTROL_INVALID"):
        asyncio.run(child._watch_stop(server, path, manifest.value, manifest.digest, 123))
    assert server.should_exit is True
    assert not manifest.path.with_name("shutdown-checkpoint.json").exists()


def test_watcher_deadline_is_bounded_without_renewing(manifest, monkeypatch):
    clock = iter((0.0, 321.0))
    monkeypatch.setattr(child, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    server = SimpleNamespace(should_exit=False)
    with pytest.raises(process.ApiProcessError, match="TIMEOUT"):
        asyncio.run(
            child._watch_stop(
                server, manifest.path.with_name("STOP"), manifest.value, manifest.digest, 123
            )
        )
    assert server.should_exit is True


def runtime_app():
    engine = object()
    runtime = MonitorRuntime(engine, enabled=True)
    runtime.stopped()
    return SimpleNamespace(state=SimpleNamespace(engine=engine, incident_monitor_runtime=runtime))


@pytest.fixture
def mock_server(monkeypatch, manifest):
    instances, configurations = [], []

    class Server:
        def __init__(self, config):
            self.config, self.started, self.force_exit = config, False, False
            self.lifespan = SimpleNamespace(**dict.fromkeys(child.LIFESPAN_FLAGS, False))
            instances.append(self)

        async def serve(self, sockets=None):
            self.started = True
            await asyncio.sleep(0)

    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setattr(
        uvicorn,
        "Config",
        lambda application, **kwargs: configurations.append((application, kwargs)) or object(),
    )

    async def watch(*args):
        return {"stop_sha256": "f" * 64, "stop_requested_at": datetime.now(UTC).isoformat()}

    monkeypatch.setattr(child, "_watch_stop", watch)
    monkeypatch.setattr(child, "static_catalog", lambda: manifest.value["static_catalog"])
    return SimpleNamespace(instances=instances, configurations=configurations)


def test_safe_normal_server_serve_return_then_checkpoint(manifest, mock_server):
    app = runtime_app()
    asyncio.run(child._serve(app, manifest.path, manifest.value, manifest.digest, "1" * 64))
    application, config = mock_server.configurations[0]
    assert application is app
    assert config == {
        "host": "127.0.0.1",
        "port": 8044,
        "log_config": None,
        "log_level": None,
        "access_log": False,
        "proxy_headers": False,
        "lifespan": "on",
        "ws": "none",
        "timeout_graceful_shutdown": 10,
    }
    value = process.strict_json(manifest.path.with_name("shutdown-checkpoint.json").read_bytes())
    assert value["monitor"]["state"] == "stopped"
    assert value["server_started"] is True and value["force_exit"] is False
    assert value["manifest_sha256"] == manifest.digest


@pytest.mark.parametrize(
    "field",
    [
        "startup_failed",
        "shutdown_failed",
        "error_occurred",
        "force_exit",
        "not_stopped",
        "engine_changed",
    ],
)
def test_failed_lifespan_or_runtime_cannot_mint_shutdown(manifest, field):
    app = runtime_app()
    server = SimpleNamespace(
        started=True,
        force_exit=False,
        lifespan=SimpleNamespace(**dict.fromkeys(child.LIFESPAN_FLAGS, False)),
    )
    if field in child.LIFESPAN_FLAGS:
        setattr(server.lifespan, field, True)
    elif field == "force_exit":
        server.force_exit = True
    elif field == "not_stopped":
        app.state.incident_monitor_runtime = MonitorRuntime(app.state.engine, enabled=True)
    else:
        app.state.engine = object()
    stop = {"stop_sha256": "f" * 64, "stop_requested_at": datetime.now(UTC).isoformat()}
    with pytest.raises(process.ApiProcessError, match="RUNTIME_INVALID"):
        child._runtime_checkpoint(app, server, manifest.value, manifest.digest, stop, "1" * 64)


def test_normal_app_lifespan_is_not_replaced_and_diagnostic_is_readonly(
    manifest, environment, monkeypatch
):
    import laicai.main as normal

    routes = {}
    marker = object()
    application = SimpleNamespace(router=SimpleNamespace(lifespan_context=marker))

    def route(path, **kwargs):
        def install(handler):
            routes[path] = handler
            return handler

        return install

    application.get = route
    factory = Mock(return_value=application)
    monkeypatch.setattr(normal, "create_app", factory)
    monkeypatch.setattr(child, "static_catalog", lambda: manifest.value["static_catalog"])
    monkeypatch.setattr(child, "preflight", Mock(return_value="1" * 64))
    calls = []

    async def serve(*args):
        calls.append(args)
        assert args[0].router.lifespan_context is marker

    monkeypatch.setattr(child, "_serve", serve)
    child.serve(manifest.path)
    assert factory.call_args.args[0].incident_monitor_enabled is True
    assert calls[0][0] is application
    payload = json.loads(routes["/__acceptance/current-api-monitor"]().body)
    assert set(payload) == {
        "contract",
        "api_id",
        "manifest_sha256",
        "database",
        "oid",
        "startup_catalog_sha256",
        "static_catalog_sha256",
    }
    assert payload["manifest_sha256"] == manifest.digest
    assert PRIVATE not in json.dumps(payload)


def test_missing_expected_digest_precedes_preflight(manifest, environment):
    del environment[process.MANIFEST_HASH]
    with pytest.raises(process.ApiProcessError, match="MANIFEST_INVALID"):
        child.serve(manifest.path)
    child.create_database_engine.assert_not_called()


def test_unknown_server_error_is_only_static_on_stderr(monkeypatch, manifest, capsys):
    monkeypatch.setattr(child, "serve", Mock(side_effect=RuntimeError(PRIVATE)))
    assert child.main(["--manifest", str(manifest.path)]) == 1
    assert capsys.readouterr().err.strip() == "CURRENT_API_MONITOR_CHILD_FAILED"
