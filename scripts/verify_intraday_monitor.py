"""Opt-in finite TEST acceptance in a brand-new, private PostgreSQL cluster.

No retained cluster is contacted. The stopped private cluster and its two TEST
databases remain as acceptance originals on success and unknown outcomes.
"""

import argparse
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / ".tools/postgresql-17.11/pgsql/bin"
UNKNOWN = "MONITOR_VERIFICATION_UNCONFIRMED"


def require(value):
    if not value:
        raise RuntimeError(UNKNOWN)


def lifespan_flags(server):
    flags = {
        key: getattr(server.lifespan, key, None)
        for key in ("startup_failed", "shutdown_failed", "error_occurred")
    }
    require(all(value is False for value in flags.values()))
    return flags


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def database_snapshot(settings):
    import psycopg
    from psycopg import sql

    with psycopg.connect(settings.psycopg_conninfo()) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        tables = connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
        ).fetchall()
        hashes = {}
        for (table,) in tables:
            rows = connection.execute(
                sql.SQL("SELECT row_to_json(t)::text FROM public.{} t").format(
                    sql.Identifier(table)
                )
            ).fetchall()
            body = json.dumps(sorted(row[0] for row in rows), ensure_ascii=True).encode()
            hashes[table] = {"count": len(rows), "sha256": hashlib.sha256(body).hexdigest()}
        sequences = {}
        names = connection.execute(
            "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename"
        ).fetchall()
        for (name,) in names:
            sequences[name] = list(
                connection.execute(
                    sql.SQL("SELECT last_value,is_called FROM public.{}").format(
                        sql.Identifier(name)
                    )
                ).fetchone()
            )
    return {"tables": hashes, "sequences": sequences}


def command(arguments, *, name, output, environment, timeout=90, cwd=ROOT):
    with (
        (output / f"{name}.stdout").open("xb") as stdout,
        (output / f"{name}.stderr").open("xb") as stderr,
    ):
        child = subprocess.Popen(
            arguments,
            cwd=cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        receipt = {"pid": child.pid, "exit_code": None}
        try:
            receipt["exit_code"] = child.wait(timeout=timeout)
        finally:
            write(output / f"{name}.result.json", receipt)
        require(receipt["exit_code"] == 0)


def normal_chain(url, output, *, browser):
    import httpx
    import uvicorn
    from laicai.main import create_app
    from laicai.platform.config import Settings
    from pydantic import SecretStr
    from sqlalchemy import text

    lock = threading.Lock()
    source = {"price": "10.00", "requests": []}

    class Relay(BaseHTTPRequestHandler):
        def do_GET(self):
            require(self.path == "/quotes")
            with lock:
                source["requests"].append(time.monotonic())
                price = source["price"]
            body = json.dumps(
                {
                    "contract": "intraday-quotes/v1",
                    "source_id": "owned-test-synthetic-source",
                    "quotes": [
                        {
                            "instrument_id": "TEST:MONITOR",
                            "name": "隔离测试标的",
                            "price": price,
                            "previous_close": "10.00",
                            "quote_at": datetime.now(UTC).isoformat(),
                            "market_status": "trading",
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    relay = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    relay_thread = threading.Thread(target=relay.serve_forever, daemon=True)
    relay_thread.start()
    settings = Settings(
        database_url=SecretStr(url),
        static_dir=ROOT / "frontend/dist" if browser else None,
        intraday_monitor_enabled=True,
        intraday_source_url=SecretStr(f"http://127.0.0.1:{relay.server_port}/quotes"),
    )
    before = database_snapshot(settings)
    write(output / "http-database-before.json", before)
    app = create_app(settings)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    api_port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="error", access_log=False)
    )
    api_thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    api_thread.start()
    base = f"http://127.0.0.1:{api_port}"
    snapshots, commands = [], []
    result = {"synthetic_test_source": True, "normal_interval_seconds": 60}

    def received(client, path, *, body=None):
        response = (
            client.get(base + path)
            if body is None
            else client.post(base + path, json=body, headers={"Origin": base})
        )
        raw = response.content
        index = len(list(output.glob("http-*.body")))
        (output / f"http-{index:03}.body").write_bytes(raw)
        write(
            output / f"http-{index:03}.json",
            {
                "path": path,
                "status": response.status_code,
                "headers": list(response.headers.multi_items()),
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            },
        )
        require(response.status_code == 200)
        require(response.headers.get("cache-control") == "no-store")
        return response.json()

    try:
        with httpx.Client(trust_env=False, timeout=5) as client:
            deadline = time.monotonic() + 20
            while not server.started and api_thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.1)
            require(server.started and api_thread.is_alive())
            deadline = time.monotonic() + 12
            while True:
                first = received(client, "/api/v1/monitor")
                if first["quote_status"] == "ready":
                    break
                require(time.monotonic() < deadline)
                time.sleep(0.2)
            snapshots.append(first)
            request = {
                "kind": "create",
                "request_id": str(uuid4()),
                "body": {
                    "instrument_id": "TEST:MONITOR",
                    "side": "buy",
                    "direction": "cross_above",
                    "threshold": "10.50",
                },
            }
            post = {"request_id": request["request_id"], **request["body"]}
            receipt = received(client, "/api/v1/monitor/rules", body=post)
            commands.append({"request": request, "receipt": receipt})
            require(received(client, "/api/v1/monitor/rules", body=post) == receipt)
            require(
                received(client, "/api/v1/monitor/commands/" + request["request_id"]) == receipt
            )
            require(not received(client, "/api/v1/monitor")["alerts"])
            # The second natural cycle establishes the rule's post-creation baseline.
            deadline = time.monotonic() + 145
            while True:
                with lock:
                    count = len(source["requests"])
                if count >= 2:
                    break
                require(time.monotonic() < deadline and api_thread.is_alive())
                time.sleep(0.2)
            with lock:
                source["price"] = "11.00"
            while True:
                snapshot = received(client, "/api/v1/monitor")
                if snapshot["alerts"]:
                    break
                require(time.monotonic() < deadline and api_thread.is_alive())
                time.sleep(1)
            snapshots.append(snapshot)
            require(len(snapshot["alerts"]) == 1 and snapshot["alerts"][0]["price"] == "11.00")
            require(snapshot["alerts"][0]["rule_id"] == receipt["rule"]["id"])
            if browser:
                node = shutil.which("node")
                require(node is not None)
                command(
                    [
                        node,
                        str(ROOT / "scripts/verify-monitor-browser.mjs"),
                        "--url",
                        base,
                        "--output",
                        str(output),
                    ],
                    name="browser",
                    output=output,
                    environment=os.environ.copy(),
                    timeout=60,
                )
            # Restart the actual API collector while the source remains above the
            # threshold; the original event must remain unique and byte-identical.
            server.should_exit = True
            api_thread.join(15)
            require(not api_thread.is_alive())
            require(
                app.state.local_shutdown_state
                == {
                    "monitor_drained": True,
                    "engine_cleanup_confirmed": True,
                }
            )
            result["first_api_lifespan"] = dict(app.state.local_shutdown_state)
            result["first_api_lifespan_flags"] = lifespan_flags(server)
            listener.close()
            app = create_app(settings)
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            api_port = listener.getsockname()[1]
            base = f"http://127.0.0.1:{api_port}"
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=api_port,
                    log_level="error",
                    access_log=False,
                )
            )
            api_thread = threading.Thread(
                target=lambda: server.run(sockets=[listener]),
                daemon=True,
            )
            api_thread.start()
            deadline = time.monotonic() + 15
            while not server.started and api_thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.1)
            require(server.started and api_thread.is_alive())
            while True:
                restarted = received(client, "/api/v1/monitor")
                with lock:
                    count = len(source["requests"])
                if count >= 4 and restarted["quote_status"] == "ready":
                    break
                require(time.monotonic() < deadline)
                time.sleep(0.1)
            require(restarted["alerts"] == snapshot["alerts"])
            snapshots.append(restarted)
            result["actual_restarts_without_duplicate"] = 1
            disable = {
                "kind": "enabled",
                "request_id": str(uuid4()),
                "rule_id": receipt["rule"]["id"],
                "expected_version": 1,
                "enabled": False,
            }
            disabled = received(
                client,
                "/api/v1/monitor/rules/" + disable["rule_id"] + "/enabled",
                body={key: disable[key] for key in ("request_id", "expected_version", "enabled")},
            )
            commands.append({"request": disable, "receipt": disabled})
            snapshots.append(received(client, "/api/v1/monitor"))
            require(snapshots[-1]["rules"][0]["enabled"] is False)
            with lock:
                clocks = list(source["requests"])
            gaps = [b - a for a, b in zip(clocks, clocks[1:], strict=False)]
            require(len(clocks) >= 4 and all(gap >= 60 for gap in gaps[:2]))
            result["original_source_request_intervals"] = gaps[:2]
            result["restart_source_interval"] = gaps[2]
            with app.state.engine.connect() as connection:
                result["database_name"] = connection.scalar(text("SELECT current_database()"))
                result["event_count"] = connection.scalar(
                    text("SELECT count(*) FROM intraday_events")
                )
                require(result["event_count"] == 1)
            write(output / "crossstack.json", {"snapshots": snapshots, "commands": commands})
    finally:
        server.should_exit = True
        api_thread.join(15)
        result["api_thread_exited"] = not api_thread.is_alive()
        result["lifespan"] = getattr(app.state, "local_shutdown_state", None)
        result["lifespan_flags"] = {
            key: getattr(getattr(server, "lifespan", None), key, None)
            for key in ("startup_failed", "shutdown_failed", "error_occurred")
        }
        listener.close()
        relay.shutdown()
        relay.server_close()
        relay_thread.join(5)
        result["source_thread_exited"] = not relay_thread.is_alive()
        write(output / "normal-chain.json", result)
    require(result["api_thread_exited"] and result["source_thread_exited"])
    require(all(value is False for value in result["lifespan_flags"].values()))
    require(result["lifespan"] == {"monitor_drained": True, "engine_cleanup_confirmed": True})
    after = database_snapshot(settings)
    write(output / "http-database-after.json", after)
    require(before["tables"].keys() == after["tables"].keys())
    require(before["sequences"] == after["sequences"])
    changes = {name for name in before["tables"] if before["tables"][name] != after["tables"][name]}
    require(
        changes
        == {
            "intraday_quotes",
            "intraday_rules",
            "intraday_events",
            "intraday_commands",
            "intraday_runtime",
        }
    )
    result["changed_tables"] = sorted(changes)
    result["all_other_tables_and_sequences_unchanged"] = True
    write(output / "normal-chain.json", result)


def run(*, browser):
    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import URL

    require(Path(sys.prefix).resolve() == (ROOT / "backend/.venv").resolve())
    require(all((BIN / leaf).is_file() for leaf in ("initdb.exe", "postgres.exe", "pg_ctl.exe")))
    output = ROOT / ".local" / ("test-intraday-" + uuid4().hex)
    require(output.resolve().is_relative_to(ROOT.resolve()))
    output.mkdir(parents=True, exist_ok=False)
    token = uuid4().hex
    write(output / "owner.json", {"token": token, "purpose": "new isolated TEST cluster"})
    print(json.dumps({"started": True, "directory": str(output)}), flush=True)
    environment = {
        k: v for k, v in os.environ.items() if not k.upper().startswith(("LAICAI_", "PG"))
    }
    for key in list(os.environ):
        if key.upper().startswith(("LAICAI_", "PG")):
            os.environ.pop(key)
    password = secrets.token_hex(24)
    pwfile = output / "init-password.tmp"
    pwfile.write_text(password, encoding="ascii")
    try:
        command(
            [
                str(BIN / "initdb.exe"),
                "-D",
                str(output / "data"),
                "-U",
                "laicai_monitor_test",
                "--pwfile",
                str(pwfile),
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                "--locale=C",
            ],
            name="initdb",
            output=output,
            environment=environment,
            timeout=45,
        )
    finally:
        pwfile.unlink(missing_ok=True)
    port = unused_port()
    base_url = URL.create(
        "postgresql+psycopg",
        username="laicai_monitor_test",
        password=password,
        host="127.0.0.1",
        port=port,
        database="postgres",
    )
    native_exit = None
    complete = False
    with (output / "postgres.log").open("xb") as log:
        postgres = subprocess.Popen(
            [
                str(BIN / "postgres.exe"),
                "-D",
                str(output / "data"),
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-c",
                "max_connections=20",
                "-c",
                "shared_buffers=32MB",
            ],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            conninfo = base_url.set(drivername="postgresql").render_as_string(hide_password=False)
            deadline = time.monotonic() + 20
            while True:
                require(postgres.poll() is None)
                try:
                    with psycopg.connect(conninfo, connect_timeout=1):
                        break
                except psycopg.OperationalError:
                    require(time.monotonic() < deadline)
                    time.sleep(0.1)
            with psycopg.connect(conninfo) as connection:
                actual_cluster = connection.execute(
                    "SELECT (pg_control_system()).system_identifier::text,current_user,"
                    "current_database(),(SELECT oid::bigint FROM pg_database "
                    "WHERE datname=current_database())"
                ).fetchone()
            write(output / "cluster-identity.json", list(actual_cluster))
            require(actual_cluster[1:3] == ("laicai_monitor_test", "postgres"))
            databases = [
                "laicai_test_monitor_unit_" + token[:12],
                "laicai_test_monitor_http_" + token[:12],
            ]
            for index, database in enumerate(databases):
                marker = f"laicai-intraday-owner:{token}:{index}"
                with psycopg.connect(conninfo, autocommit=True) as connection:
                    connection.execute(
                        sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(
                            sql.Identifier(database)
                        )
                    )
                    connection.execute(
                        sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                            sql.Identifier(database), sql.Literal(marker)
                        )
                    )
                url = base_url.set(database=database).render_as_string(hide_password=False)
                child_env = {**environment, "LAICAI_DATABASE_URL": url}
                command(
                    [sys.executable, "-m", "laicai.platform.migrate"],
                    name=f"migrate-{index}",
                    output=output,
                    environment=child_env,
                    timeout=90,
                )
                if index == 0:
                    command(
                        [
                            sys.executable,
                            "-m",
                            "pytest",
                            "backend/tests/test_intraday_pg.py",
                            "-q",
                            "--junitxml=" + str(output / "postgres-tests.xml"),
                        ],
                        name="postgres-tests",
                        output=output,
                        environment={
                            **child_env,
                            "LAICAI_INTRADAY_TEST_DATABASE_URL": url,
                            "LAICAI_INTRADAY_TEST_DATABASE_MARKER": marker,
                        },
                        timeout=90,
                    )
                    suites = list(
                        ElementTree.parse(output / "postgres-tests.xml").iter("testsuite")
                    )
                    require(suites and sum(int(suite.attrib["tests"]) for suite in suites) > 0)
                    require(
                        all(
                            suite.attrib[key] == "0"
                            for suite in suites
                            for key in ("failures", "errors", "skipped")
                        )
                    )
                else:
                    normal_chain(url, output, browser=browser)
            # Retain the stopped original databases; check ownership and no clients.
            with psycopg.connect(conninfo, autocommit=True) as connection:
                for index, database in enumerate(databases):
                    row = connection.execute(
                        "SELECT pg_get_userbyid(datdba), shobj_description(oid,'pg_database') "
                        "FROM pg_database WHERE datname=%s",
                        (database,),
                    ).fetchone()
                    require(
                        row == ("laicai_monitor_test", f"laicai-intraday-owner:{token}:{index}")
                    )
                    require(
                        connection.execute(
                            "SELECT count(*) FROM pg_stat_activity WHERE datname=%s", (database,)
                        ).fetchone()[0]
                        == 0
                    )
            complete = True
        finally:
            try:
                command(
                    [
                        str(BIN / "pg_ctl.exe"),
                        "-D",
                        str(output / "data"),
                        "-m",
                        "smart",
                        "-w",
                        "-t",
                        "20",
                        "stop",
                    ],
                    name="postgres-stop",
                    output=output,
                    environment=environment,
                    timeout=25,
                )
                native_exit = postgres.wait(timeout=5)
            finally:
                write(
                    output / "result.json",
                    {
                        "complete": complete and native_exit == 0,
                        "business_checks_complete": complete,
                        "owned_databases_retained": True,
                        "postgres_exit": native_exit,
                        "owned_directory": str(output),
                    },
                )
    require(complete and native_exit == 0)
    print(json.dumps({"complete": True, "directory": str(output)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    if not args.run:
        parser.print_help()
    else:
        try:
            run(browser=args.browser)
        except BaseException:
            print(UNKNOWN, file=sys.stderr)
            raise SystemExit(1) from None
