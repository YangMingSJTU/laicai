"""Opted-in guarded normal source collection; no database, Worker, API or recovery.

Only this case's new guard directory is used. Preserve source clocks and outputs;
the parent guard remains held until collection and its cleanup are confirmed.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import current_api_monitor_process as files
import pytest

from laicai.market.fund_cash_source_contract import assemble, validate_frozen
from laicai.market.providers import _fund_cash_process_guard as guard_api
from laicai.market.providers import sse_fund_cash_collection as source

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LAICAI_FUND_CASH_GUARDED_SOURCE_LIVE") != "1"
        or os.environ.get("LAICAI_FUND_CASH_GUARD_OS") != "1",
        reason="Explicit source and native guard acceptance opt-ins required",
    ),
]


def test_normal_source_with_inherited_guard_keeps_original_bundle_and_releases_after_exit(
    record_property,
):
    root = Path(__file__).resolve().parents[2]
    output = root / "artifacts" / ("fund-cash-guarded-source-live-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    guards = output / "guards"
    guards.mkdir()
    receipt = {
        "contract": "fund-cash-guarded-source-live/v1",
        "status": "not_completed",
        "started_at": datetime.now(UTC).isoformat(),
        "database_or_worker": False,
        "child_exit_confirmed": False,
    }
    record_property("artifact_directory", str(output))
    held, failure = None, None
    try:
        held = guard_api.create_guard(guards, uuid4().hex)
        anchor = held.anchor()
        receipt["guard_anchor"] = anchor
        original, observed = source.subprocess.Popen, []

        def observe(command, **options):
            process = original(command, **options)
            observed.append(process.pid)
            return process

        with patch.object(source.subprocess, "Popen", observe):
            bundle = source.collect_bounded(guard=held)
        receipt["child_exit_confirmed"] = True
        receipt["child_pids"] = observed
        assert len(observed) == 1
        batch = assemble(bundle)
        assert validate_frozen(batch.model_dump(mode="json")) == batch
        receipt["bundle_sha256"] = files.write_new(
            output / "normal-source-batch.json", batch.model_dump(mode="json"), cap=16 * 1024 * 1024
        )
        receipt["source_started_at"] = batch.bundle.started_at
        receipt["source_completed_at"] = batch.bundle.completed_at
        receipt["snapshot_digest"] = batch.semantic_digest
        receipt["receipt_digest"] = batch.receipt_digest
        receipt["report_pages"] = [report.page_count for report in batch.bundle.reports]
        assert source._QUARANTINE is None
        with pytest.raises(guard_api.GuardRejected) as busy:
            guard_api.probe_guard(guards, anchor)
        assert str(busy.value) == "FUND_CASH_GUARD_IN_USE"
        held.close()
        held = None
        checked = guard_api.probe_guard(guards, anchor)
        try:
            assert checked.anchor() == anchor
        finally:
            checked.close()
        receipt.update(status="passed", child_exit_confirmed=True, original_guard_reacquired=True)
    except BaseException as error:
        failure = error
        receipt.update(status="failed", reason_code="FUND_CASH_GUARDED_SOURCE_CHECK_FAILED")
        if source._QUARANTINE is not None:
            receipt["source_cleanup_unconfirmed"] = True
    finally:
        if held is not None:
            try:
                held.close()
            except BaseException as error:
                failure = error if failure is None else failure
                receipt.update(status="failed", parent_guard_cleanup_unconfirmed=True)
        receipt["finished_at"] = datetime.now(UTC).isoformat()
        files.write_new(output / "receipt.json", receipt, cap=64 * 1024)
    if failure is not None:
        # No arbitrary provider/OS failure text is a public test diagnostic.
        pytest.fail("FUND_CASH_GUARDED_SOURCE_CHECK_FAILED", pytrace=False)
    assert json.loads((output / "receipt.json").read_bytes())["status"] == "passed"
