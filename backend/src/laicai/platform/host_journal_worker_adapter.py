"""Observe an original Worker CLI return in memory; never reopen its controls."""

import re
from pathlib import PureWindowsPath

from laicai.platform import host_journal_contract as c

_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)


def worker_result(action, result, *, research_only=None):
    """Return safe Finished kwargs, not private-file or current-process proof."""
    c.require(type(action) is str and action in c.WORKER_CONTROL_ACTIONS)
    prepare = action == "worker.control.prepare"
    keys = {"contract", "control_directory", "launch_id"}
    keys |= (
        {"launch_sha256"}
        if prepare
        else {"worker_exit_code", "launcher_exit_code", "result_sha256"}
    )
    c.require(type(result) is dict and set(result) == keys)
    expected = "local-worker-control-prepared/v1" if prepare else "local-worker-control-stopped/v1"
    c.require(type(result["contract"]) is str and result["contract"] == expected)
    identifier = result["launch_id"]
    c.require(type(identifier) is str and _ID.fullmatch(identifier) is not None)
    path = result["control_directory"]
    c.require(type(path) is str and not any(char in path for char in '\r\n\0"'))
    path = PureWindowsPath(path)
    c.require(path.is_absolute() and not str(path).startswith("\\\\") and ".." not in path.parts)
    c.require(path.name == identifier)
    digest = result["launch_sha256" if prepare else "result_sha256"]
    c.require(type(digest) is str and _HASH.fullmatch(digest) is not None)
    if prepare:
        c.require(type(research_only) is bool)
        details = c.WorkerPreparedDetails(
            kind="worker_control_prepared", research_only=research_only
        )
    else:
        c.require(research_only is None)
        c.require(type(result["worker_exit_code"]) is type(result["launcher_exit_code"]) is int)
        details = c.WorkerStoppedDetails(
            kind="worker_control_stopped",
            worker_exit_code=result["worker_exit_code"],
            launcher_exit_code=result["launcher_exit_code"],
        )
    return {
        "object": c.WorkerControlObject(kind="worker_control_launch", id=identifier).model_dump(),
        "outcome": "control_prepared" if prepare else "stop_verified",
        "reason": "SOURCE_RESULT_OBSERVED",
        "after_version": None,
        "source_refs": [],
        "details": details.model_dump(),
    }
