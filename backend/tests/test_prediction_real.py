"""Opt-in real sealed-input/read-view acceptance; never issue or evaluate predictions.

Only a new disabled, target-configured strategy may be saved in the dedicated T14
backup copy. Market, observation, financial and prediction facts remain unchanged.
No Worker, network source, synthetic quote, future clock or approval override.
"""

import copy
import hashlib
import os
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market import baostock_prediction_review as prediction_review
from laicai.market import source_policy
from laicai.market.history import load_view
from laicai.market.models import BarRevision, CalendarSnapshot, Instrument, SnapshotBar
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.research.pipeline import digest
from laicai.research.predictions import engine as kernel
from laicai.research.predictions import input_contract
from laicai.research.predictions.schemas import PredictionTarget
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

pytestmark = pytest.mark.integration
NAME = "真实预测验收 · 等待用途确认"
OWNED_DATABASE = "laicai_test_predictions_real20261011"
OWNED_DATABASES = {OWNED_DATABASE, "laicai_test_predictions_real_restore20261011"}
CONFIG_TABLES = {
    "strategy_drafts",
    "strategy_releases",
    "strategy_instances",
    "strategy_commands",
    "strategy_release_visibility",
    "strategy_versions",
}


def business_fingerprint(engine):
    """Read-only hashes, excluding only the explicitly owned configuration writes."""
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        tables = connection.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        )
        result = {}
        for table in tables:
            if table in CONFIG_TABLES:
                continue
            # Names come exclusively from pg_tables, not user input.
            quoted = connection.dialect.identifier_preparer.quote(table)
            rows = list(
                connection.scalars(
                    text(
                        f"SELECT to_jsonb(t)::text FROM public.{quoted} t "
                        "ORDER BY to_jsonb(t)::text"
                    )
                )
            )
            result[table] = {
                "count": len(rows),
                "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest(),
            }
        return result


def test_real_seals_calendar_and_unapproved_read_view_preserve_business_history():
    if (
        os.environ.get("LAICAI_PREDICTION_REAL_ACCEPTANCE") != "1"
        or os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") != "1"
    ):
        pytest.skip("Requires explicit real prediction acceptance and isolated database opt-ins")
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    assert url, "Dedicated PostgreSQL URL is required"
    settings = Settings(database_url=SecretStr(url), market_collection_enabled=False)
    engine = create_database_engine(settings)
    assert engine.url.database in OWNED_DATABASES
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == engine.url.database
        assert source_policy.REAL_PREDICTION_APPROVALS == {
            prediction_review.SOURCE_ID: prediction_review.SOURCE_EVIDENCE_HASH,
        }
        before = business_fingerprint(engine)
        assert before["predictions"]["count"] == before["simulation_accounts"]["count"] == 0
        with Session(engine) as session, session.begin():
            assert (
                session.scalar(text("SELECT count(*) FROM bar_revisions WHERE data_mode <> 'real'"))
                == 0
            )
            view = load_view(session, "XSHG:510300")
            assert view and view.strategy
            identity = session.get(Instrument, "XSHG:510300")
            stored_calendar = session.get(CalendarSnapshot, view.snapshot.calendar_id)
            calendar = input_contract.validate_calendar_seal(
                stored_calendar,
                identity=identity,
                mode="real",
                evidence_cutoff=view.snapshot.cutoff,
            )
            members = list(
                session.execute(
                    select(SnapshotBar.position, BarRevision)
                    .join(BarRevision, SnapshotBar.bar_id == BarRevision.id)
                    .where(SnapshotBar.snapshot_id == view.snapshot.id)
                    .order_by(SnapshotBar.position)
                )
            )
            bars = input_contract.validate_snapshot_seal(
                view.snapshot,
                view.strategy,
                members,
                identity=identity,
                calendar=calendar,
                known_at=datetime.now(UTC),
            )
            assert len(bars) == 183
            assert (bars[0].trading_date, bars[-1].trading_date) == (
                date(2026, 1, 5),
                date(2026, 10, 9),
            )
            assert all(bar.source_published_at is None for bar in bars)
            assert bars[-1].close == Decimal("4.385")
            target = PredictionTarget(
                horizon_sessions=1, up_threshold="0.01", down_threshold="-0.01"
            )
            for start, end in (
                (date(2026, 6, 18), date(2026, 6, 22)),
                (date(2026, 9, 30), date(2026, 10, 8)),
                (date(2026, 10, 9), date(2026, 10, 12)),
            ):
                resolved = kernel.resolve_target(calendar, start, view.snapshot.cutoff, target)
                assert resolved.end_date == end
            # A true approval label must not bless changed prices or membership.
            changed_bar = SimpleNamespace(
                **{
                    **{
                        key: value
                        for key, value in bars[-1].__dict__.items()
                        if not key.startswith("_")
                    },
                    "close": bars[-1].close + 1,
                }
            )
            with pytest.raises(input_contract.InputRejected):
                input_contract.validate_bar_seal(
                    changed_bar,
                    identity=identity,
                    calendar=calendar,
                    mode="real",
                    receipt_cutoff=view.snapshot.cutoff,
                )
            with pytest.raises(input_contract.InputRejected, match="SNAPSHOT_MEMBERSHIP_MISMATCH"):
                input_contract.validate_snapshot_seal(
                    view.snapshot,
                    view.strategy,
                    members[1:],
                    identity=identity,
                    calendar=calendar,
                    known_at=datetime.now(UTC),
                )
            config = copy.deepcopy(strategies.templates()[0]["default_config"])
            config.update(name=NAME, prediction_target=target.model_dump(mode="json"))
            config["note"] = "只读门禁验收；不启用实例、不发行预测、不开放用途或导出。"
            config["timing"]["delay_minutes"] = 180
            suffix = digest(config)
            draft = strategies.create_draft(
                session,
                CreateDraft(
                    config=StrategyConfig.model_validate(config),
                    idempotency_key="prediction-real-draft-" + suffix,
                ),
            )
            for action, key in (
                (strategies.validate_draft, "validate"),
                (strategies.publish_draft, "publish"),
            ):
                result = action(
                    session,
                    draft["id"],
                    RevisionCommand(
                        expected_revision=1, idempotency_key=f"prediction-real-{key}-" + suffix
                    ),
                )
            release_id = result["id"]
            assert result["instance"]["desired_state"] == "disabled"
        with TestClient(create_app(settings), base_url="http://127.0.0.1:8030") as client:
            for scope in ("formal", "backfill"):
                response = client.get(f"/api/v1/predictions/releases/{release_id}?scope={scope}")
                assert response.status_code == 200, response.text
                page = response.json()
                assert page["data_mode"] == "real" and page["scope"] == scope
                assert page["items"] == [] and page["summary"]["total"] == 0
                assert page["summary"]["hit_rate"] is None
                assert page["reason_code"] == "NO_PREDICTIONS"
                if scope == "formal":
                    assert page["issuance"]["status"] == "blocked"
                    assert page["issuance"]["reason_code"] == "STRATEGY_NOT_RUNNING"
                else:
                    assert page["issuance"]["status"] == "not_checked"
                assert (
                    datetime.fromisoformat(page["issuance"]["checked_at"]).utcoffset() is not None
                )
                assert response.headers["cache-control"] == "no-store"
        assert business_fingerprint(engine) == before
    finally:
        engine.dispose()
