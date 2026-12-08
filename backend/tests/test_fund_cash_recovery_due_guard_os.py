"""Opted-in native guard proof-reader check, not natural due/Worker evidence."""

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import test_fund_cash_recovery_due_pg as due

FLAGS = ("LAICAI_FUND_CASH_RECOVERY_DUE_GUARD_OS", "LAICAI_E2E_DATABASE_ISOLATED")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(key) != "1" for key in FLAGS),
        reason="Explicit native guard reader acceptance required",
    ),
]


def test_two_original_windows_guards_are_read_through_their_exclusive_proof_handles(
    record_property,
):
    assert os.name == "nt"
    output = due.held.ROOT / "artifacts" / ("fund-cash-recovery-guard-read-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    root = output / "guards"
    root.mkdir()
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": "fund-cash-recovery-native-guard-reader/v1",
        "status": "not_completed",
        "started_at": datetime.now(UTC).isoformat(),
        "database": False,
        "source_network": False,
        "child_process": False,
        "natural_due": False,
        "guard_files_preserved": True,
    }
    owned, rows = [], []
    try:
        for _ in range(2):
            attempt = uuid4().hex
            reference = due.guards.create_guard(root, attempt)
            owned.append(reference)
            rows.append(
                {"kind": "started", "attempt_id": attempt, "payload": {"guard": reference.anchor()}}
            )
            assert reference.close() is True
        proof = due._guard_proofs(output, rows)
        assert len(proof) == 2
        for item in proof:
            # Only after _guard_proofs confirmed both original native closes.
            raw = due.held.files.read_bounded(root / (item["attempt_id"] + ".guard"), 4096)
            assert len(raw) == item["bytes"] and due.held.files.digest_bytes(raw) == item["sha256"]
        receipt.update(status="passed", proofs=proof)
    finally:
        try:
            for reference in owned:
                if reference.close() is not True:
                    receipt["status"] = "cleanup_unconfirmed"
                    raise due.held.normal.OutcomeUnconfirmed()
        finally:
            receipt["finished_at"] = datetime.now(UTC).isoformat()
            due.held._save(output, "receipt.json", receipt)
