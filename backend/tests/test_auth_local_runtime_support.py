"""Pure fake-transport checks; no native calls, SQL, browser or real HTTP."""

import json
from copy import deepcopy
from types import SimpleNamespace

import auth_local_runtime_live_pg as support
import pytest
import test_auth_local_runtime_live_pg as live
from test_release_results_pg import CleanupUnconfirmed


def test_native_json_preserves_exact_bigints_and_normalizes_nested_pg_containers():
    value = {"rows": (("sequence", 2**63 - 1, True),), "none": None}
    result = support.native_json(value)
    assert result == {"rows": [["sequence", 9223372036854775807, True]], "none": None}
    assert json.loads(json.dumps(result)) == result
    assert value["rows"] == (("sequence", 2**63 - 1, True),)


@pytest.mark.parametrize("value", [0.0, 1.5, float("nan"), float("inf"), object(), {1: "key"}])
def test_native_json_rejects_non_json_and_float_evidence(value):
    with pytest.raises(AssertionError):
        support.native_json({"nested": [value]})


@pytest.mark.parametrize("failure_phase", ["exercise", "candidate-reopen", "final-reopen"])
def test_case_explicit_unknown_flag_survives_body_and_reopen_failures(
    tmp_path, monkeypatch, failure_phase
):
    monkeypatch.setattr(support, "ROOT", tmp_path)
    (tmp_path / "artifacts").mkdir()
    monkeypatch.setattr(support.control, "_private", lambda path, *, create: path.mkdir())
    monkeypatch.setenv("LAICAI_RELEASE_RESULTS_CASE_DEADLINE", "2099-01-01T00:00:00+00:00")
    secret = "PRIVATE_PASSWORD_COOKIE_PROBE"
    state = SimpleNamespace(outcome_unconfirmed=False)

    def exercise(*args):
        assert state.outcome_unconfirmed is True
        if failure_phase == "exercise":
            raise RuntimeError(secret)

    def reopen(path, *, receipt_name="receipt.json"):
        assert state.outcome_unconfirmed is True
        if receipt_name == (
            "receipt-candidate.json" if failure_phase == "candidate-reopen" else "receipt.json"
        ):
            raise RuntimeError(secret)

    monkeypatch.setattr(support, "exercise", exercise)
    monkeypatch.setattr(support, "revalidate", reopen)
    with pytest.raises((CleanupUnconfirmed, RuntimeError)):
        live.test_password_local_runtime_start_reuse_stop_and_restart(state, lambda *_args: None)
    assert state.outcome_unconfirmed is True
    for path in (tmp_path / "artifacts").rglob("*.json"):
        assert secret not in path.read_text()


@pytest.fixture
def transport(monkeypatch):
    state = {"calls": [], "closed": False}

    class Response:
        status = 200

        def getheader(self, name):
            return dict(self.getheaders()).get(name)

        def getheaders(self):
            return [
                ("Content-Type", "application/json"),
                ("Cache-Control", "no-store"),
                ("Set-Cookie", "session=PRIVATE_COOKIE; HttpOnly"),
            ]

        def read(self, size):
            state["read_cap"] = size
            return state["body"]

    class Client:
        def __init__(self, host, port, *, timeout):
            state["connection"] = (host, port, timeout)

        def request(self, method, path, *, body, headers):
            state["calls"].append((method, path, body, headers))

        def getresponse(self):
            return Response()

        def close(self):
            state["closed"] = True

    monkeypatch.setattr(support.http.client, "HTTPConnection", Client)
    state["body"] = b'{"state":"authenticated","csrf_token":"PRIVATE_CSRF"}'
    return state


def test_login_keeps_password_cookie_and_csrf_body_out_of_saved_http_evidence(tmp_path, transport):
    value, cookie, record = support.request(
        tmp_path, "login", "/api/v1/auth/login", password="PRIVATE_PASSWORD"
    )
    assert value["csrf_token"] == "PRIVATE_CSRF" and "PRIVATE_COOKIE" in cookie
    assert record["body"] is None and record["secret_body_omitted"] is True
    assert not any(name.lower() == "set-cookie" for name, _ in record["headers"])
    saved = support.base.raw(tmp_path / "login.http.json")
    assert all(
        secret not in saved for secret in (b"PRIVATE_PASSWORD", b"PRIVATE_COOKIE", b"PRIVATE_CSRF")
    )
    assert [path.name for path in tmp_path.iterdir()] == ["login.http.json"]
    assert transport["read_cap"] == 16385 and transport["closed"] is True
    assert json.loads(transport["calls"][0][2]) == {"password": "PRIVATE_PASSWORD"}


def test_ordinary_get_keeps_original_body_and_never_saves_supplied_probe_or_cookie(
    tmp_path, transport
):
    transport["body"] = b'{"items":[],"total":0}'
    value, _cookie, record = support.request(
        tmp_path,
        "business",
        "/api/v1/watchlist",
        headers={"Cookie": "PRIVATE_COOKIE", "X-Laicai-Local-Probe": "PRIVATE_PROBE"},
    )
    assert value == {"items": [], "total": 0}
    assert record["secret_body_omitted"] is False
    assert support.base.reopen(tmp_path, record["body"]) == transport["body"]
    assert record["received_sha256"] == support.base.sha(transport["body"])
    assert record["received_bytes"] == len(transport["body"])
    for path in tmp_path.iterdir():
        assert (
            b"PRIVATE_COOKIE" not in path.read_bytes() and b"PRIVATE_PROBE" not in path.read_bytes()
        )
    assert transport["closed"] is True


@pytest.mark.parametrize("raw", [b"", b"x" * 16385])
def test_empty_or_oversize_login_is_closed_and_saves_no_secret_bytes(tmp_path, transport, raw):
    transport["body"] = raw
    with pytest.raises(AssertionError):
        support.request(tmp_path, "bad", "/api/v1/auth/login", password="PRIVATE_PASSWORD")
    assert transport["closed"] is True and list(tmp_path.iterdir()) == []


def test_matrix_requires_thirteen_commands_twenty_http_reads_and_old_identity_rejection():
    matrices = {
        label: support.matrices(label) for label in ("password", "password-restart", "disabled")
    }
    assert [len(commands) for commands, _ in matrices.values()] == [7, 3, 3]
    assert [len(http) for _, http in matrices.values()] == [9, 8, 3]
    assert matrices["password"][0] == [
        "password-start",
        "password-reuse",
        "password-changed-verifier",
        "password-changed-origin",
        "password-changed-mode",
        "password-changed-target",
        "password-stop",
    ]
    assert matrices["password-restart"][1]["password-restart-old-session"] == (
        "GET",
        "/api/v1/watchlist",
        401,
    )
    assert matrices["password-restart"][1]["password-restart-old-probe"] == (
        "GET",
        "/api/v1/runtime",
        401,
    )
    assert matrices["password"][1]["password-probe-business"] == ("GET", "/api/v1/watchlist", 401)
    with pytest.raises(AssertionError):
        support.matrices("foreign")


@pytest.fixture
def saved_chain(tmp_path, monkeypatch):
    """Synthetic originals; native/control leaves are explicit fakes, not exit evidence."""
    clock = "2026-10-25T05:00:00+00:00"
    identity = {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 20000,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "b" * 32,
        "system_identifier": "7700130856057557020",
    }
    record = {
        "contract": support.CONTRACT,
        "status": "passed",
        "schema_revision": "0046_forward_simulation",
        "api_port": 8055,
        "worker": False,
        "source_io": False,
        "browser": False,
        "started_at": clock,
        "finished_at": clock,
        "identity": identity,
        "database_before": {"synthetic": [2**63 - 1]},
        "database_after": {"synthetic": [2**63 - 1]},
        "phases": [],
    }
    originals, launches = {}, {}
    monkeypatch.setattr(
        support.base,
        "stopped_files",
        lambda root, ready, *, port: originals[ready["control_directory"]],
    )
    monkeypatch.setattr(
        support.control, "_launch", lambda path, *, indexed: (path, launches[path], "a" * 64)
    )
    monkeypatch.setattr(
        support.base, "ps", lambda script, *, port: ["synthetic-pwsh", script, str(port)]
    )

    def save(name, value):
        (tmp_path / name).write_text(json.dumps(value), encoding="utf-8")

    for i, label in enumerate(("password", "password-restart", "disabled"), 1):
        private = "synthetic-control-" + label
        runtime = {
            "contract": "local-runtime/v2",
            "scope": "api_process",
            "schema_revision": "0046_forward_simulation",
            "source_fingerprint": "a" * 64,
            "database_target_fingerprint": "b" * 64,
            "access_policy_fingerprint": ("c" if i < 3 else "d") * 64,
            "api_instance_id": f"10000000-0000-4000-8000-{i:012d}",
            "started_at": clock,
        }
        ready = {
            "runtime": runtime,
            "control_directory": private,
            "server": {"synthetic_id": i},
            "launcher": {"synthetic_id": i + 10},
        }
        originals[private] = {"synthetic_control_hash": str(i) * 64}
        launches[private] = {
            "probe_key": str(i) * 64,
            "access_configuration_fingerprint": ("e" if i < 3 else "f") * 64,
        }
        phase = {
            "name": label,
            "ready": ready,
            "controls": originals[private],
            "database_after": deepcopy(record["database_before"]),
            "commands": [],
            "http": [],
            "native_exit": {
                "server": ready["server"],
                "launcher": ready["launcher"],
                "server_exit_code": 0,
                "launcher_exit_code": 0,
            },
            "logs": {
                key: support.base.blob(tmp_path, label + key + ".bin", b"")
                for key in ("stdout", "stderr")
            },
        }
        command_names, http = support.matrices(label)
        for name in command_names:
            child = {
                "name": name,
                "exit_confirmed": True,
                "exit_code": 1 if "-changed-" in name else 0,
                "arguments": support.base.ps(
                    "stop-backend.ps1" if name.endswith("-stop") else "start-backend.ps1", port=8055
                ),
                "started_at": clock,
                "finished_at": clock,
                **{
                    key: support.base.blob(tmp_path, name + key + ".bin", b"")
                    for key in ("stdout", "stderr")
                },
            }
            phase["commands"].append(child)
            save(name + ".json", child)
        for name, (method, path, status) in http.items():
            secret = method == "POST"
            dto = (
                {
                    "detail": {
                        "code": "ACCESS_AUTHENTICATION_REQUIRED",
                        "message": "访问验证未通过，请重新检查登录状态。",
                    }
                }
                if status == 401
                else (
                    runtime
                    if path == "/api/v1/runtime"
                    else {"database": {"status": "ready"}}
                    if path == "/api/v1/ready"
                    else {"items": [], "total": 0}
                )
            )
            raw = json.dumps(dto).encode()
            response = {
                "label": name,
                "method": method,
                "path": path,
                "status": status,
                "started_at": clock,
                "finished_at": clock,
                "headers": [["Content-Type", "application/json"], ["Cache-Control", "no-store"]],
                "body": None if secret else support.base.blob(tmp_path, name + ".body", raw),
                "secret_body_omitted": secret,
                "received_bytes": len(raw),
                "received_sha256": support.base.sha(raw),
            }
            phase["http"].append(response)
            save(name + ".http.json", response)
        record["phases"].append(phase)
        save(label + "-ready.json", ready)
        save(label + ".phase.json", phase)
    save("receipt.json", record)
    return SimpleNamespace(
        root=tmp_path, record=record, identity=identity, save=save, launches=launches
    )


def test_complete_synthetic_matrix_passes_only_with_explicit_fake_native_and_control_leaves(
    saved_chain,
):
    assert support.revalidate(saved_chain.root) == saved_chain.identity


@pytest.mark.parametrize(
    "issue",
    [
        "missing-reuse",
        "missing-changed-verifier",
        "missing-old-session",
        "missing-old-probe",
        "command-order",
        "http-order",
        "changed-old-status",
        "changed-probe-business",
        "private-header",
        "wrong-runtime",
        "wrong-business",
        "unconfirmed-native",
        "database-change",
        "reused-probe",
    ],
)
def test_saved_matrix_omissions_and_wrong_recovery_facts_cannot_be_revalidated(saved_chain, issue):
    record = saved_chain.record
    password, restarted, disabled = record["phases"]
    if issue in {"missing-reuse", "missing-changed-verifier"}:
        suffix = "-reuse" if issue == "missing-reuse" else "-changed-verifier"
        password["commands"] = [
            row for row in password["commands"] if not row["name"].endswith(suffix)
        ]
    elif issue in {"missing-old-session", "missing-old-probe"}:
        suffix = "-old-session" if issue == "missing-old-session" else "-old-probe"
        restarted["http"] = [row for row in restarted["http"] if not row["label"].endswith(suffix)]
    elif issue == "command-order":
        password["commands"] = list(reversed(password["commands"]))
    elif issue == "http-order":
        restarted["http"] = list(reversed(restarted["http"]))
    elif issue in {"changed-old-status", "changed-probe-business"}:
        phase, suffix = (
            (restarted, "-old-session")
            if issue == "changed-old-status"
            else (password, "-probe-business")
        )
        next(row for row in phase["http"] if row["label"].endswith(suffix))["status"] = 200
    elif issue == "private-header":
        password["http"][0]["headers"].append(["sEt-CoOkIe", "PRIVATE_SESSION"])
    elif issue in {"wrong-runtime", "wrong-business"}:
        suffix = "-user-runtime" if issue == "wrong-runtime" else "-public-business"
        phase = password if issue == "wrong-runtime" else disabled
        row = next(row for row in phase["http"] if row["label"].endswith(suffix))
        raw = b'{"wrong":"closed-but-unrelated"}'
        (saved_chain.root / row["body"]["file"]).write_bytes(raw)
        row["received_bytes"] = row["body"]["bytes"] = len(raw)
        row["received_sha256"] = row["body"]["sha256"] = support.base.sha(raw)
    elif issue == "unconfirmed-native":
        restarted["native_exit"]["server_exit_code"] = 259
    elif issue == "database-change":
        disabled["database_after"]["synthetic"].append(1)
    else:
        launches = saved_chain.launches
        launches[restarted["ready"]["control_directory"]]["probe_key"] = launches[
            password["ready"]["control_directory"]
        ]["probe_key"]
    for phase in record["phases"]:
        saved_chain.save(phase["name"] + ".phase.json", phase)
        for response in phase["http"]:
            saved_chain.save(response["label"] + ".http.json", response)
    saved_chain.save("receipt.json", record)
    with pytest.raises(AssertionError):
        support.revalidate(saved_chain.root)
