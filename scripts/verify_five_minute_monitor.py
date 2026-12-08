"""Finite five-minute acceptance in a NEW owned TEST cluster, never a daily DB.

The HTTP chain waits for two original 300-second collection intervals. Source
quotes are explicitly synthetic TEST data. This is not live-source acceptance.
"""

import argparse
import hashlib
import json
import os
import secrets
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

from verify_intraday_monitor import (
    BIN,
    ROOT,
    command,
    database_snapshot,
    lifespan_flags,
    require,
    unused_port,
    write,
)


def source_seal():
    paths = sorted((ROOT / "backend/src/laicai/market").glob("intraday_*.py"))
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths
    }


def normal_chain(url, output, static_dir):
    import httpx
    import uvicorn
    from laicai.main import create_app
    from laicai.platform.config import Settings
    from pydantic import SecretStr

    lock = threading.Lock()
    source = {"price": "10.00", "requests": []}

    class Relay(BaseHTTPRequestHandler):
        def do_GET(self):
            require(self.path == "/quotes")
            with lock:
                clock = datetime.now(UTC).isoformat()
                source["requests"].append({"monotonic": time.monotonic(), "quote_at": clock})
                quote_price = source["price"]
            raw = json.dumps(
                {
                    "contract": "intraday-quotes/v1",
                    "source_id": "owned-five-minute-test",
                    "quotes": [
                        {
                            "instrument_id": "TEST:FIVE_MINUTE",
                            "name": "五分钟隔离测试",
                            "price": quote_price,
                            "previous_close": "10.00",
                            "quote_at": clock,
                            "market_status": "trading",
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_):
            pass

    relay = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    relay_thread = threading.Thread(target=relay.serve_forever, name="owned-test-relay")
    relay_thread.start()
    settings = Settings(
        database_url=SecretStr(url),
        static_dir=static_dir,
        intraday_monitor_enabled=True,
        intraday_source_url=SecretStr(f"http://127.0.0.1:{relay.server_port}/quotes"),
    )
    before = database_snapshot(settings)
    write(output / "database-before.json", before)
    proof = {
        "synthetic_test_source": True,
        "interval_seconds": 300,
        "status": "unconfirmed",
        "lifespans": [],
        "snapshots": [],
        "commands": [],
    }
    servers = []

    def start():
        app = create_app(settings)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=listener.getsockname()[1],
                access_log=False,
                log_config=None,
                proxy_headers=False,
                ws="none",
                lifespan="on",
            )
        )
        errors = []

        def serve():
            try:
                server.run(sockets=[listener])
            except BaseException:
                errors.append("API_THREAD_RAISED")

        thread = threading.Thread(target=serve, name="owned-five-minute-api")
        servers.append((app, server, listener, thread, errors))
        thread.start()
        deadline = time.monotonic() + 20
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        require(server.started and thread.is_alive())
        return f"http://127.0.0.1:{listener.getsockname()[1]}"

    def stop(item):
        app, server, listener, thread, errors = item
        server.should_exit = True
        thread.join(15)
        receipt = {
            "thread_exited": not thread.is_alive(),
            "errors": errors,
            "cleanup": getattr(app.state, "local_shutdown_state", None),
        }
        proof["lifespans"].append(receipt)
        write(output / "normal-chain.json", proof)
        require(receipt["thread_exited"] and not errors)
        require(receipt["cleanup"] == {"monitor_drained": True, "engine_cleanup_confirmed": True})
        receipt["flags"] = lifespan_flags(server)
        listener.close()

    index = 0
    with httpx.Client(trust_env=False, timeout=5) as client:

        def received(base, path="/api/v1/monitor", body=None):
            nonlocal index
            response = (
                client.get(base + path)
                if body is None
                else client.post(base + path, json=body, headers={"Origin": base})
            )
            raw = response.content
            index += 1
            (output / f"http-{index:03}.body").write_bytes(raw)
            write(
                output / f"http-{index:03}.json",
                {
                    "url": base + path,
                    "status": response.status_code,
                    "headers": list(response.headers.multi_items()),
                    "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                },
            )
            require(
                response.status_code == 200 and response.headers.get("cache-control") == "no-store"
            )
            return response.json()

        def wait_snapshot(base, predicate, deadline):
            while True:
                snapshot = received(base)
                if predicate(snapshot):
                    return snapshot
                require(time.monotonic() < deadline and servers[-1][3].is_alive())
                time.sleep(0.5)

        complete = False
        try:
            base = start()
            first = wait_snapshot(
                base, lambda value: value["quote_status"] == "ready", time.monotonic() + 12
            )
            require(first["contract"] == "intraday-monitor/v2")
            require(
                first["collection_interval_seconds"] == 300 and first["poll_interval_seconds"] == 60
            )
            proof["snapshots"].append(first)
            post = {
                "request_id": str(uuid4()),
                "instrument_id": "TEST:FIVE_MINUTE",
                "side": "buy",
                "direction": "cross_above",
                "threshold": "10.50",
            }
            receipt = received(base, "/api/v1/monitor/rules", post)
            require(received(base, "/api/v1/monitor/rules", post) == receipt)
            require(received(base, "/api/v1/monitor/commands/" + post["request_id"]) == receipt)
            proof["commands"].append(
                {
                    "request": {
                        "kind": "create",
                        "request_id": post["request_id"],
                        "body": {key: value for key, value in post.items() if key != "request_id"},
                    },
                    "receipt": receipt,
                }
            )
            print(json.dumps({"phase": "waiting_original_300_second_baseline"}), flush=True)
            deadline = time.monotonic() + 635
            last_report = time.monotonic()
            while True:
                with lock:
                    count = len(source["requests"])
                require(time.monotonic() < deadline and servers[-1][3].is_alive())
                if count >= 2:
                    break
                if time.monotonic() - last_report >= 30:
                    print(
                        json.dumps({"phase": "waiting_baseline", "source_requests": count}),
                        flush=True,
                    )
                    last_report = time.monotonic()
                time.sleep(0.25)
            second = wait_snapshot(
                base, lambda value: value["last_success_at"] != first["last_success_at"], deadline
            )
            require(not second["alerts"])
            proof["snapshots"].append(second)
            with lock:
                source["price"] = "11.00"
            print(json.dumps({"phase": "waiting_original_300_second_crossing"}), flush=True)
            last_report = time.monotonic()
            while True:
                with lock:
                    count = len(source["requests"])
                require(time.monotonic() < deadline and servers[-1][3].is_alive())
                if count >= 3:
                    break
                if time.monotonic() - last_report >= 30:
                    print(
                        json.dumps({"phase": "waiting_crossing", "source_requests": count}),
                        flush=True,
                    )
                    last_report = time.monotonic()
                time.sleep(0.25)
            triggered = wait_snapshot(base, lambda value: bool(value["alerts"]), deadline)
            require(len(triggered["alerts"]) == 1 and triggered["alerts"][0]["price"] == "11.00")
            require(triggered["alerts"][0]["rule_id"] == receipt["rule"]["id"])
            require(triggered["alerts"][0]["time_policy"] == "five-minute-snapshot/v1")
            require(triggered["alerts"][0]["active"] is True)
            proof["snapshots"].append(triggered)
            if static_dir is not None:
                import shutil

                node = shutil.which("node")
                require(node is not None)
                command(
                    [
                        node,
                        str(ROOT / "scripts/verify_five_minute_monitor_browser.mjs"),
                        "--url",
                        base,
                        "--output",
                        str(output / "browser"),
                    ],
                    name="browser",
                    output=output,
                    environment=os.environ.copy(),
                    timeout=60,
                )
            stop(servers[-1])
            base = start()
            restarted = wait_snapshot(
                base, lambda value: value["quote_status"] == "ready", time.monotonic() + 15
            )
            require(restarted["alerts"] == triggered["alerts"])
            proof["snapshots"].append(restarted)
            disable = {"request_id": str(uuid4()), "expected_version": 1, "enabled": False}
            disabled = received(
                base, "/api/v1/monitor/rules/" + receipt["rule"]["id"] + "/enabled", disable
            )
            proof["commands"].append(
                {
                    "request": {"kind": "enabled", "rule_id": receipt["rule"]["id"], **disable},
                    "receipt": disabled,
                }
            )
            proof["snapshots"].append(received(base))
            require(proof["snapshots"][-1]["rules"][0]["enabled"] is False)
            with lock:
                clocks = list(source["requests"])
            gaps = [
                b["monotonic"] - a["monotonic"] for a, b in zip(clocks, clocks[1:], strict=False)
            ]
            require(len(gaps) >= 2 and all(300 <= gap <= 330 for gap in gaps[:2]))
            proof["original_collection_intervals"] = gaps[:2]
            proof["source_requests"] = clocks
            write(
                output / "crossstack.json",
                {"snapshots": proof["snapshots"], "commands": proof["commands"]},
            )
            complete = True
        finally:
            cleanup_failed = False
            for item in servers:
                if item[3].is_alive():
                    try:
                        stop(item)
                    except BaseException:
                        cleanup_failed = True
                if not item[3].is_alive():
                    item[2].close()
            relay.shutdown()
            relay.server_close()
            relay_thread.join(5)
            proof["source_thread_exited"] = not relay_thread.is_alive()
            proof["status"] = (
                "http_chain_passed"
                if complete and not relay_thread.is_alive() and not cleanup_failed
                else "unconfirmed"
            )
            write(output / "normal-chain.json", proof)
        require(complete and proof["source_thread_exited"] and not cleanup_failed)
    after = database_snapshot(settings)
    write(output / "database-after.json", after)
    require(
        before["tables"].keys() == after["tables"].keys()
        and before["sequences"] == after["sequences"]
    )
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
    proof["changed_tables"] = sorted(changes)
    proof["all_other_tables_and_sequences_unchanged"] = True
    proof["status"] = "passed"
    write(output / "normal-chain.json", proof)


def run(static_dir):
    import psycopg
    from laicai.platform import local_control
    from psycopg import sql
    from sqlalchemy.engine import URL

    require(Path(sys.prefix).resolve() == (ROOT / "backend/.venv").resolve())
    output = ROOT / ".local" / ("test-five-minute-" + uuid4().hex)
    local_control._private(output, create=True)
    sealed = source_seal()
    write(output / "source-before.json", sealed)
    token = uuid4().hex
    write(output / "owner.json", {"contract": "five-minute-test-owner/v1", "id": token})
    print(json.dumps({"started": True, "directory": str(output)}), flush=True)
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("LAICAI_", "PG"))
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
                "laicai_five_test",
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
    base_url = URL.create(
        "postgresql+psycopg",
        username="laicai_five_test",
        password=password,
        host="127.0.0.1",
        port=unused_port(),
        database="postgres",
    )
    conninfo = base_url.set(drivername="postgresql").render_as_string(hide_password=False)
    proof = {"status": "unconfirmed", "postgres_exit": None, "pg_smart_stop": False}
    write(output / "result.json", proof)
    databases = []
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
                str(base_url.port),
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
            deadline = time.monotonic() + 20
            while True:
                require(postgres.poll() is None)
                try:
                    with psycopg.connect(conninfo, connect_timeout=1):
                        break
                except psycopg.OperationalError:
                    require(time.monotonic() < deadline)
                    time.sleep(0.1)
            databases = [
                "laicai_test_five_unit_" + token[:12],
                "laicai_test_five_http_" + token[:12],
            ]
            for index, database in enumerate(databases):
                marker = f"laicai-five-minute-test:{token}:{index}"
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
                child_env = environment | {"LAICAI_DATABASE_URL": url}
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
                        environment=child_env
                        | {
                            "LAICAI_INTRADAY_TEST_DATABASE_URL": url,
                            "LAICAI_INTRADAY_TEST_DATABASE_MARKER": marker,
                        },
                        timeout=90,
                    )
                    suites = list(
                        ElementTree.parse(output / "postgres-tests.xml").iter("testsuite")
                    )
                    require(suites and sum(int(s.attrib["tests"]) for s in suites) > 0)
                    require(
                        all(
                            s.attrib[k] == "0"
                            for s in suites
                            for k in ("errors", "failures", "skipped")
                        )
                    )
                else:
                    normal_chain(url, output, static_dir)
            require(source_seal() == sealed)
            write(output / "source-after.json", source_seal())
            complete = True
        finally:
            proof["cleanup_errors"] = []
            try:
                with psycopg.connect(conninfo, connect_timeout=3) as connection:
                    proof["remaining_owned_database_sessions"] = connection.execute(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname=ANY(%s)", (databases,)
                    ).fetchone()[0]
            except BaseException:
                proof["cleanup_errors"].append("SESSION_OBSERVATION_UNCONFIRMED")
            try:
                # Only the original Popen/data directory is controlled. SQL
                # unavailability never authorizes another process or a Kill.
                if postgres.poll() is None:
                    command(
                        [
                            str(BIN / "pg_ctl.exe"),
                            "-D",
                            str(output / "data"),
                            "stop",
                            "-m",
                            "smart",
                            "-w",
                            "-t",
                            "20",
                        ],
                        name="postgres-stop",
                        output=output,
                        environment=environment,
                        timeout=25,
                    )
                    proof["pg_smart_stop"] = True
                proof["postgres_exit"] = postgres.wait(timeout=5)
            except BaseException:
                proof["cleanup_errors"].append("OWNED_PG_STOP_UNCONFIRMED")
            proof["status"] = (
                "passed"
                if complete
                and proof["pg_smart_stop"]
                and proof["postgres_exit"] == 0
                and proof.get("remaining_owned_database_sessions") == 0
                and not proof["cleanup_errors"]
                else "unconfirmed"
            )
            write(output / "result.json", proof)
    require(proof["status"] == "passed")
    print(json.dumps({"status": "passed", "proof": str(output / "result.json")}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--static-dir", type=Path)
    args = parser.parse_args()
    if not args.run:
        parser.print_help()
        return 0
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    try:
        run(args.static_dir.resolve() if args.static_dir else None)
        return 0
    except BaseException:
        print(
            json.dumps({"status": "unconfirmed", "code": "FIVE_MINUTE_ACCEPTANCE_UNCONFIRMED"}),
            flush=True,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
