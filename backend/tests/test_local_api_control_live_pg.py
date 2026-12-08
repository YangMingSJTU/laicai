"""Only an explicitly owned new TEST source may run these normal process scenarios."""

import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import local_api_control_live_pg as support
import pytest
from test_release_results_pg import FLAGS, CleanupUnconfirmed
from test_release_results_pg import owned as owned

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in (*FLAGS, support.FLAG)),
        reason="Explicit fresh-owned local API control and isolation opt-ins required",
    ),
]


def test_normal_local_api_cooperative_stop_binds_original_instance_and_drains(
    owned, record_property
):
    owned.outcome_unconfirmed = True
    output = support.ROOT / "artifacts" / ("local-api-control-normal-" + uuid4().hex)
    support.control._private(output, create=True)
    record_property("artifact_directory", str(output))
    receipt = {"contract": support.CONTRACT, "status": "unknown", "started_at": support.now()}
    primary = None
    try:
        shared = datetime.fromisoformat(os.environ["LAICAI_RELEASE_RESULTS_CASE_DEADLINE"])
        assert shared.utcoffset() == timedelta(0)
        remaining = (shared - datetime.now(UTC)).total_seconds()
        assert remaining > 20
        support.exercise(owned, output, receipt, time.monotonic() + min(180, remaining))
        receipt.update(status="passed", finished_at=support.now())
        support.save(output, "receipt-candidate.json", receipt)
        support.revalidate(output, receipt_name="receipt-candidate.json")
    except BaseException as error:
        primary = error
        receipt.update(status="unknown", reason_code="LOCAL_API_CONTROL_CHAIN_UNCONFIRMED")
        frames, cursor = [], error.__traceback__
        while cursor is not None and len(frames) < 64:
            filename = support.Path(cursor.tb_frame.f_code.co_filename).resolve()
            frames.append(
                {
                    "file": filename.relative_to(support.ROOT).as_posix()
                    if filename.is_relative_to(support.ROOT)
                    else "external",
                    "line": cursor.tb_lineno,
                }
            )
            cursor = cursor.tb_next
        receipt["failure_frames"] = frames
    receipt["finished_at"] = support.now()
    support.save(output, "receipt.json", receipt)
    if primary is not None:
        raise CleanupUnconfirmed() from primary
    try:
        support.revalidate(output)
    except BaseException as error:
        raise CleanupUnconfirmed() from error
    for claim in (
        "normal_api_stop_and_native_exit_verified",
        "per_stop_database_state_unchanged",
        "original_client_timeout_preserved",
    ):
        record_property(claim, True)
    owned.outcome_unconfirmed = False
