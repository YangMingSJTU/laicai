"""One finite owned-TEST normal-API/Worker acceptance; import performs no IO.

The initial source publication is historical synthetic setup. Business creation,
enable, later formal publication, registered analysis, submission, EOD receipt,
confirmation and restart use actual clocks and the unchanged production mains.
There is no real-source, nonempty-action, valuation, comparison or multi-day claim.
"""

import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from forward_v8_natural_fixture import (
    LIMITATIONS,
    approve_empty_actions,
    approve_inputs,
    empty_actions_payload,
    initial_batch,
    opening_evidence,
    packet_payload,
    publish_initial,
    publish_release,
    publish_stage2,
    scenario,
    source_inputs,
    stage2_batch,
)
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from laicai.execution import accounts, evidence, replay
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.local_control import NativeProcess, _listeners
from laicai.platform.models import PlatformMetadata
from laicai.platform.runtime_identity import source_fingerprint
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    metadata_key,
)
from laicai.research.strategies.observation_models import StrategyObservation

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / "backend/.venv/Scripts/python.exe"
ORIGIN = "http://127.0.0.1:28058"
EXPECTED = {
    "strategy": {"cash": "14514.6", "fees": "85.4", "quantity": "700", "cost": "85485.4"},
    "benchmark": {"cash": "2302.4", "fees": "97.6", "quantity": "800", "cost": "97697.6"},
}


def exercise(*, directory, state, command, child_env, writer, deadline, setup_only=False):
    assert directory.parent == (ROOT / ".local").resolve()
    token = directory.name.removeprefix("test-forward-v8-natural-")
    assert len(token) == 32 and state["database"] == "laicai_test_forward_v8_natural_" + token
    assert not _listeners(28058)
    engine = create_database_engine(
        Settings(database_url=SecretStr(child_env["LAICAI_DATABASE_URL"]))
    )
    children, observations = [], []
    primary = None
    harness_paths = (
        Path(__file__),
        ROOT / "backend/tests/forward_v8_natural_child.py",
        ROOT / "backend/tests/forward_v8_natural_fixture.py",
        ROOT / "backend/tests/resume_fixtures.py",
        ROOT / "artifacts/run-forward-v8-natural-20261025.py",
        ROOT / "backend/migrations/versions/0046_forward_simulation.py",
        ROOT / "backend/migrations/forward_simulation_source_contexts.py",
        ROOT / "backend/migrations/forward_simulation_pair_triggers.py",
        *sorted((ROOT / "artifacts/simulation-v8-dist").rglob("*.*")),
    )

    def harness_seal():
        return {
            path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in harness_paths
        }

    original_harness = harness_seal()
    archived = directory / "harness-sources"
    archived.mkdir()
    for relative, digest in original_harness.items():
        raw = (ROOT / relative).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest
        with (archived / relative.replace("/", "__")).open("xb") as stream:
            stream.write(raw)
    plan = scenario(datetime.now(UTC), token)
    state["natural"] = {
        "status": "running",
        "anchor": plan.anchor.isoformat(),
        "decision_close": plan.decision_close.isoformat(),
        "stage2_not_before": plan.stage2_not_before.isoformat(),
        "window": replay.encode(plan.window),
        "next_open": plan.next_open.isoformat(),
        "next_close": plan.next_close.isoformat(),
        "instrument_id": plan.instrument_id,
        "limitations": list(LIMITATIONS),
        "normal_powershell_start": False,
        "registered_test_mode_selector": "fixture",
        "harness_manifest": original_harness,
    }
    identity = {
        "database": state["database"],
        "oid": state["database_identity"][0],
        "owner": "laicai",
        "owner_oid": state["database_identity"][1],
        "marker": state["marker"],
        "system_identifier": state["system_identifier"],
    }
    child_env = child_env.copy()
    child_env.update(
        LAICAI_FORWARD_V8_NATURAL_TEST="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_STATIC_DIR=str(ROOT / "artifacts/simulation-v8-dist"),
    )
    fingerprint = source_fingerprint()

    def save_stage(name, payload):
        assert harness_seal() == original_harness
        value = {"stage": name, "recorded_at": datetime.now(UTC).isoformat(), **payload}
        path = directory / ("natural-" + name + ".json")
        writer(path, value)
        raw = path.read_bytes()
        assert json.loads(raw) == value
        state["natural"].setdefault("stage_records", []).append(
            {"file": path.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        )

    def child_json(label):
        raw = (directory / (label + ".stdout.bin")).read_bytes()
        assert 0 < len(raw) <= 256 * 1024
        return json.loads(raw)

    def packet(phase, batch, snapshot_id):
        approved = approve_inputs(source_inputs(plan, batch, snapshot_id, datetime.now(UTC)))
        empty = approve_empty_actions(approved)
        source_name, empty_name = phase + "-source.json", phase + "-empty-actions.json"
        writer(directory / source_name, packet_payload(approved))
        writer(directory / empty_name, empty_actions_payload(empty))
        value = {
            "contract": "forward-v8-natural-child-input/v1",
            "directory": str(directory),
            "identity": identity,
            "instrument_id": plan.instrument_id,
            "source_fingerprint": fingerprint,
            "packet": source_name,
            "packet_sha256": hashlib.sha256((directory / source_name).read_bytes()).hexdigest(),
            "empty_actions": empty_name,
            "empty_actions_sha256": hashlib.sha256(
                (directory / empty_name).read_bytes()
            ).hexdigest(),
        }
        path = directory / (phase + "-child-input.json")
        writer(path, value)
        return path

    def start(kind, label, input_path):
        assert harness_seal() == original_harness
        control_module = "laicai.local_control" if kind == "api" else "laicai.worker_control"
        prepare = [PYTHON, "-m", control_module, "prepare"]
        prepare += ["--host", "127.0.0.1", "--port", "28058"] if kind == "api" else ["--full"]
        command(label + "-prepare", prepare, env=child_env, timeout=10)
        ticket = child_json(label + "-prepare")
        control_directory = ticket["control_directory"]
        args = [
            PYTHON,
            ROOT / "backend/tests/forward_v8_natural_child.py",
            kind,
            "--input",
            input_path,
        ]
        if kind == "api":
            args += ["--host", "127.0.0.1", "--port", "28058"]
        args += ["--control-directory", control_directory]
        child, native = command(label, args, env=child_env, persistent=True)
        item = {
            "kind": kind,
            "label": label,
            "child": child,
            "native": native,
            "control": control_directory,
            "running": True,
        }
        children.append(item)
        ready_at = time.monotonic() + 30
        # Wait for this original ticket, never discover/adopt a port occupant.
        while not (Path(control_directory) / "ready.json").exists():
            assert child.poll() is None and time.monotonic() < ready_at
            time.sleep(0.1)
        command(
            label + "-ready",
            [PYTHON, "-m", control_module, "ready", "--control-directory", control_directory],
            env=child_env,
            timeout=10,
        )
        ready = child_json(label + "-ready")
        extra = NativeProcess(ready["server" if kind == "api" else "worker"]["pid"])
        item["extra"] = extra
        assert ready["launcher"] == native.identity
        assert extra.identity == ready["server" if kind == "api" else "worker"]
        if kind == "api":
            assert _listeners(28058) == {extra.identity["pid"]}
            assert ready["runtime"]["source_fingerprint"] == fingerprint
        else:
            assert ready["identity"]["research_only"] is False
            assert ready["consumer"]["queues"] == ["platform", "research", "simulation"]
            assert ready["consumer"]["concurrency"] == 1 and ready["consumer"]["wait"] is True
        item["ready"] = ready
        return item

    def stop(item):
        if not item["running"]:
            return
        module = "laicai.local_control" if item["kind"] == "api" else "laicai.worker_control"
        command(
            item["label"] + "-stop",
            [
                PYTHON,
                "-m",
                module,
                "stop",
                "--control-directory",
                item["control"],
                "--timeout-seconds",
                "30",
            ],
            env=child_env,
            timeout=33,
        )
        result = child_json(item["label"] + "-stop")
        assert result["contract"] == (
            "local-api-control-stopped/v2"
            if item["kind"] == "api"
            else "local-worker-control-stopped/v1"
        )
        code = item["child"].wait(timeout=5)
        native_code = item["native"].wait(time.monotonic() + 3)
        owned_native_code = item["extra"].wait(time.monotonic() + 3)
        assert code == native_code == owned_native_code == 0
        state["processes"][item["label"]].update(
            exit_code=code,
            native_exit_code=native_code,
            owned_native_identity=item["extra"].identity,
            owned_native_exit_code=owned_native_code,
            cooperative_stop=result,
        )
        if item["kind"] == "worker":
            keys = (PROFILE_KEY, *(metadata_key(key) for key in COVERAGE))
            with Session(engine) as session:
                rows = dict(
                    session.execute(
                        select(PlatformMetadata.key, PlatformMetadata.value).where(
                            PlatformMetadata.key.in_(keys)
                        )
                    ).all()
                )
            assert set(rows) == set(keys)
            profile = decode_profile(rows[PROFILE_KEY])
            assert profile.run_id == item["ready"]["identity"]["worker_instance_id"].replace(
                "-", ""
            )
            assert profile.mode == "full" and profile.fixture_database is True
            for component in COVERAGE:
                record = decode_record(rows[metadata_key(component)])
                assert (record.run_id, record.cycle) == (profile.run_id, profile.cycle)
                assert record.phase in {"returned", "disabled", "skipped", "dispatch_errors"}
            state["processes"][item["label"]]["original_scan_metadata"] = rows
        for kind in ("stdout", "stderr"):
            log = directory / (item["label"] + "." + kind + ".bin")
            raw = log.read_bytes()
            state["processes"][item["label"]][kind] = {
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        item["running"] = False
        item["extra"].close()
        item["native"].close()
        if item["kind"] == "api":
            assert not _listeners(28058)

    def http(method, path, body=None, status=200):
        assert path.startswith("/api/v1/") and time.monotonic() < deadline
        label = "http-" + str(len(observations) + 1).zfill(3)
        supplied = (
            None
            if body is None
            else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        request = urllib.request.Request(
            ORIGIN + path,
            supplied,
            {"Content-Type": "application/json", "Origin": ORIGIN, "Accept": "application/json"},
            method=method,
        )
        started = datetime.now(UTC)
        try:
            response = urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read(1024 * 1024 + 1)
            received_status, headers = (
                response.status,
                [list(item) for item in response.headers.items()],
            )
        assert len(raw) <= 1024 * 1024
        with (directory / (label + ".body.bin")).open("xb") as stream:
            stream.write(raw)
        record = {
            "method": method,
            "path": path,
            "started_at": started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "status": received_status,
            "headers": headers,
            "body_file": label + ".body.bin",
            "body_bytes": len(raw),
            "body_sha256": hashlib.sha256(raw).hexdigest(),
        }
        observations.append(record)
        writer(directory / (label + ".json"), record)
        assert received_status == status
        normalized_headers = {key.lower(): value for key, value in headers}
        assert normalized_headers["cache-control"] == "no-store"
        return json.loads(raw)

    def snapshot():
        with Session(engine) as session:
            values = {}
            for role in ("strategy", "benchmark"):
                row = session.get(SimulationAccount, state["natural"][role + "_account_id"])
                value = accounts.read_account(session, row.id, test_scope=True)
                facts = list(
                    session.scalars(
                        select(SimulationFact)
                        .where(SimulationFact.account_id == row.id)
                        .order_by(SimulationFact.sequence)
                    )
                )
                values[role] = {
                    "summary": value,
                    "facts": [accounts.fact_dict(fact) for fact in facts],
                }
            return replay.encode(values)

    def wait_until(target, label):
        save_stage(label, {"waiting_until": target.isoformat()})
        while datetime.now(UTC) < target:
            assert time.monotonic() < deadline and source_fingerprint() == fingerprint
            assert harness_seal() == original_harness
            assert all(item["child"].poll() is None for item in children if item["running"])
            time.sleep(min(5, max(0.01, (target - datetime.now(UTC)).total_seconds())))

    try:
        with Session(engine) as session, session.begin():
            initial = publish_initial(session, plan)
            released = publish_release(session, plan)
        state["natural"]["release_id"] = released["id"]
        first_input = packet("phase1", initial_batch(plan), initial.snapshot_id)
        api1 = start("api", "api-phase1", first_input)
        creation = {
            "scope": "fixture",
            "release_id": released["id"],
            "name": "原时钟窗口隔离验收",
            "initial_cash": "100000.00",
            "execution_profile_id": "daily-next-open-eod/v1",
        }
        checked = http("POST", "/api/v1/simulations/creation-check", creation)
        assert checked["creation_allowed"] is True
        create_key = "natural-create-" + token
        created = http(
            "POST",
            "/api/v1/simulations",
            {
                **creation,
                "check_id": checked["check_id"],
                "confirmed": True,
                "idempotency_key": create_key,
            },
            status=201,
        )
        assert created["state"] == "created" and created["revision"] == 0
        for role, key in (("strategy", "id"), ("benchmark", "benchmark_account_id")):
            state["natural"][role + "_account_id"] = created[key]
        before = snapshot()
        assert all(
            value["summary"]["orders"] == [] and value["facts"] == [] for value in before.values()
        )
        save_stage("created", {"result": created, "financial": before})
        instance = http("GET", "/api/v1/strategies/instances/" + released["id"])
        http(
            "PUT",
            "/api/v1/strategies/instances/" + released["id"],
            {
                "expected_revision": instance["revision"],
                "idempotency_key": "natural-observe-" + token,
                "desired_state": "running",
            },
        )
        account_path = "/api/v1/simulations/accounts/" + created["id"]
        resume = http("GET", account_path + "/resume-check?scope=fixture")
        assert resume["resume_allowed"] is True
        enabled = http(
            "POST",
            account_path + "/resume?scope=fixture",
            {
                "expected_revision": 0,
                "check_id": resume["check_id"],
                "idempotency_key": "natural-enable-" + token,
                "confirmed": True,
            },
        )
        assert enabled["desired_state"] == "running"
        activated = snapshot()
        assert activated["strategy"]["summary"]["orders"] == []
        assert len(activated["benchmark"]["summary"]["orders"]) == 1
        assert datetime.now(UTC) < plan.decision_close
        save_stage("enabled", {"financial": activated})
        worker1 = start("worker", "worker-phase1", first_input)
        if setup_only:
            wait_until(datetime.now(UTC) + timedelta(seconds=65), "setup-original-scan")
            stop(worker1)
            stop(api1)
            state["natural"].update(
                status="setup_verified",
                http=observations,
                source_fingerprint=fingerprint,
                no_natural_submission_or_confirmation_claim=True,
            )
            return
        wait_until(plan.stage2_not_before, "waiting-original-thirty-minutes")
        stop(worker1)
        stop(api1)
        actual_publication = datetime.now(UTC)
        with Session(engine) as session, session.begin():
            second = publish_stage2(session, plan, actual_publication)
        second_input = packet("phase2", stage2_batch(plan, actual_publication), second.snapshot_id)
        api2 = start("api", "api-phase2", second_input)
        worker2 = start("worker", "worker-phase2", second_input)
        # Only the normal Worker creates registered analysis and the strategy order.
        while True:
            current = snapshot()
            if len(current["strategy"]["summary"]["orders"]) == 1:
                break
            assert datetime.now(UTC) < plan.window["window_end"] and time.monotonic() < deadline
            assert worker2["child"].poll() is None
            time.sleep(5)
        with Session(engine) as session:
            registered = list(
                session.scalars(
                    select(StrategyObservation).where(
                        StrategyObservation.release_id == released["id"]
                    )
                )
            )
            assert any(
                row.snapshot_id == second.snapshot_id and row.data_mode == "fixture"
                for row in registered
            )
        for role in EXPECTED:
            order = current[role]["summary"]["orders"][0]
            assert order["status"] == "accepted"
            assert order["quantity"] == EXPECTED[role]["quantity"]
            assert replay._timestamp(order["opens_at"]) == plan.next_open
            assert replay._timestamp(order["confirmation_due_at"]) == plan.next_close
        save_stage(
            "normal-worker-submitted", {"financial": current, "registered_count": len(registered)}
        )
        # Keep the first-receipt case separate from a missing-evidence retry.
        # Normal Worker stop/start changes no due time or retry policy.
        stop(worker2)
        wait_until(plan.next_close, "waiting-original-eod")
        with Session(engine) as session, session.begin():
            registered_receipt = evidence.register_evidence(
                session, opening_evidence(plan, datetime.now(UTC)), test_scope=True
            )
            receipt = {
                "id": registered_receipt.id,
                "source_id": registered_receipt.source_id,
                "recorded_at": replay.encode(registered_receipt.recorded_at),
                "input_hash": registered_receipt.input_hash,
            }
        save_stage("opening-receipt-registered", {"receipt": receipt})
        confirmation_worker = start("worker", "worker-confirmation", second_input)
        confirmation_deadline = time.monotonic() + 150
        while True:
            current = snapshot()
            if all(
                value["summary"]["orders"][0]["status"] == "filled" for value in current.values()
            ):
                break
            assert time.monotonic() < min(deadline, confirmation_deadline)
            assert confirmation_worker["child"].poll() is None
            time.sleep(5)
        for role, expected in EXPECTED.items():
            summary = current[role]["summary"]
            assert summary["cash"] == expected["cash"] and summary["fees"] == expected["fees"]
            assert summary["positions"] == [
                {
                    "instrument_id": plan.instrument_id,
                    "quantity": expected["quantity"],
                    "cost": expected["cost"],
                }
            ]
            assert summary["frozen_cash"] == "0" and len(summary["orders"]) == 1
        save_stage("confirmed", {"financial": current})
        stop(confirmation_worker)
        immutable = snapshot()
        worker3 = start("worker", "worker-restart", second_input)
        wait_until(
            datetime.now(UTC) + timedelta(seconds=65),
            "waiting-restart-original-scan",
        )
        stop(worker3)
        assert snapshot() == immutable
        state["natural"]["http"] = observations
        save_stage("restart-verified", {"financial": immutable})
        http(
            "GET",
            "/api/v1/simulations/creation-commands/"
            + create_key
            + "?"
            + urlencode({"scope": "fixture", "release_id": released["id"]}),
        )
        account_path = "/api/v1/simulations/accounts/" + state["natural"]["strategy_account_id"]
        public_strategy = http("GET", account_path + "?scope=fixture")
        public_benchmark = http("GET", account_path + "/benchmark?scope=fixture")["pair"]["account"]
        for role, public in (("strategy", public_strategy), ("benchmark", public_benchmark)):
            original = immutable[role]["summary"]
            for field in ("id", "revision", "state_hash", "cash", "fees", "positions"):
                assert public[field] == original[field]
            assert len(public["orders"]) == 1
            assert public["orders"][0]["id"] == original["orders"][0]["id"]
            assert public["orders"][0]["status"] == "filled"
            assert public["orders"][0]["filled_quantity"] == EXPECTED[role]["quantity"]
        assert snapshot() == immutable
        save_stage("normal-http-confirmed-originals", {"financial_unchanged": True})
        stop(api2)
        assert source_fingerprint() == fingerprint
        state["natural"].update(status="passed", source_fingerprint=fingerprint, expected=EXPECTED)
    except BaseException as error:
        primary = error
        locations, trace = [], error.__traceback__
        while trace is not None:
            path = Path(trace.tb_frame.f_code.co_filename).resolve()
            if path.is_relative_to(ROOT):
                locations.append(
                    {"file": path.relative_to(ROOT).as_posix(), "line": trace.tb_lineno}
                )
            trace = trace.tb_next
        state["natural"]["primary_failure"] = {"type": type(error).__name__, "locations": locations}
        raise
    finally:
        failures = []
        for child in reversed(children):
            if child["running"]:
                try:
                    stop(child)
                except BaseException as error:
                    failures.append(error)
        try:
            engine.dispose()
        except BaseException as error:
            failures.append(error)
        state["natural"]["http"] = observations
        if failures:
            state["natural"]["cleanup_unconfirmed"] = [type(error).__name__ for error in failures]
            raise BaseExceptionGroup(
                "FORWARD_V8_NATURAL_CHILD_CLEANUP_UNCONFIRMED",
                ([primary] if primary is not None else []) + failures,
            ) from None


def audit_saved(directory, state):
    """Reopen stopped originals before the parent considers deleting its TEST DB."""
    natural = state["natural"]
    assert natural["status"] in {"passed", "setup_verified"}
    assert "primary_failure" not in natural and "cleanup_unconfirmed" not in natural
    for relative, digest in natural["harness_manifest"].items():
        path = (ROOT / relative).resolve(strict=True)
        assert path.is_relative_to(ROOT)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
        archived = directory / "harness-sources" / relative.replace("/", "__")
        assert hashlib.sha256(archived.read_bytes()).hexdigest() == digest
    for record in [*natural["stage_records"], *natural["http"]]:
        filename = record.get("file", record.get("body_file"))
        path = (directory / filename).resolve(strict=True)
        assert path.parent == directory and path.stat().st_nlink == 1 and not path.is_symlink()
        raw = path.read_bytes()
        assert len(raw) == record.get("bytes", record.get("body_bytes"))
        assert hashlib.sha256(raw).hexdigest() == record.get("sha256", record.get("body_sha256"))
    for label, process in state["processes"].items():
        if label == "postgres":
            continue
        assert process["exit_code"] == process["native_exit_code"] == 0
        if label.startswith(("api-phase", "worker-")) and not label.endswith(
            ("-prepare", "-ready", "-stop")
        ):
            assert process["owned_native_exit_code"] == 0
        for kind in ("stdout", "stderr"):
            raw = (directory / (label + "." + kind + ".bin")).read_bytes()
            assert len(raw) == process[kind]["bytes"]
            assert hashlib.sha256(raw).hexdigest() == process[kind]["sha256"]
    assert natural["http"] and natural["stage_records"]
    return {
        "http_bodies": len(natural["http"]),
        "http_bytes": sum(record["body_bytes"] for record in natural["http"]),
        "original_stages": len(natural["stage_records"]),
        "processes_before_pg_stop": len(state["processes"]),
        "harness_manifest": natural["harness_manifest"],
    }
