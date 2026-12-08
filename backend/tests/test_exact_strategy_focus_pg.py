"""Finite in-process GET acceptance; only normally migrated owned TEST DB writes."""

import os
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch

from laicai.main import create_app
from laicai.market.catalog import candidate_instrument
from laicai.market.history import load_view
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import service
from laicai.research.strategies.schemas import (
    CreateDraft,
    RevisionCommand,
    StrategyConfig,
    VisibilityCommand,
)

FLAGS = ("LAICAI_STRATEGY_FOCUS_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit finite strategy-focus acceptance and isolated TEST database required",
    ),
]


def key():
    return "exact-focus-" + uuid4().hex


@contextmanager
def readonly_sql(engine):
    queries = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY")
        )
        if " FROM DATA_SNAPSHOTS" in normalized or " FROM OBSERVATIONS" in normalized:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        queries.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield queries
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def exercise(engine, settings, progress):
    instrument = candidate_instrument().model_copy(
        update={
            "id": "TEST:EXACT_FOCUS",
            "symbol": "EXACT_FOCUS",
            "venue": "TEST",
            "verification_status": "fixture",
        }
    )
    with Session(engine) as session, session.begin():
        session.add(Instrument(**instrument.model_dump(mode="json")))
        session.flush()
        batch = make_batch(instrument.id, count=30)
        commit_observation(
            session,
            prepare_batch(batch),
            run_id=key(),
            attempt=1,
            observed_at=batch.cutoff + timedelta(seconds=1),
        )
        old = load_view(session, instrument.id)
        old_context, old_id = old.id, old.strategy.id
        config = StrategyConfig.model_validate(
            {
                **service.templates()[0]["default_config"],
                "instrument_ids": [instrument.id],
                "name": "TEST exact old release",
            }
        )
        draft = service.create_draft(session, CreateDraft(config=config, idempotency_key=key()))
        service.validate_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
        release = service.publish_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
        service.change_visibility(
            session,
            release["id"],
            VisibilityCommand(expected_revision=1, archived=True, idempotency_key=key()),
        )
    progress["stage"] = "later-normal-history"
    with Session(engine) as session, session.begin():
        batch = make_batch(instrument.id, count=31)
        commit_observation(
            session,
            prepare_batch(batch),
            run_id=key(),
            attempt=1,
            observed_at=batch.cutoff + timedelta(seconds=1),
        )
        current = load_view(session, instrument.id)
        assert current.strategy.id != old_id and current.id != old_context
        service.create_draft(
            session,
            CreateDraft(
                config=config.model_copy(update={"name": "TEST newer unrelated draft"}),
                idempotency_key=key(),
            ),
        )
    baseline = fingerprint(engine)
    application = create_app(settings.model_copy(update={"incident_monitor_enabled": False}))
    with TestClient(application) as client:
        api_engine = application.state.engine
        progress["stage"] = "actual-readonly-old-market-context"
        with readonly_sql(api_engine) as queries:
            old_response = client.get(
                "/api/v1/strategies/ma-5-20",
                params={
                    "instrument_id": instrument.id,
                    "data_mode": "fixture",
                    "context": old_context,
                },
            )
        assert old_response.status_code == 200
        result = old_response.json()
        assert result["contract"] == "fixed-market-strategy/v1"
        assert result["view_context"]["id"] == old_context and result["observation"]["id"] == old_id
        assert result["observation"]["decision_date"] == "2026-08-30"
        assert result["observation"]["ma5"] == "128" and result["observation"]["ma20"] == "120.5"
        assert any("CURRENT_DATABASE()" in query for query in queries)
        assert old_response.headers["cache-control"] == "no-store"
        progress["stage"] = "actual-readonly-exact-archived-release"
        with readonly_sql(api_engine):
            selected = client.get("/api/v1/strategies/releases/" + release["id"])
        assert selected.status_code == 200
        assert selected.json()["id"] == release["id"] and selected.json()["archived"] is True
        assert selected.json()["config"]["name"] == "TEST exact old release"
        assert selected.json()["config_hash"] == release["config_hash"]
        with readonly_sql(api_engine):
            wrong_mode = client.get(
                "/api/v1/strategies/ma-5-20",
                params={
                    "instrument_id": instrument.id,
                    "data_mode": "real",
                    "context": old_context,
                },
            )
            missing = client.get("/api/v1/strategies/releases/" + str(uuid4()))
            rules = client.get(
                "/api/v1/strategies/ma-5-20",
                params={"instrument_id": instrument.id, "data_mode": "fixture"},
            )
        assert wrong_mode.status_code == 404
        assert missing.status_code == 404
        assert (
            rules.status_code == 200
            and rules.json()["observation"] is None
            and rules.json()["view_context"] is None
        )
        assert fingerprint(engine) == baseline
    assert fingerprint(engine) == baseline


def test_fixed_market_context_and_archived_release_remain_exact_and_get_only():
    progress = {"stage": "explicit-isolation"}
    failed = None
    source = None
    original = None
    try:
        settings = Settings(
            database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]),
            incident_monitor_enabled=False,
        )
        source = create_database_engine(settings)
        with source.connect() as connection:
            actual = connection.scalar(text("SELECT current_database()"))
            assert actual == source.url.database and "test" in actual.lower().split("_")
        original = fingerprint(source)
        with isolated_process_database(settings) as lease:
            engine = create_database_engine(lease.settings)
            try:
                progress["stage"] = "owned-normal-migration-and-seed"
                exercise(engine, lease.settings, progress)
            finally:
                engine.dispose()
    except Exception:
        failed = progress["stage"]
    finally:
        if source is not None:
            try:
                if original is not None and fingerprint(source) != original:
                    failed = "retained-source-changed"
            except Exception:
                failed = "retained-source-recheck"
            finally:
                source.dispose()
    if failed is not None:
        pytest.fail("EXACT_STRATEGY_FOCUS_ACCEPTANCE_FAILED: " + failed, pytrace=False)
