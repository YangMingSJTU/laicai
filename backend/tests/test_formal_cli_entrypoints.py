"""Fresh -m admission only: no configuration, database, provider or service."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CANARY = "FORMAL_CLI_PRIVATE_ARGUMENT_CANARY"
COMMANDS = (
    ("laicai.platform.migrate", [], 1, "MIGRATION_UNCONFIRMED"),
    (
        "laicai.market.distribution_collection",
        ["--once"],
        2,
        "DISCLOSURE_COLLECTION_DISABLED",
    ),
    (
        "laicai.research.backtests.baostock_dataset",
        ["--context", "v1:" + "a" * 64 + ":none:0"],
        1,
        "DATASET_CONFIGURATION_UNAVAILABLE",
    ),
)


@pytest.mark.parametrize("module,args,closed_exit,reason", COMMANDS)
@pytest.mark.parametrize("case", ["help", "bad-argv", "unconfigured"])
def test_fresh_interpreter_entry_is_closed_without_resource_configuration(
    tmp_path, module, args, closed_exit, reason, case
):
    # Do not inherit LAICAI/PG credentials, gates, home configuration or PYTHONPATH.
    environment = {
        key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ
    }
    environment.update(
        PYTHONPATH=str(ROOT / "backend/src"),
        PYTHONIOENCODING="utf-8",
        PYTHONNOUSERSITE="1",
    )
    arguments = ["--help"] if case == "help" else ["--help", CANARY]
    if case == "unconfigured":
        arguments = args
    result = subprocess.run(
        [sys.executable, "-m", module, *arguments],
        cwd=tmp_path,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert CANARY not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    if case == "help":
        assert result.returncode == 0 and result.stdout.startswith("Usage:")
        assert result.stderr == ""
        return
    assert result.stdout == ""
    assert result.returncode == (2 if case == "bad-argv" else closed_exit)
    records = [json.loads(line) for line in result.stderr.splitlines()]
    assert records and "reason_code" in records[-1]
    assert set(records[-1]) == {"status", "reason_code"}
    if case == "unconfigured":
        assert records[-1]["reason_code"] == reason
    else:
        assert records[-1]["status"] == "rejected"
    for record in records[:-1]:
        assert set(record) == {"time", "level", "event"}
        assert record["event"] == "process_diagnostic"
