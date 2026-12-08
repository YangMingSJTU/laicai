"""Opt-in public TestClient/real-PG verification in a brand-new owned cluster.

This is ASGI TestClient evidence, never TCP/browser/collector evidence. Retain
the normally stopped database, full command outputs and original body hashes.
"""

import argparse
import json
import os
import runpy
import secrets
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
HELPERS = runpy.run_path(
    str(ROOT / "scripts/verify_intraday_monitor.py"), run_name="public_reader_test_helpers"
)
BIN = HELPERS["BIN"]
require = HELPERS["require"]
command = HELPERS["command"]
write = HELPERS["write"]


def run():
    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import URL

    require(Path(sys.prefix).resolve() == (ROOT / "backend/.venv").resolve())
    token = uuid4().hex
    output = ROOT / ".local" / ("test-public-monitor-reader-" + token)
    require(output.resolve().is_relative_to((ROOT / ".local").resolve()))
    output.mkdir(parents=True, exist_ok=False)
    write(output / "owner.json", {"token": token, "purpose": "new TEST public ASGI reader"})
    print(json.dumps({"started": True, "directory": str(output)}), flush=True)
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("LAICAI_", "PG"))
    }
    password = secrets.token_hex(24)
    password_file = output / "init-password.tmp"
    password_file.write_text(password, encoding="ascii")
    try:
        command(
            [
                str(BIN / "initdb.exe"),
                "-D",
                str(output / "data"),
                "-U",
                "laicai_public_reader_test",
                "--pwfile",
                str(password_file),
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
        password_file.unlink(missing_ok=True)
    url = URL.create(
        "postgresql+psycopg",
        username="laicai_public_reader_test",
        password=password,
        host="127.0.0.1",
        port=HELPERS["unused_port"](),
        database="postgres",
    )
    conninfo = url.set(drivername="postgresql").render_as_string(hide_password=False)
    completed, native_exit = False, None
    with (output / "postgres.log").open("xb") as log:
        postgres = subprocess.Popen(
            [
                str(BIN / "postgres.exe"),
                "-D",
                str(output / "data"),
                "-h",
                "127.0.0.1",
                "-p",
                str(url.port),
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
        write(output / "postgres-launch.json", {"pid": postgres.pid, "port": url.port})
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
            database = "laicai_test_public_reader_" + token[:12]
            marker = "laicai-public-reader-owner:" + token
            with psycopg.connect(conninfo, autocommit=True) as connection:
                actual = connection.execute(
                    "SELECT (pg_control_system()).system_identifier::text,current_user,"
                    "current_database()"
                ).fetchone()
                require(actual[1:] == ("laicai_public_reader_test", "postgres"))
                write(output / "cluster-identity.json", list(actual))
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
            target = url.set(database=database).render_as_string(hide_password=False)
            command(
                [
                    sys.executable,
                    "-m",
                    "laicai.platform.migrate",
                ],
                name="migrate",
                output=output,
                environment={**environment, "LAICAI_DATABASE_URL": target},
                timeout=90,
            )
            command(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "backend/tests/test_intraday_pg.py::"
                    "test_public_testclient_actual_engine_preserves_full_database_and_sequences",
                    "--junitxml=" + str(output / "public-testclient.xml"),
                ],
                name="public-testclient",
                output=output,
                environment={
                    **environment,
                    "LAICAI_INTRADAY_TEST_DATABASE_URL": target,
                    "LAICAI_INTRADAY_TEST_DATABASE_MARKER": marker,
                    "LAICAI_INTRADAY_PUBLIC_PG_ARTIFACT_DIR": str(output),
                },
                timeout=90,
            )
            suites = list(ElementTree.parse(output / "public-testclient.xml").iter("testsuite"))
            require(sum(int(suite.attrib["tests"]) for suite in suites) == 1)
            require(
                all(
                    suite.attrib[key] == "0"
                    for suite in suites
                    for key in ("errors", "failures", "skipped")
                )
            )
            with psycopg.connect(conninfo) as connection:
                owner = connection.execute(
                    "SELECT pg_get_userbyid(datdba),shobj_description(oid,'pg_database'),"
                    "(SELECT count(*) FROM pg_stat_activity WHERE datname=%s) "
                    "FROM pg_database WHERE datname=%s",
                    (database, database),
                ).fetchone()
                require(owner == ("laicai_public_reader_test", marker, 0))
                write(
                    output / "owned-database-finish.json",
                    {
                        "database": database,
                        "owner": owner[0],
                        "marker": owner[1],
                        "remaining_sessions": owner[2],
                    },
                )
            completed = True
        finally:
            try:
                require(json.loads((output / "owner.json").read_text())["token"] == token)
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
                        "complete": completed and native_exit == 0,
                        "testclient_business_checks_complete": completed,
                        "postgres_exit": native_exit,
                        "database_retained": True,
                        "transport": "ASGI TestClient with actual PostgreSQL, not TCP",
                    },
                )
    require(completed and native_exit == 0)
    print(json.dumps({"complete": True, "directory": str(output)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    if parser.parse_args().run:
        try:
            run()
        except BaseException:
            print("PUBLIC_READER_TEST_UNCONFIRMED", file=sys.stderr)
            raise SystemExit(1) from None
    else:
        parser.print_help()
