"""Only explicit new-owned PG opt-ins execute this normal TCP acceptance."""

import os
from uuid import uuid4

import current_incident_timeline_pg as support
import pytest
from process_database_support import isolated_process_database

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in support.FLAGS),
        reason="Explicit new owned0045 timeline PG/TCP acceptance and isolation required",
    ),
]


def test_owned_201_event_normal_tcp_timeline_prefix_ack_and_performance(record_property):
    source = support.settings()
    output = support.ROOT / "artifacts" / ("incident-timeline-pg-" + uuid4().hex)
    output.mkdir()
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": support.CONTRACT,
        "status": "unknown",
        "schema_revision": support.HEAD,
        "started_at": support.now(),
        "cleanup_confirmed": False,
        "scope": {
            "normal_tcp": True,
            "same_process_api_thread": True,
            "worker": False,
            "synthetic_finding_seed": True,
            "financial_facts": False,
            "monitor": False,
            "browser": False,
            "hardware_limits_enforced": False,
        },
    }
    primary = None
    try:
        with isolated_process_database(
            source, preserve_on_error_codes=frozenset({support.UNKNOWN})
        ) as lease:
            try:
                support.exercise(lease, output, receipt)
                support.validate_evidence(output, receipt)
            except BaseException as error:
                if isinstance(error, support.Unconfirmed):
                    raise
                raise support.Unconfirmed() from error
        receipt.update(status="passed", cleanup_confirmed=True)
    except BaseException as error:
        primary = error
        receipt["status"] = "unknown"
        receipt["reason_code"] = support.UNKNOWN
    receipt["finished_at"] = support.now()
    support.save(output, "receipt.json", receipt)
    if primary is not None:
        pytest.fail(support.UNKNOWN, pytrace=False)
    support.revalidate(output)
