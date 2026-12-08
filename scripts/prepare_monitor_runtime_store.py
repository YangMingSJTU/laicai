"""Prepare a NEW monitor-only cluster/profile. Never accepts an existing DB URL.

--test creates an independent TEST profile and can exercise two actual native
host generations. Default execution without --run only prints help. Old stores
and earlier unknown outcomes are retained, never adopted or deleted.
"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from verify_intraday_monitor import (
    BIN,
    ROOT,
    command,
    database_snapshot,
    require,
    unused_port,
    write,
)


def clean_environment():
    return {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("PG", "LAICAI_"))
    }


def prepare(static_dir, *, test, relay_config=None):
    import psycopg
    from laicai.market import monitor_runtime as profile
    from laicai.platform import backup_schedule_windows as windows
    from laicai.platform import local_control as control
    from psycopg import sql
    from sqlalchemy.engine import URL

    require(Path(sys.prefix).resolve() == (ROOT / "backend/.venv").resolve())
    parent = Path(os.environ["LOCALAPPDATA"]) / ("LaicaiMonitorTests" if test else "LaicaiMonitor")
    control._private(parent, create=not parent.exists())
    root = control._private(parent / uuid4().hex, create=True)
    pg_port = unused_port() if test else 15434
    local_port, public_port = (unused_port(), unused_port()) if test else (8062, 8060)
    require(len({pg_port, local_port, public_port}) == 3)
    with socket.socket() as check:
        check.bind(("127.0.0.1", pg_port))
    owner = "laicai_test_monitor_owner" if test else "laicai_monitor_owner"
    local_date = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d")
    database = "laicai_test_monitor_" + root.name[:12] if test else "laicai_monitor_" + local_date
    marker = "laicai-monitor-profile:" + root.name
    env = clean_environment()
    write(
        root / "creation-intent.json",
        {
            "contract": "monitor-new-store-intent/v1",
            "profile_id": root.name,
            "owner_sid": windows.current_sid(),
            "repo": str(ROOT),
            "created_at": control.now(),
            "test": test,
            "data_dir": str(root / "data"),
            "database": database,
            "owner": owner,
            "pg_port": pg_port,
            "local_port": local_port,
            "public_port": public_port,
            "relay_config": str(relay_config) if relay_config is not None else None,
        },
    )
    print(
        json.dumps(
            {
                "phase": "creating_new_test_store" if test else "creating_new_monitor_store",
                "root": str(root),
            }
        ),
        flush=True,
    )
    password = secrets.token_hex(32)
    pwfile = root / "init-password.tmp"
    pwfile.write_text(password, encoding="ascii")
    try:
        command(
            [
                str(BIN / "initdb.exe"),
                "-D",
                str(root / "data"),
                "-U",
                owner,
                "--pwfile",
                str(pwfile),
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                "--locale=C",
            ],
            name="initdb",
            output=root,
            environment=env,
            timeout=45,
        )
    finally:
        pwfile.unlink(missing_ok=True)
    target = URL.create(
        "postgresql+psycopg",
        username=owner,
        password=password,
        host="127.0.0.1",
        port=pg_port,
        database=database,
    )
    url = target.render_as_string(hide_password=False)
    conninfo = target.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    result = {
        "contract": "monitor-store-preparation/v1",
        "status": "unconfirmed",
        "profile_root": str(root),
        "test": test,
        "initial_pg_smart_stop": False,
        "initial_postgres_exit": None,
        "cleanup_errors": [],
    }
    write(root / "preparation-result.json", result)
    complete = False
    with (root / "postgres-bootstrap.log").open("xb") as log:
        postgres = subprocess.Popen(
            [
                str(BIN / "postgres.exe"),
                "-D",
                str(root / "data"),
                "-h",
                "127.0.0.1",
                "-p",
                str(pg_port),
                "-c",
                "max_connections=20",
                "-c",
                "shared_buffers=32MB",
            ],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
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
            command(
                [sys.executable, "-I", "-B", "-m", "laicai.platform.migrate"],
                name="migrate",
                output=root,
                environment=env | {"LAICAI_DATABASE_URL": url},
                timeout=90,
            )
            with psycopg.connect(
                target.set(drivername="postgresql").render_as_string(hide_password=False)
            ) as connection:
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                row = connection.execute("""SELECT current_database(),d.oid::bigint,
                    pg_get_userbyid(d.datdba),d.datdba::bigint,shobj_description(d.oid,'pg_database'),
                    (pg_control_system()).system_identifier::text FROM pg_database d
                    WHERE d.datname=current_database()""").fetchone()
                require(
                    connection.execute("SELECT version_num FROM alembic_version").fetchall()
                    == [(profile.REVISION,)]
                )
            identity = dict(
                zip(
                    ("database", "oid", "owner", "owner_oid", "marker", "system_identifier"),
                    row,
                    strict=True,
                )
            )
            require(
                identity["database"] == database
                and identity["owner"] == owner
                and identity["marker"] == marker
            )
            bootstrap = {
                "contract": "monitor-runtime-bootstrap/v1",
                "profile_id": root.name,
                "owner_sid": windows.current_sid(),
                "repo": str(control.REPO),
                "created_at": control.now(),
                "data_dir": str(root / "data"),
                "pg_bin": str(BIN),
                "pg_port": pg_port,
                "local_port": local_port,
                "public_port": public_port,
                "identity": identity,
                "creation": {
                    "initdb_exit_code": 0,
                    "migration_exit_code": 0,
                    "schema_revision": profile.REVISION,
                },
            }
            control._write(root / "bootstrap.json", bootstrap)
            profile_command = [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "laicai.market.monitor_runtime",
                "init",
                "--root",
                str(root),
                "--static-dir",
                str(static_dir),
                "--local-port",
                str(local_port),
                "--public-port",
                str(public_port),
                "--pg-port",
                str(pg_port),
            ]
            if relay_config is not None:
                profile_command.extend(["--relay-config", str(relay_config)])
            command(
                profile_command,
                name="profile-init",
                output=root,
                environment=env | {"LAICAI_MONITOR_DATABASE_URL": url},
                timeout=30,
            )
            result["identity"] = identity
            complete = True
        finally:
            try:
                if postgres.poll() is None:
                    command(
                        [
                            str(BIN / "pg_ctl.exe"),
                            "-D",
                            str(root / "data"),
                            "stop",
                            "-m",
                            "smart",
                            "-w",
                            "-t",
                            "20",
                        ],
                        name="bootstrap-smart-stop",
                        output=root,
                        environment=env,
                        timeout=25,
                    )
                    result["initial_pg_smart_stop"] = True
                result["initial_postgres_exit"] = postgres.wait(timeout=5)
            except BaseException:
                result["cleanup_errors"].append("ORIGINAL_BOOTSTRAP_PG_STOP_UNCONFIRMED")
            result["status"] = (
                "prepared"
                if complete
                and result["initial_pg_smart_stop"]
                and result["initial_postgres_exit"] == 0
                and not result["cleanup_errors"]
                else "unconfirmed"
            )
            write(root / "preparation-result.json", result)
    require(result["status"] == "prepared")
    return root


def exercise(root):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    import httpx
    from laicai.market import intraday_service
    from laicai.market import monitor_runtime as profile
    from laicai.market import monitor_runtime_host as host
    from laicai.market.intraday_contract import CreateRule, SourceBatch
    from laicai.platform.config import Settings
    from laicai.platform.database import create_database_engine
    from pydantic import SecretStr

    _, _, bootstrap, _ = profile.load_profile(root)
    raw = profile.load_secret(root, bootstrap)
    settings = Settings(database_url=SecretStr(raw))
    env = clean_environment()
    case = {"contract": "monitor-runtime-acceptance/v1", "status": "unconfirmed", "generations": []}
    write(root / "control-acceptance.json", case)
    post = {
        "request_id": str(uuid4()),
        "instrument_id": "TEST:RUNTIME_PERSISTENCE",
        "side": "buy",
        "direction": "cross_above",
        "threshold": "10.50",
    }
    original_rule = None
    before = None
    for generation in (1, 2):
        with (root / f"host-{generation}.log").open("xb") as log:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "laicai.market.monitor_runtime",
                    "run",
                    "--root",
                    str(root),
                ],
                cwd=ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            record = {
                "generation": generation,
                "launcher_pid": child.pid,
                "original_exit": None,
                "stop_confirmed": False,
            }
            case["generations"].append(record)
            owned_ready = False
            try:
                deadline = time.monotonic() + 35
                while True:
                    require(child.poll() is None and time.monotonic() < deadline)
                    try:
                        ready = host.read_run(root)
                        owned_ready = True
                        break
                    except Exception:
                        time.sleep(0.2)
                record["run_id"] = ready[1].name
                record["host"] = ready[3]["host"]
                local, public = (
                    f"http://127.0.0.1:{bootstrap['local_port']}",
                    f"http://127.0.0.1:{bootstrap['public_port']}",
                )
                if before is None:
                    before = database_snapshot(settings)
                    write(root / "control-database-before.json", before)
                    # Library-only, explicitly TEST setup. The host keeps its
                    # source disconnected; the HTTP POST below is a receipt
                    # replay, never relabelled as initial HTTP rule creation.
                    engine = create_database_engine(settings)
                    relay = "http://127.0.0.1:18765/owned-runtime-test"
                    try:
                        now = datetime.now(UTC)
                        intraday_service.ingest(
                            engine,
                            relay,
                            SourceBatch.model_validate(
                                {
                                    "contract": "intraday-quotes/v1",
                                    "source_id": "owned-runtime-test",
                                    "quotes": [
                                        {
                                            "instrument_id": post["instrument_id"],
                                            "name": "TEST持久保存",
                                            "price": "10.00",
                                            "previous_close": "10.00",
                                            "quote_at": now.isoformat(),
                                            "market_status": "trading",
                                        }
                                    ],
                                }
                            ),
                            received_at=now,
                        )
                        original_rule = intraday_service.create_rule(
                            engine,
                            CreateRule.model_validate(post),
                            settings=SimpleNamespace(
                                intraday_monitor_enabled=True, intraday_source_url=SecretStr(relay)
                            ),
                        )["rule"]
                    finally:
                        engine.dispose()
                    case["fixture_seed"] = "normal_library_TEST_ingest_and_create"
                with httpx.Client(trust_env=False, timeout=5) as client:
                    for name, address in (("local", local), ("public", public)):
                        response = client.get(
                            address + "/api/v1/monitor",
                            headers={"Origin": "https://yangmingsjtu.github.io"}
                            if name == "public"
                            else {},
                        )
                        (root / f"generation-{generation}-{name}.body").write_bytes(
                            response.content
                        )
                        write(
                            root / f"generation-{generation}-{name}.headers.json",
                            list(response.headers.multi_items()),
                        )
                        require(response.status_code == 200)
                        payload = response.json()
                        require(
                            payload["contract"] == "intraday-monitor/v2"
                            and payload["collection_interval_seconds"] == 300
                        )
                        if name == "public":
                            require(
                                payload["quote_status"] == "unconfigured"
                                and payload["rules"] == []
                                and payload["instruments"] == []
                            )
                        elif generation == 2:
                            require(payload["rules"] == [original_rule])
                    result = client.post(
                        local + "/api/v1/monitor/rules", json=post, headers={"Origin": local}
                    )
                    require(result.status_code == 200)
                    require(result.json()["rule"] == original_rule)
                current = database_snapshot(settings)
                write(root / f"control-database-generation-{generation}.json", current)
                if generation == 1:
                    changes = {
                        name
                        for name in before["tables"]
                        if before["tables"][name] != current["tables"][name]
                    }
                    require(
                        changes
                        == {
                            "intraday_rules",
                            "intraday_commands",
                            "intraday_quotes",
                            "intraday_runtime",
                        }
                        and before["sequences"] == current["sequences"]
                    )
                    require(
                        current["tables"]["intraday_rules"]["count"]
                        == current["tables"]["intraday_commands"]["count"]
                        == 1
                    )
                    saved = current
                else:
                    require(current == saved)
            finally:
                if owned_ready:
                    command(
                        [
                            sys.executable,
                            "-I",
                            "-B",
                            "-m",
                            "laicai.market.monitor_runtime",
                            "stop",
                            "--root",
                            str(root),
                        ],
                        name=f"host-stop-{generation}",
                        output=root,
                        environment=env,
                        timeout=35,
                    )
                    record["stop_confirmed"] = True
                    record["original_exit"] = child.wait(timeout=5)
                write(root / "control-acceptance.json", case)
            require(record["stop_confirmed"] and record["original_exit"] == 0)
    case["status"] = "passed"
    write(root / "control-acceptance.json", case)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--exercise", action="store_true")
    parser.add_argument("--static-dir", type=Path)
    parser.add_argument("--relay-config", type=Path)
    args = parser.parse_args()
    if not args.run:
        parser.print_help()
        return 0
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    try:
        require(args.static_dir is not None and (args.static_dir / "index.html").is_file())
        require(not args.exercise or args.test)
        require(not args.exercise or args.relay_config is None)
        require(args.relay_config is None or args.relay_config.is_file())
        root = prepare(
            args.static_dir.resolve(),
            test=args.test,
            relay_config=args.relay_config.resolve() if args.relay_config is not None else None,
        )
        if args.exercise:
            exercise(root)
        print(
            json.dumps(
                {"status": "test_passed" if args.exercise else "prepared", "root": str(root)}
            ),
            flush=True,
        )
        return 0
    except BaseException:
        print(
            json.dumps({"status": "unconfirmed", "code": "MONITOR_STORE_PREPARATION_UNCONFIRMED"}),
            flush=True,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
