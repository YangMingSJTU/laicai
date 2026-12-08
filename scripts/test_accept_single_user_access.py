"""Pure finite-controller checks; no service, credential or database allocation."""

import asyncio
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import accept_single_user_access as access
import pytest


def test_save_atomically_publishes_closed_json_and_never_overwrites(tmp_path):
    path = tmp_path / "ready.json"
    access.save(path, {"generation": 1})
    assert access.read(path) == {"generation": 1}
    with pytest.raises(FileExistsError):
        access.save(path, {"generation": 2})
    assert access.read(path) == {"generation": 1}
    assert sorted(item.name for item in tmp_path.iterdir()) == ["ready.json"]


def test_save_failure_cleans_own_unpublished_partial(tmp_path):
    with pytest.raises(ValueError):
        access.save(tmp_path / "ready.json", {"invalid": float("nan")})
    assert list(tmp_path.iterdir()) == []


def test_default_entry_never_allocates(monkeypatch, capsys):
    monkeypatch.setattr(access.sys, "argv", ["PRIVATE_PROGRAM"])
    monkeypatch.setattr(access, "run", lambda: pytest.fail("must not allocate"))
    assert access.main() == 2
    assert capsys.readouterr() == ("", "ACCESS_ACCEPTANCE_REQUIRES_RUN\n")


@pytest.mark.parametrize("failure", ["ready_write", "invalid_stop", "stop_read"])
def test_failed_controller_still_requests_owned_lifespan_shutdown(monkeypatch, tmp_path, failure):
    import uvicorn
    from laicai import main
    from laicai.platform import safe_logging

    instances = []

    class Server:
        def __init__(self, config):
            self.started = False
            self.should_exit = False
            self.stopped = False
            self.lifespan = SimpleNamespace()
            instances.append(self)

        async def serve(self):
            self.started = True
            while not self.should_exit:
                await asyncio.sleep(0)
            self.stopped = True

    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setattr(main, "create_app", lambda _: None)
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)
    monkeypatch.setenv("LAICAI_AUTH_ACCEPTANCE_HASH", "scrypt$v1$" + "a" * 32 + "$" + "b" * 128)
    real_save = access.save

    def save(path, value):
        if failure == "ready_write":
            raise ValueError("PRIVATE_CONTROL_CANARY")
        real_save(path, value)

    monkeypatch.setattr(access, "save", save)
    if failure != "ready_write":
        (tmp_path / "stop-1.json").write_text(json.dumps({"wrong": "identity"}))
    if failure == "stop_read":
        monkeypatch.setattr(
            access, "read", lambda _: (_ for _ in ()).throw(OSError("PRIVATE_READ_CANARY"))
        )

    async def bounded():
        with pytest.raises((ValueError, OSError)):
            await asyncio.wait_for(access.serve(tmp_path, 1), timeout=1)

    asyncio.run(bounded())
    assert len(instances) == 1
    assert instances[0].should_exit and instances[0].stopped
    assert not (tmp_path / "stopped-1.json").exists()


def test_environment_drops_all_runtime_auth_and_database_configuration(monkeypatch):
    monkeypatch.setenv("LAICAI_DATABASE_URL", "PRIVATE_DATABASE")
    monkeypatch.setenv("LAICAI_AUTH_PASSWORD_HASH", "PRIVATE_VERIFIER")
    monkeypatch.setenv("PGPASSWORD", "PRIVATE_PASSWORD")
    env = access.environment()
    assert not any(key.startswith(("PG", "LAICAI_")) for key in env)
    assert all("PRIVATE" not in value for value in env.values())


def browser_result():
    return {
        "contract": "single-user-access-results/v1",
        "runner_status": "passed",
        "errors_count": 0,
        "elapsed_ms": 1200,
        "tests": [
            {"project": project, "status": "passed", "errors_count": 0, "elapsed_ms": 200}
            for project in ("desktop", "tablet", "mobile", "narrow")
        ],
    }


def test_requires_all_four_original_terminal_browser_results():
    access.verify_browser_result(browser_result())


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(runner_status="failed"),
        lambda row: row.update(runner_status="timedout"),
        lambda row: row.update(errors_count=1),
        lambda row: row.update(errors_count=False),
        lambda row: row.update(extra="untrusted"),
        lambda row: row["tests"].pop(),
        lambda row: row["tests"][0].update(project="narrow"),
        lambda row: row["tests"][0].update(status="skipped"),
        lambda row: row["tests"][0].update(status="failed"),
        lambda row: row["tests"][0].update(errors_count=1),
        lambda row: row["tests"][0].update(errors_count=False),
        lambda row: row["tests"][0].update(raw_error="PRIVATE_ERROR"),
    ],
    ids=[
        "failed",
        "timeout",
        "errors",
        "bool-errors",
        "extra",
        "missing",
        "duplicate",
        "skip",
        "case-fail",
        "case-error",
        "case-bool",
        "case-extra",
    ],
)
def test_proof_pass_cannot_override_failed_missing_or_invalid_runner_result(change):
    value = copy.deepcopy(browser_result())
    change(value)
    with pytest.raises(ValueError, match="ACCESS_ACCEPTANCE_BROWSER_RESULT_REJECTED"):
        access.verify_browser_result(value)


ROOT_PROCESS = {
    "pid": 500,
    "parent_pid": 100,
    "created_at_ticks": "639283284000000000",
    "kind": "node",
}
WORKER_PROCESS = {
    "pid": 501,
    "parent_pid": 500,
    "created_at_ticks": "639283284000000010",
    "kind": "node",
}
CHROME_PROCESS = {
    "pid": 502,
    "parent_pid": 501,
    "created_at_ticks": "639283284000000020",
    "kind": "chromium",
}


def process_wire(rows):
    return json.dumps(rows).encode()


def test_environment_retains_normal_windows_roots_without_runtime_secrets(monkeypatch):
    monkeypatch.setenv("SystemDrive", "Q:")
    monkeypatch.setenv("ProgramData", "Q:/ProgramData")
    monkeypatch.setenv("ALLUSERSPROFILE", "Q:/ProgramData")
    env = {key.lower(): value for key, value in access.environment().items()}
    assert env["systemdrive"] == "Q:"
    assert env["programdata"] == env["allusersprofile"] == "Q:/ProgramData"


def test_closed_cim_wire_preserves_exact_birth_without_raw_names():
    rows = [ROOT_PROCESS, WORKER_PROCESS, CHROME_PROCESS]
    assert access._parse_process_rows(process_wire(rows)) == rows


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(pid=True),
        lambda row: row.update(pid=500.0),
        lambda row: row.update(pid="500"),
        lambda row: row.update(pid=0),
        lambda row: row.update(pid=-1),
        lambda row: row.update(pid=2**32),
        lambda row: row.update(parent_pid=False),
        lambda row: row.update(parent_pid="100"),
        lambda row: row.update(parent_pid=-1),
        lambda row: row.update(parent_pid=2**32),
        lambda row: row.update(created_at_ticks=639283284000000000),
        lambda row: row.update(created_at_ticks="0639283284000000000"),
        lambda row: row.update(created_at_ticks="639283284000000001"),
        lambda row: row.update(created_at_ticks="3155378976000000000"),
        lambda row: row.update(created_at_ticks="PRIVATE_BIRTH_CANARY"),
        lambda row: row.update(kind="PRIVATE_EXE_NAME"),
        lambda row: row.update(CommandLine="PRIVATE_COMMAND"),
        lambda row: row.pop("parent_pid"),
    ],
)
def test_cim_wire_rejects_bad_identity_and_unclosed_fields(change):
    row = ROOT_PROCESS.copy()
    change(row)
    with pytest.raises(ValueError, match="^ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED$"):
        access._parse_process_rows(process_wire([row]))


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"[]" + b" " * (512 * 1024),
        b"{}",
        b"null",
        b"\xff",
        process_wire([ROOT_PROCESS, ROOT_PROCESS]),
        process_wire([ROOT_PROCESS] * 4097),
        b'[{"pid":500,"pid":501}]',
    ],
    ids=["empty", "oversize", "object", "null", "utf8", "duplicate-pid", "row-cap", "key-dup"],
)
def test_cim_wire_rejects_malformed_duplicate_or_unbounded_rows(raw):
    with pytest.raises(ValueError, match="^ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED$"):
        access._parse_process_rows(raw)


def test_cim_sampling_has_its_own_three_second_bound_and_no_private_properties(monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=process_wire([ROOT_PROCESS]), stderr=b"")

    monkeypatch.setattr(access.subprocess, "run", run)
    monkeypatch.setattr(access, "time", SimpleNamespace(monotonic=lambda: 100.0))
    assert access._process_snapshot(105.0) == [ROOT_PROCESS]
    assert calls[0][1]["timeout"] == 3.0
    assert calls[0][1]["stdin"] == subprocess.DEVNULL
    assert "-Property ProcessId,ParentProcessId,CreationDate,Name" in calls[0][0][-1]
    for forbidden in ("CommandLine", "Environment", "Stop-Process", ".Kill("):
        assert forbidden not in calls[0][0][-1]
    assert access._process_snapshot(100.25) == [ROOT_PROCESS]
    assert calls[-1][1]["timeout"] == 0.25
    with pytest.raises(ValueError, match="ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED"):
        access._process_snapshot(100.0)
    assert len(calls) == 2


@pytest.mark.parametrize("failure", ["exit", "stderr", "timeout", "late"])
def test_cim_failure_is_static_without_private_diagnostics_or_deadline_extension(
    monkeypatch, failure
):
    now = [100.0]

    def run(command, **_kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("PRIVATE_COMMAND", 3, output=b"PRIVATE_OUTPUT")
        if failure == "late":
            now[0] = 106.0
        return SimpleNamespace(
            returncode=1 if failure == "exit" else 0,
            stdout=process_wire([ROOT_PROCESS]),
            stderr=b"PRIVATE_DIAGNOSTIC" if failure == "stderr" else b"",
        )

    monkeypatch.setattr(access.subprocess, "run", run)
    monkeypatch.setattr(access, "time", SimpleNamespace(monotonic=lambda: now[0]))
    with pytest.raises(ValueError) as error:
        access._process_snapshot(105.0)
    assert str(error.value) == (
        "ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED"
        if failure == "late"
        else "ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED"
    )
    assert "PRIVATE" not in str(error.value)


def test_lineage_never_adopts_older_orphan_or_unrelated_process():
    orphan = WORKER_PROCESS | {"pid": 600, "created_at_ticks": "639283283999999990"}
    orphan_child = CHROME_PROCESS | {"pid": 601, "parent_pid": 600}
    unrelated = CHROME_PROCESS | {"pid": 602, "parent_pid": 10}
    rows = [ROOT_PROCESS, WORKER_PROCESS, CHROME_PROCESS, orphan, orphan_child, unrelated]
    assert access._descendants(rows, ROOT_PROCESS) == [ROOT_PROCESS, WORKER_PROCESS, CHROME_PROCESS]


@pytest.mark.parametrize("field", ["pid", "parent_pid", "created_at_ticks", "kind"])
def test_root_snapshot_must_match_original_held_native_identity(field):
    row = ROOT_PROCESS.copy()
    row[field] = {
        "pid": 999,
        "parent_pid": 999,
        "created_at_ticks": "639283284000000010",
        "kind": "other",
    }[field]
    with pytest.raises(ValueError, match="ACCESS_ACCEPTANCE_PROCESS_ANCHOR_REJECTED"):
        access._descendants([row], ROOT_PROCESS)


def test_terminal_pid_reuse_is_not_adopted_as_original_process():
    reused = WORKER_PROCESS | {"created_at_ticks": "639283284000000100", "kind": "other"}
    checks = access._process_exit_checks([ROOT_PROCESS, WORKER_PROCESS, CHROME_PROCESS], [reused])
    assert [row["terminal_state"] for row in checks] == ["absent", "different_birth", "absent"]
    assert checks[1]["created_at_ticks"] == WORKER_PROCESS["created_at_ticks"]
    assert checks[1]["kind"] == "node"


class OriginalBrowser:
    pid = ROOT_PROCESS["pid"]
    returncode = None

    def poll(self):
        return self.returncode

    def kill(self):
        pytest.fail("MUST_NOT_KILL_OR_ADOPT_BROWSER_IDENTITIES")


def fake_sampling(monkeypatch, *, terminal=None, live=None, code=0):
    original = OriginalBrowser()
    now, calls = [100.0], []
    live = [ROOT_PROCESS, WORKER_PROCESS, CHROME_PROCESS] if live is None else live

    def snapshot(deadline):
        assert deadline == 165.0
        calls.append(deadline)
        now[0] += 0.1
        if len(calls) == 1:
            return live
        if len(calls) == 2:
            original.returncode = code
            # A snapshot crossing exit must not introduce this unrelated identity.
            return live + [CHROME_PROCESS | {"pid": 999}]
        return [] if terminal is None else terminal

    monkeypatch.setattr(access, "_held_process_anchor", lambda _: ROOT_PROCESS.copy())
    monkeypatch.setattr(access, "_process_snapshot", snapshot)
    monkeypatch.setattr(
        access,
        "time",
        SimpleNamespace(
            monotonic=lambda: now[0],
            sleep=lambda duration: now.__setitem__(0, now[0] + duration),
        ),
    )
    return original, calls


def test_wait_browser_keeps_native_exit_and_sampled_cleanup_distinct(monkeypatch, tmp_path):
    original, calls = fake_sampling(monkeypatch, code=1)
    path = tmp_path / "processes.json"
    assert access.wait_browser(original, 165.0, path) == 1
    evidence = access.read(path)
    assert evidence["status"] == "sampled_identities_exited"
    assert evidence["native_runner_exit_code"] == 1
    assert evidence["coverage"] == "finite_samples_only_not_all_short_lived_processes"
    assert evidence["context_shutdown"] == "not_independently_observed_by_process_sampling"
    assert len(evidence["processes"]) == 3 and len(evidence["exit_checks"]) == 3
    assert not evidence["samples"][-1]["admitted"]
    assert len(calls) == 3


@pytest.mark.parametrize("terminal", [[CHROME_PROCESS], [WORKER_PROCESS], [ROOT_PROCESS]])
def test_same_birth_survivor_prevents_cleanup_pass_without_killing(monkeypatch, tmp_path, terminal):
    original, _ = fake_sampling(monkeypatch, terminal=terminal)
    path = tmp_path / "processes.json"
    with pytest.raises(ValueError, match="ACCESS_ACCEPTANCE_PROCESS_STILL_PRESENT"):
        access.wait_browser(original, 165.0, path)
    evidence = access.read(path)
    assert evidence["status"] == "unconfirmed" and evidence["native_runner_exit_code"] == 0
    assert evidence["failure_code"] == "ACCESS_ACCEPTANCE_PROCESS_STILL_PRESENT"


@pytest.mark.parametrize("live", [[ROOT_PROCESS], [ROOT_PROCESS, WORKER_PROCESS]])
def test_no_sampled_chromium_or_worker_is_incomplete_not_success(monkeypatch, tmp_path, live):
    original, _ = fake_sampling(monkeypatch, live=live)
    path = tmp_path / "processes.json"
    with pytest.raises(ValueError, match="ACCESS_ACCEPTANCE_PROCESS_COVERAGE_INCOMPLETE"):
        access.wait_browser(original, 165.0, path)
    assert access.read(path)["status"] == "unconfirmed"


def test_witness_write_failure_preserves_original_sampling_failure(monkeypatch, tmp_path):
    original = OriginalBrowser()
    primary = ValueError("ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED")
    monkeypatch.setattr(access, "_held_process_anchor", lambda _: (_ for _ in ()).throw(primary))
    monkeypatch.setattr(access, "save", lambda *_: (_ for _ in ()).throw(OSError("PRIVATE_IO")))
    with pytest.raises(ValueError) as error:
        access.wait_browser(original, time.monotonic() + 65, tmp_path / "processes.json")
    assert error.value is primary


def test_unknown_primary_is_never_copied_into_closed_process_witness(monkeypatch, tmp_path):
    original = OriginalBrowser()
    primary = RuntimeError("PRIVATE_UNEXPECTED_FAILURE")
    monkeypatch.setattr(access, "_held_process_anchor", lambda _: (_ for _ in ()).throw(primary))
    path = tmp_path / "processes.json"
    with pytest.raises(RuntimeError) as error:
        access.wait_browser(original, time.monotonic() + 65, path)
    assert error.value is primary
    assert "PRIVATE" not in path.read_text()
    assert access.read(path)["failure_code"] == "ACCESS_ACCEPTANCE_PROCESS_UNCONFIRMED"


def test_expired_browser_budget_never_queries_or_reads_a_process(monkeypatch, tmp_path):
    original = OriginalBrowser()
    monkeypatch.setattr(access, "time", SimpleNamespace(monotonic=lambda: 100.0))
    monkeypatch.setattr(
        access, "_held_process_anchor", lambda _: pytest.fail("expired anchor read")
    )
    monkeypatch.setattr(access, "_process_snapshot", lambda _: pytest.fail("expired CIM query"))
    with pytest.raises(ValueError, match="ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED"):
        access.wait_browser(original, 99.0, tmp_path / "processes.json")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows original handle/CIM precision witness")
def test_actual_owned_short_node_native_handle_matches_read_only_cim():
    node = shutil.which("node")
    if node is None or shutil.which("pwsh") is None:
        pytest.skip("Node.js and PowerShell 7 are required for read-only CIM witness")
    original = subprocess.Popen(
        [node, "-e", "process.stdin.resume()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=access.environment(),
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        anchor = access._held_process_anchor(original)
        rows = access._process_snapshot(time.monotonic() + 3)
        assert next(row for row in rows if row["pid"] == original.pid) == anchor
        assert original.poll() is None
    finally:
        original.stdin.close()
        assert original.wait(timeout=3) == 0


PRIVATE_SCAN_VALUE = "SYNTHETIC_PRIVATE_SCAN_SENTINEL_20261024"


def test_known_private_scan_is_closed_and_binds_actual_file_hashes(tmp_path):
    (tmp_path / "one.json").write_bytes(b'{"closed":true}')
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "two.bin").write_bytes(b"normal bytes")
    result = access.scan_private_artifacts(
        tmp_path, [PRIVATE_SCAN_VALUE, PRIVATE_SCAN_VALUE.encode()], time.monotonic() + 5
    )
    assert result["status"] == "verified_no_known_values"
    assert result["checked_values"] == 1
    assert result["checked_files"] == 2 and result["matched_files"] == 0
    expected = {
        hashlib.sha256(name.encode()).hexdigest(): hashlib.sha256(raw).hexdigest()
        for name, raw in (("one.json", b'{"closed":true}'), ("nested/two.bin", b"normal bytes"))
    }
    assert {row["path_sha256"]: row["sha256"] for row in result["files"]} == expected
    raw = (tmp_path / "private-artifact-scan.json").read_text()
    assert PRIVATE_SCAN_VALUE not in raw and "one.json" not in raw and "two.bin" not in raw


@pytest.mark.parametrize("location", ["contents", "filename", "boundary"])
def test_matching_known_private_value_never_becomes_pass_or_echoes_value(tmp_path, location):
    name = PRIVATE_SCAN_VALUE if location == "filename" else "private.bin"
    body = PRIVATE_SCAN_VALUE.encode() if location == "contents" else b"ordinary"
    if location == "boundary":
        body = b"x" * (65536 - 10) + PRIVATE_SCAN_VALUE.encode()
    (tmp_path / name).write_bytes(body)
    result = access.scan_private_artifacts(tmp_path, [PRIVATE_SCAN_VALUE], time.monotonic() + 5)
    assert result["status"] == "matched" and result["matched_files"] == 1
    assert PRIVATE_SCAN_VALUE not in json.dumps(result)
    assert PRIVATE_SCAN_VALUE not in (tmp_path / "private-artifact-scan.json").read_text()


@pytest.mark.parametrize("values", [[], ["short"], [None], ["\ud800" * 20], [b"x" * 1025]])
def test_unknown_private_inputs_fail_closed_without_copying_input(tmp_path, values):
    result = access.scan_private_artifacts(tmp_path, values, time.monotonic() + 5)
    assert result["status"] == "unconfirmed" and result["checked_files"] == 0


def test_expired_private_scan_budget_is_unconfirmed_without_reading(tmp_path, monkeypatch):
    (tmp_path / "ordinary.bin").write_bytes(b"ordinary")
    monkeypatch.setattr(access, "time", SimpleNamespace(monotonic=lambda: 100.0))
    result = access.scan_private_artifacts(tmp_path, [PRIVATE_SCAN_VALUE], 99.0)
    assert result["status"] == "unconfirmed" and result["checked_files"] == 0


@pytest.mark.parametrize("change", ["new-file", "replace-content"])
def test_changing_private_scan_inputs_are_unknown_not_a_clean_pass(tmp_path, monkeypatch, change):
    target = tmp_path / "ordinary.bin"
    target.write_bytes(b"ordinary")
    original, calls = access._scan_resources, []

    def resources(directory, deadline):
        calls.append(1)
        if len(calls) == 2:
            if change == "new-file":
                (directory / "later.bin").write_bytes(b"later")
            else:
                target.write_bytes(PRIVATE_SCAN_VALUE.encode())
        return original(directory, deadline)

    monkeypatch.setattr(access, "_scan_resources", resources)
    result = access.scan_private_artifacts(tmp_path, [PRIVATE_SCAN_VALUE], time.monotonic() + 5)
    assert result["status"] == "unconfirmed"


def test_private_scan_rejects_hardlinked_resources_without_reading_outside(tmp_path):
    (tmp_path / "ordinary.bin").write_bytes(b"ordinary")
    (tmp_path / "linked.bin").hardlink_to(tmp_path / "ordinary.bin")
    result = access.scan_private_artifacts(tmp_path, [PRIVATE_SCAN_VALUE], time.monotonic() + 5)
    assert result["status"] == "unconfirmed" and result["checked_files"] == 0


def test_private_scan_resource_count_is_bounded(tmp_path):
    for ordinal in range(257):
        (tmp_path / f"resource-{ordinal}.bin").write_bytes(b"ordinary")
    result = access.scan_private_artifacts(tmp_path, [PRIVATE_SCAN_VALUE], time.monotonic() + 5)
    assert result["status"] == "unconfirmed" and result["checked_files"] == 0


def test_private_scan_never_overwrites_a_preexisting_witness(tmp_path):
    path = tmp_path / "private-artifact-scan.json"
    original = b"ORIGINAL_CLOSED_WITNESS"
    path.write_bytes(original)
    with pytest.raises(FileExistsError):
        access.scan_private_artifacts(tmp_path, [PRIVATE_SCAN_VALUE], time.monotonic() + 5)
    assert path.read_bytes() == original


def test_final_protocol_is_checked_before_private_values_can_reach_disk(tmp_path):
    path = tmp_path / "receipt.json"
    with pytest.raises(ValueError, match="ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED"):
        access.save_private_checked(path, {"unsafe": PRIVATE_SCAN_VALUE}, [PRIVATE_SCAN_VALUE])
    assert not path.exists() and list(tmp_path.iterdir()) == []
    access.save_private_checked(path, {"status": "failed_or_unconfirmed"}, [PRIVATE_SCAN_VALUE])
    assert access.read(path) == {"status": "failed_or_unconfirmed"}
