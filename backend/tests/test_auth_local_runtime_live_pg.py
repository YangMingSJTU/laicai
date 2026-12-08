"""Explicit fresh-owned current-schema normal authentication startup acceptance."""

import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import auth_local_runtime_live_pg as support
import pytest
from test_release_results_pg import FLAGS, CleanupUnconfirmed
from test_release_results_pg import owned as owned

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in (*FLAGS, support.FLAG)),
        reason="Explicit fresh-owned authentication startup and isolation opt-ins required",
    ),
]


def test_password_local_runtime_start_reuse_stop_and_restart(owned, record_property):
    owned.outcome_unconfirmed = True
    output = support.ROOT / "artifacts" / ("auth-local-runtime-normal-" + uuid4().hex)
    support.control._private(output, create=True)
    record_property("artifact_directory", str(output))
    receipt = {"contract": support.CONTRACT, "status": "unknown", "started_at": support.base.now()}
    primary = None
    try:
        shared = datetime.fromisoformat(os.environ["LAICAI_RELEASE_RESULTS_CASE_DEADLINE"])
        assert shared.utcoffset() == timedelta(0)
        remaining = (shared - datetime.now(UTC)).total_seconds()
        assert remaining > 20
        support.exercise(owned, output, receipt, time.monotonic() + min(180, remaining))
        receipt.update(status="passed", finished_at=support.base.now())
        support.base.save(output, "receipt-candidate.json", receipt)
        support.revalidate(output, receipt_name="receipt-candidate.json")
        assert support.base.read(output / "receipt-candidate.json") == receipt
    except BaseException as error:
        primary = error
        frames, cursor = [], error.__traceback__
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
        receipt.update(
            status="unknown",
            reason_code="AUTH_LOCAL_RUNTIME_CHAIN_UNCONFIRMED",
            failure_frames=frames,
        )
    receipt["finished_at"] = support.base.now()
    support.base.save(output, "receipt.json", receipt)
    if primary is not None:
        raise CleanupUnconfirmed() from primary
    support.revalidate(output)
    for claim in support.CLAIMS:
        record_property(claim, True)
    owned.outcome_unconfirmed = False
