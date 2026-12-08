"""Finite normal PowerShell/password/TCP acceptance on one newly owned TEST DB.

No Worker, provider, user credential, retained database or daily cutover. Login
secrets stay in memory; saved HTTP records omit request headers and Set-Cookie.
"""

import http.client
import json
import secrets
import time
from contextlib import ExitStack
from pathlib import Path

import local_api_control_live_pg as base
from test_release_results_pg import assert_fresh_source, fingerprint

from laicai.platform import local_control as control
from laicai.platform.access_password import hash_password

ROOT = base.ROOT
PORT = 8055
ORIGIN = f"http://127.0.0.1:{PORT}"
CONTRACT = "auth-local-runtime-normal-process/v1"
FLAG = "LAICAI_AUTH_LOCAL_RUNTIME_ACCEPTANCE"
CLAIMS = (
    "normal_password_start_reuse_stop_restart_verified",
    "whole_database_unchanged",
    "anonymous_and_narrow_capability_boundaries_verified",
)


def matrices(label):
    commands = ["start", "reuse"]
    responses = {}
    if label == "password":
        commands += ["changed-verifier", "changed-origin", "changed-mode", "changed-target"]
    commands += ["stop"]
    if label in {"password", "password-restart"}:
        for name, path in (
            ("runtime", "/api/v1/runtime"),
            ("ready", "/api/v1/ready"),
            ("business", "/api/v1/watchlist"),
        ):
            responses["anonymous-" + name] = ("GET", path, 401)
        responses.update(
            {
                "probe-runtime": ("GET", "/api/v1/runtime", 200),
                "probe-ready": ("GET", "/api/v1/ready", 200),
                "probe-business": ("GET", "/api/v1/watchlist", 401),
            }
        )
        if label == "password":
            responses.update(
                {
                    "login": ("POST", "/api/v1/auth/login", 200),
                    "user-runtime": ("GET", "/api/v1/runtime", 200),
                    "user-business": ("GET", "/api/v1/watchlist", 200),
                }
            )
        else:
            responses.update(
                {
                    "old-session": ("GET", "/api/v1/watchlist", 401),
                    "old-probe": ("GET", "/api/v1/runtime", 401),
                }
            )
    else:
        assert label == "disabled"
        responses = {
            "public-" + name: ("GET", path, 200)
            for name, path in (
                ("runtime", "/api/v1/runtime"),
                ("ready", "/api/v1/ready"),
                ("business", "/api/v1/watchlist"),
            )
        }
    return [label + "-" + name for name in commands], {
        label + "-" + name: value for name, value in responses.items()
    }


def native_json(value):
    # PG fingerprints contain tuples and exact big integers. Convert containers
    # once, without rounding integers, before sealing and reopening evidence.
    if type(value) in (list, tuple):
        return [native_json(item) for item in value]
    if type(value) is dict:
        assert all(type(key) is str for key in value)
        return {key: native_json(item) for key, item in value.items()}
    assert value is None or type(value) in (str, bool, int)
    return value


def request(directory, label, path, *, headers=None, password=None, require_no_store=True):
    started = base.now()
    supplied = dict(headers or {})
    body, method = None, "GET"
    if password is not None:
        method = "POST"
        body = json.dumps({"password": password}).encode()
        supplied.update(
            {
                "Origin": ORIGIN,
                "X-Laicai-Request": "same-origin",
                "Content-Type": "application/json",
            }
        )
    client = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
    try:
        client.request(method, path, body=body, headers=supplied)
        response = client.getresponse()
        raw = response.read(16385)
        assert 0 < len(raw) <= 16384
        cookie = response.getheader("Set-Cookie")
        record = {
            "label": label,
            "method": method,
            "path": path,
            "status": response.status,
            "started_at": started,
            "finished_at": base.now(),
            "headers": [
                list(pair) for pair in response.getheaders() if pair[0].lower() != "set-cookie"
            ],
            "body": None if password is not None else base.blob(directory, label + ".body", raw),
            "secret_body_omitted": password is not None,
            "received_bytes": len(raw),
            "received_sha256": base.sha(raw),
        }
        base.save(directory, label + ".http.json", record)
        value = control.decode(raw)
        if require_no_store:
            assert response.getheader("Cache-Control") == "no-store"
        return value, cookie, record
    finally:
        client.close()


def run_command(directory, label, env, deadline, *, stop=False, success=True):
    record = base.command(
        directory,
        label,
        base.ps("stop-backend.ps1" if stop else "start-backend.ps1", port=PORT),
        env,
        deadline=deadline,
        seconds=31,
    )
    assert record["exit_confirmed"] and (record["exit_code"] == 0) is success
    return record


def exercise(owned, directory, receipt, deadline):
    assert_fresh_source(owned)
    assert not control._listeners(PORT)
    assert not control._index(PORT).exists()
    assert not any(
        (ROOT / f"artifacts/backend-{PORT}.{kind}.log").exists() for kind in ("stdout", "stderr")
    )
    assert (ROOT / "frontend/dist/index.html").is_file()
    baseline = native_json(fingerprint(owned.engine))
    password = "Owned-runtime-" + secrets.token_hex(20)
    verifier = hash_password(password)
    rotated = hash_password("Owned-rotated-" + secrets.token_hex(20))
    env = base.environment(owned.settings)
    env.update(
        LAICAI_AUTH_ENABLED="1",
        LAICAI_AUTH_ORIGIN=ORIGIN,
        LAICAI_AUTH_PASSWORD_HASH=verifier,
        LAICAI_STATIC_DIR=str(ROOT / "frontend/dist"),
    )
    receipt.update(
        schema_revision="0046_forward_simulation",
        identity=owned.identity,
        api_port=PORT,
        worker=False,
        source_io=False,
        browser=False,
        database_before=baseline,
        phases=[],
    )
    old_cookie = old_probe = old_instance = None
    for label in ("password", "password-restart", "disabled"):
        current = env.copy()
        if label == "disabled":
            current.update(
                LAICAI_AUTH_ENABLED="0",
                LAICAI_AUTH_ORIGIN="unused-invalid",
                LAICAI_AUTH_PASSWORD_HASH="unused-invalid",
            )
        phase = {"name": label, "commands": [], "http": []}
        receipt["phases"].append(phase)
        phase["commands"].append(run_command(directory, label + "-start", current, deadline))
        index, _ = control._read(control._index(PORT))
        ready = control.ready(index["control_directory"])
        assert ready["runtime"]["contract"] == "local-runtime/v2"
        assert ready["contract"] == "local-api-control-ready/v2"
        assert ready["launcher"]["parent_pid"] == phase["commands"][0]["pid"]
        phase["ready"] = ready
        base.save(directory, label + "-ready.json", ready)
        with ExitStack() as stack:
            server = stack.enter_context(control.NativeProcess(ready["server"]["pid"]))
            launcher = stack.enter_context(control.NativeProcess(ready["launcher"]["pid"]))
            assert server.identity == ready["server"] and launcher.identity == ready["launcher"]
            assert server.exit_code() == launcher.exit_code() == 259
            _, launch, _ = control._launch(ready["control_directory"])
            probe = launch["probe_key"]
            capability = {"X-Laicai-Local-Probe": probe, "Origin": ORIGIN}
            phase["commands"].append(run_command(directory, label + "-reuse", current, deadline))
            assert control.ready(ready["control_directory"]) == ready

            def get(suffix, path, status, headers=None, *, label=label, phase=phase):
                value, cookie, record = request(
                    directory,
                    label + "-" + suffix,
                    path,
                    headers=headers,
                    require_no_store=not (label == "disabled" and path == "/api/v1/ready"),
                )
                phase["http"].append(record)
                assert record["status"] == status and cookie is None
                return value

            if label != "disabled":
                for name, path in (
                    ("runtime", "/api/v1/runtime"),
                    ("ready", "/api/v1/ready"),
                    ("business", "/api/v1/watchlist"),
                ):
                    get("anonymous-" + name, path, 401)
                assert get("probe-runtime", "/api/v1/runtime", 200, capability) == ready["runtime"]
                assert (
                    get("probe-ready", "/api/v1/ready", 200, capability)["database"]["status"]
                    == "ready"
                )
                get("probe-business", "/api/v1/watchlist", 401, capability)
                if label == "password":
                    dto, cookie, login = request(
                        directory, label + "-login", "/api/v1/auth/login", password=password
                    )
                    phase["http"].append(login)
                    assert login["status"] == 200 and dto["state"] == "authenticated" and cookie
                    old_cookie = cookie.split(";", 1)[0]
                    assert (
                        get("user-runtime", "/api/v1/runtime", 200, {"Cookie": old_cookie})
                        == ready["runtime"]
                    )
                    assert get(
                        "user-business", "/api/v1/watchlist", 200, {"Cookie": old_cookie}
                    ) == {"items": [], "total": 0}
                    old_probe, old_instance = probe, ready["runtime"]["api_instance_id"]
                    variants = {
                        "changed-verifier": {"LAICAI_AUTH_PASSWORD_HASH": rotated},
                        "changed-origin": {"LAICAI_AUTH_ORIGIN": "http://127.0.0.1:8056"},
                        "changed-mode": {"LAICAI_AUTH_ENABLED": "0"},
                        "changed-target": {
                            "LAICAI_DATABASE_URL": owned.settings.require_database_url() + "_other"
                        },
                    }
                    for variant, changes in variants.items():
                        candidate = current.copy()
                        candidate.update(changes)
                        phase["commands"].append(
                            run_command(
                                directory, label + "-" + variant, candidate, deadline, success=False
                            )
                        )
                        assert control.ready(ready["control_directory"]) == ready
                        assert server.exit_code() == launcher.exit_code() == 259
                else:
                    assert (
                        ready["runtime"]["api_instance_id"] != old_instance and probe != old_probe
                    )
                    get("old-session", "/api/v1/watchlist", 401, {"Cookie": old_cookie})
                    get(
                        "old-probe",
                        "/api/v1/runtime",
                        401,
                        {"X-Laicai-Local-Probe": old_probe, "Origin": ORIGIN},
                    )
            else:
                assert get("public-runtime", "/api/v1/runtime", 200) == ready["runtime"]
                assert get("public-ready", "/api/v1/ready", 200)["database"]["status"] == "ready"
                assert get("public-business", "/api/v1/watchlist", 200) == {"items": [], "total": 0}

            # An old owned instance remains stoppable after local configuration
            # becomes invalid; stop authority is its original private tickets.
            invalid = current.copy()
            invalid.update(
                LAICAI_AUTH_ENABLED="invalid",
                LAICAI_AUTH_ORIGIN="invalid",
                LAICAI_AUTH_PASSWORD_HASH="invalid",
                LAICAI_DATABASE_URL="invalid",
            )
            phase["commands"].append(
                run_command(directory, label + "-stop", invalid, deadline, stop=True)
            )
            assert server.wait(min(deadline, time.monotonic() + 10)) == 0
            assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
            assert not control._listeners(PORT) and not control._index(PORT).exists()
            phase["native_exit"] = {
                "server": server.identity,
                "launcher": launcher.identity,
                "server_exit_code": 0,
                "launcher_exit_code": 0,
            }
            phase["controls"] = base.stopped_files(directory, ready, port=PORT)
            phase["logs"] = base._logs(directory, label, port=PORT)
            phase["database_after"] = native_json(fingerprint(owned.engine))
            assert phase["database_after"] == baseline
            phase["finished_at"] = base.now()
            base.save(directory, label + ".phase.json", phase)
    assert base.identity(owned.engine) == owned.identity
    receipt["database_after"] = native_json(fingerprint(owned.engine))
    assert receipt["database_after"] == baseline


def revalidate(directory, *, receipt_name="receipt.json"):
    directory = Path(directory)
    record = base.read(directory / receipt_name)
    assert record["contract"] == CONTRACT and record["status"] == "passed"
    assert record["schema_revision"] == "0046_forward_simulation" and record["api_port"] == PORT
    assert record["worker"] is record["source_io"] is record["browser"] is False
    assert record["database_before"] == record["database_after"]
    assert [phase["name"] for phase in record["phases"]] == [
        "password",
        "password-restart",
        "disabled",
    ]
    begin, end = control.clock(record["started_at"]), control.clock(record["finished_at"])
    instances = set()
    policies, configurations, probe_keys = [], [], set()
    for phase in record["phases"]:
        assert base.read(directory / (phase["name"] + ".phase.json")) == phase
        ready = base.read(directory / (phase["name"] + "-ready.json"))
        assert ready == phase["ready"] and ready["runtime"]["contract"] == "local-runtime/v2"
        assert ready["runtime"]["api_instance_id"] not in instances
        instances.add(ready["runtime"]["api_instance_id"])
        assert phase["controls"] == base.stopped_files(directory, ready, port=PORT)
        _, launch, _ = control._launch(ready["control_directory"], indexed=False)
        assert launch["probe_key"] not in probe_keys
        probe_keys.add(launch["probe_key"])
        configurations.append(launch["access_configuration_fingerprint"])
        policies.append(ready["runtime"]["access_policy_fingerprint"])
        assert phase["database_after"] == record["database_before"]
        assert (
            phase["native_exit"]["server_exit_code"]
            == phase["native_exit"]["launcher_exit_code"]
            == 0
        )
        assert (
            phase["native_exit"]["server"] == ready["server"]
            and phase["native_exit"]["launcher"] == ready["launcher"]
        )
        command_names, expected_responses = matrices(phase["name"])
        assert [child["name"] for child in phase["commands"]] == command_names
        assert [response["label"] for response in phase["http"]] == list(expected_responses)
        for child in phase["commands"]:
            assert base.read(directory / (child["name"] + ".json")) == child
            assert child["exit_confirmed"] is True and type(child["exit_code"]) is int
            rejected = "-changed-" in child["name"]
            assert (child["exit_code"] == 0) is not rejected
            assert child["arguments"] == base.ps(
                "stop-backend.ps1" if child["name"].endswith("-stop") else "start-backend.ps1",
                port=PORT,
            )
            assert (
                begin
                <= control.clock(child["started_at"])
                <= control.clock(child["finished_at"])
                <= end
            )
            for stream in ("stdout", "stderr"):
                base.reopen(directory, child[stream])
        for response in phase["http"]:
            assert base.read(directory / (response["label"] + ".http.json")) == response
            assert not any(name.lower() == "set-cookie" for name, _ in response["headers"])
            assert (response["method"], response["path"], response["status"]) == expected_responses[
                response["label"]
            ]
            headers = {name.lower(): value for name, value in response["headers"]}
            assert headers["content-type"] == "application/json"
            if not (phase["name"] == "disabled" and response["path"] == "/api/v1/ready"):
                assert headers["cache-control"] == "no-store"
            if response["secret_body_omitted"]:
                assert (
                    response["method"] == "POST"
                    and response["status"] == 200
                    and response["body"] is None
                )
            else:
                assert response["method"] == "GET"
                raw = base.reopen(directory, response["body"])
                assert (
                    len(raw) == response["received_bytes"]
                    and base.sha(raw) == response["received_sha256"]
                )
                dto = control.decode(raw)
                if response["status"] == 401:
                    assert dto == {
                        "detail": {
                            "code": "ACCESS_AUTHENTICATION_REQUIRED",
                            "message": "访问验证未通过，请重新检查登录状态。",
                        }
                    }
                elif response["path"] == "/api/v1/runtime":
                    assert dto == ready["runtime"]
                elif response["path"] == "/api/v1/ready":
                    assert dto["database"]["status"] == "ready"
                else:
                    assert response["path"] == "/api/v1/watchlist" and dto == {
                        "items": [],
                        "total": 0,
                    }
            assert (
                begin
                <= control.clock(response["started_at"])
                <= control.clock(response["finished_at"])
                <= end
            )
        for stream in ("stdout", "stderr"):
            base.reopen(directory, phase["logs"][stream])
    assert len(instances) == 3
    assert policies[0] == policies[1] != policies[2]
    assert configurations[0] == configurations[1] != configurations[2]
    return record["identity"].copy()
