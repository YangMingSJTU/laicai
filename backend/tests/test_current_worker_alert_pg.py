"""Finite current persistent Worker acceptance; collection never starts resources."""

import os
from uuid import uuid4

import current_worker_alert_acceptance as acceptance
import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(
            os.environ.get(key) != "1"
            for key in (
                acceptance.FLAG,
                "LAICAI_CURRENT_API_MONITOR_ACCEPTANCE",
                "LAICAI_WORKER_ALERT_LIVE_E2E",
                "LAICAI_E2E_DATABASE_ISOLATED",
            )
        ),
        reason="Explicit owned persistent Worker/API/browser acceptance required",
    ),
]


def test_persistent_confirmation_fault_recovery_reaches_open_page(record_property):
    output = acceptance.ROOT / "artifacts" / ("worker-alert-recovery-" + uuid4().hex)
    record_property("artifact_directory", str(output))
    result = acceptance.run(output)
    if result["status"] != "passed":
        pytest.fail(acceptance.UNKNOWN, pytrace=False)
