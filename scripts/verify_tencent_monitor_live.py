"""Finite real-Tencent acceptance in one newly prepared owned TEST profile.

No source IO occurs before explicit --run/--root. This runner never changes
quotes, clocks, cadence or thresholds after the initial grid is frozen. The
first post-command sample establishes baselines; only later samples may cross.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
SOURCE = "tencent-local-monitor-v1"
IDS = ("ETF:SH.510300", "STOCK:SH.600519")
CHINA = timezone(timedelta(hours=8))
TARGET_DIRECTIONS = ("any", "cross_below")


class Rejected(ValueError):
    def __init__(self, code="LIVE_ACCEPTANCE_UNCONFIRMED"):
        self.code = code
        super().__init__(code)


def require(value, code="LIVE_ACCEPTANCE_UNCONFIRMED"):
    if not value:
        raise Rejected(code)


def now():
    return datetime.now(UTC).isoformat()


def instant(value):
    result = datetime.fromisoformat(value)
    require(result.utcoffset() == timedelta(0))
    return result


def raw_json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode("utf8")


def write(path, value):
    raw = value if type(value) is bytes else raw_json(value)
    with path.open("xb") as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def load_database_snapshot():
    """Resolve the reviewed sibling explicitly, including under Python -I."""
    source = REPO / "scripts/verify_intraday_monitor.py"
    spec = importlib.util.spec_from_file_location("owned_monitor_snapshot_helper", source)
    require(spec is not None and spec.loader is not None)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.database_snapshot


def text_price(value):
    return format(value, "f")


def frozen_grid(snapshot):
    """96 TEST side/direction combinations, frozen before later real observations."""
    rows = {item["instrument_id"]: item for item in snapshot["instruments"]}
    require(set(rows) == set(IDS))
    commands = []
    for identity, tick, radius in [(IDS[0], Decimal("0.001"), 8), (IDS[1], Decimal("0.01"), 4)]:
        center = Decimal(rows[identity]["last_price"])
        require(center > 0 and center % tick == 0)
        for step in range(-radius, radius):
            threshold = center + (Decimal(step) + Decimal("0.5")) * tick
            require(threshold > 0)
            for side in ("buy", "sell"):
                for direction in ("cross_above", "cross_below"):
                    commands.append(
                        {
                            "request_id": str(uuid4()),
                            "instrument_id": identity,
                            "side": side,
                            "direction": direction,
                            "threshold": text_price(threshold),
                        }
                    )
    require(len(commands) == 96)
    return commands


def fresh_snapshot(value):
    require(value["contract"] == "intraday-monitor/v2")
    require(value["source_id"] == SOURCE and value["quote_status"] == "ready")
    require(value["availability"] == "scheduled" and value["last_error_code"] is None)
    require(value["collection_interval_seconds"] == 300 and value["poll_interval_seconds"] == 60)
    require({row["instrument_id"] for row in value["instruments"]} == set(IDS))
    checked = instant(value["checked_at"])
    for row in value["instruments"]:
        quote, received = instant(row["quote_at"]), instant(row["received_at"])
        require(row["availability"] == "snapshot" and type(row["last_price"]) is str)
        require(
            quote <= received <= checked < quote + timedelta(seconds=180), "LIVE_SOURCE_NOT_CURRENT"
        )
        require(quote.astimezone(CHINA).date() == checked.astimezone(CHINA).date())
    return value


def oracle_cross(previous, current, rule):
    """Independent decimal oracle; no calls to the production crossed/projector."""
    before, after, threshold = (
        Decimal(previous["payload"]["price"]),
        Decimal(current["payload"]["price"]),
        Decimal(rule["threshold"]),
    )
    pclock, nclock = instant(previous["quote_at"]), instant(current["quote_at"])
    pr, nr = instant(previous["received_at"]), instant(current["received_at"])
    if not (
        previous["source_id"] == current["source_id"] == SOURCE
        and previous["instrument_id"] == current["instrument_id"] == rule["instrument_id"]
        and previous["payload"]["market_status"] == current["payload"]["market_status"] == "trading"
        and pclock < nclock
        and pclock >= instant(rule["updated_at"])
        and pclock.astimezone(CHINA).date() == nclock.astimezone(CHINA).date()
        and pclock <= pr < pclock + timedelta(seconds=180)
        and nclock <= nr < nclock + timedelta(seconds=180)
        and timedelta(0) < nr - pr <= timedelta(seconds=330)
    ):
        return False
    return (
        before < threshold <= after
        if rule["direction"] == "cross_above"
        else before > threshold >= after
    )


def matching_events(previous, current, rules, events):
    expected = {
        rule["id"]: rule
        for rule in rules
        if oracle_cross(previous[rule["instrument_id"]], current[rule["instrument_id"]], rule)
    }
    selected = [
        event for event in events if event["quote_id"] in {row["id"] for row in current.values()}
    ]
    actual = {event["rule_id"]: event for event in selected}
    require(len(selected) == len(actual), "LIVE_EVENT_ORACLE_MISMATCH")
    require(set(actual) == set(expected), "LIVE_EVENT_ORACLE_MISMATCH")
    for identity, event in actual.items():
        rule = expected[identity]
        before, after = previous[rule["instrument_id"]], current[rule["instrument_id"]]
        require(event["previous_quote_id"] == before["id"] and event["quote_id"] == after["id"])
        require(
            event["price"] == after["payload"]["price"] and event["threshold"] == rule["threshold"]
        )
        require(event["side"] == rule["side"] and event["direction"] == rule["direction"])
        require(
            instant(event["quote_at"]) == instant(after["quote_at"])
            and event["rule_version"] == rule["version"]
        )
    return list(actual.values())


def event_delta(previous_rows, current_rows, current_facts):
    """Bind every old SQL row exactly; only new quote IDs form this round.

    Ledger JSON is retained separately. These hashes cover the complete parsed
    row's canonical JSON bytes, not a claim to original SQL wire formatting.
    SQL row order is deliberately irrelevant.
    """

    def rows(values):
        result = {}
        for row in values:
            require(type(row) is dict and type(row.get("id")) is str)
            require(
                row["id"] == row["payload"]["id"] and row["id"] not in result,
                "LIVE_EVENT_HISTORY_MISMATCH",
            )
            result[row["id"]] = row
        return result

    previous, current = rows(previous_rows), rows(current_rows)
    require(set(previous) <= set(current), "LIVE_EVENT_HISTORY_MISMATCH")
    require(
        all(raw_json(row) == raw_json(current[key]) for key, row in previous.items()),
        "LIVE_EVENT_HISTORY_MISMATCH",
    )
    added = [row for key, row in current.items() if key not in previous]
    quote_ids = {row["id"] for row in current_facts.values()}
    require(
        all(row["payload"]["quote_id"] in quote_ids for row in added), "LIVE_EVENT_ROUND_MISMATCH"
    )
    evidence = {
        "contract": "tencent-live-event-history/v1",
        "canonical_previous_row_sha256": {
            key: hashlib.sha256(raw_json(row)).hexdigest() for key, row in previous.items()
        },
        "canonical_current_row_sha256": {
            key: hashlib.sha256(raw_json(row)).hexdigest() for key, row in current.items()
        },
        "preserved_event_ids": sorted(previous),
        "new_event_ids": [row["id"] for row in added],
        "current_quote_ids": sorted(quote_ids),
        "previous_rows_unchanged": True,
    }
    return [row["payload"] for row in added], evidence


def assess_crosses(previous, current, rules, events, *, target_direction="any"):
    """Validate all new events, then select this round's explicit target only."""
    require(target_direction in TARGET_DIRECTIONS)
    matched = matching_events(previous, current, rules, events)
    result = {"oracle_pairs": [], "real_events": [], "target_events": [], "non_target_events": []}
    for event in matched:
        before = previous[event["instrument_id"]]["payload"]["price"]
        after = current[event["instrument_id"]]["payload"]["price"]
        strict = (
            min(Decimal(before), Decimal(after))
            < Decimal(event["threshold"])
            < max(Decimal(before), Decimal(after))
        )
        selected = strict and (target_direction == "any" or event["direction"] == target_direction)
        result["oracle_pairs"].append(
            {
                "event_id": event["id"],
                "previous_price": before,
                "current_price": after,
                "threshold": event["threshold"],
                "strictly_between": strict,
                "previous_quote_id": event["previous_quote_id"],
                "quote_id": event["quote_id"],
                "side": event["side"],
                "direction": event["direction"],
                "target_selected": selected,
            }
        )
        if strict:
            result["real_events"].append(event)
            result["target_events" if selected else "non_target_events"].append(event)
    return result


def target_status(target_direction, target_events):
    require(target_direction in TARGET_DIRECTIONS)
    return (
        "real_source_and_cross_verified"
        if target_events
        else "source_fresh_cross_pending"
        if target_direction == "any"
        else "target_pending"
    )


def ticket_signature(ticket):
    """An immutable original control signature; no current source/SQL dependency."""
    return (
        str(ticket[0]),
        str(ticket[1]),
        ticket[2],
        ticket[4],
        ticket[6],
        hashlib.sha256(raw_json(ticket[3])).hexdigest(),
        hashlib.sha256(raw_json(ticket[5])).hexdigest(),
    )


def require_owned_run(ticket, child, natives, control):
    launch, ready = ticket[3], ticket[5]
    parent = launch["launcher"] if launch["launcher"] is not None else launch["host"]
    require(
        parent["pid"] == child.pid and child.poll() is None, "LIVE_ORIGINAL_LINEAGE_UNCONFIRMED"
    )
    require(
        natives[child.pid].identity["parent_pid"] == os.getpid(),
        "LIVE_ORIGINAL_LINEAGE_UNCONFIRMED",
    )
    anchors = [launch["host"], ready["postgres"], ready["relay"]["server"]]
    anchors.extend(
        item for item in (launch["launcher"], ready["relay"]["launcher"]) if item is not None
    )
    for expected in anchors:
        native = natives[expected["pid"]]
        require(
            native.identity == expected and native.exit_code() == 259,
            "LIVE_ORIGINAL_NATIVE_UNCONFIRMED",
        )
    owners = [
        launch["host"]["pid"],
        launch["host"]["pid"],
        ready["postgres"]["pid"],
        ready["relay"]["server"]["pid"],
    ]
    require(
        all(
            control._listeners(port) == {pid}
            for port, pid in zip(launch["ports"], owners, strict=True)
        ),
        "LIVE_ORIGINAL_PORT_UNCONFIRMED",
    )


def stop_original(root, original_ticket, child, natives, host, control):
    current = host.read_run(root)
    require(ticket_signature(current) == original_ticket, "LIVE_ORIGINAL_CONTROLS_CHANGED")
    require_owned_run(current, child, natives, control)
    return host.stop(root, timeout=30)


def latest_facts(records):
    facts = {}
    for row in records:
        identity = row["instrument_id"]
        if identity not in facts or instant(row["quote_at"]) > instant(facts[identity]["quote_at"]):
            facts[identity] = row
    require(set(facts) == set(IDS))
    return facts


def bind_sample(snapshot, facts, source):
    """Bind all source prices/clocks to SQL and the actual normal-API body."""
    require(
        source["batch"]["contract"] == "intraday-quotes/v1"
        and source["batch"]["source_id"] == SOURCE
    )
    batch = {item["instrument_id"]: item for item in source["batch"]["quotes"]}
    require(set(batch) == set(facts) == set(IDS))
    for item in snapshot["instruments"]:
        identity = item["instrument_id"]
        fact = facts[identity]
        original = batch[identity]
        require(set(fact["payload"]) == set(original), "LIVE_RAW_SQL_BINDING_UNCONFIRMED")
        require(
            all(
                instant(fact["payload"][key]) == instant(value)
                if key == "quote_at"
                else fact["payload"][key] == value
                for key, value in original.items()
            ),
            "LIVE_RAW_SQL_BINDING_UNCONFIRMED",
        )
        for view_key, quote_key in [
            ("last_price", "price"),
            ("previous_close", "previous_close"),
            ("name", "name"),
        ]:
            require(
                item[view_key] == fact["payload"][quote_key], "LIVE_SQL_HTTP_BINDING_UNCONFIRMED"
            )
        # SQL timestamp JSON may trim zero fractional digits. Compare exact UTC
        # instants, retaining both original byte representations in their files.
        require(
            instant(item["quote_at"]) == instant(fact["quote_at"])
            and instant(item["quote_at"]) == instant(fact["payload"]["quote_at"])
            and instant(item["received_at"]) == instant(fact["received_at"])
        )
        require(
            timedelta(0)
            <= instant(fact["received_at"]) - instant(source["received_at"])
            < timedelta(seconds=3),
            "LIVE_SOURCE_RECEIPT_BINDING_UNCONFIRMED",
        )


def own_profile(root):
    from laicai.market import monitor_runtime as profile
    from laicai.platform import local_control as control

    root, document, bootstrap, seal = profile.load_profile(root)
    intent = json.loads((root / "creation-intent.json").read_bytes())
    prepared = json.loads((root / "preparation-result.json").read_bytes())
    require(intent["test"] is True and intent["profile_id"] == root.name)
    require(
        control._same_path(root.parent, Path(os.environ["LOCALAPPDATA"]) / "LaicaiMonitorTests")
    )
    require(re.search(r"(?:^|_)test(?:_|$)", bootstrap["identity"]["database"]) is not None)
    require(bootstrap["identity"]["marker"] == "laicai-monitor-profile:" + root.name)
    require(
        prepared["status"] == "prepared"
        and prepared["initial_pg_smart_stop"] is True
        and type(prepared["initial_postgres_exit"]) is int
        and prepared["initial_postgres_exit"] == 0
    )
    require(
        document["contract"] == profile.PROFILE_V2 and document["relay"]["provider"] == "tencent"
    )
    require(
        not any((root / name).exists() for name in ("runs", "active.json", "running.lock")),
        "LIVE_NEW_TEST_PROFILE_REQUIRED",
    )
    require(timedelta(0) <= datetime.now(UTC) - instant(intent["created_at"]) < timedelta(hours=4))
    return root, document, bootstrap, seal


def ledger(raw, bootstrap):
    import psycopg
    from laicai.market import monitor_runtime as profile
    from laicai.platform.config import Settings

    profile.inspect_database(raw, bootstrap)
    settings = Settings(database_url=raw)
    with psycopg.connect(settings.psycopg_conninfo()) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        connection.execute("SET LOCAL TIME ZONE 'UTC'")
        result = {}
        for name in ("intraday_quotes", "intraday_rules", "intraday_events", "intraday_commands"):
            # The four identifiers above are fixed literals, never CLI/HTTP input.
            records = connection.execute(
                "SELECT row_to_json(t)::text FROM public." + name + " t"
            ).fetchall()
            result[name] = [json.loads(row[0]) for row in records]
    return result


def source_records(directory):
    records = []
    for path in sorted((directory / "relay/captures").glob("*/observation.json")):
        observation = json.loads(path.read_bytes())
        if observation["http_status"] != 200 or observation.get("batch") is None:
            continue
        body = path.with_name("response-body.bin").read_bytes()
        require(hashlib.sha256(body).hexdigest() == observation["body_sha256"])
        require(
            observation["body_complete"] is True and observation["batch"]["source_id"] == SOURCE
        )
        independent = {}
        for line in body.decode("gb18030", errors="strict").splitlines():
            match = re.fullmatch(r'v_(sh[0-9]{6})="([^"\r\n]*)";', line)
            require(match is not None)
            fields = match[2].split("~")
            require(len(fields) == 88 and match[1] in {"sh600519", "sh510300"})
            require(fields[2] == match[1][2:])
            identity = ("ETF:SH." if match[1] == "sh510300" else "STOCK:SH.") + fields[2]
            clock = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=CHINA)
            require(identity not in independent)
            independent[identity] = {
                "price": fields[3],
                "previous_close": fields[4],
                "quote_at": clock.astimezone(UTC).isoformat(),
            }
        require(set(independent) == set(IDS))
        for quote in observation["batch"]["quotes"]:
            require(
                all(
                    quote[key] == value
                    for key, value in independent[quote["instrument_id"]].items()
                )
            )
        records.append(
            {
                "observation_file": str(path),
                "observation_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "started_at": observation["started_at"],
                "received_at": observation["received_at"],
                "batch": observation["batch"],
            }
        )
    return sorted(records, key=lambda item: item["started_at"])


class HTTP:
    def __init__(self, output):
        import httpx

        # Avoid a test polling interval coinciding with server idle keepalive;
        # each normal-API request has its own connection, without a retry.
        self.client = httpx.Client(trust_env=False, timeout=5, headers={"Connection": "close"})
        self.output, self.count, self.latest = output, 0, None

    def request(self, base, path="/api/v1/monitor", body=None):
        self.count += 1
        stem = self.output / f"http-{self.count:04}"
        write(
            stem.with_suffix(".request.json"),
            {
                "url": base + path,
                "method": "GET" if body is None else "POST",
                "request_body": body,
                "started_at": now(),
                "timeout_seconds": 5,
                "connection": "close",
                "automatic_retry": False,
            },
        )
        try:
            response = (
                self.client.get(base + path)
                if body is None
                else self.client.post(base + path, json=body, headers={"Origin": base})
            )
        except Exception as exc:
            kind = type(exc).__name__
            allowed = {
                "ReadTimeout",
                "ReadError",
                "RemoteProtocolError",
                "ConnectError",
                "ConnectTimeout",
                "WriteError",
                "WriteTimeout",
                "PoolTimeout",
                "DecodingError",
                "TooManyRedirects",
            }
            write(
                stem.with_suffix(".error.json"),
                {
                    "code": "LIVE_HTTP_TRANSPORT_UNCONFIRMED",
                    "kind": kind if kind in allowed else "other",
                    "failed_at": now(),
                    "response_body_collected": False,
                    "response_headers_collected": False,
                },
            )
            raise Rejected("LIVE_HTTP_TRANSPORT_UNCONFIRMED") from None
        body_file = stem.with_suffix(".body")
        digest = write(body_file, response.content)
        write(
            stem.with_suffix(".json"),
            {
                "url": base + path,
                "method": "GET" if body is None else "POST",
                "request_body": body,
                "status": response.status_code,
                "headers": list(response.headers.multi_items()),
                "received_at": now(),
                "body_sha256": digest,
                "bytes": len(response.content),
            },
        )
        self.latest = {"file": str(body_file), "sha256": digest}
        require(
            response.status_code == 200 and response.headers.get("cache-control") == "no-store",
            "LIVE_HTTP_UNCONFIRMED",
        )
        try:
            return response.json()
        except Exception:
            write(
                stem.with_suffix(".error.json"),
                {
                    "code": "LIVE_HTTP_BODY_INVALID",
                    "failed_at": now(),
                    "response_body_collected": True,
                    "response_headers_collected": True,
                },
            )
            raise Rejected("LIVE_HTTP_BODY_INVALID") from None


def browser_receipt(control, path, *, run_id, manifest_sha256, requested_at):
    value, digest = control._read(path)
    control.closed(
        value,
        {
            "contract",
            "run_id",
            "stage",
            "manifest_sha256",
            "browser_exit_code",
            "status",
            "proof_file",
            "proof_sha256",
            "recorded_at",
        },
    )
    require(
        value["contract"] == "tencent-live-browser-complete/v1"
        and value["run_id"] == run_id
        and value["stage"] == "expired"
        and value["manifest_sha256"] == manifest_sha256
        and value["status"] == "passed"
    )
    require(type(value["browser_exit_code"]) is int and value["browser_exit_code"] == 0)
    require(instant(requested_at) <= instant(value["recorded_at"]) <= datetime.now(UTC))
    require(type(value["proof_file"]) is str)
    proof = control._unlinked(Path(value["proof_file"]))
    require(proof.is_relative_to(REPO / "artifacts") and proof.name == "browser-proof.json")
    info = proof.stat()
    require(proof.is_file() and info.st_nlink == 1 and 0 < info.st_size <= 4 * 1024 * 1024)
    raw = proof.read_bytes()
    require(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == value["proof_sha256"])

    def pairs(items):
        result = {}
        for key, item in items:
            require(key not in result)
            result[key] = item
        return result

    def invalid(_value):
        raise Rejected()

    observed = json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)
    manifest, _ = control._read(path.parent / "browser-expired-manifest.json")
    require(
        type(observed) is dict
        and observed.get("contract") == "live-monitor-stage-browser/v1"
        and observed.get("stage") == "expired"
        and observed.get("run_id") == run_id
        and observed.get("manifest_sha256") == manifest_sha256
        and observed.get("base") == manifest["local_url"]
        and observed.get("status") == "verified"
        and observed.get("browser_close_completed") is True
        and observed.get("browser_connected_after_close") is False
    )
    require(
        all(observed.get(key) == [] for key in ("body_errors", "page_errors", "request_failures"))
    )
    widths = observed.get("widths")
    require(type(widths) is list and len(widths) == 4)
    require(
        all(
            type(item) is dict
            and type(item.get("width")) is int
            and item.get("status") == "verified"
            and item.get("no_horizontal_overflow") is True
            for item in widths
        )
    )
    require(sorted(item["width"] for item in widths) == [320, 390, 1024, 1440])
    return {
        "status": "confirmed",
        "receipt_file": str(path),
        "receipt_sha256": digest,
        "proof_file": str(proof),
        "proof_sha256": value["proof_sha256"],
    }


def await_browser(output, manifest, *, control, window=45, monotonic=None, sleep=None):
    """Bounded test-only handoff. Missing/failed proof never becomes browser success."""
    require(type(window) is int and 0 <= window <= 45)
    monotonic, sleep = monotonic or time.monotonic, sleep or time.sleep
    manifest_file = output / "browser-expired-manifest.json"
    manifest_sha = hashlib.sha256(manifest_file.read_bytes()).hexdigest()
    receipt_file = output / "browser-expired-complete.json"
    requested_at = now()
    write(
        output / "browser-expired-request.json",
        {
            "contract": "tencent-live-browser-request/v1",
            "run_id": manifest["run_id"],
            "manifest_file": str(manifest_file),
            "manifest_sha256": manifest_sha,
            "receipt_file": str(receipt_file),
            "requested_at": requested_at,
            "window_seconds": window,
        },
    )
    print(
        json.dumps(
            {
                "phase": "expired_browser_wait",
                "receipt_file": str(receipt_file),
                "manifest": str(manifest_file),
                "window_seconds": window,
            }
        ),
        flush=True,
    )
    deadline = monotonic() + window
    while monotonic() <= deadline:
        if receipt_file.exists():
            try:
                return browser_receipt(
                    control,
                    receipt_file,
                    run_id=manifest["run_id"],
                    manifest_sha256=manifest_sha,
                    requested_at=requested_at,
                )
            except Exception:
                return {"status": "pending", "reason": "LIVE_BROWSER_RECEIPT_UNCONFIRMED"}
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        sleep(min(0.2, remaining))
    return {"status": "pending", "reason": "LIVE_BROWSER_RECEIPT_NOT_RECEIVED"}


def run(root, *, samples=3, expire=True, target_direction="any"):
    from laicai.market import monitor_runtime as profile
    from laicai.market import monitor_runtime_host as host
    from laicai.platform import local_control as control
    from laicai.platform.config import Settings

    database_snapshot = load_database_snapshot()

    require(type(samples) is int and 3 <= samples <= 4)
    require(target_direction in TARGET_DIRECTIONS)
    root, document, bootstrap, seal = own_profile(root)
    parent = control._private(root / "live-source-acceptance", create=True)
    output = control._private(parent / uuid4().hex, create=True)
    proof = {
        "contract": "tencent-live-acceptance/v1",
        "status": "unconfirmed",
        "started_at": now(),
        "root": str(root),
        "output": str(output),
        "profile_sha256": seal,
        "test_rules_only": True,
        "quotes_or_clocks_modified": False,
        "production_modified": False,
        "samples": [],
        "real_cross_events": [],
        "target_direction": target_direction,
        "target_met": False,
        "target_cross_events": [],
        "non_target_cross_events": [],
        "sample_limit": samples,
        "stop_confirmed": False,
        "original_launcher_exit": None,
        "all_native_closed": False,
    }
    write(output / "intent.json", proof)
    raw = profile.load_secret(root, bootstrap)
    environment = host.child_environment()
    http = HTTP(output)
    natives, child, ready, original_failure = {}, None, None, None
    owned_ready, original_ticket = False, None
    baseline = None

    def stage(label):
        write(output / (label + ".json"), proof)

    def browser_manifest(label, snapshot, event_ids):
        manifest = {
            "contract": "tencent-live-browser-stage/v1",
            "stage": label,
            "run_id": ready[1].name,
            "local_url": local,
            "snapshot_file": http.latest["file"],
            "snapshot_sha256": http.latest["sha256"],
            "expected_source_id": SOURCE,
            "expected_instrument_ids": list(IDS),
            "event_ids": event_ids,
            "created_at": now(),
        }
        path = output / (
            "browser-" + ("reminder" if label == "candidate" else label) + "-manifest.json"
        )
        write(path, manifest)
        print(json.dumps({"phase": label, "manifest": str(path), "local_url": local}), flush=True)
        return manifest

    try:
        with (output / "host.log").open("xb") as log:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "laicai.market.monitor_runtime",
                    "run",
                    "--root",
                    str(root),
                ],
                cwd=REPO,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        natives[child.pid] = control.NativeProcess(child.pid)
        deadline = time.monotonic() + 45
        while True:
            require(child.poll() is None and time.monotonic() < deadline, "LIVE_START_UNCONFIRMED")
            try:
                ready = host.read_run(root)
                break
            except Exception:
                time.sleep(0.2)
        directory, launch, saved_ready = ready[1], ready[3], ready[5]
        proof["ports"] = launch["ports"]
        anchors = [launch["host"], saved_ready["postgres"], saved_ready["relay"]["server"]]
        anchors.extend(
            item
            for item in (launch["launcher"], saved_ready["relay"]["launcher"])
            if item is not None
        )
        require(any(item["pid"] == child.pid for item in anchors))
        for expected in anchors:
            if expected["pid"] not in natives:
                natives[expected["pid"]] = control.NativeProcess(expected["pid"])
            native = natives[expected["pid"]]
            require(native.identity == expected and native.exit_code() == 259)
        proof.update(
            run_id=directory.name, original_natives=[item.identity for item in natives.values()]
        )
        local, public = (
            f"http://127.0.0.1:{bootstrap['local_port']}",
            f"http://127.0.0.1:{bootstrap['public_port']}",
        )
        proof.update(local_url=local, public_url=public, ports=launch["ports"])
        require_owned_run(ready, child, natives, control)
        original_ticket = ticket_signature(ready)
        owned_ready = True  # SQL admission is not authority to stop an original owned run.
        write(
            output / "owned-startup-ticket.json",
            {
                "signature": original_ticket,
                "natives": proof["original_natives"],
                "ports": launch["ports"],
            },
        )
        profile.inspect_database(raw, bootstrap)
        initial = ledger(raw, bootstrap)
        require(
            not initial["intraday_rules"]
            and not initial["intraday_events"]
            and not initial["intraday_commands"]
        )
        baseline = database_snapshot(Settings(database_url=raw))
        write(output / "database-before.json", baseline)
        public_body = http.request(public)
        require(
            public_body["quote_status"] == "unconfigured"
            and public_body["source_id"] is None
            and not public_body["instruments"]
            and not public_body["rules"]
            and not public_body["alerts"]
        )
        deadline = time.monotonic() + 60
        while True:
            first = http.request(local)
            if first["quote_status"] == "ready":
                fresh_snapshot(first)
                break
            require(time.monotonic() < deadline, "LIVE_FIRST_FRESH_SAMPLE_UNCONFIRMED")
            time.sleep(2)
        proof["samples"].append({"snapshot": first, "body": dict(http.latest)})
        first_ledger = ledger(raw, bootstrap)
        first_source = source_records(directory)
        require(len(first_source) == 1)
        bind_sample(first, latest_facts(first_ledger["intraday_quotes"]), first_source[0])
        write(output / "ledger-1.json", first_ledger)
        write(output / "source-samples-1.json", first_source)
        stage("sample-1")
        browser_manifest("fresh", first, [])
        posts = frozen_grid(first)
        write(
            output / "frozen-rule-requests.json",
            {
                "created_at": now(),
                "requests": posts,
                "scope": "owned TEST DB; precommitted observation thresholds, no trade orders",
            },
        )
        rules = []
        for command in posts:
            receipt = http.request(local, "/api/v1/monitor/rules", command)
            # Compare admitted response JSON, not per-request header/timing bytes.
            require(receipt == http.request(local, "/api/v1/monitor/rules", command))
            require(
                receipt == http.request(local, "/api/v1/monitor/commands/" + command["request_id"])
            )
            require(receipt["status"] == "confirmed")
            rule = receipt["rule"]
            require(
                all(
                    rule[key] == command[key]
                    for key in ("instrument_id", "side", "direction", "threshold")
                )
            )
            rules.append(rule)
        write(output / "confirmed-test-rules.json", rules)
        stage("rules-confirmed")
        print(
            json.dumps(
                {
                    "phase": "rules_confirmed",
                    "root": str(root),
                    "output": str(output),
                    "rules": len(rules),
                    "local_url": local,
                }
            ),
            flush=True,
        )
        previous_facts = None
        previous_event_rows = first_ledger["intraday_events"]
        last_success = first["last_success_at"]
        deadline = time.monotonic() + (samples - 1) * 300 + 90
        for number in range(2, samples + 1):
            while True:
                require(
                    child.poll() is None and time.monotonic() < deadline,
                    "LIVE_SAMPLE_WAIT_UNCONFIRMED",
                )
                current = http.request(local)
                if (
                    current["last_success_at"] != last_success
                    and current["quote_status"] == "ready"
                ):
                    fresh_snapshot(current)
                    break
                time.sleep(5)
            last_success = current["last_success_at"]
            actual = ledger(raw, bootstrap)
            write(output / f"ledger-{number}.json", actual)
            facts = latest_facts(actual["intraday_quotes"])
            events, event_history = event_delta(
                previous_event_rows, actual["intraday_events"], facts
            )
            write(output / f"event-history-{number}.json", event_history)
            previous_event_rows = actual["intraday_events"]
            target_events = []
            if number == 2:
                require(not events, "LIVE_FIRST_BASELINE_EMITTED_EVENT")
                require(
                    all(
                        instant(facts[rule["instrument_id"]]["quote_at"])
                        >= instant(rule["updated_at"])
                        for rule in rules
                    )
                )
            else:
                assessed = assess_crosses(
                    previous_facts, facts, rules, events, target_direction=target_direction
                )
                proof["real_cross_events"].extend(assessed["real_events"])
                proof["non_target_cross_events"].extend(assessed["non_target_events"])
                target_events = assessed["target_events"]
                proof["target_cross_events"].extend(target_events)
                proof["target_met"] = bool(proof["target_cross_events"])
                write(output / f"oracle-pairs-{number}.json", assessed["oracle_pairs"])
            previous_facts = facts
            proof["samples"].append({"snapshot": current, "body": dict(http.latest)})
            source = source_records(directory)
            require(len(source) == number)
            bind_sample(current, facts, source[-1])
            require(
                all(
                    (instant(b["started_at"]) - instant(a["started_at"])).total_seconds() >= 300
                    for a, b in zip(source, source[1:], strict=False)
                )
            )
            write(output / f"source-samples-{number}.json", source)
            stage(f"sample-{number}")
            print(
                json.dumps(
                    {
                        "phase": "sample",
                        "number": number,
                        "real_events": len(proof["real_cross_events"]),
                        "target_events": len(target_events),
                        "target_direction": target_direction,
                        "output": str(output),
                    }
                ),
                flush=True,
            )
            if target_events:
                event_ids = [row["id"] for row in target_events]
                require(
                    set(event_ids)
                    <= {item["id"] for item in current["alerts"] if item["active"] is True}
                )
                browser_manifest("candidate", current, event_ids)
                if expire:
                    expires = max(instant(row["valid_until"]) for row in target_events)
                    while datetime.now(UTC) <= expires + timedelta(seconds=1):
                        require(child.poll() is None)
                        time.sleep(min(5, max(0.1, (expires - datetime.now(UTC)).total_seconds())))
                    expired = http.request(local)
                    require(
                        not any(
                            item["active"] for item in expired["alerts"] if item["id"] in event_ids
                        )
                    )
                    expired_manifest = browser_manifest("expired", expired, event_ids)
                    proof["expired_browser"] = await_browser(
                        output, expired_manifest, control=control
                    )
                break
        after = database_snapshot(Settings(database_url=raw))
        write(output / "database-after.json", after)
        changes = sorted(
            name for name in baseline["tables"] if baseline["tables"][name] != after["tables"][name]
        )
        require(
            set(changes)
            <= {
                "intraday_quotes",
                "intraday_runtime",
                "intraday_commands",
                "intraday_rules",
                "intraday_events",
            }
        )
        require(baseline["sequences"] == after["sequences"])
        proof.update(
            changed_tables=changes,
            sequences_unchanged=True,
            actual_cross_sides=sorted({event["side"] for event in proof["real_cross_events"]}),
            actual_cross_directions=sorted(
                {event["direction"] for event in proof["real_cross_events"]}
            ),
            status=target_status(target_direction, proof["target_cross_events"]),
        )
    except BaseException as exc:
        original_failure = exc.code if isinstance(exc, Rejected) else "LIVE_ACCEPTANCE_UNCONFIRMED"
        proof["original_error_code"] = original_failure
    finally:
        if owned_ready:
            try:
                completed = stop_original(root, original_ticket, child, natives, host, control)
                write(output / "original-completed.json", completed)
                proof["stop_confirmed"] = True
                proof["original_launcher_exit"] = child.wait(timeout=10)
                require(proof["original_launcher_exit"] == 0)
                for native in natives.values():
                    require(native.wait(time.monotonic() + 5) == 0)
                proof["ports_released"] = not any(
                    control._listeners(port) for port in proof["ports"]
                )
                require(proof["ports_released"])
            except BaseException:
                proof["cleanup_error_code"] = "LIVE_ORIGINAL_STOP_UNCONFIRMED"
        for native in natives.values():
            try:
                native.close()
            except BaseException:
                proof["cleanup_error_code"] = "LIVE_ORIGINAL_HANDLE_CLOSE_UNCONFIRMED"
        proof["all_native_closed"] = all(
            item.cleanup_confirmed is True for item in natives.values()
        )
        try:
            http.client.close()
        except BaseException:
            proof["cleanup_error_code"] = "LIVE_HTTP_CLIENT_CLOSE_UNCONFIRMED"
        proof["finished_at"] = now()
        if (
            original_failure is not None
            or "cleanup_error_code" in proof
            or not (
                proof["stop_confirmed"]
                and proof["all_native_closed"]
                and proof["original_launcher_exit"] == 0
            )
        ):
            proof["status"] = "unconfirmed"
        write(output / "result.json", proof)
    print(
        json.dumps(
            {
                "status": proof["status"],
                "output": str(output),
                "real_cross_events": len(proof["real_cross_events"]),
                "stop_confirmed": proof["stop_confirmed"],
            }
        ),
        flush=True,
    )
    return 0 if proof["status"] != "unconfirmed" else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--samples", type=int, choices=(3, 4), default=3)
    parser.add_argument("--no-expiry", action="store_true")
    parser.add_argument("--target-direction", choices=TARGET_DIRECTIONS, default="any")
    args = parser.parse_args(argv)
    if not args.run:
        parser.print_help()
        return 0
    try:
        require(args.root is not None)
        from laicai.platform.safe_logging import configure_safe_logging

        configure_safe_logging()
        return run(
            args.root,
            samples=args.samples,
            expire=not args.no_expiry,
            target_direction=args.target_direction,
        )
    except BaseException:
        print('{"status":"unconfirmed","code":"LIVE_ACCEPTANCE_UNCONFIRMED"}', flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
