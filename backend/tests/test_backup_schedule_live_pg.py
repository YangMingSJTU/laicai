"""Explicit owned TEST integration wrapper; default collection creates nothing."""

import os
import time
from datetime import UTC, datetime
from uuid import uuid4

import backup_schedule_live_pg as support
import pytest
from test_release_results_pg import FLAGS, CleanupUnconfirmed
from test_release_results_pg import owned as owned


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in (*FLAGS, support.FLAG)),
    reason="Explicit owned PG/Task Scheduler backup acceptance required",
)
def test_normal_backup_schedule_tasks_restore_and_status(owned, record_property):
    owned.outcome_unconfirmed = True
    output = support.ROOT / "artifacts" / ("backup-schedule-normal-" + uuid4().hex)
    support.control._private(output, create=True)
    record_property("artifact_directory", str(output))
    receipt = {"contract": support.CONTRACT, "status": "unknown", "started_at": support.now()}
    primary = None
    try:
        shared = datetime.fromisoformat(os.environ["LAICAI_RELEASE_RESULTS_CASE_DEADLINE"])
        assert shared.utcoffset() is not None
        remaining = (shared - datetime.now(UTC)).total_seconds()
        assert remaining >= 180
        enabled = os.environ.get(support.BROWSER_FLAG, "0")
        assert enabled in {"0", "1"}
        support.exercise(
            owned,
            output,
            receipt,
            time.monotonic() + min(205, remaining - 5),
            browser_callback=support.run_browser if enabled == "1" else None,
        )
        receipt.update(
            status="passed" if enabled == "1" else "backend_verified", finished_at=support.now()
        )
        support.save(output, "receipt-candidate.json", receipt)
        support.revalidate(output, receipt_name="receipt-candidate.json")
        support.save(output, "receipt.json", receipt)
    except BaseException as error:
        primary = error
        receipt.update(
            status="unknown",
            reason_code="BACKUP_SCHEDULE_CHAIN_UNCONFIRMED",
            finished_at=support.now(),
        )
        cursor, frames = error.__traceback__, []
        while cursor is not None and len(frames) < 64:
            path = support.Path(cursor.tb_frame.f_code.co_filename).resolve()
            frames.append(
                {
                    "file": path.relative_to(support.ROOT).as_posix()
                    if path.is_relative_to(support.ROOT)
                    else "external",
                    "line": cursor.tb_lineno,
                }
            )
            cursor = cursor.tb_next
        receipt["failure_frames"] = frames
        # Never overwrite a receipt already sealed before a later replay failure.
        filename = (
            "receipt.json"
            if not (output / "receipt.json").exists()
            else "post-revalidation-failure.json"
        )
        support.save(output, filename, receipt)
    if primary is not None:
        raise CleanupUnconfirmed() from primary
    for claim in support.CLAIMS:
        record_property(claim, True)
    if enabled == "1":
        record_property(support.BROWSER_CLAIM, True)
    record_property(
        "restored_test_identity", support.json.dumps(receipt["target_identity"], sort_keys=True)
    )
    record_property("restored_database_cleanup_confirmed", True)
    owned.outcome_unconfirmed = False
