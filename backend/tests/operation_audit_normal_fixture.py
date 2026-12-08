"""New0049 normal-API inputs; importing never creates resources or approvals."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import current_schema_restore_checks as catalog
from resume_fixtures import fixture_rules
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.execution import accounts, benchmark_service, subjects
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.platform.operation_audit_contract import canonical
from laicai.platform.operation_audit_models import OperationAuditEvent
from laicai.platform.operation_audit_sources import record_from_row
from laicai.platform.pool_read_guard import pool_read_guard
from laicai.research.strategies import service
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

HEAD = "0049_operation_audit"
TOTAL = 22
IDENTITY_KEYS = {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
IDENTITY_SQL = text(
    "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),d.datdba::bigint,"
    "shobj_description(d.oid,'pg_database'),(pg_control_system()).system_identifier::text "
    "FROM pg_database d WHERE d.datname=current_database()"
)


def require(value):
    if not value:
        raise ValueError("OPERATION_AUDIT_NORMAL_UNCONFIRMED")


def identity_value(value, token):
    require(type(token) is str and re.fullmatch(r"[0-9a-f]{32}", token))
    require(type(value) is dict and set(value) == IDENTITY_KEYS)
    require(value["database"] == "laicai_test_op_audit_" + token)
    require(value["owner"] == "laicai")
    require(value["marker"] == "laicai-operation-audit-normal-owner:" + token)
    require(all(type(value[key]) is int and 0 < value[key] < 2**32 for key in ("oid", "owner_oid")))
    require(type(value["system_identifier"]) is str and value["system_identifier"].isdecimal())
    require(0 < int(value["system_identifier"]) < 2**64)
    return dict(value)


@dataclass(frozen=True)
class Prepared:
    token: str
    identity_json: str
    config_json: str
    account_id: str
    seed_release_id: str

    @property
    def identity(self):
        return identity_value(json.loads(self.identity_json), self.token)

    @property
    def config(self):
        return StrategyConfig.model_validate_json(self.config_json).model_dump(mode="json")


def verify_identity(session, expected):
    subjects.require_database(session, "fixture")
    actual = tuple(session.execute(IDENTITY_SQL).one())
    require(
        actual
        == tuple(
            expected[key]
            for key in ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
        )
    )
    require(session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD)


def seed(session, *, token, identity):
    """Caller owns a fresh TEST transaction. Exactly five local-program receipts."""
    expected = identity_value(identity, token)
    require(not session.new and not session.dirty and not session.deleted)
    verify_identity(session, expected)
    require(session.scalar(select(func.count()).select_from(OperationAuditEvent)) == 0)
    instrument = candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token.upper(),
            "symbol": token.upper(),
            "venue": "TEST",
            "timezone": "UTC",
            "name": "TEST operation audit",
            "verification_status": "fixture",
        }
    )
    require(session.get(Instrument, instrument.id) is None)
    session.add(Instrument(**instrument.model_dump(mode="json")))
    session.flush()
    config = StrategyConfig.model_validate(
        {
            **service.templates()[0]["default_config"],
            "name": "TEST seed " + token[:12],
            "instrument_ids": [instrument.id],
        }
    )

    def key(label):
        return "audit-normal-" + token + "-seed-" + label

    draft = service.create_draft(session, CreateDraft(config=config, idempotency_key=key("create")))
    service.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key("validate"))
    )
    release = service.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key("publish"))
    )
    opened = accounts._command(
        session,
        key("open"),
        "open",
        {
            "release_id": release["id"],
            "test_scope": True,
        },
        lambda: benchmark_service.create_pending_experiment(
            session,
            release=session.get(StrategyRelease, release["id"]),
            identity=instrument,
            name="TEST audit pending pair",
            initial_cash=Decimal("100000"),
            rules=fixture_rules(),
            key=key("open"),
            created_at=datetime.now(UTC),
            mode="fixture",
            creation_proof=None,
        ),
    )
    return Prepared(
        token,
        canonical(expected),
        canonical(config.model_dump(mode="json")),
        opened["id"],
        release["id"],
    )


def originals(engine, prepared):
    """Original-source admission in its own complete RR/read-only transaction."""
    with pool_read_guard(engine), engine.connect() as connection:
        connection.execution_options(isolation_level="REPEATABLE READ")
        with connection.begin(), Session(connection, autoflush=False) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            verify_identity(session, prepared.identity)
            values = [
                record_from_row(session, row)
                for row in session.scalars(
                    select(OperationAuditEvent).order_by(OperationAuditEvent.ordinal.desc())
                )
            ]
            require(all(value.scope == "fixture" for value in values))
            require(not session.new and not session.dirty and not session.deleted)
    return values


def snapshot(engine, prepared):
    """Complete73-table/120-trigger/14-sequence state, with identity rechecks."""

    def identity():
        with pool_read_guard(engine), engine.connect() as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                session.execute(text("SET TRANSACTION READ ONLY"))
                verify_identity(session, prepared.identity)

    identity()
    with pool_read_guard(engine):
        result = catalog.snapshot(engine)
    identity()
    require(result["protection_and_sequences"]["schema_revision"] == HEAD)
    return result


def control_arguments(stage, *, port=28062, directory=None):
    """Standard launcher/control argv only; Root owns processes and original handles."""
    require(type(port) is int and port == 28062)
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
