"""Current owned-PG refresh failures, with explicitly synthetic source clocks.

No provider child or external request is run. Each case owns a fresh current
TEST database; fixture payloads are engineering inputs, never new real captures.
"""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import current_api_monitor_process as files
import pytest
from accept_account_matrix import fingerprint
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_stock_profile_contract import parse
from test_stock_profiles_pg import FLAGS
from test_stock_profiles_pg import stock_env as stock_env

from laicai.market import stock_profile_refresh as refresh
from laicai.market import stock_profiles as storage
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot
from laicai.market.stock_profile_read_contract import EVIDENCE_PATHS
from laicai.market.stock_profile_refresh_contract import RefreshInvalid, decode_record
from laicai.market.stock_profile_v3_contract import admit

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock profile acceptance and owned TEST isolation required",
    ),
]
BASE = datetime(2026, 10, 21, 1, 30, tzinfo=UTC)


@pytest.fixture
def env(stock_env, monkeypatch):
    state = SimpleNamespace(engine=stock_env.engine, now=BASE)
    monkeypatch.setattr(refresh, "utc_now", lambda: state.now)
    monkeypatch.setattr(storage, "utc_now", lambda: state.now)

    def collect():
        state.now += timedelta(seconds=1)
        raw = parse().model_dump(mode="json")
        raw["received_at"] = state.now
        for index, (section, name) in enumerate(EVIDENCE_PATHS):
            raw[section][name]["received_at"] = state.now - timedelta(microseconds=7 - index)
        return admit(raw, now=state.now)

    monkeypatch.setattr(refresh, "collect", collect)
    with Session(state.engine) as session:
        descriptor = dict(
            session.execute(
                text(
                    "SELECT current_database() AS database,d.oid,current_user AS owner,"
                    "shobj_description(d.oid,'pg_database') AS marker "
                    "FROM pg_database d WHERE d.datname=current_database()"
                )
            )
            .mappings()
            .one()
        )
    leaf = "stock-profile-current-pg-resource-" + descriptor["database"].split("_")[-1] + ".json"
    files.write_new(Path(__file__).resolve().parents[2] / "artifacts" / leaf, descriptor, cap=4096)
    return state


def record(env):
    with Session(env.engine, autoflush=False) as session:
        return decode_record(refresh._values(session))


def assert_no_facts(env):
    with Session(env.engine) as session:
        assert session.scalar(select(func.count()).select_from(StockProfileReceipt)) == 0
        assert session.scalar(select(func.count()).select_from(StockProfileSnapshot)) == 0


def test_publication_rollback_resamples_actual_failure_completion_clock(env, monkeypatch):
    def publication_failed(_session, _batch):
        env.now += timedelta(seconds=3)
        raise RuntimeError("SYNTHETIC_PUBLICATION_FAILURE")

    monkeypatch.setattr(storage, "publish", publication_failed)
    result = refresh.sweep(env.engine, now=env.now)
    assert result == {"status": "failed", "reason_code": "STOCK_PROFILE_REFRESH_FAILED"}
    saved = record(env)
    assert saved.finished == env.now == BASE + timedelta(seconds=4)
    assert saved.next_attempt == BASE + timedelta(minutes=15)
    assert saved.success is saved.snapshot_id is saved.receipt_id is None
    assert_no_facts(env)


def test_rollback_clock_regression_preserves_pending_instead_of_inventing_finish(env, monkeypatch):
    def publication_failed(_session, _batch):
        env.now = BASE
        raise RuntimeError("SYNTHETIC_CLOCK_REGRESSION")

    monkeypatch.setattr(storage, "publish", publication_failed)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_CLOCK_INVALID"):
        refresh.sweep(env.engine, now=env.now)
    saved = record(env)
    assert saved.outcome == "in_progress" and saved.finished is None
    assert saved.failures == 0
    assert_no_facts(env)


def test_source_exit_unknown_keeps_original_error_pending_and_restart_not_due(env, monkeypatch):
    from laicai.market.providers.stock_profile_transport import StockProfileTransportError

    original = StockProfileTransportError("STOCK_PROFILE_CLEANUP_UNCONFIRMED")
    original.code = "STOCK_PROFILE_CLEANUP_UNCONFIRMED"

    def unconfirmed():
        env.now += timedelta(seconds=1)
        raise original

    monkeypatch.setattr(refresh, "collect", unconfirmed)
    with pytest.raises(StockProfileTransportError) as caught:
        refresh.sweep(env.engine, now=env.now)
    assert caught.value is original
    saved = record(env)
    assert saved.outcome == "in_progress" and saved.finished is None
    assert saved.failures == 0
    assert_no_facts(env)
    before = fingerprint(env.engine)
    env.engine.dispose()
    monkeypatch.setattr(refresh, "collect", lambda: pytest.fail("not due must not collect"))
    assert refresh.sweep(env.engine, now=BASE + timedelta(seconds=60)) == {"status": "not_due"}
    assert fingerprint(env.engine) == before
