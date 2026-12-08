"""Offline evidence and fixture-outcome checks; no process, DB or native API calls."""

import copy
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import local_api_control_live_pg as support
import pytest
import test_local_api_control_live_pg as live
from test_release_results_pg import CleanupUnconfirmed


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setattr(support, "ROOT", tmp_path)
    clock = support.now()
    identity = {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 20000,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "b" * 32,
        "system_identifier": "7700130856057557020",
    }
    db = {f"table_{index}": "a" * 64 for index in range(69)}
    db.update(
        triggers=["closed synthetic protection"] * 106,
        sequence_state=[1] * 13,
        sequence_definition=["closed synthetic sequence"] * 13,
    )
    receipt = {
        "contract": support.CONTRACT,
        "status": "passed",
        "started_at": clock,
        "finished_at": clock,
        "identity": identity,
        "schema_revision": "0046_forward_simulation",
        "monitor_enabled": False,
        "worker": False,
        "api_port": 8049,
        "phases": [],
    }
    prepared = {
        "contract": "local-runtime-expected/v2",
        "schema_revision": "0046_forward_simulation",
        "source_fingerprint": "a" * 64,
        "database_target_fingerprint": "b" * 64,
        "access_policy_fingerprint": "d" * 64,
    }
    changed = {**prepared, "source_fingerprint": "c" * 64}
    controls = {}
    child_id = 0
    for index, name in enumerate(support.SCENARIOS):
        ready = {
            "contract": support.control.READY,
            "control_directory": f"C:/private/{index}",
            "launch_id": str(index) * 32,
            "launch_sha256": "a" * 64,
            "runtime": {
                **prepared,
                "contract": "local-runtime/v2",
                "scope": "api_process",
                "api_instance_id": str(uuid4()),
                "started_at": clock,
            },
            "server": {
                "pid": 500 + index,
                "parent_pid": 400 + index,
                "image": "C:/python.exe",
                "created_at_ticks": 10000 + index * 100 + 3,
            },
            "launcher": {
                "pid": 400 + index,
                "parent_pid": 1000 + child_id,
                "image": "C:/repo/backend/.venv/Scripts/python.exe",
                "created_at_ticks": 10000 + index * 100 + 2,
            },
        }
        phase = {
            "name": name,
            "started_at": clock,
            "finished_at": clock,
            "ready": ready,
            "database_before": copy.deepcopy(db),
            "database_after": copy.deepcopy(db),
            "children": [],
            "http": [],
            "native_exit": {
                "server": ready["server"],
                "launcher": ready["launcher"],
                "server_exit_code": 0,
                "launcher_exit_code": 0,
                "witness": "independently_held_windows_native_handles",
                "checked_at": clock,
            },
            "controls": {
                "directory": ready["control_directory"],
                "files": {"STOP": {"bytes": 100, "sha256": "d" * 64}},
                "result_sha256": "e" * 64,
            },
        }
        names = [name + "-start"]
        if name == "changed-source":
            names += [
                name + suffix
                for suffix in ("-expected-before", "-expected-after", "-refused-start")
            ]
            probe = b'"""synthetic offline probe"""\n'
            phase["probe"] = {
                "file": "source-probe.py",
                "removed": True,
                "before": prepared,
                "after": changed,
                "original": support.blob(tmp_path, "probe.py", probe),
                "bytes": len(probe),
                "sha256": support.sha(probe),
            }
        elif name == "request-drain":
            names.append(name + "-timeout")
        names.append(name + "-stop")
        for child_name in names:
            body = b""
            if child_name.endswith("-expected-before"):
                body = support.control.encode(prepared)
            elif child_name.endswith("-expected-after"):
                body = support.control.encode(changed)
            failure = child_name.endswith(("-timeout", "-refused-start"))
            child = {
                "contract": "local-api-control-original-child/v1",
                "name": child_name,
                "arguments": ["synthetic-offline-command"],
                "started_at": clock,
                "finished_at": clock,
                "exit_code": 1 if failure else 0,
                "exit_confirmed": True,
                "pid": 1000 + child_id,
                "process_identity": {
                    "pid": 1000 + child_id,
                    "created_at_ticks": str(10000 + index * 100 + child_id),
                    "witness": "original_windows_process_handle",
                },
                "stdout": support.blob(tmp_path, child_name + ".stdout.bin", body),
                "stderr": support.blob(
                    tmp_path,
                    child_name + ".stderr.bin",
                    b"LOCAL_API_CONTROL_UNCONFIRMED\n" if failure else b"",
                ),
            }
            if child_name.endswith(("-expected-before", "-expected-after")):
                child["arguments"] = [
                    "python",
                    "-m",
                    "laicai.platform.runtime_identity",
                    "--expected",
                ]
            elif name == "request-drain" and not child_name.endswith("-start"):
                child["arguments"] = [
                    "python",
                    "-m",
                    "laicai.local_control",
                    "stop",
                    "--port",
                    "8049",
                    "--timeout-seconds",
                    "0.25" if child_name.endswith("-timeout") else "10",
                ]
            else:
                script = (
                    "start-backend.ps1" if child_name.endswith("-start") else "stop-backend.ps1"
                )
                child["arguments"] = [
                    "pwsh",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(tmp_path / "scripts" / script),
                    "-Port",
                    "8049",
                ]
            if child_name.endswith("-start") and not child_name.endswith("-refused-start"):
                child["process_identity"]["created_at_ticks"] = str(10000 + index * 100)
            support.save(tmp_path, child_name + ".json", child)
            phase["children"].append(child)
            child_id += 1
        http = [
            ("runtime", "/api/v1/runtime", 200, ready["runtime"]),
            ("ready", "/api/v1/ready", 200, {"database": {"status": "ready"}}),
            ("watchlist", "/api/v1/watchlist", 200, {"items": [], "total": 0}),
        ]
        if name == "database-unready":
            http.append(("unready", "/api/v1/ready", 503, {"database": {"status": "unreachable"}}))
            phase["database_disabled"] = {
                "enabled": False,
                "identity": identity,
                "terminated_owned_idle": [{"pid": 123, "client_port": 111}],
            }
            phase["database_restored"] = {"enabled": True, "identity": identity}
        elif name == "changed-source":
            http.append(("original-runtime", "/api/v1/runtime", 200, ready["runtime"]))
        elif name == "request-drain":
            http.append(("blocked-get", "/api/v1/watchlist", 200, {"items": [], "total": 0}))
            phase["blocked"] = {"observed_at": clock}
            phase["lock_released_at"] = clock
            phase["timeout"] = {
                "server_active": True,
                "launcher_active": True,
                "completed_absent": True,
                "stop_sha256": "d" * 64,
                "checked_at": clock,
                "receipt_sha256": support.sha(support.raw(tmp_path / (name + "-timeout.json"))),
            }
        for suffix, path, status, data in http:
            key = name + "-" + suffix
            row = {
                "url": support.ORIGIN + path,
                "method": "GET",
                "started_at": clock,
                "finished_at": clock,
                "status": status,
                "headers": [["Content-Type", "application/json"], ["Cache-Control", "no-store"]],
                "body": support.blob(tmp_path, key + ".bin", support.control.encode(data)),
            }
            phase["http"].append(row)
            support.save(tmp_path, key + ".json", row)
        logs = b"\n".join(
            support.control.encode({"event": event})
            for event in ("server_started", "server_stopped")
        )
        phase["api_logs"] = {
            "stdout": support.blob(tmp_path, name + ".api-out.bin", b""),
            "stderr": support.blob(tmp_path, name + ".api-err.bin", logs),
        }
        controls[ready["control_directory"]] = phase["controls"]
        support.save(tmp_path, name + "-ready-original.json", ready)
        support.save(tmp_path, name + ".json", phase)
        receipt["phases"].append(phase)
    support.save(tmp_path, "receipt.json", receipt)
    monkeypatch.setattr(
        support,
        "stopped_files",
        lambda _output, ready, *, port: (
            controls[ready["control_directory"]]
            if port == receipt["api_port"]
            else pytest.fail("wrong original port")
        ),
    )
    return tmp_path, receipt


def test_complete_synthetic_saved_evidence_reopens_without_resources(saved):
    path, receipt = saved
    assert support.revalidate(path) == receipt["identity"]


@pytest.mark.parametrize(
    "kind", ["unknown", "body", "timeout", "native", "database", "missing-phase"]
)
def test_incomplete_or_replaced_evidence_cannot_be_upgraded_to_a_pass(saved, kind):
    path, receipt = saved
    if kind == "body":
        (path / "normal-runtime.bin").write_bytes(b"replaced actual body")
    elif kind == "timeout":
        (path / "request-drain-timeout.json").write_bytes(b"{}")
    else:
        if kind == "unknown":
            receipt["status"] = "unknown"
        elif kind == "native":
            receipt["phases"][0]["native_exit"]["server_exit_code"] = 1
        elif kind == "database":
            receipt["phases"][0]["database_after"]["table_0"] = "b" * 64
        else:
            receipt["phases"].pop()
        (path / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(AssertionError):
        support.revalidate(path)


@pytest.mark.parametrize("phase", ["exercise", "candidate", "final"])
def test_yield_fixture_outcome_flag_remains_unknown_on_each_failure(tmp_path, monkeypatch, phase):
    root = tmp_path / "repo"
    (root / "artifacts").mkdir(parents=True)
    monkeypatch.setattr(support, "ROOT", root)
    monkeypatch.setattr(support.control, "_private", lambda path, create: path.mkdir())
    monkeypatch.setenv(
        "LAICAI_RELEASE_RESULTS_CASE_DEADLINE",
        (datetime.now(UTC) + timedelta(seconds=30)).isoformat(),
    )
    owned = SimpleNamespace(outcome_unconfirmed=False)
    calls = []

    def exercise(*_args):
        if phase == "exercise":
            raise RuntimeError("private-source-failure")

    def revalidate(_path, **kwargs):
        calls.append(kwargs)
        if phase == "candidate" or phase == "final" and not kwargs:
            raise RuntimeError("private-evidence-failure")

    monkeypatch.setattr(support, "exercise", exercise)
    monkeypatch.setattr(support, "revalidate", revalidate)
    with pytest.raises(CleanupUnconfirmed) as error:
        live.test_normal_local_api_cooperative_stop_binds_original_instance_and_drains(
            owned, lambda *_: None
        )
    assert owned.outcome_unconfirmed is True
    assert vars(error.value)["code"] == "RELEASE_RESULTS_PG_CLEANUP_UNCONFIRMED"


@pytest.mark.parametrize("body", [b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1.2}'])
def test_saved_metadata_is_strict_not_last_key_wins(tmp_path, body):
    path = tmp_path / "evidence.json"
    path.write_bytes(body)
    with pytest.raises(AssertionError):
        support.read(path)


@pytest.mark.parametrize("ending", [b"\n", b"\r\n"])
def test_timeout_is_exactly_one_closed_line_with_platform_newline(ending):
    support.timeout_diagnostic(b"LOCAL_API_CONTROL_UNCONFIRMED" + ending)


@pytest.mark.parametrize(
    "body",
    [
        b"LOCAL_API_CONTROL_UNCONFIRMED",
        b" LOCAL_API_CONTROL_UNCONFIRMED\n",
        b"LOCAL_API_CONTROL_UNCONFIRMED \n",
        b"LOCAL_API_CONTROL_UNCONFIRMED\r",
        b"LOCAL_API_CONTROL_UNCONFIRMED\n\n",
        b"LOCAL_API_CONTROL_UNCONFIRMED\r\n\r\n",
        b"LOCAL_API_CONTROL_UNCONFIRMED\nprivate detail\n",
        b"OTHER_CODE\r\n",
    ],
)
def test_timeout_never_strips_whitespace_or_accepts_an_extra_diagnostic(body):
    with pytest.raises(AssertionError):
        support.timeout_diagnostic(body)


@pytest.mark.parametrize("value", ["1024", "8050", "65535"])
def test_new_owned_port_is_explicitly_selected_once_from_closed_environment(monkeypatch, value):
    monkeypatch.setenv(support.PORT_ENV, value)
    assert support.test_port() == int(value)
    monkeypatch.setattr(support.shutil, "which", lambda _: "pwsh")
    assert support.ps("start-backend.ps1", port=int(value))[-2:] == ["-Port", value]
    args = support.cli(0.25, port=int(value))
    assert args[args.index("--port") + 1] == value


@pytest.mark.parametrize(
    "value", ["", " 8050", "8050 ", "+8050", "08050", "8050/x", "1023", "65536", "true"]
)
def test_owned_port_environment_never_guesses_or_accepts_padded_values(monkeypatch, value):
    monkeypatch.setenv(support.PORT_ENV, value)
    with pytest.raises(AssertionError):
        support.test_port()


def test_owned_port_default_remains_8049(monkeypatch):
    monkeypatch.delenv(support.PORT_ENV, raising=False)
    assert support.test_port() == 8049


def test_reopen_uses_original_receipt_port_even_if_next_run_environment_changed(saved, monkeypatch):
    path, receipt = saved
    monkeypatch.setenv(support.PORT_ENV, "8050")
    monkeypatch.setattr(support, "PORT", 65000)
    assert support.revalidate(path) == receipt["identity"]


def _save_synthetic_changes(path, receipt):
    """Build offline fixtures only; never operates on actual acceptance artifacts."""
    for phase in receipt["phases"]:
        for child in phase["children"]:
            (path / (child["name"] + ".json")).write_text(json.dumps(child), encoding="utf-8")
        for row in phase["http"]:
            (path / (support.Path(row["body"]["file"]).stem + ".json")).write_text(
                json.dumps(row), encoding="utf-8"
            )
        if phase["name"] == "request-drain":
            phase["timeout"]["receipt_sha256"] = support.sha(
                support.raw(path / "request-drain-timeout.json")
            )
        (path / (phase["name"] + ".json")).write_text(json.dumps(phase), encoding="utf-8")
    (path / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")


def test_new_8050_receipt_binds_every_original_url_and_child_port_without_global_port(
    saved, monkeypatch
):
    path, receipt = saved
    receipt["api_port"] = 8050
    for phase in receipt["phases"]:
        for child in phase["children"]:
            args = child["arguments"]
            for flag in ("--port", "-Port"):
                if flag in args:
                    args[args.index(flag) + 1] = "8050"
        for row in phase["http"]:
            row["url"] = row["url"].replace(":8049/", ":8050/")
    _save_synthetic_changes(path, receipt)
    monkeypatch.setenv(support.PORT_ENV, "8049")
    assert support.revalidate(path) == receipt["identity"]
    phase = receipt["phases"][0]
    phase["children"][0]["arguments"][-1] = "8049"
    _save_synthetic_changes(path, receipt)
    with pytest.raises(AssertionError):
        support.revalidate(path)


def test_reopen_accepts_windows_original_crlf_bytes_without_rewriting_them(saved):
    path, receipt = saved
    timed = next(
        child for child in receipt["phases"][-1]["children"] if child["name"].endswith("-timeout")
    )
    body = b"LOCAL_API_CONTROL_UNCONFIRMED\r\n"
    (path / timed["stderr"]["file"]).write_bytes(body)
    timed["stderr"].update(bytes=len(body), sha256=support.sha(body))
    _save_synthetic_changes(path, receipt)
    assert support.revalidate(path) == receipt["identity"]
    assert support.reopen(path, timed["stderr"]) == body
