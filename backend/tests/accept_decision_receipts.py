"""Finite retained TEST receipt/UI acceptance; never launches any Worker.

Preparation deliberately uses historical synthetic clocks and TEST approvals.
The preview installs neither, permits GET/HEAD and SELECT/SHOW only, and retains
the dedicated database for inspection instead of rewriting frozen bindings.
"""

import argparse
import json
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from accept_account_matrix import assert_fresh, fingerprint, store_new
from accept_comparison_ui import read_only_app
from account_matrix_fixtures import historical_clock
from fastapi.testclient import TestClient
from resume_account_fixtures import approve, publish
from resume_account_fixtures import seed as seed_account
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_resume_accounts_postgres import dispatch, resume, window

from laicai.execution import accounts, decision_jobs, replay, resume_gate
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow, SimulationFact
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

ROOT = Path(__file__).resolve().parents[2]
DATABASE = "laicai_test_decision_receipts_accepted20261011"
MANIFEST = ROOT / "artifacts" / "decision-receipts-manifest-20261011.json"
BASELINE = ROOT / "artifacts" / "decision-receipts-baseline-20261011.json"
CONTRACT = "decision-receipts-test-acceptance/v1"


def checked_engine(settings):
    if any(
        os.environ.get(name) != "1"
        for name in (
            "LAICAI_DECISION_RECEIPTS_ACCEPTANCE",
            "LAICAI_E2E_DATABASE_ISOLATED",
        )
    ):
        raise RuntimeError("DECISION_RECEIPTS_EXPLICIT_ISOLATION_REQUIRED")
    engine = create_database_engine(settings)
    if (engine.url.host, engine.url.port, engine.url.database) != ("127.0.0.1", 15432, DATABASE):
        engine.dispose()
        raise RuntimeError("DECISION_RECEIPTS_EXACT_DATABASE_REQUIRED")
    with engine.connect() as connection:
        if connection.scalar(text("SELECT current_database()")) != DATABASE:
            raise RuntimeError("DECISION_RECEIPTS_CONNECTED_DATABASE_MISMATCH")
    if database_health(engine).status != "ready":
        raise RuntimeError("DECISION_RECEIPTS_MIGRATIONS_REQUIRED")
    return engine


def _due(session, item, patch):
    publish(session, item)
    item.clock.now = item.batch.cutoff + timedelta(seconds=2)
    approve(item, patch)
    win = (
        window(session, item)
        if not hasattr(item, "next_window_id")
        else session.get(SimulationDecisionWindow, item.next_window_id)
    )
    before = accounts.read_account(session, item.account_id, test_scope=True)
    projection_before = deepcopy(session.get(SimulationAccount, item.account_id).projection)
    result = dispatch(session, item, win)
    row = session.get(SimulationAccount, item.account_id)
    if win.status == "no_trade":
        assert (result["revision"], result["state_hash"], row.projection) == (
            before["revision"],
            before["state_hash"],
            projection_before,
        )
        assert result["orders"] == before["orders"] == [] and result["frozen_cash"] == "0"
    following = decision_jobs.summary(session, item.account_id)
    assert following["status"] == "waiting" and following["decision_close"] > replay.encode(
        win.decision_close
    )
    item.next_window_id = following["id"]
    return result


def seed(engine):
    if MANIFEST.exists() or BASELINE.exists():
        raise RuntimeError("DECISION_RECEIPTS_PRIOR_ARTIFACTS_REFUSED")
    fresh = fingerprint(engine)
    assert_fresh(engine, fresh)
    now = datetime.now(UTC)
    last_close = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if last_close + timedelta(hours=2) > now:
        last_close -= timedelta(days=1)
    items = []
    original = (accounts.utc_now, resume_gate.PROVIDERS, resume_gate.TRUSTED_REGISTRY)
    with Session(engine) as session, session.begin():
        for kind, capital in (
            ("target_met", "100000"),
            ("submitted", "100000"),
            ("below_lot", "100"),
        ):
            first_close = last_close - timedelta(days=2) if kind == "target_met" else last_close
            with (
                historical_clock(first_close - timedelta(hours=4)),
                pytest.MonkeyPatch.context() as patch,
            ):
                item = seed_account(
                    session,
                    patch,
                    decision_close=first_close,
                    extra_sessions=5,
                    initial_cash=Decimal(capital),
                )
                if kind == "target_met":
                    item.batch = item.batch.model_copy(
                        update={
                            "bars": tuple(
                                bar.model_copy(
                                    update={
                                        "open": Decimal(200 - index),
                                        "high": Decimal(202 - index),
                                        "low": Decimal(199 - index),
                                        "close": Decimal(201 - index),
                                    }
                                )
                                for index, bar in enumerate(item.batch.bars)
                            )
                        }
                    )
                    approve(item, patch)
                resume(session, item)
                result = _due(session, item, patch)
                if kind == "target_met":
                    for _ in range(2):
                        last = item.batch.bars[-1]
                        close = last.completed_at + timedelta(days=1)
                        price = last.close - Decimal("0.5")
                        added = last.model_copy(
                            update={
                                "trading_date": close.date(),
                                "completed_at": close,
                                "received_at": close + timedelta(minutes=2),
                                "open": price,
                                "high": price + 1,
                                "low": price - 1,
                                "close": price,
                            }
                        )
                        item.batch = item.batch.model_copy(
                            update={
                                "bars": item.batch.bars + (added,),
                                "decision_date": close.date(),
                                "cutoff": close + timedelta(hours=1),
                            }
                        )
                        result = _due(session, item, patch)
                assert item.clock.now < now
                receipts = list(
                    session.scalars(
                        select(SimulationDecisionReceipt)
                        .where(
                            SimulationDecisionReceipt.account_id == item.account_id,
                        )
                        .order_by(SimulationDecisionReceipt.sequence)
                    )
                )
                expected_count = 3 if kind == "target_met" else 1 if kind == "below_lot" else 0
                assert len(receipts) == expected_count
                if kind == "submitted":
                    assert len(result["orders"]) == 1 and result["frozen_cash"] == "90000"
                items.append(
                    {
                        "kind": kind,
                        "account_id": item.account_id,
                        "release_id": item.release_id,
                        "instrument_id": item.instrument_id,
                        "revision": result["revision"],
                        "state_hash": result["state_hash"],
                        "receipt_ids": [value.id for value in receipts],
                    }
                )
    assert original == (accounts.utc_now, resume_gate.PROVIDERS, resume_gate.TRUSTED_REGISTRY)
    baseline = fingerprint(engine)
    manifest = {
        "contract": CONTRACT,
        "database": DATABASE,
        "data_mode": "fixture",
        "historical_fixture_clock": True,
        "worker_started": False,
        "api_origin": "http://127.0.0.1:8036",
        "items": items,
        "fingerprint": replay.digest(baseline),
        "prepared_at": replay.encode(now),
    }
    store_new(BASELINE, baseline)
    store_new(MANIFEST, manifest)
    return manifest


def audit(engine, settings):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert manifest["contract"] == CONTRACT and manifest["database"] == DATABASE
    assert fingerprint(engine) == baseline and replay.digest(baseline) == manifest["fingerprint"]
    assert not resume_gate.PROVIDERS and not resume_gate.TRUSTED_REGISTRY.approvals
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SimulationAccount)) == 3
        assert session.scalar(select(func.count()).select_from(SimulationDecisionReceipt)) == 4
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationFact)
                .where(SimulationFact.operation == "submit")
            )
            == 1
        )
    histories = []
    with TestClient(read_only_app(settings)) as client:
        assert client.get("/api/v1/ready").status_code == 200
        for item in manifest["items"]:
            base = f"/api/v1/simulations/accounts/{item['account_id']}"
            detail = client.get(base, params={"scope": "fixture"})
            assert detail.status_code == 200, detail.text
            assert detail.json()["revision"] == item["revision"]
            response = client.get(base + "/decisions", params={"scope": "fixture", "limit": 1})
            assert response.status_code == 200, response.text
            first = response.json()
            records = first["items"][:]
            following = first["next_cursor"]
            while following:
                assert len(records) < 5, "unexpected or repeating pagination"
                page = client.get(
                    base + "/decisions",
                    params={"scope": "fixture", "limit": 1, "cursor": following},
                )
                assert page.status_code == 200, page.text
                value = page.json()
                assert (
                    value["context"] == first["context"]
                    and value["watermarks"] == first["watermarks"]
                )
                records.extend(value["items"])
                following = value["next_cursor"]
            assert len(records) == (3 if item["kind"] == "target_met" else 1)
            assert len({value["id"] for value in records}) == len(records)
            expected_reason = {
                "target_met": "TARGET_ALREADY_MET",
                "below_lot": "BELOW_LOT_SIZE",
                "submitted": None,
            }[item["kind"]]
            assert all(value["reason_code"] == expected_reason for value in records)
            assert first["current_schedule"]["status"] == "waiting"
            histories.append(
                {
                    "account_id": item["account_id"],
                    "items": records,
                    "watermarks": first["watermarks"],
                }
            )
        assert client.post("/api/v1/simulations").status_code == 405
    assert fingerprint(engine) == baseline
    return {
        "verified": True,
        "fingerprint": manifest["fingerprint"],
        "histories": histories,
        "worker_started": False,
        "synthetic_clock": True,
        "rows_schema_and_sequences_unchanged": True,
    }


def create_preview():
    settings = Settings().model_copy(
        update={
            "static_dir": ROOT / "frontend" / "dist",
            "market_collection_enabled": False,
            "fund_distributions_enabled": False,
        }
    )
    if not (settings.static_dir / "index.html").is_file():
        raise RuntimeError("DECISION_RECEIPTS_BUILT_ASSETS_REQUIRED")
    engine = checked_engine(settings)
    try:
        audit(engine, settings)
    finally:
        engine.dispose()
    return read_only_app(settings)


def verify_restore(engine, settings):
    """Compare an already-restored, exact TEST target; never creates or mutates it."""
    from pydantic import SecretStr

    target_name = "laicai_test_decision_receipts_restore20261011"
    restored_settings = settings.model_copy(
        update={
            "database_url": SecretStr(
                engine.url.set(database=target_name).render_as_string(hide_password=False)
            ),
        }
    )
    restored = create_database_engine(restored_settings)
    try:
        assert (restored.url.host, restored.url.port, restored.url.database) == (
            "127.0.0.1",
            15432,
            target_name,
        )
        with restored.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == target_name
            modes = connection.scalars(
                text(
                    "SELECT t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE NOT t.tgisinternal "
                    "AND n.nspname='public'"
                )
            ).all()
            assert modes and all(value == "O" for value in modes)
        before = fingerprint(engine)
        assert fingerprint(restored) == before
        source_audit = audit(engine, settings)
        restored_audit = audit(restored, restored_settings)
        assert source_audit == restored_audit
        assert fingerprint(engine) == fingerprint(restored) == before
        return {
            "verified": True,
            "source_database": DATABASE,
            "restored_database": target_name,
            "tables": len(before) - 1,
            "enabled_triggers": len(modes),
            "fingerprint": source_audit["fingerprint"],
            "dto_equal": True,
            "rows_schema_and_sequences_unchanged": True,
            "worker_started": False,
        }
    finally:
        restored.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seed", "audit", "restore-audit"))
    args = parser.parse_args()
    settings = Settings()
    engine = checked_engine(settings)
    try:
        result = (
            seed(engine)
            if args.action == "seed"
            else verify_restore(engine, settings)
            if args.action == "restore-audit"
            else audit(engine, settings)
        )
        if args.action == "restore-audit":
            store_new(ROOT / "artifacts" / "decision-receipts-restore-20261011.json", result)
        print(json.dumps(result, ensure_ascii=False))
    finally:
        engine.dispose()
