"""Explicit new-owned TEST normal API and report-link browser acceptance."""

import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import release_report_link_live_pg as support
from test_release_results_pg import CleanupUnconfirmed
from test_release_results_pg import owned as owned

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in support.FLAGS),
        reason="Explicit new-owned TEST report-link browser opt-ins required",
    ),
]


def test_normal_old_report_links_reload_and_native_history(owned, record_property):
    # pytest resumes yield fixtures with next(), so every outer IO/clock failure
    # must retain the database until the final independent re-open has passed.
    owned.outcome_unconfirmed = True
    output = support.ROOT / "artifacts" / ("release-report-link-normal-" + uuid4().hex)
    output.mkdir()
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
        owned.outcome_unconfirmed = True
        primary = error
        receipt.update(status="unknown", reason_code="RELEASE_REPORT_LINK_CHAIN_UNCONFIRMED")
        frames, cursor = [], error.__traceback__
        while cursor is not None and len(frames) < 64:
            filename = Path(cursor.tb_frame.f_code.co_filename).resolve()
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
    try:
        support.save(output, "receipt.json", receipt)
    except BaseException as error:
        owned.outcome_unconfirmed = True
        raise CleanupUnconfirmed() from BaseExceptionGroup(
            "Report link and final receipt", ([primary] if primary else []) + [error]
        )
    if primary is not None:
        raise CleanupUnconfirmed() from primary
    try:
        support.revalidate(output)
    except BaseException as error:
        owned.outcome_unconfirmed = True
        raise CleanupUnconfirmed() from error
    owned.outcome_unconfirmed = False
