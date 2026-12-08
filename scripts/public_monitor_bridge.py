"""Explicit, bounded read-only publisher for one owned local monitor.

This script does not collect, connect to SQL, expose a private API, or modify
the sealed backend. Missing desired state is stopped. Public data is shared
without authentication; the separate private tickets control this process only.
"""

import argparse
import contextlib
import hashlib
import http.server
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import Future, TimeoutError
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_runtime_host as host
from laicai.market import monitor_stability as stability
from laicai.market import monitor_supervisor as supervisor
from laicai.market.intraday_public import pages_origin
from laicai.market.monitor_windows import StoreLease, capture_wmi
from laicai.platform import local_control as control
from laicai.platform.runtime_identity import RuntimeIdentity, source_fingerprint

REPO = Path(__file__).absolute().parents[1]
SCRIPT = Path(__file__).absolute()
CAP = 1024 * 1024
MAX_REQUESTS = 4
PATHS = {"/health", "/api/v1/monitor"}
OPPORTUNITY_PATHS = {"/api/v1/opportunities", "/api/v1/opportunities/history"}


def opportunity_path(path):
    return (
        path in OPPORTUNITY_PATHS
        or re.fullmatch(r"/api/v1/opportunities/history/[a-f0-9]{64}", path) is not None
        or re.fullmatch(r"/api/v1/opportunities/[a-f0-9]{64}/charts", path) is not None
    )


def public_path(path):
    return path in PATHS or opportunity_path(path)


INPUT_KEYS = {
    "contract",
    "test",
    "upstream_root",
    "upstream_deployment_id",
    "upstream_deployment_sha256",
    "source_fingerprint",
    "database_target_fingerprint",
    "access_policy_fingerprint",
    "source_id",
    "instrument_ids",
    "port",
    "allowed_origin",
    "node",
}
CONFIG_KEYS = INPUT_KEYS | {
    "root",
    "owner_sid",
    "created_at",
    "python",
    "base_python",
    "dependency_seals",
    "upstream_port",
    "upstream_binding_sha256",
    "typescript_version",
    "publication_review",
}
CONFIG_V2_KEYS = CONFIG_KEYS | {"schema_revision", "monitor_contract"}
DESIRED_KEYS = {"contract", "binding_sha256", "command_id", "desired", "requested_at"}
LAUNCH_KEYS = {
    "contract",
    "root",
    "run_id",
    "binding_sha256",
    "upstream_binding_sha256",
    "created_at",
    "nonce",
    "host",
    "launcher",
    "host_wmi",
    "launcher_wmi",
    "port",
}
_RETAINED = []


class Rejected(ValueError):
    def __init__(self, code="PUBLIC_BRIDGE_UNCONFIRMED"):
        super().__init__(code)
        self.code = code


def require(value, code="PUBLIC_BRIDGE_UNCONFIRMED"):
    if not value:
        raise Rejected(code)


def now():
    return datetime.now(UTC).isoformat()


def encode(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def strict_json(raw, limit=CAP):
    require(type(raw) is bytes and 0 < len(raw) <= limit)

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result)
            result[key] = value
        return result

    def invalid(_):
        raise Rejected()

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)


def closed(value, keys):
    require(type(value) is dict and set(value) == set(keys))
    return value


def file_sha(value):
    path = control._unlinked(Path(value))
    before = path.stat()
    require(path.is_file() and before.st_nlink == 1 and 0 <= before.st_size <= 256 * CAP)
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        while chunk := stream.read(CAP):
            hasher.update(chunk)
    after = path.stat()

    def identity(s):
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_nlink

    require(identity(before) == identity(opened) == identity(after))
    return hasher.hexdigest()


def private_root(value, *, test=None, create=False):
    root = control._unlinked(Path(value))
    require(control.ID.fullmatch(root.name))
    bases = {
        False: Path(os.environ["LOCALAPPDATA"]) / "LaicaiMonitorPublicBridges",
        True: Path(os.environ["LOCALAPPDATA"]) / "LaicaiMonitorPublicBridgeTests",
    }
    choices = bases.values() if test is None else [bases[test]]
    require(any(control._same_path(root.parent, base) for base in choices))
    if create:
        control._private(root.parent, create=not root.parent.exists())
    return control._private(root, create=create)


def input_value(value):
    closed(value, INPUT_KEYS)
    require(value["contract"] == "public-monitor-bridge-input/v1" and type(value["test"]) is bool)
    require(type(value["upstream_root"]) is str and Path(value["upstream_root"]).is_absolute())
    require(
        type(value["upstream_deployment_id"]) is str
        and control.ID.fullmatch(value["upstream_deployment_id"])
    )
    for key in (
        "upstream_deployment_sha256",
        "source_fingerprint",
        "database_target_fingerprint",
        "access_policy_fingerprint",
    ):
        require(type(value[key]) is str and control.HASH.fullmatch(value[key]))
    require(type(value["port"]) is int and 1024 <= value["port"] <= 65535)
    pages_origin(value["allowed_origin"])
    require(type(value["node"]) is str and Path(value["node"]).is_absolute())
    require(
        type(value["source_id"]) is str
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value["source_id"])
    )
    ids = value["instrument_ids"]
    require(
        type(ids) is list
        and 0 < len(ids) <= 32
        and all(type(v) is str for v in ids)
        and len(set(ids)) == len(ids)
    )
    require(
        all(type(v) is str and re.fullmatch(r"(?:ETF|STOCK):[A-Za-z0-9._-]{1,47}", v) for v in ids)
    )
    return value


def dependency_paths(node):
    return list(
        dict.fromkeys(
            [
                SCRIPT,
                Path(sys.executable).absolute(),
                Path(sys._base_executable).absolute(),
                Path(node),
                REPO / "scripts/public_monitor_contract.mjs",
                REPO / "scripts/validate_public_monitor_snapshot.mjs",
                REPO / "frontend/src/monitor/monitor-contract.ts",
                REPO / "frontend/node_modules/typescript/lib/typescript.js",
                REPO / "frontend/node_modules/typescript/package.json",
            ]
        )
    )


def upstream_binding(config):
    binding = deployment.load(
        config["upstream_root"],
        config["upstream_deployment_id"],
        current=False,
        expected_seal=config["upstream_deployment_sha256"],
    )
    require(binding.effective_source_hash == config["source_fingerprint"])
    schema = approved_schema(binding)
    if config["contract"] in {"public-monitor-bridge-config/v1", "public-monitor-bridge-config/v2"}:
        require(schema == configured_versions(config)[0])
    return binding


def approved_schema(binding):
    """Use only the schema explicitly sealed by this particular deployment."""
    document = binding.deployment_document
    schema = document["approved"]["schema_revision"]
    if schema == "0051_intraday_monitor":
        require(document["contract"] in {"monitor-deployment/v1", "monitor-deployment/v2"})
    else:
        require(
            schema == "0052_intraday_clock_skew"
            and (document["contract"], document.get("kind"))
            in {
                ("monitor-deployment/v3", "schema-relay-upgrade"),
                ("monitor-deployment/v4", "stock-opportunities"),
            }
        )
    return schema


def configured_versions(config):
    if config.get("contract") == "public-monitor-bridge-config/v2":
        require(
            config.get("schema_revision") == "0052_intraday_clock_skew"
            and config.get("monitor_contract") == "intraday-monitor/v3"
        )
        return "0052_intraday_clock_skew", "intraday-monitor/v3"
    require("schema_revision" not in config and "monitor_contract" not in config)
    return "0051_intraday_monitor", "intraday-monitor/v2"


def upstream_seal(config, binding):
    return digest(
        encode(
            {
                "root": str(binding.root),
                "deployment_id": binding.deployment_id,
                "deployment_sha256": binding.deployment_seal,
                "bootstrap_sha256": binding.bootstrap_seal,
                "source_fingerprint": config["source_fingerprint"],
                "database_target_fingerprint": config["database_target_fingerprint"],
                "access_policy_fingerprint": config["access_policy_fingerprint"],
                "port": binding.bootstrap["local_port"],
            }
        )
    )


@dataclass(frozen=True)
class Binding:
    root: Path
    config: dict
    seal: str


def prepare(root, value):
    input_value(value)
    binding = upstream_binding(value)
    require(value["port"] not in binding.deployment_document["ports"])
    require(source_fingerprint() == value["source_fingerprint"])
    deps = {str(path): file_sha(path) for path in dependency_paths(value["node"])}
    ts = strict_json(
        profile.regular_bytes(REPO / "frontend/node_modules/typescript/package.json", control.CAP),
        control.CAP,
    )["version"]
    require(type(ts) is str and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-.A-Za-z0-9]*)?", ts))
    root = private_root(root, test=value["test"], create=True)
    config = dict(
        value,
        contract="public-monitor-bridge-config/v1",
        root=str(root),
        owner_sid=profile.windows.current_sid(),
        created_at=now(),
        python=str(Path(sys.executable).absolute()),
        base_python=str(Path(sys._base_executable).absolute()),
        dependency_seals=deps,
        upstream_port=binding.bootstrap["local_port"],
        upstream_binding_sha256=upstream_seal(value, binding),
        typescript_version=ts,
        publication_review="third_party_publication_permission_unverified",
    )
    if approved_schema(binding) == "0052_intraday_clock_skew":
        config.update(
            contract="public-monitor-bridge-config/v2",
            schema_revision="0052_intraday_clock_skew",
            monitor_contract="intraday-monitor/v3",
        )
    control._write(root / "config.json", config)
    return load(root)


def load(root, *, current=True):
    root = private_root(root)
    value, seal = control._read(root / "config.json")
    require(
        value.get("contract")
        in {"public-monitor-bridge-config/v1", "public-monitor-bridge-config/v2"}
    )
    closed(
        value,
        CONFIG_V2_KEYS if value["contract"] == "public-monitor-bridge-config/v2" else CONFIG_KEYS,
    )
    require(value["root"] == str(root))
    configured_versions(value)
    input_value(
        {k: ("public-monitor-bridge-input/v1" if k == "contract" else value[k]) for k in INPUT_KEYS}
    )
    private_root(root, test=value["test"])
    require(value["owner_sid"] == profile.windows.current_sid())
    require(value["publication_review"] == "third_party_publication_permission_unverified")
    require(control.clock(value["created_at"]) <= control.clock(now()))
    require(type(value["dependency_seals"]) is dict)
    require(
        all(
            type(k) is str
            and Path(k).is_absolute()
            and type(v) is str
            and control.HASH.fullmatch(v)
            for k, v in value["dependency_seals"].items()
        )
    )
    if current:
        require(
            control._same_path(value["python"], sys.executable)
            and control._same_path(value["base_python"], sys._base_executable)
        )
        require(set(value["dependency_seals"]) == {str(p) for p in dependency_paths(value["node"])})
        require(all(file_sha(p) == sha for p, sha in value["dependency_seals"].items()))
        require(source_fingerprint() == value["source_fingerprint"])
        binding = upstream_binding(value)
        require(
            value["upstream_port"] == binding.bootstrap["local_port"]
            and value["upstream_binding_sha256"] == upstream_seal(value, binding)
        )
    return Binding(root, value, seal)


def task_binding(root, current=True):
    b = load(root, current=current)
    return {
        "root": str(b.root),
        "owner_sid": b.config["owner_sid"],
        "created_at": b.config["created_at"],
        "python": b.config["python"],
        "script": str(SCRIPT),
        "script_sha256": b.config["dependency_seals"][str(SCRIPT)],
        "dependency_seals": b.config["dependency_seals"],
        "binding_sha256": b.seal,
        "upstream_binding_sha256": b.config["upstream_binding_sha256"],
    }


def desired(binding):
    path = binding.root / "bridge-control/desired.json"
    if not path.exists():
        return "stopped"
    value, _ = control._read(path)
    closed(value, DESIRED_KEYS)
    require(
        value["contract"] == "public-monitor-bridge-desired/v1"
        and value["binding_sha256"] == binding.seal
    )
    require(
        control.ID.fullmatch(value["command_id"]) and value["desired"] in {"running", "stopped"}
    )
    control.clock(value["requested_at"])
    require(
        control._read(binding.root / "bridge-control/commands" / (value["command_id"] + ".json"))[0]
        == value
    )
    return value["desired"]


def set_desired(binding, state):
    require(state in {"running", "stopped"})
    if state == "running" and (binding.root / "bridge-active.json").exists():
        active, _, _, _ = read_active(binding)
        require(not any((active / name).exists() for name in ("STOP", "result.json")))
    directory = control._private(
        binding.root / "bridge-control", create=not (binding.root / "bridge-control").exists()
    )
    commands = control._private(
        directory / "commands", create=not (directory / "commands").exists()
    )
    value = {
        "contract": "public-monitor-bridge-desired/v1",
        "binding_sha256": binding.seal,
        "command_id": uuid4().hex,
        "desired": state,
        "requested_at": now(),
    }
    control._write(commands / (value["command_id"] + ".json"), value)
    supervisor.atomic(directory / "desired.json", value)
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def http_get(port, path):
    require(
        type(port) is int
        and 1024 <= port <= 65535
        and (path in {"/api/v1/runtime", "/api/v1/monitor"} or opportunity_path(path))
    )
    url = f"http://127.0.0.1:{port}{path}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    deadline = time.monotonic() + 3
    with opener.open(
        urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "Connection": "close",
            },
        ),
        timeout=2,
    ) as response:
        require(response.status == 200 and response.geturl() == url)
        require(
            response.headers.get("Cache-Control") == "no-store"
            and response.headers.get_content_type() == "application/json"
        )
        require(response.headers.get("Content-Encoding", "identity").lower() == "identity")
        lengths = response.headers.get_all("Content-Length", [])
        require(
            len(lengths) == 1
            and re.fullmatch(r"[1-9][0-9]{0,6}", lengths[0])
            and not response.headers.get("Transfer-Encoding")
        )
        expected_length = int(lengths[0])
        require(expected_length <= CAP)
        chunks, size = [], 0
        while size < expected_length:
            remaining = deadline - time.monotonic()
            require(remaining > 0)
            native_socket = getattr(
                getattr(getattr(response, "fp", None), "raw", None), "_sock", None
            )
            require(native_socket is not None)
            native_socket.settimeout(min(2, remaining))
            chunk = response.read1(min(8192, expected_length - size))
            require(bool(chunk))
            chunks.append(chunk)
            size += len(chunk)
            require(size <= CAP)
        body = b"".join(chunks)
        require(len(body) == expected_length and time.monotonic() < deadline)
    return body


def runtime(value, config, host_created):
    closed(value, RuntimeIdentity.model_fields)
    model = RuntimeIdentity.model_validate(value)
    require(model.model_dump(mode="json") == value)
    require(str(UUID(value["api_instance_id"])) == value["api_instance_id"])
    for key in ("source_fingerprint", "database_target_fingerprint", "access_policy_fingerprint"):
        require(value[key] == config[key])
    require(value["schema_revision"] == configured_versions(config)[0])
    require(
        control.clock(host_created) <= control.clock(value["started_at"]) <= control.clock(now())
    )
    return value


class Validator:
    """Finite fixed-code helpers. Timeout withdraws reads; stop still drains originals."""

    def __init__(self, config):
        self.config, self.jobs, self.lock = config, [], threading.Lock()
        self.slots = threading.BoundedSemaphore(MAX_REQUESTS)

    def validate(self, body):
        require(self.slots.acquire(blocking=False), "PUBLIC_BRIDGE_BUSY")
        future = Future()

        def work():
            child = native = None
            try:
                args = [
                    self.config["node"],
                    str(REPO / "scripts/validate_public_monitor_snapshot.mjs"),
                    "--stdin",
                    "--require-v3"
                    if configured_versions(self.config)[1] == "intraday-monitor/v3"
                    else "--require-v2",
                ]
                environment = {
                    k: v
                    for k, v in host.child_environment().items()
                    if not k.upper().startswith(("NODE_", "TS_NODE_"))
                }
                child = subprocess.Popen(
                    args,
                    cwd=REPO,
                    env=environment,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                native = control.NativeProcess(child.pid)
                require(
                    native.identity["parent_pid"] == os.getpid()
                    and control._same_path(native.identity["image"], args[0])
                )
                stdout, stderr = child.communicate(body)
                require(child.wait() == native.wait(time.monotonic() + 5) == 0)
                native.close()
                require(native.cleanup_confirmed is True and not stderr and len(stdout) <= 4096)
                value = strict_json(stdout, 4096)
                closed(
                    value,
                    {
                        "contract",
                        "monitor_contract",
                        "quote_status",
                        "availability",
                        "instrument_count",
                        "rule_count",
                        "alert_count",
                        "parser_sha256",
                        "typescript_version",
                        "earliest_active_until",
                        "earliest_snapshot_expires_at",
                    },
                )
                require(
                    value["contract"] == "public-monitor-admission/v1"
                    and value["monitor_contract"] == configured_versions(self.config)[1]
                )
                require(
                    value["parser_sha256"]
                    == self.config["dependency_seals"][
                        str(REPO / "frontend/src/monitor/monitor-contract.ts")
                    ]
                    and value["typescript_version"] == self.config["typescript_version"]
                )
                future.set_result(value)
            except BaseException:
                if child is not None and child.poll() is None:
                    child.wait()  # Never abandon or kill an original helper.
                if native is not None and native.cleanup_confirmed is not True:
                    with contextlib.suppress(Exception):
                        native.close()
                if native is not None and native.cleanup_confirmed is not True:
                    _RETAINED.append(native)
                future.set_exception(Rejected())
            finally:
                self.slots.release()

        thread = threading.Thread(target=work, daemon=False)
        with self.lock:
            self.jobs = [job for job in self.jobs if job.is_alive()]
            self.jobs.append(thread)
        thread.start()
        try:
            return future.result(timeout=3)
        except TimeoutError:
            raise Rejected("PUBLIC_BRIDGE_VALIDATION_PENDING") from None

    def drain(self):
        with self.lock:
            jobs = list(self.jobs)
        for job in jobs:
            job.join()
        require(not _RETAINED)


def deadlines(value, admission, at):
    checked = control.clock(value["checked_at"])
    require(checked <= at and (at - checked).total_seconds() <= 10)
    require(value["collection_interval_seconds"] == 300 and value["poll_interval_seconds"] == 60)
    for key in ("earliest_active_until", "earliest_snapshot_expires_at"):
        if admission[key] is not None:
            require(at < control.clock(admission[key]), "PUBLIC_BRIDGE_SNAPSHOT_EXPIRED")


class Reader:
    def __init__(self, binding):
        self.binding = binding
        self.validator = Validator(binding.config)

    def read_opportunities(self, path):
        require(opportunity_path(path))
        return self.read(path)

    def read(self, path="/api/v1/monitor"):
        config = self.binding.config
        upstream = upstream_binding(config)
        allowed_ids = publication_instruments(config, upstream)
        require(upstream_seal(config, upstream) == config["upstream_binding_sha256"])
        ticket = host.read_run(upstream.root)
        expected = stability.identity(
            upstream, ticket[3]["supervision_id"], ticket[3]["generation_id"]
        )
        with contextlib.ExitStack() as stack:
            handles = {
                identity["pid"]: stack.enter_context(control.NativeProcess(identity["pid"]))
                for identity in expected["roles"].values()
                if identity is not None
            }
            stability.native_snapshot(expected, handles, config["upstream_port"])
            first = runtime(
                strict_json(http_get(config["upstream_port"], "/api/v1/runtime")),
                config,
                expected["host_created_at"],
            )
            body = http_get(config["upstream_port"], path)
            value = strict_json(body)
            if path == "/api/v1/monitor":
                admission = self.validator.validate(body)
                require(value["source_id"] is None or value["source_id"] == config["source_id"])
                require(
                    not value["instruments"]
                    or (
                        {q["instrument_id"] for q in value["instruments"]} == allowed_ids
                        if upstream.effective_document.get("opportunities") is None
                        else len(value["instruments"]) <= 7
                        and set(config["instrument_ids"])
                        <= {q["instrument_id"] for q in value["instruments"]}
                        <= allowed_ids
                    )
                )
                validate_monitor_history(value, config, upstream, allowed_ids)
            else:
                if path.endswith("/charts"):
                    require(historical_publication_enabled(config, upstream))
                validate_opportunities(
                    value, path, config, datetime.now(UTC), instrument_ids=allowed_ids
                )
            last = runtime(
                strict_json(http_get(config["upstream_port"], "/api/v1/runtime")),
                config,
                expected["host_created_at"],
            )
            require(encode(first) == encode(last))
            require(
                stability.identity(
                    upstream, ticket[3]["supervision_id"], ticket[3]["generation_id"]
                )
                == expected
            )
            stability.native_snapshot(expected, handles, config["upstream_port"])
            if path == "/api/v1/monitor":
                deadlines(value, admission, datetime.now(UTC))
                # A source-use withdrawal during the read cannot leave a broad
                # historical scope admitted by only the earlier permission.
                validate_monitor_history(value, config, upstream, allowed_ids)
            else:
                if path.endswith("/charts"):
                    require(historical_publication_enabled(config, upstream))
                validate_opportunities(
                    value, path, config, datetime.now(UTC), instrument_ids=allowed_ids
                )
        require(all(handle.cleanup_confirmed is True for handle in handles.values()))
        return body

    def drain(self):
        self.validator.drain()


def publication_instruments(config, upstream):
    opportunity = upstream.effective_document.get("opportunities")
    if opportunity is None:
        return set(config["instrument_ids"])
    from laicai.market.opportunities_runtime import admitted_quote_ids, load_configuration

    load_configuration(opportunity["root"], opportunity["config_sha256"])
    require(set(config["instrument_ids"]) == {"STOCK:SH.600519", "ETF:SH.510300"})
    return admitted_quote_ids(opportunity["root"])


def historical_publication_enabled(config, upstream):
    """A fixed-size metadata/review read, not a replay of old screen inputs.

    This scope grants no current quote membership. Old deployments retain their
    exact configured identities; only the explicitly bound dynamic SSE50 runtime
    may retain its previously saved Shanghai stock reminders after pool turnover.
    """
    opportunity = upstream.effective_document.get("opportunities")
    relay = upstream.effective_document.get("relay", {})
    if opportunity is None or relay.get("contract") != "monitor-local-quote-relay-config/v4":
        return False
    require(relay.get("provider") == "tencent")
    require(config["source_id"] == "tencent-local-monitor-v1")
    require(relay.get("candidate_selection") == opportunity)
    from laicai.market import opportunities_service as service
    from laicai.market.opportunities_runtime import load_configuration

    configuration = load_configuration(opportunity["root"], opportunity["config_sha256"])
    with service.transaction(opportunity["root"]) as connection:
        original = service._review(connection, configuration["review_id"])
        effective = service._effective_review(connection, original)
        return (
            effective.decision == "approved"
            and effective.local_analysis is True
            and effective.public_display is True
        )


def validate_monitor_history(value, config, upstream, quote_ids):
    """Keep original backend-admitted history without extending current prices.

    RuleView has no source field: its trusted normal API creation requires an
    actual saved current quote. Event facts additionally expose their immutable
    source_id, which must remain the configured source even when inactive.
    """
    extended = historical_publication_enabled(config, upstream)
    dynamic = (
        upstream.effective_document.get("relay", {}).get("contract")
        == "monitor-local-quote-relay-config/v4"
    )
    base = set(config["instrument_ids"])

    def admitted(instrument_id):
        if instrument_id in base:
            return True
        if not dynamic:
            return instrument_id in quote_ids
        return extended and re.fullmatch(r"STOCK:SH\.6[0-9]{5}", instrument_id) is not None

    if dynamic and not extended:
        # Permissions can be withdrawn between the two runtime handshakes.
        # This does not make old analysis membership a current quote grant.
        require(all(row["instrument_id"] in base for row in value["instruments"]))
    require(all(admitted(row["instrument_id"]) for row in value["rules"]))
    for row in value["alerts"]:
        require(admitted(row["instrument_id"]))
        if dynamic:
            require(row["source_id"] == config["source_id"])
        if row["instrument_id"] not in {item["instrument_id"] for item in value["instruments"]}:
            require(row["active"] is False)


def validate_opportunities(value, path, config, at, *, instrument_ids=None):
    """Closed publication-only contract, independent of the monitor parser and its cache."""
    from laicai.market.opportunities_contract import History, parse_public_snapshot

    instrument_ids = set(config["instrument_ids"]) if instrument_ids is None else instrument_ids

    require(opportunity_path(path))
    checked = control.clock(value["checked_at"])
    require(checked <= at and (at - checked).total_seconds() <= 10)
    chart = re.fullmatch(r"/api/v1/opportunities/([a-f0-9]{64})/charts", path)
    if chart is not None:
        from laicai.market.opportunities_charts import parse_public_charts

        # Historical chart membership is fixed by the selected original analysis;
        # it is deliberately separate from today's current quote membership.
        parse_public_charts(value, chart.group(1))
    elif path == "/api/v1/opportunities/history":
        parsed = History.model_validate(value)
        require(all(row.public_eligible for row in parsed.items))
        require(len({row.id for row in parsed.items}) == len(parsed.items))
    else:
        parsed = parse_public_snapshot(value, now=at)
        if path.startswith("/api/v1/opportunities/history/") and parsed.analysis is not None:
            require(parsed.analysis.id == path.rsplit("/", 1)[-1])
        require(
            all(
                row.quote is None
                or (
                    row.quote.source_id == config["source_id"]
                    and row.instrument_id in instrument_ids
                )
                for row in parsed.candidates
            )
        )


def response_body(code):
    return encode({"detail": {"code": code, "message": "公开监控暂不可读取。"}})


class BoundedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = False
    block_on_close = True
    allow_reuse_address = False

    def __init__(self, address, reader, origin):
        self.reader, self.origin = reader, origin
        self.slots = threading.BoundedSemaphore(MAX_REQUESTS)
        super().__init__(address, Handler, bind_and_activate=False)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.server_bind()
        self.server_activate()

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(3)
        return client, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            body = response_body("PUBLIC_BRIDGE_BUSY")
            with contextlib.suppress(OSError):
                # Closing a Windows socket with unread request headers can
                # reset it and discard the already-sent 503. Drain only the
                # bounded HTTP header, without creating another worker.
                request.settimeout(0.2)
                header = b""
                until = time.monotonic() + 0.2
                while b"\r\n\r\n" not in header:
                    require(time.monotonic() < until and len(header) < 16384)
                    chunk = request.recv(min(4096, 16384 - len(header)))
                    if not chunk:
                        break
                    header += chunk
                request.sendall(
                    b"HTTP/1.0 503 Service Unavailable\r\nContent-Type: application/json\r\n"
                    b"Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
                    b"Referrer-Policy: no-referrer\r\nVary: Origin\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\nContent-Security-Policy: default-src 'none'; frame-ancestors 'none'"
                    + b"\r\nConnection: close\r\n\r\n"
                    + body
                )
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, *_):
        pass  # Never log caller paths, upstream bodies or private exceptions.


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *_):
        pass

    def answer(self, status, body, *, cors=False):
        self.send_response_only(status)
        for key, value in (
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
            ("Vary", "Origin"),
            ("Connection", "close"),
        ):
            self.send_header(key, value)
        if cors:
            self.send_header("Access-Control-Allow-Origin", self.server.origin)
        if getattr(self, "command", None) == "OPTIONS" and status == 204:
            self.send_header("Access-Control-Allow-Methods", "GET")
        if status == 405:
            self.send_header("Allow", "GET")
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def handle_read(self):
        if not public_path(self.path):
            return self.answer(
                422 if "?" in self.path and public_path(self.path.split("?", 1)[0]) else 404,
                response_body("PUBLIC_BRIDGE_NOT_FOUND"),
            )
        origins = self.headers.get_all("Origin", [])
        if len(origins) > 1 or origins and origins[0] != self.server.origin:
            return self.answer(403, response_body("PUBLIC_BRIDGE_ORIGIN_REJECTED"))
        cors = bool(origins)
        if self.command == "OPTIONS":
            if (
                not cors
                or self.headers.get("Access-Control-Request-Method") != "GET"
                or self.headers.get("Access-Control-Request-Headers")
            ):
                return self.answer(405, response_body("PUBLIC_BRIDGE_READ_ONLY"), cors=cors)
            return self.answer(204, b"", cors=True)
        if self.command != "GET":
            return self.answer(405, response_body("PUBLIC_BRIDGE_READ_ONLY"), cors=cors)
        if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length", "0") != "0":
            return self.answer(422, response_body("PUBLIC_BRIDGE_QUERY_INVALID"), cors=cors)
        if self.path == "/health":
            return self.answer(
                200,
                encode(
                    {
                        "contract": "public-monitor-health/v1",
                        "status": "alive",
                        "read_only": True,
                    }
                ),
                cors=cors,
            )
        try:
            body = (
                self.server.reader.read_opportunities(self.path)
                if opportunity_path(self.path)
                else self.server.reader.read()
            )
        except Exception:
            return self.answer(503, response_body("PUBLIC_BRIDGE_UNAVAILABLE"), cors=cors)
        return self.answer(200, body, cors=cors)

    do_GET = do_OPTIONS = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_TRACE = (
        do_CONNECT
    ) = handle_read

    def send_error(self, code, message=None, explain=None):
        self.request_version = "HTTP/1.0"
        status = 405 if code == 501 else 400
        if code == 501 and not public_path(getattr(self, "path", "")):
            status = 404
        self.answer(
            status,
            response_body(
                "PUBLIC_BRIDGE_READ_ONLY" if status == 405 else "PUBLIC_BRIDGE_REQUEST_INVALID"
            ),
        )


def read_active(binding):
    index, index_sha = control._read(binding.root / "bridge-active.json")
    closed(index, {"contract", "run_id", "binding_sha256", "launch_sha256"})
    require(
        index["contract"] == "public-monitor-bridge-active/v1"
        and index["binding_sha256"] == binding.seal
    )
    require(control.ID.fullmatch(index["run_id"]))
    directory = control._private(binding.root / "runs" / index["run_id"])
    launch, launch_sha = control._read(directory / "launch.json")
    closed(launch, LAUNCH_KEYS)
    require(
        launch["contract"] == "public-monitor-bridge-launch/v1"
        and launch["root"] == str(binding.root)
        and launch["run_id"] == directory.name
    )
    require(launch_sha == index["launch_sha256"] and launch["binding_sha256"] == binding.seal)
    require(
        launch["upstream_binding_sha256"] == binding.config["upstream_binding_sha256"]
        and launch["port"] == binding.config["port"]
    )
    control._native(launch["host"])
    if launch["launcher"] is not None:
        control._native(launch["launcher"])
        require(launch["host"]["parent_pid"] == launch["launcher"]["pid"])
    require(control.HASH.fullmatch(launch["nonce"]))
    control.clock(launch["created_at"])
    return directory, launch, launch_sha, index_sha


def stopped_command(binding):
    value, _ = control._read(binding.root / "bridge-control/desired.json")
    require(desired(binding) == "stopped")
    return value


def archive_dead(binding):
    directory, launch, launch_sha, index_sha = read_active(binding)
    supervisor.gone(launch["host"], launch["host_wmi"])
    supervisor.gone(launch["launcher"], launch["launcher_wmi"])
    require(not control._listeners(launch["port"]))
    record = {
        "contract": "public-monitor-bridge-unknown-generation/v1",
        "run_id": directory.name,
        "launch_sha256": launch_sha,
        "active_sha256": index_sha,
        "original_outcome": "unknown",
        "recorded_at": now(),
    }
    if (directory / "recovery.json").exists():
        saved, _ = control._read(directory / "recovery.json")
        require(saved == dict(record, recorded_at=saved.get("recorded_at")))
        require(control.clock(saved["recorded_at"]) <= control.clock(now()))
    else:
        control._write(directory / "recovery.json", record)
    require(control._read(binding.root / "bridge-active.json")[1] == index_sha)
    os.rename(binding.root / "bridge-active.json", directory / "recovered-active.json")


def run(root):
    binding = load(root, current=False)
    if desired(binding) == "stopped":
        return {"status": "desired_stopped"}
    binding = load(root)
    with StoreLease(binding.root):
        if (binding.root / "bridge-active.json").exists():
            archive_dead(binding)
        require(not control._listeners(binding.config["port"]))
        runs = control._private(binding.root / "runs", create=not (binding.root / "runs").exists())
        directory = control._private(runs / uuid4().hex, create=True)
        with control.NativeProcess(os.getpid()) as me:
            mine = me.identity
        require(me.cleanup_confirmed is True)
        launcher = None
        with control.NativeProcess(os.getppid()) as parent:
            if control._same_path(parent.identity["image"], sys.executable):
                launcher = parent.identity
        require(parent.cleanup_confirmed is True)
        launch = {
            "contract": "public-monitor-bridge-launch/v1",
            "root": str(binding.root),
            "run_id": directory.name,
            "binding_sha256": binding.seal,
            "upstream_binding_sha256": binding.config["upstream_binding_sha256"],
            "created_at": now(),
            "nonce": os.urandom(32).hex(),
            "host": mine,
            "launcher": launcher,
            "host_wmi": capture_wmi(mine),
            "launcher_wmi": capture_wmi(launcher) if launcher else None,
            "port": binding.config["port"],
        }
        launch_sha = control._write(directory / "launch.json", launch)
        control._write(
            binding.root / "bridge-active.json",
            {
                "contract": "public-monitor-bridge-active/v1",
                "run_id": directory.name,
                "binding_sha256": binding.seal,
                "launch_sha256": launch_sha,
            },
        )
        reader = Reader(binding)
        server = BoundedServer(
            ("127.0.0.1", launch["port"]), reader, binding.config["allowed_origin"]
        )
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=False
        )
        thread.start()
        ready = {
            "contract": "public-monitor-bridge-ready/v1",
            "run_id": directory.name,
            "launch_sha256": launch_sha,
            "host": mine,
            "port": launch["port"],
            "upstream_status": "not_checked",
        }
        stop_sha = None
        try:
            ready_sha = control._write(directory / "ready.json", ready)
            while True:
                require(thread.is_alive())
                if (directory / "TEST-FAULT").exists():
                    fault, _ = control._read(directory / "TEST-FAULT")
                    require(
                        binding.config["test"] is True
                        and fault
                        == {
                            "contract": "public-monitor-bridge-test-fault/v1",
                            "launch_sha256": launch_sha,
                            "mode": "exit",
                        }
                    )
                    os._exit(86)
                if (directory / "STOP").exists():
                    stop, stop_sha = control._read(directory / "STOP")
                    require(
                        stop
                        == {
                            "contract": "public-monitor-bridge-stop/v1",
                            "run_id": directory.name,
                            "binding_sha256": binding.seal,
                            "launch_sha256": launch_sha,
                            "ready_sha256": ready_sha,
                            "nonce": launch["nonce"],
                            "command_id": stopped_command(binding)["command_id"],
                        }
                    )
                    break
                if desired(binding) == "stopped":
                    time.sleep(0.1)  # Only the original STOP establishes normal completion.
                else:
                    time.sleep(0.1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            reader.drain()
        require(stop_sha is not None)
        result = {
            "contract": "public-monitor-bridge-result/v1",
            "status": "stopped",
            "run_id": directory.name,
            "launch_sha256": launch_sha,
            "ready_sha256": ready_sha,
            "stop_sha256": stop_sha,
            "requests_drained": True,
            "helpers_drained": True,
            "listener_closed": True,
            "recorded_at": now(),
        }
        control._write(directory / "result.json", result)
        return {"status": "stopped", "run_id": directory.name}


def stop(root, timeout=30):
    binding = load(root, current=False)
    if not (binding.root / "bridge-active.json").exists():
        set_desired(binding, "stopped")
        return {"status": "desired_stopped", "active": False}
    original = read_active(binding)
    directory, launch, launch_sha, index_sha = original
    if (directory / "STOP").exists():
        previous_stop, _ = control._read(directory / "STOP")
        command = stopped_command(binding)
        require(previous_stop.get("command_id") == command["command_id"])
    else:
        command = set_desired(binding, "stopped")
    ready, ready_sha = control._read(directory / "ready.json")
    require(
        ready
        == {
            "contract": "public-monitor-bridge-ready/v1",
            "run_id": directory.name,
            "launch_sha256": launch_sha,
            "host": launch["host"],
            "port": launch["port"],
            "upstream_status": "not_checked",
        }
    )
    with contextlib.ExitStack() as stack:
        natives = [
            stack.enter_context(control.NativeProcess(v["pid"]))
            for v in (launch["host"], launch["launcher"])
            if v is not None
        ]
        require(
            [n.identity for n in natives]
            == [v for v in (launch["host"], launch["launcher"]) if v is not None]
        )
        require(all(n.exit_code() == 259 for n in natives))
        require(control._listeners(launch["port"]) == {launch["host"]["pid"]})
        stop_value = {
            "contract": "public-monitor-bridge-stop/v1",
            "run_id": directory.name,
            "binding_sha256": binding.seal,
            "launch_sha256": launch_sha,
            "ready_sha256": ready_sha,
            "nonce": launch["nonce"],
            "command_id": command["command_id"],
        }
        if (directory / "STOP").exists():
            saved, stop_sha = control._read(directory / "STOP")
            require(saved == stop_value)
        else:
            stop_sha = control._write(directory / "STOP", stop_value)
        deadline = time.monotonic() + timeout
        require(all(n.wait(deadline) == 0 for n in natives))
    require(
        all(n.cleanup_confirmed is True for n in natives) and not control._listeners(launch["port"])
    )
    result, result_sha = control._read(directory / "result.json")
    require(
        result
        == {
            "contract": "public-monitor-bridge-result/v1",
            "status": "stopped",
            "run_id": directory.name,
            "launch_sha256": launch_sha,
            "ready_sha256": ready_sha,
            "stop_sha256": stop_sha,
            "requests_drained": True,
            "helpers_drained": True,
            "listener_closed": True,
            "recorded_at": result.get("recorded_at"),
        }
    )
    require(
        control.clock(launch["created_at"])
        <= control.clock(result["recorded_at"])
        <= control.clock(now())
    )
    completed = {
        "contract": "public-monitor-bridge-completed/v1",
        "run_id": directory.name,
        "result_sha256": result_sha,
        "host_exit_code": 0,
        "launcher_exit_code": 0 if launch["launcher"] else None,
        "native_handles_closed": True,
        "port_released": True,
    }
    control._write(directory / "completed.json", completed)
    require(
        read_active(binding) == original
        and control._read(binding.root / "bridge-active.json")[1] == index_sha
    )
    os.rename(binding.root / "bridge-active.json", directory / "normal-active.json")
    return completed


def status(root):
    binding = load(root, current=False)
    state = desired(binding)
    if not (binding.root / "bridge-active.json").exists():
        return {"status": "offline", "desired": state}
    _, launch, _, _ = read_active(binding)
    try:
        with control.NativeProcess(launch["host"]["pid"]) as native:
            running = native.identity == launch["host"] and native.exit_code() == 259
        require(native.cleanup_confirmed is True)
        return {"status": "running" if running else "orphaned", "desired": state}
    except Exception:
        return {"status": "unconfirmed", "desired": state}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "operation", choices=("prepare", "run", "resume", "status", "stop", "test-fault")
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--mode", choices=("exit",))
    args = parser.parse_args(argv)
    try:
        if args.operation == "prepare":
            require(args.input is not None)
            value, _ = control._read(args.input)
            binding = prepare(args.root, value)
            result = {"status": "prepared", "binding_sha256": binding.seal}
        elif args.operation == "resume":
            result = set_desired(load(args.root), "running")
        elif args.operation == "run":
            result = run(args.root)
        elif args.operation == "stop":
            result = stop(args.root)
        elif args.operation == "status":
            result = status(args.root)
        else:
            binding = load(args.root)
            require(binding.config["test"] is True and args.mode == "exit")
            directory, _, launch_sha, _ = read_active(binding)
            control._write(
                directory / "TEST-FAULT",
                {
                    "contract": "public-monitor-bridge-test-fault/v1",
                    "launch_sha256": launch_sha,
                    "mode": "exit",
                },
            )
            result = {"status": "requested"}
        print(encode(result).decode(), flush=True)
        return 0
    except Exception:
        print('{"status":"unconfirmed","code":"PUBLIC_BRIDGE_UNCONFIRMED"}', flush=True)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
