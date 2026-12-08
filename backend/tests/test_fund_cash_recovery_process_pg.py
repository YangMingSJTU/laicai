"""Owned real-UTC CLI/finite Worker hold acceptance, not natural due processing.

A marked test fixture interrupts a normal pending commit while its inherited
guard child remains alive. It never calls an external source. The recovery CLI
and both subsequent Workers use their unmodified production module entrypoints.
"""

import os
import re
import subprocess
import sys
import sysconfig
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import current_api_monitor_acceptance as resources
import current_api_monitor_process as files
import current_worker_restore_checks as catalog
import pytest
import test_fund_cash_chain_live_pg as normal
import test_stock_daily_live_pg as catalog_tools
from fund_cash_recovery_process_checks import held_worker_metadata, sequence_delta
from process_database_support import isolated_process_database
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_fund_cash_process_guard_os import _Witness
from test_fund_cash_source_pg import _settings
from test_task_source_capture_pg import _safe_pg

from laicai.market import fund_cash_recovery_store as journal
from laicai.market.fund_cash_recovery_contract import Preview, Rearm, Started
from laicai.market.fund_cash_refresh import load_status
from laicai.market.fund_cash_refresh_contract import KEYS, next_check_at
from laicai.platform.database import create_database_engine

ROOT = Path(__file__).resolve().parents[2]
PYTHON = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
PURELIB = Path(sysconfig.get_path("purelib")).resolve()
FLAGS = ("LAICAI_FUND_CASH_RECOVERY_PROCESS_PG", "LAICAI_E2E_DATABASE_ISOLATED")
RETAIN = normal.RETAIN | frozenset({"FUND_CASH_RECOVERY_UNCONFIRMED"})
_RETAINED = []
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(key) != "1" for key in FLAGS),
        reason="Explicit owned recovery CLI/Worker process acceptance required",
    ),
]


def _now():
    return datetime.now(UTC)


def _left(deadline, cap):
    value = min(cap, deadline - time.monotonic())
    if value <= 0:
        raise normal.OutcomeUnconfirmed()
    return value


def _save(output, name, value, cap=4 * 1024 * 1024):
    return files.write_new(output / name, value, cap=cap)


def _control(output, name, nonce):
    assert name in {"parent-exit", "child-release"}
    assert type(nonce) is str and re.fullmatch(r"[0-9a-f]{32}", nonce)
    target, pending = output / name, output / (name + ".pending")
    assert not target.exists() and not pending.exists()
    with pending.open("xb") as stream:
        raw = (nonce + "\n").encode("ascii")
        assert stream.write(raw) == len(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.rename(pending, target)  # Windows publication is no-overwrite and complete.


def _state(engine):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SELECT 1"))
            checked = _now()
            with Session(connection, autoflush=False) as session:
                current = journal.load_read_projection(session, now=checked)
                status = load_status(session, checked_at=checked, enabled=True)
                return {
                    "status": status.model_dump(mode="json"),
                    "ordinal": current.current.ordinal,
                    "started": None
                    if current.current.started is None
                    else current.current.started.model_dump(mode="json"),
                    "rearm": None
                    if current.last_request is None
                    else current.last_request.rearm.model_dump(mode="json"),
                    "consumed": None
                    if current.last_request is None or current.last_request.consumed is None
                    else current.last_request.consumed.model_dump(mode="json"),
                }


def _capture(engine, output, label):
    resources.quiesce(engine)  # No writer survives into sequence fingerprints.
    snapshot = catalog.snapshot(engine)
    sequences = catalog_tools._sequence_runtime(engine, snapshot)
    metadata, state = catalog_tools._metadata(engine), _state(engine)
    _save(output, label + "-catalog.json", snapshot, 16 * 1024 * 1024)
    _save(output, label + "-sequences.json", sequences)
    _save(output, label + "-metadata.json", metadata)
    _save(output, label + "-state.json", state)
    return snapshot, sequences, metadata, state


def _cli(output, environment, label, arguments, deadline, *, expected=0, collection=False):
    """Exact own process handle, finite files, strict stdout; unknown exits retain DB."""
    assert type(expected) is int and expected in {0, 2}
    module = (
        "laicai.market.fund_cash_collection"
        if collection
        else "laicai.market.fund_cash_recovery_cli"
    )
    if collection:
        assert arguments == ["--once"] and expected == 0
    else:
        assert arguments[:1] in (["preview"], ["apply"], ["result"])
    process = None
    started, completed = _now(), False
    stdout_path, stderr_path = output / (label + ".stdout"), output / (label + ".stderr")
    try:
        with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
            process = subprocess.Popen(
                [str(PYTHON), "-m", module, *arguments],
                cwd=ROOT,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            code = process.wait(timeout=_left(deadline, 12))
            completed = True
        raw = files.read_bounded(stdout_path, 16 * 1024)
        with stderr_path.open("rb") as source:
            stderr = source.read(64 * 1024 + 1)
        assert len(stderr) <= 64 * 1024
        evidence = {
            "started_at": started.isoformat(),
            "finished_at": _now().isoformat(),
            "pid": process.pid,
            "exit_code": code,
            "exit_confirmed": True,
            "stdout_bytes": len(raw),
            "stdout_sha256": files.digest_bytes(raw),
            "stderr_bytes": len(stderr),
            "stderr_sha256": files.digest_bytes(stderr),
            "module": module,
        }
        _save(output, label + "-process.json", evidence)
        if code != expected:
            raise normal.OutcomeUnconfirmed()
        value = files.strict_json(raw)
        assert type(value) is dict
        return value, evidence
    except BaseException:
        if process is not None and not completed:
            try:
                if process.poll() is None:
                    process.kill()  # Only this newly created direct CLI handle.
                process.wait(timeout=5)
            except BaseException:
                _RETAINED.append(process)
        raise normal.OutcomeUnconfirmed() from None


def _interrupted_fixture(engine, lease, output, environment, nonce, deadline):
    identity = catalog_tools._identity(engine, lease.name)
    manifest = {
        "contract": "fund-cash-recovery-process-fixture/v1",
        "schema_revision": "0046_forward_simulation",
        "database": identity["database"],
        "oid": identity["oid"],
        "marker": identity["marker"],
        "directory": str(output),
        "nonce": nonce,
        "guard_directory": str(output / "guards"),
    }
    manifest_path = output / "fixture-manifest.json"
    _save(output, manifest_path.name, manifest)
    fixture_env = environment.copy()
    fixture_env.update(
        LAICAI_FUND_CASH_RECOVERY_PROCESS_FIXTURE="1", LAICAI_E2E_DATABASE_ISOLATED="1"
    )
    parent = child = None
    parent_done = child_done = False
    started = _now()
    try:
        with (output / "fixture-parent.log").open("xb") as log:
            parent = subprocess.Popen(
                [
                    str(PYTHON),
                    str(ROOT / "backend/tests/fund_cash_recovery_process_fixture.py"),
                    "--manifest",
                    str(manifest_path),
                ],
                cwd=ROOT,
                env=fixture_env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            ready_path = output / "parent-ready.json"
            wait_deadline = time.monotonic() + _left(deadline, 10)
            while not ready_path.exists():
                if parent.poll() is not None or time.monotonic() >= wait_deadline:
                    raise normal.OutcomeUnconfirmed()
                time.sleep(0.025)
            ready = files.strict_json(files.read_bounded(ready_path, 64 * 1024))
            assert set(ready) == {
                "contract",
                "schema_revision",
                "database",
                "oid",
                "marker",
                "parent_pid",
                "parent_started_at",
                "child_pid",
                "birth",
                "pending_values",
                "original_started",
                "child_admitted_at",
            }
            assert ready["contract"] == "fund-cash-recovery-process-ready/v1"
            assert parent.poll() is None
            assert ready["parent_pid"] == parent.pid
            assert type(ready["child_pid"]) is int and ready["child_pid"] > 0
            assert ready["child_pid"] != parent.pid
            assert all(ready[key] == identity[key] for key in ("database", "oid", "marker"))
            assert ready["schema_revision"] == "0046_forward_simulation"
            original = Started.model_validate(ready["original_started"])
            assert (
                started <= files.utc(ready["parent_started_at"]) <= files.utc(original.attempt_at)
            )
            assert files.utc(original.attempt_at) <= files.utc(ready["child_admitted_at"]) <= _now()
            child = _Witness(ready["child_pid"], ready["birth"])
            assert not child.ended()
            _control(output, "parent-exit", nonce)
            assert parent.wait(timeout=_left(deadline, 5)) == 23
            parent_done = True
            assert not child.ended()
            interrupted = _capture(engine, output, "interrupted")
            assert interrupted[3]["started"] == ready["original_started"]
            assert {key: interrupted[2][key] for key in KEYS} == ready["pending_values"]
            rejected, evidence = _cli(
                output, environment, "guard-busy-preview", ["preview"], deadline, expected=2
            )
            assert rejected == {"status": "rejected", "reason_code": "FUND_CASH_RECOVERY_REJECTED"}
            assert not child.ended()
            assert catalog.snapshot(engine) == interrupted[0]
            _control(output, "child-release", nonce)
            assert child.ended(_left(deadline, 5))
            from _winapi import GetExitCodeProcess

            assert GetExitCodeProcess(child.handle) == 0
            child_done = True
            child.close()
            child = None
        _save(
            output,
            "fixture-processes.json",
            {
                "test_fixture_not_normal_worker": True,
                "started_at": started.isoformat(),
                "finished_at": _now().isoformat(),
                "parent_pid": parent.pid,
                "parent_exit_code": 23,
                "parent_exit_confirmed": True,
                "child_pid": ready["child_pid"],
                "child_birth": ready["birth"],
                "child_exit_code": 0,
                "child_exit_confirmed": True,
                "actual_source_collection": False,
                "guard_busy_preview": evidence,
            },
        )
        return ready, interrupted
    except BaseException:
        # Never turn an unreadable ready file or a missing exact child witness
        # into permission to kill by PID or delete the owned database.
        if child is not None:
            try:
                if not (output / "child-release").exists():
                    _control(output, "child-release", nonce)
                child_done = child.ended(5)
                if child_done:
                    child.close()
                    child = None
            except BaseException:
                pass
        if parent is not None and not parent_done:
            try:
                if not (output / "parent-exit").exists():
                    _control(output, "parent-exit", nonce)
                parent_done = type(parent.wait(timeout=5)) is int
            except BaseException:
                pass
        if not parent_done or not child_done:
            _RETAINED.append((parent, child, output))
        raise normal.OutcomeUnconfirmed() from None


def _scheduled(state, ready, rearm):
    status = state["status"]
    assert state["ordinal"] == 2 and state["consumed"] is None
    assert state["started"] == ready["original_started"] and state["rearm"] == rearm
    assert status["outcome"] == "in_progress"
    assert status["last_finished_at"] is status["next_attempt_at"] is None
    assert status["current_attempt_id"] == rearm["attempt_id"]
    assert status["recovery"]["state"] == "scheduled"
    assert status["recovery"]["request_id"] == rearm["request_id"]
    assert status["recovery"]["consumed_at"] is status["recovery"]["new_attempt_id"] is None
    assert files.utc(status["checked_at"]) < files.utc(rearm["next_attempt_at"])


@_safe_pg()
def test_actual_recovery_cli_and_normal_workers_preserve_future_intent(record_property):
    assert os.name == "nt"
    assert next_check_at(_now()) - _now() > timedelta(seconds=180), (
        "Hold acceptance needs a real pre-due window"
    )
    nonce = uuid4().hex
    output = ROOT / "artifacts" / ("fund-cash-recovery-process-" + nonce)
    output.mkdir(exist_ok=False)
    (output / "guards").mkdir()
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": "fund-cash-recovery-process-acceptance/v1",
        "status": "not_completed",
        "started_at": _now().isoformat(),
        "normal_workers": [],
        "natural_due": False,
        "source_collection": False,
        "tcp_api": False,
    }
    descriptor = {}
    try:
        with isolated_process_database(_settings(), preserve_on_error_codes=RETAIN) as lease:
            engine = create_database_engine(lease.settings)
            outcome = normal.CollectionOutcome()
            failure = None
            try:
                identity = catalog_tools._identity(engine, lease.name)
                descriptor = {key: identity[key] for key in ("database", "oid")}
                descriptor.update(
                    schema_revision="0046_forward_simulation",
                    table_count=69,
                    protection_count=106,
                    sequence_count=13,
                )
                initial = _capture(engine, output, "fresh")
                assert (
                    initial[0]["protection_and_sequences"]["schema_revision"]
                    == descriptor["schema_revision"]
                )
                assert initial[0]["protection_and_sequences"]["table_count"] == 69
                assert initial[0]["protection_and_sequences"]["triggers"]["count"] == 106
                assert initial[0]["protection_and_sequences"]["sequences"]["count"] == 13
                _save(output, "resource.json", descriptor)
                environment = normal._environment(lease, output)
                # The real base interpreter avoids Windows' venv redirector PID.
                # Both paths are pinned to this checkout and its locked venv;
                # the production modules/arguments and system UTC are unchanged.
                environment["PYTHONPATH"] = os.pathsep.join(
                    (str(ROOT / "backend/src"), str(PURELIB))
                )
                environment.pop("LAICAI_STATIC_DIR", None)
                deadline = time.monotonic() + 90
                outcome.begin()
                ready, interrupted = _interrupted_fixture(
                    engine, lease, output, environment, nonce, deadline
                )
                assert interrupted[3]["ordinal"] == 1 and interrupted[3]["rearm"] is None
                outcome.confirm()
                outcome.begin()
                preview, preview_evidence = _cli(
                    output, environment, "preview", ["preview"], deadline
                )
                view = Preview.model_validate(preview["preview"])
                assert set(preview) == {"status", "preview"} and preview["status"] == "preview"
                assert (
                    files.utc(preview_evidence["started_at"])
                    <= files.utc(view.created_at)
                    <= files.utc(preview_evidence["finished_at"])
                )
                assert catalog.snapshot(engine) == interrupted[0]
                request_id = uuid4().hex
                applied, apply_evidence = _cli(
                    output,
                    environment,
                    "apply",
                    ["apply", "--token", view.token, "--request-id", request_id],
                    deadline,
                )
                rearm = Rearm.model_validate(applied["rearm"]).model_dump(mode="json")
                assert set(applied) == {"status", "rearm"}
                assert applied["status"] == "rearmed" and rearm["request_id"] == request_id
                assert (
                    files.utc(apply_evidence["started_at"])
                    <= files.utc(rearm["approved_at"])
                    <= files.utc(apply_evidence["finished_at"])
                )
                permit = _capture(engine, output, "permitted")
                assert (
                    permit[0]["protection_and_sequences"]
                    == interrupted[0]["protection_and_sequences"]
                )
                assert permit[1] == interrupted[1] and permit[2] == interrupted[2]
                assert {
                    key
                    for key in permit[0]["logical"]
                    if permit[0]["logical"][key] != interrupted[0]["logical"][key]
                } == {"fund_cash_recovery_events"}
                assert interrupted[0]["logical"]["fund_cash_recovery_events"]["count"] == 1
                assert permit[0]["logical"]["fund_cash_recovery_events"]["count"] == 2
                _scheduled(permit[3], ready, rearm)
                outcome.confirm()
                for label, enabled in (("result", True), ("result-disabled", False)):
                    outcome.begin()
                    configured = environment.copy()
                    configured["LAICAI_FUND_CASH_SOURCES_ENABLED"] = "1" if enabled else "0"
                    result, _ = _cli(
                        output, configured, label, ["result", "--request-id", request_id], deadline
                    )
                    assert result == applied and catalog.snapshot(engine) == permit[0]
                    outcome.confirm()
                outcome.begin()
                not_due, _ = _cli(
                    output, environment, "collection-once", ["--once"], deadline, collection=True
                )
                assert not_due == {"status": "not_due"} and catalog.snapshot(engine) == permit[0]
                outcome.confirm()
                previous = permit
                for ordinal, label in enumerate(("first", "not-due-restart"), 1):
                    worker = {}
                    receipt["normal_workers"].append(worker)
                    outcome.begin()
                    assert _now() < files.utc(rearm["next_attempt_at"])
                    normal._run_worker(
                        output, environment, worker, label=label, timeout=_left(deadline, 25)
                    )
                    current = _capture(engine, output, f"worker-{ordinal}")
                    worker["scan"] = held_worker_metadata(
                        previous[2],
                        current[2],
                        worker,
                        previous=previous[2] if ordinal == 2 else None,
                    )
                    sequence_delta(previous[0], current[0], previous[1], current[1], ordinal)
                    _scheduled(current[3], ready, rearm)
                    assert files.utc(worker["finished_at"]) < files.utc(rearm["next_attempt_at"])
                    outcome.confirm()
                    previous = current
                assert (
                    receipt["normal_workers"][0]["direct_child_pid"]
                    != receipt["normal_workers"][1]["direct_child_pid"]
                )
                outcome.begin()
                final_result, _ = _cli(
                    output,
                    environment,
                    "result-after-workers",
                    ["result", "--request-id", request_id],
                    deadline,
                )
                assert final_result == applied
                final = _capture(engine, output, "final")
                assert final[:3] == previous[:3]
                _scheduled(final[3], ready, rearm)
                assert time.monotonic() <= deadline
                outcome.confirm()
                receipt.update(
                    request_id=request_id,
                    original_attempt_id=rearm["attempt_id"],
                    next_attempt_at=rearm["next_attempt_at"],
                    original_pending_preserved=True,
                    permit_consumed=False,
                    normal_worker_source_phase="returned_not_a_not_due_or_collection_success_claim",
                    formal_collection_cli_result="not_due",
                )
            except BaseException as error:
                failure = error
            finally:
                try:
                    resources.quiesce(engine)
                    engine.dispose()
                except BaseException:
                    if failure is None or not outcome.preserve(failure):
                        failure = normal.OutcomeUnconfirmed()
            if failure is not None:
                if outcome.preserve(failure):
                    receipt["owned_database_retained_for_unknown_outcome"] = True
                    raise normal.OutcomeUnconfirmed() from None
                raise failure
        _save(output, "cleanup.json", {**descriptor, "owned_database_cleanup_confirmed": True})
        receipt.update(status="passed", owned_database_cleaned=True, finished_at=_now().isoformat())
    except BaseException:
        receipt.update(status="failed", finished_at=_now().isoformat())
        raise
    finally:
        _save(output, "receipt.json", receipt)
