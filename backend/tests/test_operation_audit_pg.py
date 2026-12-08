"""Opt-in one new owned TEST database; definitions alone allocate nothing.

Normal migration/service/commit/rollback and source guards are tested here, not
TCP authentication, browser interaction, Worker scheduling or financial use.
Every body exception reaches the owned lease before any database cleanup.
"""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from process_database_support import isolated_process_database
from pydantic import SecretStr
from resume_fixtures import fixture_rules
from sqlalchemy import event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from laicai.execution import accounts, benchmark_service
from laicai.execution.models import SimulationCommand
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.platform import operation_audit_context as actor_context
from laicai.platform.access_control import Session as AccessSession
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.local_control import dispose_checked
from laicai.platform.operation_audit_contract import canonical, digest
from laicai.platform.operation_audit_models import OperationAuditEvent
from laicai.platform.operation_audit_sources import record_from_row
from laicai.platform.pool_read_guard import pool_read_guard
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyCommand, StrategyRelease
from laicai.research.strategies.schemas import (
    CopyRelease,
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
    UpdateDraft,
    VisibilityCommand,
)

FLAGS = ("LAICAI_OPERATION_AUDIT_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_OPERATION_AUDIT_TEST_ADMIN_URL"
UNKNOWN = "OPERATION_AUDIT_PG_OUTCOME_UNCONFIRMED"
HEAD = "0049_operation_audit"
POST_CREATE_STATE = "stopped"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit operation-audit PG and owned TEST isolation flags required",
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
            == ("127.0.0.1", 15432, "laicai", "laicai_test_operation_audit_admin")
            and bool(url.password)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("OPERATION_AUDIT_TEST_ADMIN_INVALID", pytrace=False)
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
            with pool_read_guard(engine):
                yield SimpleNamespace(engine=engine, settings=lease.settings, identity=identity)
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


def key():
    return "operation-audit-" + uuid4().hex


def count(engine):
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(OperationAuditEvent))


def seed(session):
    token = uuid4().hex.upper()
    identity = candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token,
            "symbol": token,
            "venue": "TEST",
            "timezone": "UTC",
            "name": "操作审计合成品种",
            "verification_status": "fixture",
        }
    )
    session.add(Instrument(**identity.model_dump(mode="json")))
    session.flush()
    config = StrategyConfig.model_validate(
        {**strategies.templates()[0]["default_config"], "instrument_ids": [identity.id]}
    )
    draft = strategies.create_draft(session, CreateDraft(config=config, idempotency_key=key()))
    strategies.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
    )
    release = strategies.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
    )
    return identity, config, draft, release


def assert_rejected(session, sql, parameters=None):
    with pytest.raises(DBAPIError):
        with session.begin_nested():
            session.execute(text(sql), parameters or {})


def read_originals(engine):
    with Session(engine) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        rows = list(
            session.scalars(select(OperationAuditEvent).order_by(OperationAuditEvent.ordinal))
        )
        return [record_from_row(session, row) for row in rows]


def concurrent_create(settings, config, command_key, barrier):
    engine = create_database_engine(settings)
    primary, response = None, None
    try:
        with pool_read_guard(engine), Session(engine) as session, session.begin():
            barrier.wait(timeout=10)
            response = strategies.create_draft(
                session, CreateDraft(config=config, idempotency_key=command_key)
            )
    except BaseException as error:
        primary = error
    finally:
        try:
            closed = dispose_checked(engine) is True
        except BaseException:
            closed = False
        if not closed and primary is None:
            primary = Unconfirmed()
    if primary is not None:
        raise Unconfirmed() from None
    return response


def test_owned_stage_one_migration_commands_guards_and_sourceproof(record_property):
    with owned_database(record_property) as owned:
        engine = owned.engine
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid=c.relnamespace "
                        "WHERE n.nspname='public' AND c.relkind='r'"
                    )
                )
                == 73
            )
            assert (
                connection.scalar(text("SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal"))
                == 120
            )
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid=c.relnamespace "
                        "WHERE n.nspname='public' AND c.relkind='S'"
                    )
                )
                == 14
            )
        assert count(engine) == 0

        # Actual engine begin SET LOCAL must preserve the first-query position
        # for a following RR/read-only SET TRANSACTION. Context is server supplied
        # in this unit; this is not a TCP login/authentication claim.
        for enabled, authenticated in ((False, False), (True, False), (True, True)):
            access = AccessSession("unit-only-not-a-real-token", 1, 1) if authenticated else None
            token = actor_context._REQUEST.set(
                actor_context._RequestContext(
                    {"laicai.access_session": (None, access, 10)}, SimpleNamespace(enabled=enabled)
                )
            )
            try:
                with engine.connect() as connection, connection.begin():
                    connection.execute(
                        text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    )
                    assert (
                        connection.scalar(text("SHOW transaction_isolation")) == "repeatable read"
                    )
                    assert connection.scalar(text("SHOW transaction_read_only")) == "on"
                    actor = connection.scalar(text("SELECT operation_audit_actor()"))
                    assert actor["kind"] == (
                        "authenticated_single_user" if authenticated else "unauthenticated_request"
                    )
            finally:
                actor_context._REQUEST.reset(token)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT operation_audit_actor()")) == {
                "kind": "local_program",
                "channel": "local_program",
            }

        with Session(engine) as session, session.begin():
            identity, config, draft, release = seed(session)
        assert count(engine) == 3
        original = read_originals(engine)
        assert all(value.actor.kind == "local_program" for value in original)
        assert {value.action for value in original} == {
            "strategy.create",
            "strategy.validate",
            "strategy.publish",
        }

        # Attribution is taken from the installed transaction bridge, never from
        # a request payload. These server contexts are controlled PG unit inputs.
        for enabled, authenticated in ((False, False), (True, False), (True, True)):
            access = AccessSession("unit-only-not-a-real-token", 1, 1) if authenticated else None
            token = actor_context._REQUEST.set(
                actor_context._RequestContext(
                    {"laicai.access_session": (None, access, 10)}, SimpleNamespace(enabled=enabled)
                )
            )
            try:
                with Session(engine) as session, session.begin():
                    strategies.create_draft(
                        session, CreateDraft(config=config, idempotency_key=key())
                    )
            finally:
                actor_context._REQUEST.reset(token)
            last = read_originals(engine)[-1]
            assert last.actor.kind == (
                "authenticated_single_user" if authenticated else "unauthenticated_request"
            )
        before = count(engine)
        with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
            session.execute(
                text(
                    "SET LOCAL laicai.operation_audit_actor = "
                    '\'{"kind":"local_program","channel":"http"}\''
                )
            )
            strategies.create_draft(session, CreateDraft(config=config, idempotency_key=key()))
        assert count(engine) == before

        # Both SQL NULL and JSON null are legitimate pending source forms.
        with Session(engine) as session, session.begin():
            baseline = session.scalar(select(func.count()).select_from(OperationAuditEvent))
            for null in ("NULL", "'null'::jsonb"):
                command_key = key()
                session.execute(
                    text(
                        "INSERT INTO strategy_commands"
                        "(key,request_hash,operation,response,created_at) "
                        f"VALUES(:key,:hash,'create',{null},clock_timestamp())"
                    ),
                    {"key": command_key, "hash": "a" * 64},
                )
                assert (
                    session.scalar(select(func.count()).select_from(OperationAuditEvent))
                    == baseline
                )
                assert_rejected(
                    session,
                    "UPDATE strategy_commands SET request_hash='bad' WHERE key=:key",
                    {"key": command_key},
                )
                assert_rejected(
                    session,
                    "UPDATE strategy_commands SET response='[]'::jsonb WHERE key=:key",
                    {"key": command_key},
                )
                session.execute(
                    text(
                        "UPDATE strategy_commands SET response=CAST(:value AS jsonb) WHERE key=:key"
                    ),
                    {"value": json.dumps(draft), "key": command_key},
                )
                baseline += 1
                assert (
                    session.scalar(select(func.count()).select_from(OperationAuditEvent))
                    == baseline
                )
                for mutation in (
                    "response=response",
                    "response='{}'::jsonb",
                    "operation='update'",
                    "request_hash='bad'",
                ):
                    assert_rejected(
                        session,
                        f"UPDATE strategy_commands SET {mutation} WHERE key=:key",
                        {"key": command_key},
                    )
                assert_rejected(
                    session, "DELETE FROM strategy_commands WHERE key=:key", {"key": command_key}
                )
            assert_rejected(
                session,
                "INSERT INTO strategy_commands(key,request_hash,operation,response,created_at) "
                "VALUES(:key,:hash,'create','{}'::jsonb,clock_timestamp())",
                {"key": key(), "hash": "b" * 64},
            )

        # Real rollback consumes an identity value but commits neither source nor audit.
        rollback_key, before = key(), count(engine)
        with Session(engine) as session:
            strategies.create_draft(
                session, CreateDraft(config=config, idempotency_key=rollback_key)
            )
            assert (
                session.scalar(select(func.count()).select_from(OperationAuditEvent)) == before + 1
            )
            session.rollback()
        assert count(engine) == before
        with Session(engine) as session:
            assert session.get(StrategyCommand, rollback_key) is None

        # Successful commands retain object-specific versions and original replay.
        with Session(engine) as session, session.begin():
            strategies.update_draft(
                session,
                draft["id"],
                UpdateDraft(config=config, expected_revision=1, idempotency_key=key()),
            )
            strategies.copy_release(session, release["id"], CopyRelease(idempotency_key=key()))
            state_key = key()
            request = InstanceCommand(
                expected_revision=1, desired_state="paused", idempotency_key=state_key
            )
            state = strategies.change_instance(session, release["id"], request)
            saved_count = session.scalar(select(func.count()).select_from(OperationAuditEvent))
            assert strategies.change_instance(session, release["id"], request) == state
            assert (
                session.scalar(select(func.count()).select_from(OperationAuditEvent)) == saved_count
            )
            strategies.change_visibility(
                session,
                release["id"],
                VisibilityCommand(expected_revision=1, archived=True, idempotency_key=key()),
            )
            strategies.change_visibility(
                session,
                release["id"],
                VisibilityCommand(expected_revision=2, archived=False, idempotency_key=key()),
            )

        # Benchmark open is inserted before pair registration. The deferred
        # producer binds its actual final pair at commit and never publishes its ID.
        opening_key = key()
        with Session(engine) as session, session.begin():
            published = session.get(StrategyRelease, release["id"])
            now = datetime.now(UTC)
            before = session.scalar(select(func.count()).select_from(OperationAuditEvent))
            opened = accounts._command(
                session,
                opening_key,
                "open",
                {"release_id": published.id, "test_scope": True},
                lambda: benchmark_service.create_pending_experiment(
                    session,
                    release=published,
                    identity=identity,
                    name="TEST operation audit pair",
                    initial_cash=Decimal("100000"),
                    rules=fixture_rules(),
                    key=opening_key,
                    created_at=now,
                    mode="fixture",
                    creation_proof=None,
                ),
            )
            assert session.scalar(select(func.count()).select_from(OperationAuditEvent)) == before
            assert session.scalar(select(func.count()).select_from(SimulationCommand)) == 2
        assert count(engine) == before + 2
        with Session(engine) as session, session.begin():
            accounts.set_state(
                session,
                opened["id"],
                state=POST_CREATE_STATE,
                expected_revision=0,
                key=key(),
                test_scope=True,
            )

        concurrent_key, before = key(), count(engine)
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(concurrent_create, owned.settings, config, concurrent_key, barrier)
                for _ in range(2)
            ]
            first, second = [future.result(timeout=20) for future in futures]
        assert first == second and count(engine) == before + 1

        # Controlled delivery loss occurs strictly after the real PG commit.
        # The caller's first outcome remains unknown until a separate original-key read.
        unknown_key, before = key(), count(engine)

        class LostCommitReply(RuntimeError):
            pass

        def lose_reply(session):
            raise LostCommitReply("CONTROLLED_POST_COMMIT_DELIVERY_LOSS")

        with Session(engine) as session:
            created = strategies.create_draft(
                session, CreateDraft(config=config, idempotency_key=unknown_key)
            )
            event.listen(session, "after_commit", lose_reply)
            with pytest.raises(LostCommitReply):
                session.commit()
            event.remove(session, "after_commit", lose_reply)
        assert count(engine) == before + 1
        with Session(engine) as session, session.begin():
            assert (
                strategies.create_draft(
                    session, CreateDraft(config=config, idempotency_key=unknown_key)
                )
                == created
            )
        assert count(engine) == before + 1

        records = read_originals(engine)
        assert len({value.id for value in records}) == len(records)
        assert any(b.ordinal > a.ordinal + 1 for a, b in zip(records, records[1:], strict=False))
        benchmarks = [value for value in records if value.object.kind == "benchmark"]
        assert len(benchmarks) == 1 and benchmarks[0].object.id == opened["id"]
        assert opened["benchmark_account_id"] not in canonical(
            [value.model_dump(mode="json") for value in records]
        )
        assert all(
            value.before_version is None
            for value in records
            if value.action not in {"strategy.publish", "strategy.copy"}
        )
        with Session(engine) as session, session.begin():
            assert_rejected(session, "UPDATE platform_operation_audit_events SET scope='real'")
            assert_rejected(session, "DELETE FROM platform_operation_audit_events")
            assert_rejected(session, "TRUNCATE platform_operation_audit_events")
            assert_rejected(session, "TRUNCATE strategy_commands")
            assert_rejected(session, "TRUNCATE simulation_commands")
            assert_rejected(
                session,
                "INSERT INTO platform_operation_audit_events(strategy_command_key) VALUES(:key)",
                {"key": concurrent_key},
            )
        assert [value.model_dump(mode="json") for value in read_originals(engine)] == [
            value.model_dump(mode="json") for value in records
        ]
        record_property("complete_public_records", len(records))
        record_property(
            "public_record_digest", digest([value.model_dump(mode="json") for value in records])
        )
