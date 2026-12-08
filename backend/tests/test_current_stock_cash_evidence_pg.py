"""Only explicit owned-cluster flags run the live issuer/TCP/browser chain."""

import os
from uuid import uuid4

import current_stock_cash_evidence_pg as support
import pytest
from process_database_support import isolated_process_database

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in support.FLAGS),
        reason="Explicit new-owned stock evidence chain and isolation required",
    ),
]


def test_normal_four_pdf_cli_to_readonly_tcp_and_four_width_built_page(record_property):
    from current_stock_cash_evidence_browser import run_browser

    source = support.settings()
    output = support.ROOT / "artifacts" / ("stock-cash-evidence-pg-" + uuid4().hex)
    output.mkdir()
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": support.CONTRACT,
        "schema_revision": support.HEAD,
        "status": "unknown",
        "started_at": support.now(),
        "cleanup_confirmed": False,
        "scope": {
            "normal_cli": True,
            "real_four_pdf_source": True,
            "normal_tcp": True,
            "built_ui": True,
            "worker": False,
            "monitor": False,
            "auth": False,
            "economic_coverage": False,
            "yield_ttm": False,
            "pdf_independent_replay": False,
        },
    }
    primary = None
    deadline = support.case_deadline()
    try:
        with isolated_process_database(
            source, preserve_on_error_codes=frozenset({support.UNKNOWN})
        ) as lease:
            try:
                support.exercise(
                    lease, output, receipt, browser_callback=run_browser, deadline=deadline
                )
                support.admit_before_cleanup(output, receipt)
            except BaseException as error:
                if isinstance(error, support.Unconfirmed):
                    raise
                raise support.Unconfirmed(support.UNKNOWN) from error
        receipt.update(status="passed", cleanup_confirmed=True)
    except BaseException as error:
        primary = error
        receipt.update(status="unknown", reason_code=support.UNKNOWN)
    receipt["finished_at"] = support.now()
    support.save(output, "receipt.json", receipt)
    if primary is not None:
        pytest.fail(support.UNKNOWN, pytrace=False)
    support.revalidate(output)
