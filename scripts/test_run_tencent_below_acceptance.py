"""Synthetic TEST files/process doubles only; no service, source, SQL or browser."""

import importlib.util
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "below_orchestration", Path(__file__).with_name("run_tencent_below_acceptance.py")
)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)
T0 = datetime(2026, 12, 7, 5, 1, tzinfo=UTC)
EVENT = "1" * 64


@pytest.fixture
def case(tmp_path, monkeypatch):
    repo = tmp_path / "TEST-repo"
    artifacts = repo / "artifacts"
    artifacts.mkdir(parents=True)
    root = tmp_path / "TEST-roots" / ("a" * 32)
    owner = root / "live-source-acceptance" / ("b" * 32)
    owner.mkdir(parents=True)
    static = repo / "normal"
    static.mkdir()
    runner.write(static / "index.html", b"TEST normal build bytes")
    monkeypatch.setattr(runner, "ROOT", repo)
    monkeypatch.setattr(runner, "now", lambda: T0)
    return SimpleNamespace(
        root=root,
        owner=owner,
        static=static,
        artifacts=artifacts,
        output=artifacts / "fresh-wrapper",
        manifests={},
    )


def manifest(case, stage, *, direction="cross_below", extra_events=True):
    events = [] if stage == "fresh" else [{"id": EVENT, "direction": direction}]
    if extra_events:
        events.append({"id": "2" * 64, "direction": "cross_above"})
    snapshot = case.owner / (stage + ".body")
    raw = runner.encode({"contract": "TEST synthetic snapshot", "alerts": events})
    runner.write(snapshot, raw)
    value = {
        "contract": "tencent-live-browser-stage/v1",
        "stage": stage,
        "run_id": "c" * 32,
        "local_url": "http://127.0.0.1:19001",
        "snapshot_file": str(snapshot),
        "snapshot_sha256": runner.digest(raw),
        "expected_source_id": "tencent-local-monitor-v1",
        "event_ids": [] if stage == "fresh" else [EVENT],
        "expected_instrument_ids": ["ETF:SH.510300", "STOCK:SH.600519"],
        "created_at": T0.isoformat(),
    }
    file = case.owner / runner.MANIFEST_NAMES[stage]
    runner.write(file, value)
    case.manifests[stage] = file
    return file, value


def proof(case, destination, stage):
    destination.mkdir()
    value, sha = runner.json_read(case.manifests[stage])
    responses = []
    for index, width in enumerate((1440, 1024, 390, 320)):
        for phase in range(2):
            file = f"response-{index}-{phase}.body"
            raw = runner.encode({"scope": "closed TEST body; not live", "width": width})
            runner.write(destination / file, raw)
            responses.append(
                {
                    "url": value["local_url"] + "/api/v1/monitor",
                    "file": file,
                    "bytes": len(raw),
                    "sha256": runner.digest(raw),
                    "width": width,
                    "status": 200,
                }
            )
        runner.write(destination / f"live-monitor-{stage}-{width}.png", b"\x89PNG\r\n\x1a\nTEST")
    result = {
        "contract": "live-monitor-stage-browser/v1",
        "status": "verified",
        "stage": stage,
        "run_id": value["run_id"],
        "base": value["local_url"],
        "manifest_sha256": sha,
        "expected_event_ids": value["event_ids"],
        "browser_close_completed": True,
        "browser_connected_after_close": False,
        "body_errors": [],
        "page_errors": [],
        "request_failures": [],
        "widths": [
            {
                "width": width,
                "status": "verified",
                "no_horizontal_overflow": True,
                "monitor_reads": 2,
            }
            for width in (1440, 1024, 390, 320)
        ],
        "requests": [{"method": "GET"}],
        "responses": responses,
        "scope": "Synthetic TEST browser double; never an actual browser pass",
    }
    runner.write(destination / "browser-proof.json", result)
    return destination / "browser-proof.json"


def request(case):
    file = case.manifests["expired"]
    value, sha = runner.json_read(file)
    runner.write(
        case.owner / "browser-expired-request.json",
        {
            "contract": "tencent-live-browser-request/v1",
            "run_id": value["run_id"],
            "manifest_file": str(file),
            "manifest_sha256": sha,
            "receipt_file": str(case.owner / "browser-expired-complete.json"),
            "requested_at": T0.isoformat(),
            "window_seconds": 45,
        },
    )


def owner_result(case, pending=False):
    original = case.root / "runs" / ("c" * 32)
    original.mkdir(parents=True)
    hashes = {}
    for label in ("launch.json", "ready.json", "STOP"):
        hashes[label] = runner.write(original / label, {"scope": "TEST metadata", "kind": label})
    runtime_sha = runner.write(
        original / "result.json",
        {
            "contract": "monitor-runtime-result/v2",
            "status": "stopped",
            "apps_drained": True,
            "launch_sha256": hashes["launch.json"],
            "ready_sha256": hashes["ready.json"],
            "stop_sha256": hashes["STOP"],
        },
    )
    completed = {
        "contract": "monitor-runtime-completed/v2",
        "run_id": "c" * 32,
        "handles_closed": True,
        "result_sha256": runtime_sha,
        **{
            key: 0
            for key in (
                "host_exit_code",
                "launcher_exit_code",
                "postgres_exit_code",
                "relay_server_exit_code",
                "relay_launcher_exit_code",
            )
        },
    }
    runner.write(original / "completed.json", completed)
    runner.write(case.owner / "original-completed.json", completed)
    value = {
        "root": str(case.root),
        "output": str(case.owner),
        "run_id": "c" * 32,
        "status": "target_pending" if pending else "real_source_and_cross_verified",
        "target_direction": "cross_below",
        "sample_limit": 4,
        "target_cross_events": [] if pending else [{"id": EVENT, "direction": "cross_below"}],
        "production_modified": False,
        "quotes_or_clocks_modified": False,
        "test_rules_only": True,
        "samples": [None] * (4 if pending else 3),
        "expired_browser": {"status": "confirmed"},
        "stop_confirmed": True,
        "all_native_closed": True,
        "ports_released": True,
        "original_launcher_exit": 0,
        "started_at": T0.isoformat(),
    }
    runner.write(case.owner / "result.json", value)
    return value


def test_default_entry_is_inert_and_does_not_launch_a_child(monkeypatch, capsys):
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *_a, **_k: pytest.fail("No process"))
    assert runner.main([]) == 0
    assert "--run" in capsys.readouterr().out


def test_stdout_tail_dispatches_only_new_complete_original_lines(tmp_path):
    file = tmp_path / "TEST-stdout.bin"
    file.write_bytes(b'{"phase":"fre')
    tail = runner.JsonTail(file)
    assert tail.poll() == []
    with file.open("ab") as stream:
        stream.write(b'sh"}\n')
    assert tail.poll()[0][0] == {"phase": "fresh"}
    assert tail.poll() == []
    with file.open("ab") as stream:
        stream.write(b'{"phase":"fresh","phase":"expired"}\n')
    with pytest.raises(runner.Unconfirmed):
        tail.poll()


def test_manifest_selects_only_new_target_ids_without_excluding_prior_upward_history(case):
    manifest(case, "fresh")
    file, _ = manifest(case, "candidate")
    first = runner.admit_manifest(case.manifests["fresh"], case.root, "fresh", T0.isoformat())
    selected = runner.admit_manifest(file, case.root, "candidate", T0.isoformat(), first)
    assert selected["value"]["event_ids"] == [EVENT]


@pytest.mark.parametrize("mutation", ["above", "old", "hash", "port", "foreign_snapshot"])
def test_manifest_refuses_retrospective_foreign_or_non_target_evidence(case, mutation):
    file, value = manifest(
        case, "candidate", direction="cross_above" if mutation == "above" else "cross_below"
    )
    if mutation == "old":
        value["created_at"] = (T0 - timedelta(seconds=1)).isoformat()
    elif mutation == "hash":
        value["snapshot_sha256"] = "0" * 64
    elif mutation == "port":
        value["local_url"] = "http://127.0.0.1:65536"
    elif mutation == "foreign_snapshot":
        value["snapshot_file"] = str(case.root / "old-passed.body")
    file.write_bytes(runner.encode(value))
    with pytest.raises(runner.Unconfirmed):
        runner.admit_manifest(file, case.root, "candidate", T0.isoformat())


@pytest.mark.parametrize("mutation", ["close", "exit", "body", "missing_read", "png"])
def test_stage_requires_original_exit_complete_bodies_eight_reads_and_browser_close(case, mutation):
    manifest(case, "candidate")
    admitted = runner.admit_manifest(
        case.manifests["candidate"], case.root, "candidate", T0.isoformat()
    )
    file = proof(case, case.output, "candidate")
    value, _ = runner.json_read(file)
    code = 0
    if mutation == "close":
        value["browser_connected_after_close"] = True
    elif mutation == "exit":
        code = 1
    elif mutation == "body":
        (file.parent / value["responses"][0]["file"]).write_bytes(b"changed")
    elif mutation == "missing_read":
        value["responses"].pop()
    else:
        (file.parent / "live-monitor-candidate-320.png").write_bytes(b"not a png")
    file.write_bytes(runner.encode(value))
    with pytest.raises(runner.Unconfirmed):
        runner.validate_proof(file, admitted, code, case.static)


@pytest.mark.skipif(os.name != "nt", reason="Original callback uses Windows non-replacing rename")
def test_expired_callback_is_atomic_bound_and_never_overwrites_or_extends_45s(case):
    manifest(case, "expired")
    request(case)
    admitted = runner.admit_manifest(
        case.manifests["expired"], case.root, "expired", T0.isoformat()
    )
    file = proof(case, case.output, "expired")
    proof_sha = runner.validate_proof(file, admitted, 0, case.static)[1]
    with pytest.raises(runner.Unconfirmed, match="WINDOW_EXPIRED"):
        runner.expired_receipt(
            admitted, file, proof_sha, actual_exit=0, at=T0 + timedelta(seconds=46)
        )
    receipt = runner.expired_receipt(
        admitted, file, proof_sha, actual_exit=0, at=T0 + timedelta(seconds=44)
    )
    original = Path(receipt["file"]).read_bytes()
    assert len(json.loads(original)) == 9
    with pytest.raises(runner.Unconfirmed):
        runner.expired_receipt(
            admitted, file, proof_sha, actual_exit=0, at=T0 + timedelta(seconds=44)
        )
    assert Path(receipt["file"]).read_bytes() == original


def test_target_pending_is_not_success_even_when_original_driver_returns_zero(case):
    result = owner_result(case, pending=True)
    status, code = runner.outcome(result, 0, {"fresh": {"status": "passed"}}, [])
    assert (status, code) == ("target_pending", 4)
    assert runner.normal_stop(case.owner, result)["completed_file"]
    result["target_cross_events"] = [{"id": EVENT, "direction": "cross_above"}]
    with pytest.raises(runner.Unconfirmed):
        runner.outcome(result, 0, {"fresh": {"status": "passed"}}, [])


@pytest.mark.parametrize("failure", ["exit", "stage", "callback", "owner_stop"])
def test_failure_cannot_be_relabelled_verified(case, failure):
    result = owner_result(case)
    stages = {
        stage: {"status": "passed", "event_ids": [] if stage == "fresh" else [EVENT]}
        for stage in runner.STAGES
    }
    code = 2 if failure == "exit" else 0
    errors = [{"code": "TEST failure"}] if failure == "stage" else []
    if failure == "callback":
        result["expired_browser"]["status"] = "pending"
    if failure == "owner_stop":
        result["original_launcher_exit"] = 3
        with pytest.raises(runner.Unconfirmed):
            runner.normal_stop(case.owner, result)
    elif failure in {"exit", "stage"}:
        assert runner.outcome(result, code, stages, errors) == ("unconfirmed", 2)
    else:
        with pytest.raises(runner.Unconfirmed):
            runner.outcome(result, code, stages, errors)


@pytest.mark.parametrize("pending", [False, True])
def test_pure_orchestrator_dispatches_only_new_manifests_and_preserves_pending_exit(
    case, monkeypatch, pending
):
    selected = ("fresh",) if pending else runner.STAGES
    events = []
    for stage in selected:
        file, value = manifest(case, stage)
        events.append({"phase": stage, "manifest": str(file), "local_url": value["local_url"]})
    if not pending:
        request(case)
        events.append(
            {
                "phase": "expired_browser_wait",
                "window_seconds": 45,
                "manifest": str(case.manifests["expired"]),
                "receipt_file": str(case.owner / "browser-expired-complete.json"),
            }
        )
    owner = owner_result(case, pending=pending)
    events.append({"status": owner["status"], "output": str(case.owner)})
    commands = []
    monkeypatch.setattr(
        runner,
        "preflight",
        lambda _args: (case.root, case.output, case.static, case.artifacts / "TEST-node.exe"),
    )
    monkeypatch.setattr(runner, "source_seals", lambda: {"TEST tool": "f" * 64})
    monkeypatch.setattr(
        runner.subprocess, "Popen", lambda *_a, **_k: pytest.fail("No real process")
    )

    class Child:
        def __init__(self, args, directory, label):
            commands.append((label, args))
            self.directory, self.label, self.closed = directory, label, False
            self.stdout_path, self.stderr_path = directory / "stdout.bin", directory / "stderr.bin"
            self.process = SimpleNamespace(pid=123)
            self.intent = {"native": {"scope": "TEST process double"}}
            if label == "owner-driver":
                runner.write(self.stdout_path, b"".join(runner.encode(e) + b"\n" for e in events))
            else:
                stage = label.removeprefix("browser-")
                assert args[args.index("--manifest") + 1] == str(case.manifests[stage])
                if stage == "expired":
                    assert args[args.index("--prior-manifest") + 1] == str(
                        case.manifests["candidate"]
                    )
                proof(case, directory / "browser", stage)
                runner.write(self.stdout_path, b"TEST process double; not real stdout")
            runner.write(self.stderr_path, b"")

        def poll(self):
            return 0

        def collect(self):
            assert not self.closed
            self.closed = True
            return {
                "exit_code": 0,
                "native_handles_closed": True,
                "original_native_admitted": True,
                "scope": "Synthetic TEST process double, never actual child execution",
            }

    monkeypatch.setattr(runner, "Child", Child)
    if os.name != "nt":
        monkeypatch.setattr(runner, "expired_receipt", lambda *_a, **_k: {"scope": "TEST callback"})
    code = runner.run(SimpleNamespace())
    result, _ = runner.json_read(case.output / "orchestration-result.json")
    assert code == (4 if pending else 0)
    assert result["status"] == ("target_pending" if pending else "verified")
    assert [kind for kind, _ in commands] == ["owner-driver"] + [
        "browser-" + stage for stage in selected
    ]
    assert "--target-direction" in commands[0][1] and commands[0][1][-1] == "4"
    assert result["outer_exit_requires_caller_observation"] is True


def test_outer_budget_retains_unknown_original_child_and_never_kills(case, monkeypatch):
    monkeypatch.setattr(
        runner,
        "preflight",
        lambda _args: (case.root, case.output, case.static, case.artifacts / "TEST-node.exe"),
    )
    monkeypatch.setattr(runner, "source_seals", lambda: {"TEST": "f" * 64})
    ticks = iter(range(0, 100000, 2000))
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(runner.time, "sleep", lambda _seconds: None)

    class Child:
        def __init__(self, _args, directory, _label):
            self.directory, self.closed = directory, False
            self.stdout_path, self.stderr_path = directory / "stdout.bin", directory / "stderr.bin"
            runner.write(self.stdout_path, b"")
            runner.write(self.stderr_path, b"")
            self.process = SimpleNamespace(
                pid=123,
                kill=lambda: pytest.fail("No kill"),
                terminate=lambda: pytest.fail("No terminate"),
            )
            self.intent = {"native": {"scope": "TEST original child still alive"}}

        def poll(self):
            return None

    monkeypatch.setattr(runner, "Child", Child)
    assert runner.run(SimpleNamespace()) == 2
    result, _ = runner.json_read(case.output / "orchestration-result.json")
    assert result["status"] == "unconfirmed" and result["driver_still_running"]["pid"] == 123
    assert result["normal_stop"] is None and result["no_kill"] is True
