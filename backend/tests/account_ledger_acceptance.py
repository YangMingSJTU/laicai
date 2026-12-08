"""Finite TEST ledger/list fixture and read-only audit; never starts a Worker.

Historical submission clocks are confined to the existing private fixture helper.
Confirmations use actual system time. The HTTP application has no fixture, clock,
price or approval injection endpoint. Preserve this dedicated database after use.
"""

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from confirmation_browser_fixture import _rules, _seed_one
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.execution import account_exports, accounts, replay
from laicai.execution.models import SimulationAccount
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

DATABASE = "laicai_test_ledger_ui20261011"
FLAGS = ("LAICAI_ACCOUNT_LEDGER_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "artifacts" / "account-ledger-manifest-20261011.json"
BASELINE = ROOT / "artifacts" / "account-ledger-baseline-20261011.json"
AUDIT = ROOT / "artifacts" / "account-ledger-audit-20261011.json"


def checked_engine():
    if any(os.environ.get(name) != "1" for name in FLAGS):
        raise RuntimeError("both explicit ledger isolation flags are required")
    engine = create_database_engine(Settings())
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the exact dedicated ledger UI database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database does not match declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate the dedicated ledger database first")
        return engine
    except Exception:
        engine.dispose()
        raise


def fingerprint(engine):
    # Shared restore audit reads all tables, sequence heads and schema. It never
    # emits connection URLs, credentials or raw rows in this fixture's artifacts.
    from scripts.verify_restore import fingerprint as read_fingerprint

    with engine.connect() as connection:
        return read_fingerprint(connection.connection.driver_connection)


def store(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def seed(engine):
    if MANIFEST.exists() or BASELINE.exists():
        raise RuntimeError("prior ledger acceptance artifacts exist; never overwrite a seed")
    with Session(engine) as session, session.begin():
        if session.scalar(select(func.count()).select_from(SimulationAccount)):
            raise RuntimeError(
                "preserve existing accounts; this fixture requires an empty database"
            )
        close = (datetime.now(UTC) - timedelta(days=3)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        _, partial = _seed_one(
            session, label="账本导出 · 部分成交", partial=True, decision_close=close
        )
        _, pending = _seed_one(
            session, label="账本导出 · 缺证据", partial=False, decision_close=close
        )
        for item in (partial, pending):
            accounts.confirm_order(
                session,
                item["account_id"],
                order_id=item["order_id"],
                evidence_id=item["receipt_id"],
                key="ledger-acceptance-confirm-" + uuid4().hex,
                test_scope=True,
            )
        additional = [
            accounts.open_account(
                session,
                release_id=partial["release_id"],
                initial_cash=Decimal("100000"),
                rules=_rules(),
                key="ledger-acceptance-open-" + uuid4().hex,
                test_scope=True,
            )["id"]
            for _ in range(51)
        ]
        statements = {
            item["account_id"]: account_exports.load(
                session, item["account_id"], scope="fixture", expected_revision=2
            )
            for item in (partial, pending)
        }
        if (
            statements[partial["account_id"]]["balances"]["cash"] != "79980"
            or statements[partial["account_id"]]["orders"][0]["filled_quantity"] != "200"
            or statements[pending["account_id"]]["balances"]["frozen_cash"] != "90000"
        ):
            raise RuntimeError("synthetic financial acceptance contract changed")
    baseline = fingerprint(engine)
    manifest = {
        "data_mode": "fixture",
        "database": DATABASE,
        "account_count": 53,
        "partial_account_id": partial["account_id"],
        "pending_account_id": pending["account_id"],
        "additional_account_ids": additional,
        "historical_fixture_clock": True,
        "note": "TEST-only historical submit clock; actual-time finite confirmations; no Worker",
        "prepared_at": replay.encode(datetime.now(UTC)),
        "statement_hashes": {key: value["ledger_id"] for key, value in statements.items()},
        "fingerprint": replay.digest(baseline),
    }
    store(BASELINE, baseline)
    store(MANIFEST, manifest)
    return manifest


def audit(engine):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    if manifest["database"] != DATABASE or replay.digest(baseline) != manifest["fingerprint"]:
        raise RuntimeError("ledger acceptance baseline mismatch")
    before = fingerprint(engine)
    if before != baseline:
        raise RuntimeError("browser or HTTP reads changed the database")
    with Session(engine) as session:
        for identifier, digest in manifest["statement_hashes"].items():
            statement = account_exports.load(
                session, identifier, scope="fixture", expected_revision=2
            )
            if statement["ledger_id"] != digest:
                raise RuntimeError("fixed financial statement drifted")
    after = fingerprint(engine)
    if after != baseline:
        raise RuntimeError("ledger audit changed the database")
    result = {
        "data_mode": "fixture",
        "account_count": 53,
        "all_tables_and_schema_unchanged": True,
        "fingerprint": replay.digest(after),
        "statement_hashes": manifest["statement_hashes"],
        "worker_started": False,
    }
    store(AUDIT, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seed", "audit"))
    args = parser.parse_args()
    engine = checked_engine()
    try:
        result = seed(engine) if args.action == "seed" else audit(engine)
        print(json.dumps(result, ensure_ascii=False))
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Ledger acceptance failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
