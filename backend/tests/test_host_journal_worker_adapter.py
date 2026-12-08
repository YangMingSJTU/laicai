"""Pure original-return projection. Every process/control/path IO is forbidden."""

import copy
import json
import socket
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from laicai.platform import host_journal_contract as c
from laicai.platform.host_journal_worker_adapter import worker_result

ID = "a" * 32
PATH = "C:\\PRIVATE_CONTROL\\" + ID


def result(prepare=True):
    common = {
        "contract": "local-worker-control-prepared/v1"
        if prepare
        else "local-worker-control-stopped/v1",
        "control_directory": PATH,
        "launch_id": ID,
    }
    return common | (
        {"launch_sha256": "b" * 64}
        if prepare
        else {"worker_exit_code": 0, "launcher_exit_code": 0, "result_sha256": "c" * 64}
    )


@pytest.fixture(autouse=True)
def forbidden_io(monkeypatch):
    from laicai.platform import worker_control as control

    def forbidden(*args, **kwargs):
        raise AssertionError("ADAPTER_IO_FORBIDDEN")

    for name in ("prepare", "ready", "stop", "_launch", "_ready", "_result"):
        monkeypatch.setattr(control, name, forbidden)
    monkeypatch.setattr(control.leaf, "NativeProcess", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    for name in ("open", "stat", "resolve"):
        monkeypatch.setattr(Path, name, forbidden)


@pytest.mark.parametrize("prepare", [True, False])
def test_projection_discards_all_private_fields_and_preserves_input(prepare):
    value = result(prepare)
    before = copy.deepcopy(value)
    args = {"research_only": True} if prepare else {}
    action = "worker.control.prepare" if prepare else "worker.control.stop"
    observed = worker_result(action, value, **args)
    assert value == before
    assert set(observed) == {
        "object",
        "outcome",
        "reason",
        "after_version",
        "source_refs",
        "details",
    }
    assert observed["object"] == {"kind": "worker_control_launch", "id": ID}
    assert observed["after_version"] is None and observed["source_refs"] == []
    changed = value | {
        "control_directory": "D:\\OTHER_PRIVATE\\" + ID,
        "launch_sha256" if prepare else "result_sha256": "d" * 64,
    }
    assert worker_result(action, changed, **args) == observed
    serialized = json.dumps(observed)
    assert "PRIVATE" not in serialized and "b" * 64 not in serialized and "c" * 64 not in serialized


@pytest.mark.parametrize("prepare", [True, False])
@pytest.mark.parametrize(
    "change",
    ["extra", "missing", "contract", "id64", "leaf", "relative", "unc", "parent", "hash", "mode"],
)
def test_malformed_original_return_or_wrong_mode_rejects(prepare, change):
    value = result(prepare)
    args = {"research_only": True} if prepare else {}
    if change == "extra":
        value["nonce"] = "private"
    elif change == "missing":
        value.pop("contract")
    elif change == "contract":
        value["contract"] = "local-api-control-stopped/v2"
    elif change == "id64":
        value["launch_id"] = "a" * 64
    elif change == "leaf":
        value["control_directory"] = "C:\\PRIVATE\\" + "d" * 32
    elif change == "relative":
        value["control_directory"] = "PRIVATE\\" + ID
    elif change == "unc":
        value["control_directory"] = "\\\\server\\PRIVATE\\" + ID
    elif change == "parent":
        value["control_directory"] = "C:\\PRIVATE\\..\\" + ID
    elif change == "hash":
        value["launch_sha256" if prepare else "result_sha256"] = "invalid"
    else:
        args["research_only"] = 1 if prepare else False
    with pytest.raises((c.HostJournalRejected, ValidationError)):
        worker_result("worker.control.prepare" if prepare else "worker.control.stop", value, **args)


@pytest.mark.parametrize("bad", [False, True, 0.0, "0", 1, -1])
def test_false_or_nonzero_exit_never_becomes_stop_verified(bad):
    value = result(False) | {"worker_exit_code": bad}
    with pytest.raises((c.HostJournalRejected, ValidationError)):
        worker_result("worker.control.stop", value)
