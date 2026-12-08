"""Finite current-version TEST backup/restore audit; no Worker or history writes."""

import hashlib
import json
import os
import sys

from account_ledger_acceptance import (
    BASELINE,
    DATABASE,
    MANIFEST,
    ROOT,
    checked_engine,
    fingerprint,
    store,
)
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import account_exports, replay
from laicai.execution.models import SimulationAccount
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

RESTORED = "laicai_test_ledger_restore20261011"


def main():
    source = checked_engine()  # checks both flags and the exact source database
    restored = None
    try:
        declared = os.environ.get("LAICAI_LEDGER_RESTORE_DATABASE_URL")
        if not declared:
            raise RuntimeError("an independent restore URL is required")
        restored = create_database_engine(Settings(database_url=SecretStr(declared)))
        if restored.url.database != RESTORED or source.url.database != DATABASE:
            raise RuntimeError("only the exact source and new restore database may be checked")
        with restored.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != RESTORED:
                raise RuntimeError("restored connected identity mismatch")
        if database_health(restored).status != "ready":
            raise RuntimeError("restored database is not ready")
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if manifest["database"] != DATABASE or replay.digest(baseline) != manifest["fingerprint"]:
            raise RuntimeError("source baseline identity mismatch")
        if fingerprint(source) != baseline or fingerprint(restored) != baseline:
            raise RuntimeError("full restored contents or structure mismatch")
        with Session(source) as original, Session(restored) as copy:
            heads = list(original.execute(select(SimulationAccount.id, SimulationAccount.revision)))
            if len(heads) != 53:
                raise RuntimeError("expected all 53 current TEST accounts")
            for identifier, revision in heads:
                a = account_exports.load(
                    original, identifier, scope="fixture", expected_revision=revision
                )
                b = account_exports.load(
                    copy, identifier, scope="fixture", expected_revision=revision
                )
                if a != b:
                    raise RuntimeError("restored full replay differs")
                for format in ("json", "csv"):
                    if account_exports.render(a, format).content != (
                        account_exports.render(b, format).content
                    ):
                        raise RuntimeError("restored statement bytes differ")
                expected = manifest["statement_hashes"].get(identifier)
                if expected is not None and b["ledger_id"] != expected:
                    raise RuntimeError("restored fixed partial/pending statement drifted")
        if fingerprint(source) != baseline or fingerprint(restored) != baseline:
            raise RuntimeError("read-only replay audit changed a database")
        dump = ROOT / "artifacts" / "account-ledger-20261011.dump"
        result = {
            "verified": True,
            "data_mode": "fixture",
            "source_database": DATABASE,
            "restored_database": RESTORED,
            "tables": len(baseline) - 1,
            "triggers": baseline["schema"]["trigger_count"],
            "schema_sha256": baseline["schema"]["sha256"],
            "accounts_replayed": len(heads),
            "all_json_and_csv_bytes_identical": True,
            "all_tables_and_schema_unchanged": True,
            "dump_bytes": dump.stat().st_size,
            "dump_sha256": hashlib.sha256(dump.read_bytes()).hexdigest(),
            "statement_hashes": manifest["statement_hashes"],
            "worker_started": False,
        }
        store(ROOT / "artifacts" / "account-ledger-restore-20261011.json", result)
        print(json.dumps(result, ensure_ascii=False))
    finally:
        source.dispose()
        if restored is not None:
            restored.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Ledger restore verification failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
