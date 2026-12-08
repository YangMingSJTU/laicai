"""Opt-in new owned TEST child: actual DDL/seals/immutability, not TCP authentication.

Importing allocates nothing. Only Root dispatches the explicitly isolated PG run.
An unconfirmed test body is propagated to the lease so its database is retained.
"""

import json
import os
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import current_schema_restore_checks as catalog
import psycopg
import pytest
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from laicai.platform import operation_audit_context as actor_context
from laicai.platform.access_control import Session as AccessSession
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.local_control import dispose_checked
from laicai.platform.pool_read_guard import pool_read_guard
from laicai.platform.sensitive_access_contract import Event, canonical
from laicai.platform.sensitive_access_models import SensitiveAccessEvent
from laicai.platform.sensitive_access_store import (
    HEAD,
    SensitiveAccessError,
    persist_event,
    record_from_row,
)

FLAGS = ("LAICAI_SENSITIVE_ACCESS_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_SENSITIVE_ACCESS_TEST_ADMIN_URL"
UNKNOWN = "SENSITIVE_ACCESS_PG_OUTCOME_UNCONFIRMED"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit sensitive-access PG and owned TEST isolation flags required",
    ),
]


class Unconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def admin_settings():
    try:
        url = make_url(os.environ.get(ADMIN, ""))
        valid = (
            all(os.environ.get(flag) == "1" for flag in FLAGS)
            and not any(key.upper().startswith("PG") for key in os.environ)
            and url.drivername == "postgresql+psycopg"
            and not url.query
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_sensitive_access_admin")
            and bool(url.password)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("SENSITIVE_ACCESS_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(
        database_url=SecretStr(os.environ[ADMIN]),
        static_dir=None,
        market_collection_enabled=False,
        incident_monitor_enabled=False,
        auth_enabled=False,
    )


@contextmanager
def owned_database(record_property):
    with isolated_process_database(
        admin_settings(), preserve_on_error_codes=frozenset({UNKNOWN})
    ) as lease:
        engine, primary = None, None
        try:
            engine = create_database_engine(lease.settings)
            actor_context.install_actor_context(engine)
            with pool_read_guard(engine), engine.connect() as connection:
                identity = tuple(
                    connection.execute(
                        text(
                            "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),"
                            "d.datdba::bigint,shobj_description(d.oid,'pg_database'),"
                            "(pg_control_system()).system_identifier::text FROM pg_database d "
                            "WHERE d.datname=current_database()"
                        )
                    ).one()
                )
                assert identity[0] == lease.name and identity[2] == "laicai"
                assert type(identity[1]) is type(identity[3]) is int
                assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", identity[4])
                assert identity[5].isdecimal()
                assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            record_property("owned_test_identity", json.dumps(identity))
            yield engine
            assert engine.pool.checkedout() == 0
        except (DBAPIError, psycopg.Error):
            primary = Unconfirmed()
        except BaseException as error:
            primary = error
        finally:
            if engine is not None:
                try:
                    disposed = dispose_checked(engine) is True
                except BaseException:
                    disposed = False
                if not disposed and primary is None:
                    primary = Unconfirmed()
        if primary is not None:
            try:
                vars(primary)["code"] = UNKNOWN
            except BaseException:
                raise Unconfirmed() from None
            raise primary from None


def value(*, action="access.login"):
    login = action == "access.login"
    return Event(
        contract="sensitive-access-event/v1",
        occurrence_id=uuid4().hex,
        source_kind="server_access_decision",
        actor={"kind": "authenticated_single_user", "channel": "http"},
        action=action,
        object={"kind": "api_instance", "id": str(uuid4())},
        before_version=None,
        after_version=None,
        outcome="session_created" if login else "logout_processed",
        reason="ACCESS_SESSION_CREATED" if login else "ACCESS_LOGOUT_PROCESSED",
        occurred_at=datetime.now(UTC),
        context={
            "schema_revision": HEAD,
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64,
        },
    )


def pending(payload):
    return SensitiveAccessEvent(
        occurrence_id=payload["occurrence_id"],
        source_kind=payload["source_kind"],
        occurred_at=datetime.fromisoformat(payload["occurred_at"]),
        payload=payload,
    )


def records(engine):
    with pool_read_guard(engine), engine.connect() as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            rows = session.scalars(
                select(SensitiveAccessEvent).order_by(SensitiveAccessEvent.ordinal)
            )
            return [record_from_row(row) for row in rows]


def test_owned_0050_sql_seals_gaps_immutable_rows_and_confirmed_store(record_property):
    with owned_database(record_property) as engine:
        before = catalog.snapshot(engine)
        protection = before["protection_and_sequences"]
        assert (
            protection["table_count"],
            protection["triggers"]["count"],
            protection["sequences"]["count"],
        ) == (74, 123, 15)
        assert before["logical"]["platform_sensitive_access_events"]["count"] == 0
        record_property("catalog_counts", "74/123/15")

        # The original begin listener uses SET LOCAL, preserving first-query RR/RO.
        token = actor_context._REQUEST.set(
            SimpleNamespace(
                runtime=SimpleNamespace(enabled=True),
                scope={"laicai.access_session": (None, AccessSession("a" * 64, 1, 1), 1)},
            )
        )
        try:
            with pool_read_guard(engine), engine.connect() as connection, connection.begin():
                connection.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                assert tuple(
                    connection.execute(
                        text(
                            "SELECT current_setting('transaction_read_only'),"
                            "current_setting('transaction_isolation')"
                        )
                    ).one()
                ) == ("on", "repeatable read")
        finally:
            actor_context._REQUEST.reset(token)

        first_event = value()
        first = persist_event(engine, first_event)
        assert first.event == first_event and first.ordinal == 1
        assert first.recorded_at.tzinfo is not None
        assert canonical(records(engine)) == canonical([first])
        with pytest.raises(SensitiveAccessError):
            persist_event(engine, first_event)  # unique occurrence; never an automatic resend
        second = persist_event(engine, value(action="access.logout"))
        assert second.ordinal > first.ordinal + 1

        class RolledBack(Exception):
            pass

        rolled = None
        with pytest.raises(RolledBack):
            with pool_read_guard(engine), Session(engine) as session, session.begin():
                saved = pending(value().model_dump(mode="json"))
                session.add(saved)
                session.flush([saved])
                rolled = record_from_row(saved)
                raise RolledBack()
        third = persist_event(engine, value())
        assert third.ordinal > rolled.ordinal
        expected = [first, second, third]
        assert canonical(records(engine)) == canonical(expected)

        for statement in [
            "UPDATE platform_sensitive_access_events SET id=id",
            "DELETE FROM platform_sensitive_access_events",
            "TRUNCATE platform_sensitive_access_events",
        ]:
            with pytest.raises(DBAPIError):
                with pool_read_guard(engine), Session(engine) as session, session.begin():
                    session.execute(text(statement))
            assert canonical(records(engine)) == canonical(expected)

        for mutate in [
            lambda p: p.update(password="controlled_private_extra"),
            lambda p: p["actor"].update(kind="local_program"),
            lambda p: p["context"].update(source_fingerprint=int("1" * 64)),
            lambda p: p.update(action="access.logout"),
        ]:
            payload = value().model_dump(mode="json")
            mutate(payload)
            with pytest.raises(DBAPIError):
                with pool_read_guard(engine), Session(engine) as session, session.begin():
                    session.add(pending(payload))
                    session.flush()
            assert canonical(records(engine)) == canonical(expected)

        after = catalog.snapshot(engine)
        assert after["protection_and_sequences"] == before["protection_and_sequences"]
        for name in set(before["logical"]) - {"schema", "platform_sensitive_access_events"}:
            assert before["logical"][name] == after["logical"][name]
        assert after["logical"]["platform_sensitive_access_events"]["count"] == 3
        record_property("records", "3")
        record_property("record_ids", json.dumps([item.id for item in expected]))
        record_property("evidence_kind", "owned_TEST_PG_unit_no_TCP_authentication")
