"""Current50 owned normal-API readers; no resources or mutations on import."""

import copy
import re
from pathlib import Path

import current_schema_restore_checks as catalog
from psycopg import sql
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.platform.pool_read_guard import pool_read_guard
from laicai.platform.sensitive_access_models import SensitiveAccessEvent
from laicai.platform.sensitive_access_store import record_from_row

HEAD = "0050_sensitive_access"
PORT = 28063
IDENTITY_SQL = text(
    "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),d.datdba::bigint,"
    "shobj_description(d.oid,'pg_database'),(pg_control_system()).system_identifier::text "
    "FROM pg_database d WHERE d.datname=current_database()"
)
IDENTITY_KEYS = ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")


def require(value):
    if not value:
        raise ValueError("SENSITIVE_ACCESS_NORMAL_UNCONFIRMED")


def identity_value(value, token):
    require(type(token) is str and re.fullmatch(r"[0-9a-f]{32}", token))
    require(type(value) is dict and set(value) == set(IDENTITY_KEYS))
    require(value["database"] == "laicai_test_access_" + token)
    require(value["owner"] == "laicai")
    require(value["marker"] == "laicai-sensitive-access-normal-owner:" + token)
    require(all(type(value[k]) is int and 0 < value[k] < 2**32 for k in ("oid", "owner_oid")))
    require(type(value["system_identifier"]) is str and value["system_identifier"].isdecimal())
    require(0 < int(value["system_identifier"]) < 2**64)
    return dict(value)


def verify_identity(session, expected):
    require(tuple(session.execute(IDENTITY_SQL).one()) == tuple(expected[k] for k in IDENTITY_KEYS))
    require(session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD)


def originals(engine, expected):
    with pool_read_guard(engine), engine.connect() as connection:
        connection.execution_options(isolation_level="REPEATABLE READ")
        with connection.begin(), Session(connection, autoflush=False) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            verify_identity(session, expected)
            values = [
                record_from_row(row)
                for row in session.scalars(
                    select(SensitiveAccessEvent).order_by(SensitiveAccessEvent.ordinal.desc())
                )
            ]
            require(not session.new and not session.dirty and not session.deleted)
    return values


def raw_originals(engine, expected):
    """Retain actual PG JSON text/lexical originals alongside model admission."""
    with pool_read_guard(engine), engine.connect() as connection:
        connection.execution_options(isolation_level="REPEATABLE READ")
        with connection.begin(), Session(connection, autoflush=False) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            verify_identity(session, expected)
            rows = (
                session.execute(
                    text(
                        "SELECT row_to_json(t)::text "
                        "FROM public.platform_sensitive_access_events t "
                        "ORDER BY ordinal DESC"
                    )
                )
                .scalars()
                .all()
            )
            require(all(type(row) is str and row for row in rows))
    return rows


def snapshot(engine, expected):
    def identity():
        with pool_read_guard(engine), engine.connect() as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                session.execute(text("SET TRANSACTION READ ONLY"))
                verify_identity(session, expected)

    identity()
    with pool_read_guard(engine), engine.connect() as connection, connection.begin():
        driver = connection.connection.driver_connection
        result = catalog._snapshot(driver)
        with Session(connection, autoflush=False) as session:
            verify_identity(session, expected)
        states = []
        for (name,) in driver.execute(
            "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename"
        ).fetchall():
            state = driver.execute(
                sql.SQL("SELECT last_value,is_called FROM public.{}").format(sql.Identifier(name))
            ).fetchone()
            require(type(state[0]) is int and type(state[1]) is bool)
            states.append([name, state[0], state[1]])
        result["sequence_states"] = states
        definitions = result["protection_and_sequences"]["sequences"]
        names = [item["name"] for item in definitions["items"]]
        require(definitions["count"] == 15 and len(names) == len(set(names)) == 15)
        require(len(states) == len({row[0] for row in states}) == 15)
        require({row[0] for row in states} == set(names))
    identity()
    require(result["protection_and_sequences"]["schema_revision"] == HEAD)
    return result


def excluding_access(value):
    """Only access table contents and its identity sequence may change on auth POST."""
    result = copy.deepcopy(value)
    require("platform_sensitive_access_events" in result["logical"])
    del result["logical"]["platform_sensitive_access_events"]
    states = result["sequence_states"]
    selected = [
        item for item in states if item[0] == "platform_sensitive_access_events_ordinal_seq"
    ]
    require(len(selected) == 1)
    selected[0][1:] = ["access-state-excluded"]
    # The original logical schema aggregates include mutable sequence states;
    # keep originals in each saved catalog, compare the unaffected components
    # and every independently captured other sequence state here.
    schema = result["logical"]["schema"]
    require(set(schema) == {"sha256", "trigger_count", "components"})
    require(
        set(schema["components"])
        == {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    )
    del schema["sha256"]
    del schema["components"]["sequences"]
    return result


def control_arguments(stage, *, port=PORT, directory=None):
    require(type(port) is int and port == PORT)
    if stage == "prepare":
        require(directory is None)
        return (
            "-I",
            "-B",
            "-m",
            "laicai.local_control",
            "prepare",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        )
    require(type(directory) is str and directory and "\x00" not in directory)
    require(Path(directory).is_absolute() and ".." not in Path(directory).parts)
    if stage == "start":
        return (
            "-I",
            "-B",
            "-m",
            "laicai.server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--control-directory",
            directory,
        )
    require(stage in {"ready", "stop"})
    args = ("-I", "-B", "-m", "laicai.local_control", stage, "--control-directory", directory)
    return args + (("--timeout-seconds", "30") if stage == "stop" else ())
