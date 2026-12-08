"""Passive, bounded multi-day observations. This module never supervises a process.

Only the two normal local GETs are available. HTTP entity bytes are retained as
base64, with their actual length/hash and completeness, in immutable receipts.
Reports deliberately require human review and never automatically turn green.
"""

import base64
import contextlib
import hashlib
import http.client
import json
import os
import re
import stat
import time
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from laicai.market import monitor_runtime_host as host
from laicai.market.monitor_windows import StoreLease
from laicai.platform import local_control as control

MAX_BYTES = 128 * 1024 * 1024
MAX_RECORDS = 8192
RECORD_CAP = 1024 * 1024
BODY_CAP = 256 * 1024
HEADER_CAP = 16 * 1024
SMALL_CAP = 32768
RESERVATION = RECORD_CAP + 2 * SMALL_CAP
CHINA = timezone(timedelta(hours=8))
PATHS = ("/api/v1/runtime", "/api/v1/monitor")
NAME = re.compile(r"([0-9]{8})-([0-9a-f]{32})\.json\Z")
RUNTIME_KEYS = {
    "contract",
    "scope",
    "schema_revision",
    "source_fingerprint",
    "database_target_fingerprint",
    "access_policy_fingerprint",
    "api_instance_id",
    "started_at",
}
MONITOR_KEYS = {
    "contract",
    "checked_at",
    "quote_status",
    "fresh_until",
    "poll_interval_seconds",
    "source_id",
    "last_error_code",
    "instruments",
    "rules",
    "alerts",
    "alert_limit",
    "has_more_alerts",
    "collection_interval_seconds",
    "time_policy",
    "last_success_at",
    "next_expected_check_at",
    "snapshot_expires_at",
    "availability",
}
INSTRUMENT_KEYS = {
    "instrument_id",
    "name",
    "last_price",
    "previous_close",
    "quote_at",
    "received_at",
    "fresh_until",
    "snapshot_expires_at",
    "availability",
    "reason",
}


def quote_anchor(row, skew):
    quote, received = instant(row["quote_at"]), instant(row["received_at"])
    if not skew:
        require(quote <= received)
        return quote
    require(row["clock_policy"] in {"strict-source-clock/v1", "source-clock-skew-60s/v1"})
    tolerant = row["clock_policy"] == "source-clock-skew-60s/v1"
    require(quote <= received + timedelta(seconds=60 if tolerant else 0))
    return min(quote, received) if tolerant else quote


class ObservationRejected(ValueError):
    def __init__(self):
        super().__init__("MONITOR_STABILITY_UNCONFIRMED")


def require(value):
    if not value:
        raise ObservationRejected()


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def now():
    return datetime.now(UTC)


def instant(value):
    require(type(value) is str and len(value) <= 32)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(parsed.utcoffset() == timedelta(0))
    return parsed


def strict_json(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value)
            value[key] = item
        return value

    def invalid(_value):
        raise ObservationRejected()

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)


def child(root, name, *, create):
    path = control._unlinked(Path(root) / name)
    return control._private(path, create=create and not path.exists())


def read(path, cap=SMALL_CAP):
    control._unlinked(path)
    before = path.stat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= cap)
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(cap + 1)
        after = os.fstat(stream.fileno())
    require(
        (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        == (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
        == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
    )
    later = path.stat()
    require(
        (later.st_dev, later.st_ino, later.st_size, later.st_mtime_ns, later.st_nlink)
        == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, 1)
    )
    require(len(raw) == before.st_size)
    return strict_json(raw), digest(raw), len(raw)


def write(path, value):
    raw = encode(value)
    control._unlinked(path)
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return digest(raw), len(raw)


def identity(binding, supervision_id, generation_id):
    """Original metadata only; no secret decryption, source, SQL or business reads."""
    require(control.ID.fullmatch(supervision_id) and control.ID.fullmatch(generation_id))
    root = binding.root
    supervision = root / "supervisions" / supervision_id
    sup, sup_hash, _ = read(supervision / "launch.json")
    control.closed(
        sup,
        {
            "contract",
            "root",
            "supervision_id",
            "deployment_id",
            "deployment_sha256",
            "host",
            "launcher",
            "host_wmi",
            "launcher_wmi",
            "nonce",
            "created_at",
            "ports",
        },
    )
    require(sup["contract"] == "monitor-supervision/v1" and sup["root"] == str(root))
    require(
        sup["supervision_id"] == supervision_id and sup["deployment_id"] == binding.deployment_id
    )
    require(sup["deployment_sha256"] == binding.deployment_seal)
    directory = supervision / "generations" / generation_id
    generation, generation_hash, _ = read(directory / "launch.json")
    ready, generation_ready_hash, _ = read(directory / "ready.json")
    control.closed(
        generation,
        {
            "contract",
            "generation_id",
            "supervision_sha256",
            "deployment_sha256",
            "launcher",
            "job_atomic",
            "created_at",
        },
    )
    control.closed(
        ready,
        {
            "contract",
            "deployment_sha256",
            "ticket",
            "wmi",
            "recorded_at",
            "postmaster_sha256",
        },
    )
    require(
        type(ready["postmaster_sha256"]) is str
        and control.HASH.fullmatch(ready["postmaster_sha256"])
    )
    require(generation["contract"] == "monitor-supervisor-generation/v1")
    require(generation["generation_id"] == generation_id and generation["job_atomic"] is True)
    require(generation["supervision_sha256"] == sup_hash)
    require(generation["deployment_sha256"] == binding.deployment_seal)
    ticket = host.read_run(root)
    launch, runtime_ready = ticket[3], ticket[5]
    require(launch["contract"] == "monitor-runtime-launch/v3")
    require(launch["deployment_id"] == binding.deployment_id)
    require(launch["deployment_sha256"] == binding.deployment_seal)
    require(launch["supervision_id"] == supervision_id and launch["generation_id"] == generation_id)
    require(generation["launcher"] == (launch["launcher"] or launch["host"]))
    signature = {
        "active_sha256": ticket[2],
        "launch_sha256": ticket[4],
        "ready_sha256": ticket[6],
        "run_id": ticket[1].name,
    }
    require(ready["contract"] == "monitor-generation-ready/v1")
    require(ready["deployment_sha256"] == binding.deployment_seal and ready["ticket"] == signature)
    roles = {
        "supervisor": sup["host"],
        "supervisor_launcher": sup["launcher"],
        "host": launch["host"],
        "host_launcher": launch["launcher"],
        "postgres": runtime_ready["postgres"],
        "relay_server": runtime_ready["relay"]["server"],
        "relay_launcher": runtime_ready["relay"]["launcher"],
    }
    for value in roles.values():
        if value is not None:
            control._native(value)
    return {
        "supervision_sha256": sup_hash,
        "generation_sha256": generation_hash,
        "generation_ready_sha256": generation_ready_hash,
        "postmaster_sha256": ready["postmaster_sha256"],
        "ticket": signature,
        "host_created_at": launch["created_at"],
        "roles": roles,
    }


def native_snapshot(expected, handles, port):
    result = {}
    for name, value in expected["roles"].items():
        if value is None:
            result[name] = None
        else:
            native = handles[value["pid"]]
            require(native.identity == value and native.exit_code() == 259)
            result[name] = {"identity": native.identity, "exit_code": 259}
    require(control._listeners(port) == {expected["roles"]["host"]["pid"]})
    return result


def http_read(port, path):
    require(type(port) is int and 1024 <= port <= 65535 and path in PATHS)
    headers = [
        ["Host", f"127.0.0.1:{port}"],
        ["Accept", "application/json"],
        ["Accept-Encoding", "identity"],
        ["Connection", "close"],
    ]
    result = {
        "contract": "monitor-stability-http/v1",
        "method": "GET",
        "path": path,
        "host": "127.0.0.1",
        "port": port,
        "request_headers": headers,
        "started_at": now().isoformat(),
        "finished_at": None,
        "peer": None,
        "status": None,
        "headers": [],
        "headers_complete": False,
        "body_complete": False,
        "body_base64": "",
        "body_bytes": 0,
        "body_sha256": digest(b""),
        "error_code": None,
        "connection_close_confirmed": False,
    }
    connection, chunks, size = None, [], 0
    try:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        connection.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
        for key, value in headers:
            connection.putheader(key, value)
        connection.endheaders()
        result["peer"] = list(connection.sock.getpeername())
        response = connection.getresponse()
        result["status"] = response.status
        for pair in response.getheaders():
            if len(encode(result["headers"] + [list(pair)])) > HEADER_CAP:
                raise ObservationRejected()
            result["headers"].append(list(pair))
        result["headers_complete"] = True
        deadline = time.monotonic() + 2
        while True:
            require(time.monotonic() < deadline)
            chunk = response.read1(min(8192, BODY_CAP + 1 - size))
            if not chunk:
                result["body_complete"] = True
                break
            chunks.append(chunk)
            size += len(chunk)
            require(size <= BODY_CAP)
    except Exception:
        result["error_code"] = "HTTP_READ_UNCONFIRMED"
    finally:
        if connection is not None:
            try:
                connection.close()
                result["connection_close_confirmed"] = True
            except Exception:
                result["error_code"] = "HTTP_CLOSE_UNCONFIRMED"
        raw = b"".join(chunks)[:BODY_CAP]
        result.update(
            body_base64=base64.b64encode(raw).decode("ascii"),
            body_bytes=len(raw),
            body_sha256=digest(raw),
            finished_at=now().isoformat(),
        )
    return result


def http_body(value, path, policy):
    require(value["contract"] == "monitor-stability-http/v1" and value["path"] == path)
    require(value["method"] == "GET" and value["host"] == "127.0.0.1")
    require(value["port"] == policy["local_port"])
    require(value["peer"] == ["127.0.0.1", policy["local_port"]])
    require(
        not any(key.lower() in {"cookie", "authorization"} for key, _ in value["request_headers"])
    )
    raw = base64.b64decode(value["body_base64"], validate=True)
    require(len(raw) == value["body_bytes"] <= BODY_CAP and digest(raw) == value["body_sha256"])
    require(value["status"] == 200 and value["error_code"] is None)
    require(value["body_complete"] is True and value["headers_complete"] is True)
    require(value["connection_close_confirmed"] is True)
    headers = [(key.lower(), item) for key, item in value["headers"]]
    require([item for key, item in headers if key == "cache-control"] == ["no-store"])
    require(not any(key == "set-cookie" for key, _ in headers))
    require(all(item.lower() == "identity" for key, item in headers if key == "content-encoding"))
    require(
        any(
            key == "content-type" and item.split(";", 1)[0] == "application/json"
            for key, item in headers
        )
    )
    return strict_json(raw)


def assess(record, policy):
    result = {
        "classification": "unconfirmed",
        "violations": [],
        "source_error_code": None,
        "source_day": None,
        "window": None,
        "sample_key": None,
        "runtime_identity": None,
        "clocks": None,
        "recovery_cooldown": None,
    }
    try:
        require(record["native_handles_closed"] is True)
        require(record["identity_before"] == record["identity_after"])
        require(record["native_before"] == record["native_after"])
        require(record["identity_before"] is not None)
        require(type(record["native_before"]) is dict)
        require(set(record["native_before"]) == set(record["identity_before"]["roles"]))
        for role, expected in record["identity_before"]["roles"].items():
            if expected is None:
                require(record["native_before"][role] is None)
            else:
                control._native(expected)
                require(record["native_before"][role] == {"identity": expected, "exit_code": 259})
        responses = record["http"]
        require(len(responses) == 2)
        runtime = http_body(responses[0], PATHS[0], policy)
        require(set(runtime) == RUNTIME_KEYS and runtime["contract"] == "local-runtime/v2")
        require(runtime["scope"] == "api_process")
        require(runtime["schema_revision"] == policy["schema_revision"])
        require(runtime["source_fingerprint"] == policy["source_fingerprint"])
        require(str(UUID(runtime["api_instance_id"])) == runtime["api_instance_id"])
        for key in (
            "source_fingerprint",
            "database_target_fingerprint",
            "access_policy_fingerprint",
        ):
            require(type(runtime[key]) is str and control.HASH.fullmatch(runtime[key]))
        require(
            instant(record["identity_before"]["host_created_at"])
            <= instant(runtime["started_at"])
            <= instant(responses[0]["finished_at"])
        )
        result["runtime_identity"] = runtime
        value = http_body(responses[1], PATHS[1], policy)
        require(policy["schema_revision"] in {"0051_intraday_monitor", "0052_intraday_clock_skew"})
        skew = policy["schema_revision"] == "0052_intraday_clock_skew"
        require(set(value) == MONITOR_KEYS | ({"max_future_skew_seconds"} if skew else set()))
        require(value["contract"] == ("intraday-monitor/v3" if skew else "intraday-monitor/v2"))
        if skew:
            require(
                type(value["max_future_skew_seconds"]) is int
                and value["max_future_skew_seconds"] == 60
            )
        require(
            value["collection_interval_seconds"] == 300 and value["poll_interval_seconds"] == 60
        )
        require(
            value["time_policy"]
            == ("five-minute-snapshot-skew60/v1" if skew else "five-minute-snapshot/v1")
        )
        checked = instant(value["checked_at"])
        require(checked <= instant(responses[1]["finished_at"]))
        result["clocks"] = {
            key: value[key]
            for key in (
                "checked_at",
                "last_success_at",
                "next_expected_check_at",
                "snapshot_expires_at",
                "fresh_until",
            )
        }
        rows = value["instruments"]
        require(type(rows) is list and len(rows) <= 32)
        result["clocks"]["instruments"] = [
            {
                key: row[key]
                for key in (
                    "instrument_id",
                    "availability",
                    "quote_at",
                    "received_at",
                    "fresh_until",
                    "snapshot_expires_at",
                    "last_price",
                )
            }
            for row in rows
        ]
        require(len({row["instrument_id"] for row in rows}) == len(rows))
        for row in rows:
            require(
                set(row)
                == INSTRUMENT_KEYS | ({"clock_policy", "last_known_quote"} if skew else set())
            )
            quote_anchor(row, skew)
            if skew:
                old = row["last_known_quote"]
                if old is not None:
                    require(
                        set(old)
                        == {
                            "price",
                            "previous_close",
                            "quote_at",
                            "received_at",
                            "source_id",
                            "clock_policy",
                            "fresh_until",
                            "snapshot_expires_at",
                        }
                    )
                    require(old["source_id"] == value["source_id"])
                    require(
                        all(
                            old[key] == row[key]
                            for key in ("quote_at", "received_at", "clock_policy", "fresh_until")
                        )
                    )
                    require(
                        type(old["price"]) is str
                        and Decimal(old["price"]).is_finite()
                        and Decimal(old["price"]) > 0
                    )
                    require(
                        instant(old["snapshot_expires_at"])
                        == instant(old["received_at"]) + timedelta(seconds=330)
                    )
            for key in ("quote_at", "received_at", "fresh_until", "snapshot_expires_at"):
                instant(row[key])
            if row["availability"] != "snapshot":
                require(row["last_price"] is None and row["previous_close"] is None)
        for key in (
            "last_success_at",
            "next_expected_check_at",
            "snapshot_expires_at",
            "fresh_until",
        ):
            if value[key] is not None:
                instant(value[key])
        for key in ("rules", "alerts"):
            require(type(value[key]) is list and len(value[key]) <= (100 if key == "rules" else 50))
        if value["source_id"] is not None:
            require(value["source_id"] == policy["source_id"])
        if value["last_error_code"] == "INTRADAY_AWAITING_SOURCE":
            require(value["availability"] == "waiting")
            result["classification"] = "waiting"
        elif value["last_error_code"] is not None:
            require(
                value["last_error_code"]
                in {
                    "INTRADAY_SOURCE_UNAVAILABLE",
                    "INTRADAY_SOURCE_INVALID",
                    "INTRADAY_SOURCE_CLOCK_INVALID",
                    "INTRADAY_SOURCE_STALE",
                    "INTRADAY_SOURCE_DENIED",
                    "INTRADAY_SOURCE_RATE_LIMITED",
                    "INTRADAY_RECEIPT_EXPIRED",
                    "INTRADAY_SOURCE_CLOCK_CONFLICT",
                    "INTRADAY_UNAVAILABLE",
                }
            )
            result.update(
                classification="source_failure", source_error_code=value["last_error_code"]
            )
        elif (
            value["availability"] == "scheduled"
            and rows
            and all(row["availability"] == "closed" for row in rows)
        ):
            require(value["source_id"] == policy["source_id"])
            require(value["quote_status"] == "ready" and value["last_success_at"] is not None)
            require(
                all(row["last_price"] is None and row["previous_close"] is None for row in rows)
            )
            result["classification"] = "closed"
        elif value["availability"] == "scheduled" and value["quote_status"] == "ready" and rows:
            require(value["source_id"] == policy["source_id"])
            success = instant(value["last_success_at"])
            require(success <= checked)
            samples = []
            for row in rows:
                if row["availability"] == "closed":
                    require(row["last_price"] is None)
                    continue
                require(row["availability"] == "snapshot")
                require(
                    type(row["last_price"]) is str
                    and re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,8})?", row["last_price"])
                )
                require(Decimal(row["last_price"]) > 0)
                received = instant(row["received_at"])
                expiry = instant(row["snapshot_expires_at"])
                anchor = quote_anchor(row, skew)
                require(received <= success and received < anchor + timedelta(seconds=180))
                require(expiry <= min(received, success) + timedelta(seconds=330))
                require(
                    checked < expiry
                    and instant(row["fresh_until"]) == anchor + timedelta(seconds=180)
                )
                samples.append((row["instrument_id"], row["quote_at"], row["received_at"]))
            require(samples)
            fresh = all(
                checked < quote_anchor(row, skew) + timedelta(seconds=180)
                for row in rows
                if row["availability"] == "snapshot"
            )
            result["classification"] = "fresh_source_sample" if fresh else "historical_snapshot"
            dates = {instant(quote).astimezone(CHINA).date().isoformat() for _, quote, _ in samples}
            if (
                fresh
                and len(dates) == 1
                and next(iter(dates)) == checked.astimezone(CHINA).date().isoformat()
            ):
                result["source_day"] = next(iter(dates))
                minute = checked.astimezone(CHINA).hour * 60 + checked.astimezone(CHINA).minute
                result["window"] = (
                    "morning"
                    if 570 <= minute < 690
                    else "afternoon"
                    if 780 <= minute < 897
                    else "outside_windows"
                )
                result["sample_key"] = digest(encode([value["last_success_at"], samples]))
        elif value["availability"] in {"waiting", "unconfigured", "overdue", "unavailable"}:
            result["classification"] = value["availability"]
            require(
                all(row["last_price"] is None and row["previous_close"] is None for row in rows)
            )
        else:
            raise ObservationRejected()
        for event in value["alerts"]:
            require(type(event.get("active")) is bool)
            if event["active"]:
                require(result["classification"] == "fresh_source_sample")
                require(checked < instant(event["valid_until"]))
        declared = record["declared_cooldown_until"]
        if declared is not None and checked < instant(declared):
            result["recovery_cooldown"] = {
                "until": declared,
                "provenance": "supervisor_declared_not_independently_proven",
            }
    except Exception:
        result["violations"].append("OBSERVATION_ADMISSION_UNCONFIRMED")
        result["classification"] = "unconfirmed"
    return result


def policy_for(binding, interval):
    require(interval in (60, 300) and type(interval) is int)
    provider = binding.effective_document["relay"].get("provider", "efinance")
    require(provider in {"efinance", "tencent"})
    return {
        "contract": "monitor-stability-policy/v1",
        "deployment_id": binding.deployment_id,
        "deployment_sha256": binding.deployment_seal,
        "profile_id": binding.root.name,
        "source_fingerprint": binding.effective_source_hash,
        "schema_revision": binding.effective_document.get("schema_revision", host.profile.REVISION),
        "source_id": "tencent-local-monitor-v1"
        if provider == "tencent"
        else "efinance-eastmoney-local-v1",
        "local_port": binding.bootstrap["local_port"],
        "interval_seconds": interval,
        "target_source_days": 3,
        "required_windows": ["morning", "afternoon"],
        "window_timezone": "Asia/Shanghai",
        "automatic_verification": False,
        "verification_policy": "manual_review_of_actual_days_and_continuous_windows",
        "max_bytes": MAX_BYTES,
        "max_records": MAX_RECORDS,
    }


def state(directory, policy_hash):
    allowed = {"policy.json", "head.json", "store.lease", "observations"}
    for number, path in enumerate(directory.iterdir(), 1):
        require(number <= len(allowed) and path.name in allowed)
    observations = child(directory, "observations", create=False)
    names, total = [], 0
    for count, path in enumerate(observations.iterdir(), 1):
        require(count <= MAX_RECORDS and NAME.fullmatch(path.name))
        control._unlinked(path)
        info = path.stat()
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= RECORD_CAP
        )
        total += info.st_size
        require(total <= MAX_BYTES)
        names.append(path.name)
    names.sort()
    require(all(int(NAME.fullmatch(name)[1]) == i for i, name in enumerate(names)))
    head_path = directory / "head.json"
    head = None
    if names:
        head, _, _ = read(head_path)
        require(
            set(head)
            == {
                "contract",
                "policy_sha256",
                "count",
                "records_bytes",
                "last_record",
                "last_record_sha256",
            }
        )
        require(
            head["contract"] == "monitor-stability-head/v1" and head["policy_sha256"] == policy_hash
        )
        require(type(head["count"]) is int and head["count"] == len(names))
        require(type(head["records_bytes"]) is int and head["records_bytes"] == total)
        require(head["last_record"] == names[-1])
        require(read(observations / names[-1], RECORD_CAP)[1] == head["last_record_sha256"])
    else:
        require(not head_path.exists())
    return observations, names, total, head


def observe(
    binding, supervision_id, generation_id, *, interval_seconds=300, recovery_cooldown_until=None
):
    """The supervisor may ignore any stopped/unconfirmed return; collector is untouched."""
    result = {"status": "observer_unconfirmed", "deployment_id": binding.deployment_id}
    try:
        require(
            control.ID.fullmatch(binding.deployment_id)
            and control.HASH.fullmatch(binding.deployment_seal)
        )
        root = control._private(binding.root)
        directory = child(child(root, "stability", create=True), binding.deployment_id, create=True)
        with StoreLease(directory):
            policy = policy_for(binding, interval_seconds)
            path = directory / "policy.json"
            if not path.exists():
                write(path, policy)
            require(encode(read(path)[0]) == encode(policy))
            policy_hash = read(path)[1]
            child(directory, "observations", create=True)
            observations, names, total, head = state(directory, policy_hash)
            if len(names) >= MAX_RECORDS or total + RESERVATION > MAX_BYTES:
                return dict(result, status="observer_stopped_capacity")
            if recovery_cooldown_until is not None:
                instant(recovery_cooldown_until)
            observation_id = uuid4().hex
            record = {
                "contract": "monitor-stability-observation/v1",
                "observation_id": observation_id,
                "sequence": len(names),
                "policy_sha256": policy_hash,
                "previous_sha256": None if head is None else head["last_record_sha256"],
                "supervision_id": supervision_id,
                "generation_id": generation_id,
                "started_at": now().isoformat(),
                "finished_at": None,
                "declared_cooldown_until": recovery_cooldown_until,
                "identity_before": None,
                "identity_after": None,
                "native_before": None,
                "native_after": None,
                "native_handles_closed": False,
                "http": [],
                "error_code": None,
            }
            write(
                directory / "pending.json",
                {
                    key: record[key]
                    for key in (
                        "contract",
                        "observation_id",
                        "sequence",
                        "policy_sha256",
                        "started_at",
                    )
                },
            )
            handles = {}
            try:
                expected = identity(binding, supervision_id, generation_id)
                record["identity_before"] = expected
                with contextlib.ExitStack() as stack:
                    for value in expected["roles"].values():
                        if value is not None and value["pid"] not in handles:
                            handles[value["pid"]] = stack.enter_context(
                                control.NativeProcess(value["pid"])
                            )
                    record["native_before"] = native_snapshot(
                        expected, handles, policy["local_port"]
                    )
                    for target in PATHS:
                        record["http"].append(http_read(policy["local_port"], target))
                    record["identity_after"] = identity(binding, supervision_id, generation_id)
                    require(record["identity_after"] == expected)
                    record["native_after"] = native_snapshot(
                        expected, handles, policy["local_port"]
                    )
                record["native_handles_closed"] = all(
                    n.cleanup_confirmed is True for n in handles.values()
                )
            except Exception:
                record["error_code"] = "GENERATION_OR_HTTP_UNCONFIRMED"
            record["finished_at"] = now().isoformat()
            record["assessment"] = assess(record, policy)
            raw = encode(record)
            require(len(raw) <= RECORD_CAP and total + len(raw) + SMALL_CAP <= MAX_BYTES)
            filename = f"{len(names):08d}-{observation_id}.json"
            record_hash, size = write(directory / "receipt.pending", record)
            os.rename(directory / "receipt.pending", observations / filename)
            new_head = {
                "contract": "monitor-stability-head/v1",
                "policy_sha256": policy_hash,
                "count": len(names) + 1,
                "records_bytes": total + size,
                "last_record": filename,
                "last_record_sha256": record_hash,
            }
            write(directory / "head.pending", new_head)
            os.replace(directory / "head.pending", directory / "head.json")
            require(read(directory / "head.json")[0] == new_head)
            (directory / "pending.json").unlink()
            return dict(
                result,
                status="observed",
                observation_id=observation_id,
                receipt_file=str(observations / filename),
                receipt_sha256=record_hash,
                assessment=record["assessment"],
            )
    except Exception:
        return result


def report(root, deployment_id):
    """Reopen the complete bounded prefix offline. No automatic multi-day pass."""
    result = {
        "contract": "monitor-stability-report/v1",
        "status": "pending",
        "deployment_id": deployment_id,
        "automatic_verification": False,
        "target_source_days": 3,
        "observations": 0,
        "observed_days": [],
        "clockgaps": [],
        "sourceerrors": [],
        "closed_observations": [],
        "recovery_cooldowns": [],
        "violations": [],
        "generations": [],
        "pending_reasons": ["ACTUAL_MULTI_DAY_WINDOWS_REQUIRE_MANUAL_REVIEW"],
        "limitations": (
            "GET receipt time never renews source clocks; runtime hashes are frozen API identity, "
            "not SQL/source provenance. No weekday-based trading calendar or automatic green."
        ),
    }
    try:
        require(type(deployment_id) is str and control.ID.fullmatch(deployment_id))
        directory = child(
            child(control._private(Path(root)), "stability", create=False),
            deployment_id,
            create=False,
        )
        with StoreLease(directory):
            policy, policy_hash, _ = read(directory / "policy.json")
            require(
                policy["deployment_id"] == deployment_id
                and policy["automatic_verification"] is False
            )
            observations, names, _, _ = state(directory, policy_hash)
            result["observations"] = len(names)
            days, prior, previous_hash, runtime_by_generation = {}, None, None, {}
            for sequence, name in enumerate(names):
                value, record_hash, _ = read(observations / name, RECORD_CAP)
                require(value["sequence"] == sequence and value["policy_sha256"] == policy_hash)
                require(
                    value["previous_sha256"] == previous_hash
                    and value["observation_id"] == NAME.fullmatch(name)[2]
                )
                previous_hash = record_hash
                checked = instant(value["started_at"])
                require(checked <= instant(value["finished_at"]))
                assessment = assess(value, policy)
                require(encode(assessment) == encode(value["assessment"]))
                result["violations"].extend(
                    {"observation_id": value["observation_id"], "code": code}
                    for code in assessment["violations"]
                )
                if prior is not None:
                    delta = (checked - instant(prior["started_at"])).total_seconds()
                    if delta < 0:
                        result["violations"].append(
                            {
                                "observation_id": value["observation_id"],
                                "code": "OBSERVATION_CLOCK_REVERSED",
                            }
                        )
                    elif delta >= policy["interval_seconds"] * 2:
                        result["clockgaps"].append(
                            {
                                "previous_observation_id": prior["observation_id"],
                                "observation_id": value["observation_id"],
                                "elapsed_seconds": delta,
                                "expected_interval_seconds": policy["interval_seconds"],
                                "semantics": "observation gap, not a source collection SLA",
                            }
                        )
                prior = value
                generation = [value["supervision_id"], value["generation_id"]]
                if generation not in result["generations"]:
                    result["generations"].append(generation)
                runtime = assessment["runtime_identity"]
                if runtime is not None:
                    key = tuple(generation)
                    if key in runtime_by_generation and runtime_by_generation[key] != runtime:
                        result["violations"].append(
                            {
                                "observation_id": value["observation_id"],
                                "code": "GENERATION_RUNTIME_CHANGED",
                            }
                        )
                    runtime_by_generation[key] = runtime
                if assessment["source_error_code"]:
                    result["sourceerrors"].append(
                        {
                            "observation_id": value["observation_id"],
                            "code": assessment["source_error_code"],
                        }
                    )
                if assessment["classification"] == "closed":
                    result["closed_observations"].append(value["observation_id"])
                if assessment["recovery_cooldown"] is not None:
                    result["recovery_cooldowns"].append(
                        {
                            "observation_id": value["observation_id"],
                            **assessment["recovery_cooldown"],
                        }
                    )
                day = assessment["source_day"]
                if day is not None and not assessment["violations"]:
                    summary = days.setdefault(
                        day,
                        {
                            "date": day,
                            "observations": 0,
                            "sample_keys": [],
                            "windows": {
                                key: [] for key in ("morning", "afternoon", "outside_windows")
                            },
                        },
                    )
                    summary["observations"] += 1
                    if assessment["sample_key"] not in summary["sample_keys"]:
                        summary["sample_keys"].append(assessment["sample_key"])
                    summary["windows"][assessment["window"]].append(
                        {
                            "sequence": sequence,
                            "observed_at": value["started_at"],
                            "sample_key": assessment["sample_key"],
                            "clocks": assessment["clocks"],
                        }
                    )
            for summary in days.values():
                summary["continuous_windows"] = {}
                for window, entries in summary["windows"].items():
                    segments = []
                    previous_entry = None
                    for entry in entries:
                        continues = previous_entry is not None and (
                            entry["sequence"] == previous_entry["sequence"] + 1
                            and timedelta(0)
                            <= instant(entry["observed_at"])
                            - instant(previous_entry["observed_at"])
                            < timedelta(seconds=2 * policy["interval_seconds"])
                        )
                        if not continues:
                            segments.append(
                                {
                                    "first_observed_at": entry["observed_at"],
                                    "last_observed_at": entry["observed_at"],
                                    "observations": 0,
                                    "sample_keys": [],
                                }
                            )
                        segment = segments[-1]
                        segment["observations"] += 1
                        segment["last_observed_at"] = entry["observed_at"]
                        if entry["sample_key"] not in segment["sample_keys"]:
                            segment["sample_keys"].append(entry["sample_key"])
                        previous_entry = entry
                    summary["continuous_windows"][window] = segments
            result["observed_days"] = [days[key] for key in sorted(days)]
            result["policy"] = policy
            if len(days) < 3:
                result["pending_reasons"].append("FEWER_THAN_THREE_ACTUAL_SOURCE_DAYS")
            if result["clockgaps"]:
                result["pending_reasons"].append("OBSERVATION_GAPS_REQUIRE_REVIEW")
            if result["violations"]:
                result["pending_reasons"].append("EVIDENCE_VIOLATIONS")
    except Exception:
        result["violations"].append({"code": "OBSERVATION_PREFIX_UNCONFIRMED"})
    return result
