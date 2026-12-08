"""Opt-in current-account SQL bound and normal PS/TCP acceptance."""

import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import account_read_performance_live_pg as support
import pytest
from test_release_results_pg import FLAGS, CleanupUnconfirmed
from test_release_results_pg import owned as owned

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in (*FLAGS, support.FLAG)),
        reason="Explicit fresh-owned account read performance and isolation opt-ins required",
    ),
]


def test_normal_account_command_batches_and_tcp_preserve_complete_ledger(
    owned,
    monkeypatch,
    record_property,
):
    owned.outcome_unconfirmed = True
    output = support.ROOT / "artifacts" / ("account-read-performance-normal-" + uuid4().hex)
    support.control._private(output, create=True)
    record_property("artifact_directory", str(output))
    receipt = {"contract": support.CONTRACT, "status": "unknown", "started_at": support.base.now()}
    primary = None
    try:
        shared = datetime.fromisoformat(os.environ["LAICAI_RELEASE_RESULTS_CASE_DEADLINE"])
        assert shared.utcoffset() == timedelta(0)
        remaining = (shared - datetime.now(UTC)).total_seconds()
        assert 20 < remaining <= 220
        deadline = time.monotonic() + remaining
        descriptor, setup = support.seed(owned, monkeypatch)
        receipt.update(descriptor=descriptor, setup=setup)
        support.base.save(output, "setup.json", {"descriptor": descriptor, "setup": setup})
        runner = None
        if os.environ.get(support.BROWSER_FLAG) == "1":
            from account_read_performance_browser import run

            runner = run
        support.exercise(owned, output, receipt, deadline, browser_runner=runner)
        receipt.update(
            status="passed" if runner is not None else "backend_verified",
            finished_at=support.base.now(),
        )
        support.base.save(output, "receipt-candidate.json", receipt)
        support.revalidate(output, receipt_name="receipt-candidate.json")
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
            reason_code="ACCOUNT_READ_PERFORMANCE_CHAIN_UNCONFIRMED",
            failure_frames=frames,
        )
    receipt["finished_at"] = support.base.now()
    support.base.save(output, "receipt.json", receipt)
    if primary is not None:
        raise CleanupUnconfirmed() from primary
    support.revalidate(output)
    for claim in support.CLAIMS:
        record_property(claim, True)
    if receipt["browser"] is not False:
        record_property("normal_four_width_browser_verified", True)
    owned.outcome_unconfirmed = False
