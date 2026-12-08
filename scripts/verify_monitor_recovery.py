"""Opt-in recovery acceptance of ONE unused, explicitly prepared TEST store.

No bootstrap, Task, external source request, direct SQL write, fake quote, Kill, profile
replacement or cleanup deletion. Faults use the product's TEST-only os._exit.
Cold success is NOT fresh-market, nonempty-rule, reboot or multi-day evidence.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

REPO = Path(__file__).absolute().parents[1]
TABLES = (
    "intraday_quotes",
    "intraday_rules",
    "intraday_events",
    "intraday_commands",
    "intraday_runtime",
)
ROLES = ("host", "host_launcher", "postgres", "relay_server", "relay_launcher")
_RETAINED = []


class Rejected(ValueError):
    def __init__(self, code="RECOVERY_ACCEPTANCE_UNCONFIRMED"):
        super().__init__(code)
        self.code = code


def require(value, code="RECOVERY_ACCEPTANCE_UNCONFIRMED"):
    if not value:
        raise Rejected(code)


def now():
    return datetime.now(UTC).isoformat()


def raw(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def write(path, value):
    content = value if type(value) is bytes else raw(value)
    with path.open("xb") as stream:
        stream.write(content)
    return sha(content)


def helpers():
    path = REPO / "scripts/verify_tencent_monitor_live.py"
    spec = importlib.util.spec_from_file_location("recovery_live_read_helpers", path)
    require(spec is not None and spec.loader is not None)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row_map(rows, key):
    require(type(rows) is list)
    result = {}
    for row in rows:
        require(type(row) is dict and type(row.get(key)) is str and row[key] not in result)
        result[row[key]] = row
    return result


def unchanged_history(before, after, *, cleared=True):
    """Full original immutable rows; rule baselines alone may be reset."""
    require(set(before) == set(after) == set(TABLES))
    for table in ("intraday_quotes", "intraday_events", "intraday_commands"):
        key = "request_id" if table == "intraday_commands" else "id"
        original, current = row_map(before[table], key), row_map(after[table], key)
        require(set(original) <= set(current), "RECOVERY_HISTORY_MISMATCH")
        require(
            all(raw(row) == raw(current[key]) for key, row in original.items()),
            "RECOVERY_HISTORY_MISMATCH",
        )
    original, current = (
        row_map(before["intraday_rules"], "id"),
        row_map(after["intraday_rules"], "id"),
    )
    require(set(original) == set(current), "RECOVERY_RULE_MISMATCH")
    for key, row in original.items():
        a = {name: value for name, value in row.items() if name != "last_quote_id"}
        b = {name: value for name, value in current[key].items() if name != "last_quote_id"}
        require(raw(a) == raw(b), "RECOVERY_RULE_MISMATCH")
        if cleared:
            require(current[key]["last_quote_id"] is None, "RECOVERY_BASELINE_NOT_CLEARED")
    return {
        "immutable_prefix_preserved": True,
        "rules_preserved": len(original),
        "commands_preserved": len(before["intraday_commands"]),
        "baselines_cleared": cleared,
    }


def database_delta(before, after):
    require(set(before) == set(after) == {"tables", "sequences"})
    require(set(before["tables"]) == set(after["tables"]) and len(after["tables"]) == 79)
    require(len(after["sequences"]) == 15 and before["sequences"] == after["sequences"])
    changed = sorted(
        name for name in before["tables"] if before["tables"][name] != after["tables"][name]
    )
    require(set(changed) <= set(TABLES), "RECOVERY_UNRELATED_DATABASE_CHANGE")
    return {
        "changed_tables": changed,
        "other_74_tables_unchanged": True,
        "sequences_unchanged": True,
    }


def cadence_prefix(content, binding, head):
    """Read a complete immutable operational prefix; never create a summary."""
    from laicai.platform import local_control as control

    require(type(content) is bytes and 0 < len(content) <= 128 * 1024 and content.endswith(b"\n"))
    require(
        type(binding) is dict
        and set(binding) == {"contract", "profile_root", "provider", "symbols", "source_key"}
    )
    require(binding["contract"] == "monitor-source-cadence-binding/v1")
    require(
        binding["source_key"] == sha(raw({k: v for k, v in binding.items() if k != "source_key"}))
    )
    require(
        set(head)
        == {"contract", "source_key", "sequence", "record_sha256", "journal_bytes", "tail_offset"}
    )
    require(
        head["contract"] == "monitor-source-cadence-head/v1"
        and head["source_key"] == binding["source_key"]
    )
    require(
        all(
            type(head[key]) is int and head[key] >= 0
            for key in ("sequence", "journal_bytes", "tail_offset")
        )
    )
    previous, offset, tail_offset, records = None, 0, 0, []
    common = {
        "contract",
        "source_key",
        "sequence",
        "previous_sha256",
        "kind",
        "epoch",
        "recorded_at",
        "monotonic_ns",
    }
    extra = {
        "activation": {"not_before"},
        "attempt": {"attempt_id", "not_before"},
        "restriction": {"attempt_id", "restriction", "http_status", "not_before"},
        "halt": {"reason"},
    }
    for index, line in enumerate(content.splitlines(keepends=True)):
        require(line.endswith(b"\n") and len(line) <= 2049)
        value = control.decode(line[:-1])
        require(type(value) is dict and value.get("kind") in extra)
        require(set(value) == common | extra[value["kind"]])
        require(
            value["contract"] == "monitor-source-cadence-record/v1"
            and value["source_key"] == binding["source_key"]
        )
        require(
            type(value["sequence"]) is int
            and value["sequence"] == index
            and value["previous_sha256"] == previous
        )
        tail_offset, offset = offset, offset + len(line)
        previous = sha(line[:-1])
        records.append(value)
    require(type(head["sequence"]) is int and head["sequence"] == len(records) - 1)
    require(
        head["journal_bytes"] == len(content)
        and head["tail_offset"] == tail_offset
        and head["record_sha256"] == previous
    )
    return {
        "journal_sha256": sha(content),
        "records": records,
        "attempts": sum(item["kind"] == "attempt" for item in records),
    }


def supervisor_signature(ticket):
    return {
        "root": str(ticket[0]),
        "directory": str(ticket[1]),
        "active_sha256": ticket[2],
        "launch_sha256": ticket[4],
        "launch_canonical_sha256": sha(raw(ticket[3])),
    }


def child_signature(ticket):
    return {
        "run_id": ticket[1].name,
        "active_sha256": ticket[2],
        "launch_sha256": ticket[4],
        "ready_sha256": ticket[6],
    }


def original_parent(launch, child_pid, runner_pid):
    parent = launch["launcher"] if launch["launcher"] is not None else launch["host"]
    require(
        parent["pid"] == child_pid and parent["parent_pid"] == runner_pid,
        "RECOVERY_ORIGINAL_PARENT_MISMATCH",
    )
    if launch["launcher"] is not None:
        require(launch["host"]["parent_pid"] == child_pid)
    return parent


def startup_runtime(value, expected, launch_created_at):
    from laicai.platform import local_control as control
    from laicai.platform.runtime_identity import RuntimeIdentity

    control.closed(value, set(RuntimeIdentity.model_fields))
    model = RuntimeIdentity.model_validate(value)
    require(str(UUID(model.api_instance_id)) == model.api_instance_id)
    for key in (
        "schema_revision",
        "source_fingerprint",
        "database_target_fingerprint",
        "access_policy_fingerprint",
    ):
        require(getattr(model, key) == getattr(expected, key), "RECOVERY_RUNTIME_IDENTITY_MISMATCH")
    require(
        control.clock(launch_created_at)
        <= control.clock(value["started_at"])
        <= control.clock(now())
    )
    return model.model_dump(mode="json")


def roles(ticket):
    launch, ready = ticket[3], ticket[5]
    return dict(
        zip(
            ROLES,
            (
                launch["host"],
                launch["launcher"],
                ready["postgres"],
                ready["relay"]["server"],
                ready["relay"]["launcher"],
            ),
            strict=True,
        )
    )


class Owner:
    def __init__(self, child, primary):
        self.child, self.primary = child, primary
        self.sup = self.ticket = self.generation = None
        self.natives = {primary.identity["pid"]: primary}
        self.current = {}
        self.exited_confirmed = False
        self.closed = False


def predecessor_pending(observed, owner, known):
    """A new original child may briefly observe ONLY its proven dead predecessor."""
    for prior in known:
        if prior is owner or prior.sup is None:
            continue
        if supervisor_signature(observed) == supervisor_signature(prior.sup):
            require(
                prior.exited_confirmed is True
                and type(prior.child.poll()) is int
                and prior.child.poll() != 259,
                "RECOVERY_PREDECESSOR_NOT_CONFIRMED_DEAD",
            )
            return True
    return False


class Acceptance:
    def __init__(self, binding, output, live, *, wait_source_seconds):
        from laicai.market import monitor_runtime as profile
        from laicai.market import monitor_runtime_host as host
        from laicai.market import monitor_supervisor as supervisor
        from laicai.platform import local_control as control
        from laicai.platform.config import Settings

        self.binding, self.root, self.output = binding, binding.root, output
        self.live, self.host, self.profile, self.supervisor, self.control = (
            live,
            host,
            profile,
            supervisor,
            control,
        )
        self.settings = Settings
        self.raw_url = profile.load_secret(binding.root, binding.bootstrap)
        self.http = live.HTTP(output)
        self.snapshot = live.load_database_snapshot()
        self.wait_source_seconds = wait_source_seconds
        self.owners, self.pending_launches, self.baseline, self.reference = [], [], None, None
        self.proof = {
            "contract": "monitor-recovery-acceptance/v1",
            "status": "unconfirmed",
            "root": str(self.root),
            "deployment_id": binding.deployment_id,
            "deployment_sha256": binding.deployment_seal,
            "started_at": now(),
            "wait_source_seconds": wait_source_seconds,
            "source_success_claimed": False,
            "rule_coverage": "not_covered",
            "stages": [],
            "faults": [],
            "stops": [],
            "production_modified": False,
            "tasks_modified": False,
            "database_retained": True,
            "quotes_or_clocks_injected": False,
            "source_requested_directly": False,
            "limitations": [
                "No OS reboot, Task retry or multi-day acceptance",
                "Cold run does not prove fresh-market or nonempty-rule recovery",
            ],
        }

    def emit(self, phase, **values):
        print(json.dumps({"phase": phase, "output": str(self.output), **values}), flush=True)

    def hold(self, owner, identity):
        if identity is None:
            return None
        pid = identity["pid"]
        if pid not in owner.natives:
            owner.natives[pid] = self.control.NativeProcess(pid)
        native = owner.natives[pid]
        require(native.identity == identity)
        return native

    def current_owned(self, owner):
        require(owner.child.poll() is None)
        sup = self.supervisor.read_supervision(self.root)
        require(supervisor_signature(sup) == supervisor_signature(owner.sup))
        ticket = self.host.read_run(self.root)
        require(child_signature(ticket) == child_signature(owner.ticket))
        require(
            ticket[3]["supervision_id"] == sup[1].name
            and ticket[3]["generation_id"] == owner.generation.name
        )
        for identity in owner.current.values():
            if identity is not None:
                native = owner.natives[identity["pid"]]
                require(
                    native.identity == identity and native.exit_code() == 259,
                    "RECOVERY_ORIGINAL_NATIVE_MISMATCH",
                )
        ports = ticket[3]["ports"]
        owners = [ticket[3]["host"]["pid"]] * 2 + [
            ticket[5]["postgres"]["pid"],
            ticket[5]["relay"]["server"]["pid"],
        ]
        require(
            all(
                self.control._listeners(port) == {pid}
                for port, pid in zip(ports, owners, strict=True)
            )
        )
        return ticket

    def start(self, label):
        argv = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "laicai.market.monitor_supervisor",
            "run",
            "--root",
            str(self.root),
            "--deployment",
            self.binding.deployment_id,
        ]
        write(
            self.output / f"{label}-launch-intent.json",
            {"argv": argv, "created_at": now(), "original_parent_pid": os.getpid()},
        )
        with (self.output / f"{label}.log").open("xb") as log:
            child = subprocess.Popen(
                argv,
                cwd=REPO,
                env=self.host.child_environment(),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self.pending_launches.append(child)
        write(
            self.output / f"{label}-created-process.json", {"pid": child.pid, "recorded_at": now()}
        )
        owner = Owner(child, self.control.NativeProcess(child.pid))
        require(owner.primary.identity["parent_pid"] == os.getpid())
        self.owners.append(owner)
        self.pending_launches.remove(child)
        write(self.output / f"{label}-original-parent.json", owner.primary.identity)
        return self.await_generation(owner)

    def await_generation(self, owner, previous=None):
        deadline = time.monotonic() + 45
        while True:
            require(
                owner.child.poll() is None and time.monotonic() < deadline,
                "RECOVERY_READY_UNCONFIRMED",
            )
            try:
                sup = self.supervisor.read_supervision(self.root)
                if predecessor_pending(sup, owner, self.owners):
                    raise self.control.NotReady()
                original_parent(sup[3], owner.child.pid, os.getpid())
                require(sup[5].deployment_seal == self.binding.deployment_seal)
                if owner.sup is not None:
                    require(supervisor_signature(sup) == supervisor_signature(owner.sup))
                current, _ = self.control._read(sup[1] / "generation-current.json")
                self.control.closed(current, {"generation_id"})
                require(self.control.ID.fullmatch(current["generation_id"]))
                if current["generation_id"] == previous:
                    raise self.control.NotReady()
                generation = sup[1] / "generations" / current["generation_id"]
                saved, _ = self.control._read(generation / "ready.json")
                ticket = self.host.read_run(self.root)
                require(
                    ticket[3]["contract"] == self.host.LAUNCH_V3
                    and ticket[3]["deployment_sha256"] == self.binding.deployment_seal
                )
                require(
                    ticket[3]["supervision_id"] == sup[1].name
                    and ticket[3]["generation_id"] == generation.name
                )
                require(saved["ticket"] == child_signature(ticket))
                launch, _ = self.control._read(generation / "launch.json")
                require(
                    launch["job_atomic"] is True and launch["launcher"] == ticket[3]["launcher"]
                )
                require(launch["launcher"]["parent_pid"] == sup[3]["host"]["pid"])
                owner.current = {
                    "supervisor": sup[3]["host"],
                    "supervisor_launcher": sup[3]["launcher"],
                    **roles(ticket),
                }
                for identity in owner.current.values():
                    self.hold(owner, identity)
                owner.sup, owner.ticket, owner.generation = sup, ticket, generation
                self.current_owned(owner)
                return owner
            except self.control.NotReady:
                time.sleep(0.2)

    def ledger(self):
        import psycopg

        with psycopg.connect(
            self.settings(database_url=self.raw_url).psycopg_conninfo()
        ) as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            connection.execute("SET LOCAL TIME ZONE 'UTC'")
            return {
                table: [
                    json.loads(row[0])
                    for row in connection.execute(
                        "SELECT row_to_json(t)::text FROM public." + table + " t"
                    ).fetchall()
                ]
                for table in TABLES
            }

    def summary(self, owner):
        directory = owner.ticket[1] / "relay"
        cadence = self.root / "source-cadence"
        source_binding, binding_sha = self.control._read(cadence / "binding.json")
        require(
            source_binding["profile_root"] == str(self.root)
            and source_binding["provider"] == self.binding.effective_document["relay"]["provider"]
        )
        head, head_sha = self.control._read(cadence / "head.json")
        content = self.profile.regular_bytes(cadence / "journal.jsonl", 128 * 1024)
        require(self.control._read(cadence / "head.json")[1] == head_sha)
        evidence = cadence_prefix(content, source_binding, head)
        value, sealed = None, None
        if (directory / "summary.json").exists():
            value, sealed = self.control._read(directory / "summary.json")
            require(
                value["run_id"] == owner.ticket[1].name
                and value["config_sha256"]
                == self.profile.digest(self.binding.effective_document["relay"])
            )
            require(type(value["attempts"]) is int and value["attempts"] >= 0)
        if self.wait_source_seconds == 0:
            require(evidence["attempts"] == 0, "RECOVERY_COLD_SOURCE_ATTEMPT_OCCURRED")
            require(value is None or value["attempts"] == 0)
            require(not list((directory / "captures").glob("*/response-body.bin")))
        return {
            "summary": value,
            "sha256": sealed,
            "summary_present": value is not None,
            "binding_sha256": binding_sha,
            "head_sha256": head_sha,
            "cadence": evidence,
            "upstream_attempts_total": evidence["attempts"],
        }

    def stage(self, owner, label, *, compare=True):
        self.current_owned(owner)
        identity = self.profile.inspect_database(self.raw_url, self.binding.bootstrap)
        require(identity == self.binding.bootstrap["identity"])
        ledger = self.ledger()
        snapshot = self.snapshot(self.settings(database_url=self.raw_url))
        monitor = self.http.request(f"http://127.0.0.1:{self.binding.bootstrap['local_port']}")
        require(
            monitor["contract"] == "intraday-monitor/v2"
            and monitor["collection_interval_seconds"] == 300
            and monitor["poll_interval_seconds"] == 60
            and monitor["time_policy"] == "five-minute-snapshot/v1"
        )
        monitor_body = dict(self.http.latest)
        runtime = self.http.request(
            f"http://127.0.0.1:{self.binding.bootstrap['local_port']}", "/api/v1/runtime"
        )
        runtime_body = dict(self.http.latest)
        from laicai.platform.runtime_identity import expected_identity

        expected = expected_identity(
            self.host.safe_settings(
                self.raw_url, self.binding.bootstrap, self.binding.effective_document
            )[0]
        )
        require(expected.source_fingerprint == self.binding.effective_source_hash)
        runtime = startup_runtime(runtime, expected, owner.ticket[3]["created_at"])
        source = self.summary(owner)
        self.current_owned(owner)
        require(self.profile.inspect_database(self.raw_url, self.binding.bootstrap) == identity)
        history = (
            unchanged_history(self.reference, ledger)
            if compare and self.reference is not None
            else None
        )
        delta = database_delta(self.baseline, snapshot) if self.baseline is not None else None
        reset, reset_sha = self.control._read(owner.ticket[1] / "baseline-reset.json")
        require(
            reset["baselines_cleared"] is True
            and reset["current_withdrawn"] is True
            and reset["immutable_history_modified"] is False
            and reset["engine_cleanup_confirmed"] is True
        )
        require(all(rule["last_quote_id"] is None for rule in ledger["intraday_rules"]))
        require(not any(event["active"] for event in monitor["alerts"]))
        if self.wait_source_seconds == 0:
            require(
                all(not ledger[table] for table in TABLES if table != "intraday_runtime"),
                "RECOVERY_COLD_DATA_WAS_NOT_EMPTY",
            )
        write(self.output / f"{label}-ledger.json", ledger)
        write(self.output / f"{label}-database.json", snapshot)
        record = {
            "label": label,
            "supervision": supervisor_signature(owner.sup),
            "ticket": child_signature(owner.ticket),
            "original_natives": owner.current,
            "database_identity": identity,
            "monitor_body": monitor_body,
            "runtime": runtime,
            "runtime_body": runtime_body,
            "source": source,
            "baseline_reset_sha256": reset_sha,
            "history": history,
            "database_delta": delta,
            "checked_at": now(),
        }
        write(self.output / f"{label}.json", record)
        self.proof["stages"].append(record)
        if self.baseline is None:
            self.baseline, self.reference = snapshot, ledger
        self.emit(
            label, run_id=owner.ticket[1].name, source_attempts=source["upstream_attempts_total"]
        )
        return ledger

    def optional_rules(self, owner):
        if self.wait_source_seconds == 0:
            return
        deadline = time.monotonic() + self.wait_source_seconds
        local = f"http://127.0.0.1:{self.binding.bootstrap['local_port']}"
        while True:
            self.current_owned(owner)
            monitor = self.http.request(local)
            try:
                self.live.fresh_snapshot(monitor)
                break
            except self.live.Rejected:
                if time.monotonic() >= deadline:
                    self.proof["rule_coverage"] = "pending_actual_fresh_quote"
                    return
                time.sleep(min(5, max(0, deadline - time.monotonic())))
        commands = []
        for index, item in enumerate(monitor["instruments"][:2]):
            require(item["last_price"] is not None)
            commands.append(
                {
                    "request_id": str(uuid4()),
                    "instrument_id": item["instrument_id"],
                    "side": "buy" if index == 0 else "sell",
                    "direction": "cross_above" if index == 0 else "cross_below",
                    "threshold": item["last_price"],
                }
            )
        require(len(commands) == 2)
        write(
            self.output / "frozen-rule-requests.json",
            {
                "scope": "TEST recovery only; not trade advice",
                "commands": commands,
                "created_at": now(),
            },
        )
        for command in commands:
            receipt = self.http.request(local, "/api/v1/monitor/rules", command)
            require(receipt == self.http.request(local, "/api/v1/monitor/rules", command))
            require(
                receipt
                == self.http.request(local, "/api/v1/monitor/commands/" + command["request_id"])
            )
            require(receipt["status"] == "confirmed")
            require(
                all(
                    receipt["rule"][key] == command[key]
                    for key in ("instrument_id", "side", "direction", "threshold")
                )
            )
        self.reference = self.ledger()
        require(
            len(self.reference["intraday_rules"]) == len(self.reference["intraday_commands"]) == 2
        )
        write(self.output / "rules-before-fault.json", self.reference)
        self.proof["rule_coverage"] = "two_actual_normal_api_rules"

    def wait_old(self, owner, identities, label, *, expected=None):
        result = {}
        for name, identity in identities.items():
            if identity is not None:
                native = owner.natives[identity["pid"]]
                code = native.wait(time.monotonic() + 30)
                require(type(code) is int and code != 259)
                if expected is not None:
                    require(code == expected)
                result[name] = {"native": identity, "actual_exit_code": code}
        write(self.output / f"{label}-original-native-exits.json", result)
        if set(identities) == set(owner.current) and identities == owner.current:
            owner.exited_confirmed = True
        return result

    def close(self, owner, identities):
        for identity in identities.values():
            if identity is not None and identity["pid"] in owner.natives:
                native = owner.natives.pop(identity["pid"])
                native.close()
                require(native.cleanup_confirmed is True)

    def fault(self, owner, mode, label):
        self.current_owned(owner)
        write(
            self.output / f"{label}-intent.json",
            {
                "mode": mode,
                "supervision": supervisor_signature(owner.sup),
                "ticket": child_signature(owner.ticket),
                "created_at": now(),
            },
        )
        # Bind the TEST fault to the already held ORIGINAL generation. The
        # convenience CLI discovers the current generation; discovering again
        # here could fault an uncaptured replacement after an unrelated crash.
        self.supervisor._test_scope(self.binding)
        result = {
            "contract": "monitor-test-fault/v1",
            "mode": mode,
            "supervision_sha256": owner.sup[4],
            "generation_id": owner.generation.name,
            "request_id": uuid4().hex,
        }
        self.control._write(owner.generation / "TEST-FAULT", result)
        write(self.output / f"{label}-request.json", result)
        self.emit(label, mode=mode)

    def archive(self, generation, label):
        plan, plan_sha = self.control._read(generation / "recovery/plan.json")
        completed, completed_sha = self.control._read(generation / "recovery/completed.json")
        require(plan["original_run_outcome"] == completed["original_run_outcome"] == "unknown")
        require(completed["plan_sha256"] == plan_sha)
        for move in plan["moves"]:
            target = generation / "recovery" / move["name"]
            if move["directory"]:
                require(target.is_dir() and not any(target.iterdir()))
            else:
                require(self.profile.file_sha(target) == move["sha256"])
        result = {
            "plan_sha256": plan_sha,
            "completed_sha256": completed_sha,
            "original_run_outcome": "unknown",
        }
        write(self.output / f"{label}-archive.json", result)
        return result

    def normal_stop(self, owner, label):
        self.current_owned(owner)
        write(
            self.output / f"{label}-intent.json",
            {
                "supervision": supervisor_signature(owner.sup),
                "ticket": child_signature(owner.ticket),
                "created_at": now(),
            },
        )
        result = self.supervisor.stop(self.root)
        require(owner.child.wait(timeout=10) == 0)
        self.wait_old(owner, owner.current, label, expected=0)
        require(
            not any(self.control._listeners(port) for port in self.supervisor._ports(self.binding))
        )
        saved, saved_sha = self.control._read(owner.sup[1] / "completed.json")
        require(raw(result) == raw(saved))
        self.close(owner, owner.current)
        require(not owner.natives)
        owner.closed = True
        record = {
            "label": label,
            "completed_sha256": saved_sha,
            "original_launcher_exit": 0,
            "held_native_handles_closed": True,
            "ports_released": True,
        }
        self.proof["stops"].append(record)
        write(self.output / f"{label}.json", record)
        self.emit(label)

    def stopped_probe(self):
        require(self.supervisor.desired(self.binding) == "stopped")
        before = {
            name: sorted(path.name for path in (self.root / name).iterdir())
            for name in ("runs", "supervisions")
        }
        argv = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "laicai.market.monitor_supervisor",
            "run",
            "--root",
            str(self.root),
            "--deployment",
            self.binding.deployment_id,
        ]
        write(
            self.output / "desired-stopped-probe-intent.json", {"argv": argv, "created_at": now()}
        )
        with (self.output / "desired-stopped-probe.log").open("xb") as stream:
            child = subprocess.Popen(
                argv,
                cwd=REPO,
                env=self.host.child_environment(),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self.pending_launches.append(child)
        with self.control.NativeProcess(child.pid) as native:
            require(native.identity["parent_pid"] == os.getpid())
            require(child.wait(timeout=30) == native.wait(time.monotonic() + 5) == 0)
        require(native.cleanup_confirmed is True)
        self.pending_launches.remove(child)
        require(
            before
            == {name: sorted(path.name for path in (self.root / name).iterdir()) for name in before}
        )
        require(
            not any(self.control._listeners(port) for port in self.supervisor._ports(self.binding))
        )
        write(
            self.output / "desired-stopped-probe.json",
            {
                "original_exit_code": 0,
                "generation_directories_unchanged": True,
                "ports_released": True,
            },
        )


def run(root, deployment_id, *, wait_source_seconds=0):
    from laicai.market import monitor_deployment as deployment
    from laicai.platform import local_control as control

    require(type(wait_source_seconds) is int and 0 <= wait_source_seconds <= 3600)
    live = helpers()
    root, _, _, _ = live.own_profile(root)
    binding = deployment.load(root, deployment_id)
    require(binding.deployment_document["admission"]["kind"] == "fresh-test")
    require(
        not any(
            (root / name).exists()
            for name in (
                "supervisions",
                "supervisor-active.json",
                "supervisor-last.json",
                "supervisor-control",
            )
        )
    )
    with __import__("laicai.market.monitor_windows", fromlist=["StoreLease"]).StoreLease(root):
        deployment.activation_admission(binding)
    parent = control._private(root / "recovery-acceptance", create=True)
    output = control._private(parent / uuid4().hex, create=True)
    app = Acceptance(binding, output, live, wait_source_seconds=wait_source_seconds)
    write(output / "intent.json", app.proof)
    active = None
    primary = None
    try:
        app.supervisor.set_desired(binding, "running")
        active = app.start("supervisor-1")
        app.stage(active, "generation-1")
        app.optional_rules(active)
        old_generation, old_roles = active.generation, dict(roles(active.ticket))
        app.fault(active, "host_exit", "host-fault")
        exits = app.wait_old(active, old_roles, "host-fault")
        require(
            exits["host"]["actual_exit_code"] == exits["host_launcher"]["actual_exit_code"] == 86
        )
        active = app.await_generation(active, previous=old_generation.name)
        app.archive(old_generation, "host-fault")
        app.close(active, old_roles)
        app.stage(active, "generation-2")
        app.proof["faults"].append(
            {"kind": "host_exit", "actual_host_exit": 86, "original_generation_outcome": "unknown"}
        )
        old = active
        old_generation, old_current = old.generation, dict(old.current)
        app.fault(old, "supervisor_exit", "supervisor-fault")
        require(old.child.wait(timeout=30) == 87)
        exits = app.wait_old(old, old_current, "supervisor-fault")
        require(
            exits["supervisor"]["actual_exit_code"]
            == exits["supervisor_launcher"]["actual_exit_code"]
            == 87
        )
        require(not any(control._listeners(port) for port in app.supervisor._ports(binding)))
        active = None
        resumed = app.start("supervisor-2")
        active = resumed
        app.archive(old_generation, "supervisor-fault")
        app.close(old, old_current)
        require(not old.natives)
        old.closed = True
        app.stage(active, "generation-3")
        app.proof["faults"].append(
            {
                "kind": "supervisor_exit",
                "actual_supervisor_exit": 87,
                "kernel_kill_on_close_observed": True,
                "original_generation_outcome": "unknown",
            }
        )
        app.normal_stop(active, "normal-stop-1")
        active = None
        app.stopped_probe()
        app.supervisor.set_desired(binding, "running")
        active = app.start("supervisor-3")
        app.stage(active, "generation-4-explicit-resume")
        app.normal_stop(active, "normal-stop-2")
        active = None
        app.proof["status"] = (
            "cold_recovery_verified" if wait_source_seconds == 0 else "recovery_verified"
        )
        app.proof["desired_stopped_probe"] = "verified"
    except BaseException as error:
        primary = error.code if isinstance(error, Rejected) else "RECOVERY_ACCEPTANCE_UNCONFIRMED"
        app.proof["original_error_code"] = primary
    finally:
        if active is not None and not active.closed:
            try:
                app.normal_stop(active, "separate-exception-stop")
            except BaseException:
                app.proof["cleanup_error_code"] = "RECOVERY_ORIGINAL_STOP_UNCONFIRMED"
        for owner in app.owners:
            if not owner.closed:
                _RETAINED.append(owner)
        _RETAINED.extend(app.pending_launches)
        try:
            app.http.client.close()
        except BaseException:
            app.proof["cleanup_error_code"] = "RECOVERY_HTTP_CLOSE_UNCONFIRMED"
        if (
            primary is not None
            or "cleanup_error_code" in app.proof
            or any(not o.closed for o in app.owners)
            or app.pending_launches
        ):
            app.proof["status"] = "unconfirmed"
        app.proof["all_original_owners_closed"] = not app.pending_launches and all(
            o.closed for o in app.owners
        )
        app.proof["finished_at"] = now()
        write(output / "result.json", app.proof)
    app.emit("finished", status=app.proof["status"], rule_coverage=app.proof["rule_coverage"])
    return 0 if app.proof["status"] != "unconfirmed" else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--deployment")
    parser.add_argument("--wait-source-seconds", type=int, default=0)
    args = parser.parse_args(argv)
    if not args.run:
        parser.print_help()
        return 0
    try:
        from laicai.platform.safe_logging import configure_safe_logging

        configure_safe_logging()
        require(args.root is not None and args.deployment is not None)
        return run(args.root, args.deployment, wait_source_seconds=args.wait_source_seconds)
    except BaseException:
        print('{"status":"unconfirmed","code":"RECOVERY_ACCEPTANCE_UNCONFIRMED"}', flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
