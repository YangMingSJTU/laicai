"""Official reported-profile values in newly owned PostgreSQL TEST DBs only.

The reviewed capture lease checks both explicit flags and the private logical
admin placeholder, then connects only to postgres and its random owned DB.
These finite publish/HTTP checks never open a retained source, download a PDF,
start main lifespan, run a Worker, or listen on a port. The source was verified
separately; reported June values do not prove current prices or financial rights.
"""

import json
import os
import re
import socket
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, date, datetime
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from accept_account_matrix import fingerprint
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_task_source_capture_pg import FLAGS, PRIVATE_SENTINELS, _safe_pg
from test_task_source_capture_pg import captured as captured

from laicai.market import profile_collection, routes, watchlist
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.market.profile_contract import (
    INSTRUMENT_ID,
    SOURCE_QUALITY_REASON,
    FundProfileBatch,
    ProfileReport,
    snapshot_id,
)
from laicai.market.providers.sse_profiles import ProfileCollectionRejected
from laicai.platform.health import SCHEMA_REVISION

PATH = "/api/v1/instruments/XSHG:510300/profile"
TABLE = "fund_profile_snapshots"
RECEIVED = datetime(2026, 8, 30, 9, 0, 0, 123456, tzinfo=UTC)
DOCUMENT = (
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_2Q86.pdf"
)
DOCUMENT_HASH = "c58a800bd564014e2d49826a0e9ccd965fdee8333a37f138e41442ad71dfe0ad"
FROM_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z_0-9]*)"?')
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]


@_safe_pg()
def test_finite_collector_publishes_captured_source_and_rejects_before_network_when_withdrawn(
    profile_env,
    monkeypatch,
):
    env, batch = profile_env, _batch()
    calls = []
    profile_collection._load_runtime()

    def collect():
        calls.append("captured-official-batch")
        return batch

    monkeypatch.setattr(profile_collection, "collect", collect)
    result = profile_collection.collect_and_publish(env.engine)
    assert result == {"snapshot_id": snapshot_id(batch), "created": True}
    with Session(env.engine) as session:
        _assert_profile(env.profiles.load_profile(session, INSTRUMENT_ID), batch)
    baseline = fingerprint(env.engine)

    def failed_source():
        raise ProfileCollectionRejected("PROFILE_TEMPLATE_UNSUPPORTED")

    monkeypatch.setattr(profile_collection, "collect", failed_source)
    with pytest.raises(ProfileCollectionRejected):
        profile_collection.collect_and_publish(env.engine)
    assert fingerprint(env.engine) == baseline
    with Session(env.engine) as session, session.begin():
        identity = session.get(Instrument, INSTRUMENT_ID)
        identity.capabilities = {
            **identity.capabilities,
            "profile": {
                "status": "disabled",
                "reason_code": "TEST_WITHDRAWN",
                "reason": "Withdrawn",
            },
        }
    baseline = fingerprint(env.engine)
    monkeypatch.setattr(profile_collection, "collect", collect)
    with pytest.raises(env.profiles.ProfileRejected, match="PROFILE_DISABLED"):
        profile_collection.collect_and_publish(env.engine)
    assert calls == ["captured-official-batch"]
    assert fingerprint(env.engine) == baseline


def _batch(*, received_at=None):
    source_report = os.environ.get("LAICAI_FUND_PROFILE_SOURCE_JUNIT")
    if source_report:
        try:
            root = ET.parse(source_report).getroot()
            suites = list(root.iter("testsuite"))
            properties = root.findall(".//property[@name='fund_profile_source_batch']")
            if (
                not suites
                or len(properties) != 1
                or any(
                    int(suite.get(key, "0")) != 0
                    for suite in suites
                    for key in ("failures", "errors", "skipped")
                )
            ):
                raise ValueError
            batch = FundProfileBatch.model_validate_json(properties[0].get("value", ""))
            if (
                batch.report.document_url != DOCUMENT
                or batch.report.document_sha256 != DOCUMENT_HASH
            ):
                raise ValueError
        except (OSError, ET.ParseError, ValueError, TypeError):
            pytest.fail("FUND_PROFILE_SOURCE_CAPTURE_INVALID", pytrace=False)
        if received_at is None:
            return batch
        payload = batch.model_dump(mode="python")
        payload["report"]["received_at"] = received_at
        return FundProfileBatch.model_validate(payload)
    return FundProfileBatch(
        report=ProfileReport(
            title="华泰柏瑞沪深300交易型开放式指数证券投资基金2026年中期报告",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 6, 30),
            announced_on=date(2026, 8, 29),
            received_at=received_at or RECEIVED,
            document_url=DOCUMENT,
            document_sha256=DOCUMENT_HASH,
            evidence_pages=(5, 6, 30),
        ),
        full_name="华泰柏瑞沪深300交易型开放式指数证券投资基金",
        manager="华泰柏瑞基金管理有限公司",
        custodian="中国工商银行股份有限公司",
        benchmark="沪深300指数",
        inception_date=date(2012, 5, 4),
        listing_date=date(2012, 5, 28),
        net_assets_cny="94872183996.40",
        total_units="18914887690.00",
        unit_nav_cny="5.0157",
        management_fee_annual_rate="0.0015",
        custody_fee_annual_rate="0.0005",
        fee_effective_from=None,
    )


@pytest.fixture(scope="session")
def profile_public_dto_capture(record_testsuite_property):
    if os.environ.get("LAICAI_FUND_PROFILE_DTO_CAPTURE") != "1":
        return None

    def record(payload, *, database):
        value = {"path": PATH, "query": {}, "payload": payload}
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        if (
            database in encoded
            or any(
                marker in encoded
                for marker in (*PRIVATE_SENTINELS, '"token"', '"attempt_token"', '"password"')
            )
            or any(
                scheme in encoded.lower()
                for scheme in ("postgresql://", "postgresql+psycopg://", "private://")
            )
        ):
            pytest.fail("FUND_PROFILE_PUBLIC_DTO_CAPTURE_INVALID", pytrace=False)
        # Official public PDF URLs and hash references are intentional DTO data.
        record_testsuite_property("fund_profile_public_dto", encoded)

    return record


@pytest.fixture
def profile_env(captured, monkeypatch, profile_public_dto_capture):
    with _safe_pg():
        profiles = import_module("laicai.market.profiles")
        model = import_module("laicai.market.profile_models").FundProfileSnapshot
        assert SCHEMA_REVISION == "0046_forward_simulation"
        with Session(captured.engine) as session:
            assert (
                session.scalar(text("SELECT version_num FROM alembic_version")) == SCHEMA_REVISION
            )
        # Normal catalog/watchlist admission retains the migration's unverified
        # identity. No source-policy approval or verified account is manufactured.
        admitted = watchlist.add_watchlist(captured.engine, candidate_instrument())
        assert admitted.instrument.id == INSTRUMENT_ID
        assert admitted.instrument.verification_status == "unverified"
        network_calls = []

        def no_network(*_args, **_kwargs):
            network_calls.append("forbidden")
            raise AssertionError("FUND_PROFILE_EXTERNAL_NETWORK_FORBIDDEN")

        monkeypatch.setattr(socket, "create_connection", no_network)
        monkeypatch.setattr(urllib.request, "urlopen", no_network)
        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
        yield SimpleNamespace(
            engine=captured.engine,
            profiles=profiles,
            model=model,
            capture=profile_public_dto_capture,
        )
        assert network_calls == []


@contextmanager
def _client(env):
    application = FastAPI()
    application.state.engine = env.engine
    application.include_router(routes.router, prefix="/api/v1")
    with TestClient(application) as client:
        yield client


def _snapshots(env):
    with Session(env.engine) as session:
        return [
            {
                column.name: deepcopy(getattr(row, column.name))
                for column in env.model.__table__.columns
            }
            for row in session.scalars(
                select(env.model).order_by(env.model.received_at, env.model.id)
            )
        ]


def _capabilities(env):
    with Session(env.engine) as session:
        row = session.get(Instrument, INSTRUMENT_ID)
        return deepcopy(row.capabilities), row.verification_status


def _only_profile_changes(before, after):
    assert set(before) == set(after)
    assert all(
        after[key] == value for key, value in before.items() if key not in {TABLE, "instruments"}
    )


@contextmanager
def _readonly_profile_sql(engine):
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized == (
            "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        # A profile read may consult only its own snapshots and catalog;
        # health preflight reads schema/version metadata, never quote/research/
        # account facts, registers a task, or evaluates a strategy.
        assert set(FROM_TABLE.findall(normalized)) <= {
            "ALEMBIC_VERSION",
            "PLATFORM_METADATA",
            "INSTRUMENTS",
            "FUND_PROFILE_SNAPSHOTS",
        }
        health = normalized == "SELECT 1" or normalized.startswith(
            (
                "SELECT TO_REGCLASS(",
                "SELECT VERSION_NUM FROM ALEMBIC_VERSION",
                "SELECT VALUE FROM PLATFORM_METADATA",
            )
        )
        if normalized.startswith("SELECT ") and not health:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get(client, env, *, params=None, status=200, code=None):
    before = fingerprint(env.engine)
    with _readonly_profile_sql(env.engine) as statements:
        response = client.get(PATH, params=params)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert env.engine.url.database not in response.text
    assert all(marker not in response.text for marker in PRIVATE_SENTINELS)
    assert fingerprint(env.engine) == before
    payload = response.json()
    if code is not None:
        assert payload["detail"]["code"] == code
    if status == 200:
        assert any("CURRENT_DATABASE()" in statement for statement in statements)
        if env.capture is not None:
            env.capture(payload, database=env.engine.url.database)
    return payload


def _assert_profile(payload, batch):
    assert set(payload) == {
        "instrument_id",
        "data_mode",
        "quality",
        "items",
        "summary",
        "next_cursor",
        "as_of",
    }
    assert payload["instrument_id"] == INSTRUMENT_ID and payload["data_mode"] == "real"
    assert payload["quality"] == {
        "status": "partial",
        "reason_code": "FUND_REPORTED_PROFILE",
        "reason": SOURCE_QUALITY_REASON,
    }
    assert payload["items"] == [] and payload["next_cursor"] is None
    assert payload["as_of"] == "2026-06-30"
    assert payload["summary"] == {
        "snapshot_id": snapshot_id(batch),
        **batch.model_dump(mode="json"),
    }
    assert payload["summary"]["fee_effective_from"] is None


def _reject_history_sql(session, statement, *, message):
    rejected = False
    try:
        with session.begin_nested():
            session.execute(text(statement))
    except DBAPIError as error:
        rejected = (
            getattr(error.orig, "sqlstate", None) == "P0001"
            and getattr(getattr(error.orig, "diag", None), "message_primary", None) == message
        )
    if not rejected:
        raise RuntimeError("FUND_PROFILE_IMMUTABILITY_GUARD_NOT_ENFORCED") from None


@_safe_pg()
def test_normal_publish_is_atomic_idempotent_display_only_and_history_is_immutable(profile_env):
    env, batch = profile_env, _batch()
    before = fingerprint(env.engine)
    capabilities, verified = _capabilities(env)
    assert _snapshots(env) == []
    # The producer returns before the caller commits. A normal caller failure
    # must roll both the snapshot and newly available profile capability back.
    with pytest.raises(RuntimeError, match="FUND_PROFILE_SYNTHETIC_CALLER_ROLLBACK"):
        with Session(env.engine) as session, session.begin():
            result = env.profiles.publish(session, batch)
            assert result == {"snapshot_id": snapshot_id(batch), "created": True}
            assert (
                session.get(Instrument, INSTRUMENT_ID).capabilities["profile"]["status"]
                == "available"
            )
            raise RuntimeError("FUND_PROFILE_SYNTHETIC_CALLER_ROLLBACK")
    assert fingerprint(env.engine) == before
    with Session(env.engine) as session, session.begin():
        first = env.profiles.publish(session, batch)
        second = env.profiles.publish(session, batch)
    assert first == {"snapshot_id": snapshot_id(batch), "created": True}
    assert second == {"snapshot_id": snapshot_id(batch), "created": False}
    saved = _snapshots(env)
    assert len(saved) == 1 and saved[0]["payload"] == batch.model_dump(mode="json")
    current, verification = _capabilities(env)
    assert verification == verified == "unverified"
    assert current["profile"]["status"] == "available"
    assert {key: value for key, value in current.items() if key != "profile"} == {
        key: value for key, value in capabilities.items() if key != "profile"
    }
    _only_profile_changes(before, fingerprint(env.engine))

    with Session(env.engine) as session, session.begin():
        for statement in (
            f"UPDATE {TABLE} SET payload=payload",
            f"DELETE FROM {TABLE}",
            f"TRUNCATE {TABLE}",
        ):
            _reject_history_sql(session, statement, message="fund profile snapshots are immutable")
        path = Path(__file__).resolve().parents[1] / "migrations/versions/0032_fund_profiles.py"
        spec = spec_from_file_location("fund_profile_downgrade_guard", path)
        migration = module_from_spec(spec)
        spec.loader.exec_module(migration)
        # Execute the actual guarded downgrade in a savepoint. The exception
        # occurs before either DROP; no history is discarded or trigger bypassed.
        with pytest.raises(DBAPIError) as caught, session.begin_nested():
            migration.op = Operations(MigrationContext.configure(session.connection()))
            migration.downgrade()
        if (
            getattr(caught.value.orig, "sqlstate", None) != "P0001"
            or getattr(caught.value.orig.diag, "message_primary", None)
            != "cannot discard immutable fund profiles"
        ):
            raise RuntimeError("FUND_PROFILE_DOWNGRADE_GUARD_NOT_ENFORCED") from None
    assert _snapshots(env) == saved
    with Session(env.engine) as session, session.begin():
        invalid = batch.model_copy(update={"net_assets_cny": "-1"})
        with pytest.raises(env.profiles.ProfileRejected) as rejected:
            env.profiles.publish(session, invalid)
        assert rejected.value.code == "PROFILE_PAYLOAD_INVALID"
    assert _snapshots(env) == saved


@_safe_pg()
def test_original_profile_http_reads_real_report_without_quotes_or_research_and_never_writes(
    profile_env,
):
    env, batch = profile_env, _batch()
    with _client(env) as client:
        empty = _get(client, env)
        assert empty["instrument_id"] == INSTRUMENT_ID and empty["data_mode"] == "unavailable"
        assert empty["quality"]["reason_code"] == "PROFILE_NOT_COLLECTED"
        assert empty["summary"] is empty["as_of"] is empty["next_cursor"] is None
        assert empty["items"] == []
        with Session(env.engine) as session, session.begin():
            env.profiles.publish(session, batch)
            instrument = session.get(Instrument, INSTRUMENT_ID)
            instrument.capabilities = {
                **instrument.capabilities,
                "research": {
                    "status": "disabled",
                    "reason_code": "TEST_QUOTE_ONLY",
                    "reason": "No research",
                },
            }
        with Session(env.engine) as session:
            assert (
                session.scalar(
                    text("SELECT count(*) FROM data_snapshots WHERE instrument_id=:id"),
                    {"id": INSTRUMENT_ID},
                )
                == 0
            )
            assert session.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
        _assert_profile(_get(client, env), batch)
        _get(client, env, params={"scope": "fixture"}, status=422, code="INVALID_PROFILE_QUERY")
        _get(
            client,
            env,
            params=[("cursor", "a"), ("cursor", "b")],
            status=422,
            code="INVALID_PROFILE_QUERY",
        )
        # A later receipt of the same official report is a new immutable
        # snapshot, not a fabricated correction of the disclosed values.
        later = _batch(received_at=datetime.now(UTC))
        assert later.report.received_at > batch.report.received_at
        with Session(env.engine) as session, session.begin():
            env.profiles.publish(session, later)
        rows = _snapshots(env)
        assert len(rows) == 2 and rows[0]["id"] == snapshot_id(batch)
        _assert_profile(_get(client, env), later)


@_safe_pg()
def test_display_withdrawal_survives_new_publication_and_profile_loader_never_autoflushes(
    profile_env,
):
    env, batch = profile_env, _batch()
    with Session(env.engine) as session, session.begin():
        env.profiles.publish(session, batch)
        instrument = session.get(Instrument, INSTRUMENT_ID)
        instrument.capabilities = {
            **instrument.capabilities,
            "profile": {
                "status": "disabled",
                "reason_code": "TEST_WITHDRAWN",
                "reason": "Display withdrawn",
            },
        }
    with _client(env) as client:
        _get(client, env, status=403, code="PROFILE_DISABLED")
        newer = _batch(received_at=datetime.now(UTC))
        assert newer.report.received_at > batch.report.received_at
        with Session(env.engine) as session, session.begin():
            result = env.profiles.publish(session, newer)
        assert result["created"] is True
        assert _capabilities(env)[0]["profile"]["status"] == "disabled"
        _get(client, env, status=403, code="PROFILE_DISABLED")
        assert len(_snapshots(env)) == 2
        with Session(env.engine) as session, session.begin():
            instrument = session.get(Instrument, INSTRUMENT_ID)
            instrument.capabilities = {
                **instrument.capabilities,
                "profile": {
                    "status": "available",
                    "reason_code": "TEST_REOPENED",
                    "reason": "Explicit display restoration",
                },
            }
        _assert_profile(_get(client, env), newer)
    before = fingerprint(env.engine)
    with Session(env.engine) as session:
        instrument = session.get(Instrument, INSTRUMENT_ID)
        instrument.name = "Pending local edit must never flush during a profile read"
        operations = []

        def select_only(_connection, _cursor, statement, _parameters, *_args):
            assert statement.lstrip().upper().startswith("SELECT ")
            operations.append("SELECT")

        connection = session.connection()
        event.listen(connection, "before_cursor_execute", select_only)
        try:
            _assert_profile(env.profiles.load_profile(session, INSTRUMENT_ID), newer)
            assert instrument in session.dirty
        finally:
            event.remove(connection, "before_cursor_execute", select_only)
        assert operations
    assert fingerprint(env.engine) == before
