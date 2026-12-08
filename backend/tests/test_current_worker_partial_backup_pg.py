"""One explicit nonempty current product restore; default collection allocates nothing."""

import os
from pathlib import Path
from uuid import uuid4

import current_worker_partial_backup_acceptance as acceptance
import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get(acceptance.FLAG) != "1"
        or os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") != "1",
        reason="Explicit owned current partial product restore acceptance required",
    ),
]


def test_current_partial_finance_product_restore_and_natural_once_recheck(record_property):
    output = acceptance.ROOT / "artifacts" / ("current-worker-partial-backup-" + uuid4().hex)
    record_property("artifact_directory", str(output))
    result = acceptance.run(Path(output))
    if result["status"] != "passed":
        pytest.fail("CURRENT_PARTIAL_BACKUP_OUTCOME_UNCONFIRMED", pytrace=False)
