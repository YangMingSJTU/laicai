"""Offline original-file witness. Never fetches an API/source or modifies a store.

--input is an explicit original-file plan; --output must be a new private folder.
Without --run this CLI is inert. A raw seven-security response and its admission
to saved API evidence are separate results, including during lunch/after-hours.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).absolute().parent.parent
BASE = ["1.600519", "1.510300"]
CAP = 64 * 1024 * 1024


def require(value):
    if not value:
        raise ValueError("NATURAL_COLLECTION_UNCONFIRMED")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def decode_plan(raw):
    def pairs(values):
        result = {}
        for key, value in values:
            require(key not in result)
            result[key] = value
        return result

    def invalid(_):
        raise ValueError("NATURAL_COLLECTION_UNCONFIRMED")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid, parse_float=invalid)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def original(path, maximum=CAP):
    path = Path(path)
    require(path.is_absolute())
    for parent in (path, *path.parents):
        require(not parent.is_symlink() and not getattr(parent, "is_junction", lambda: False)())
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= maximum)
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    later = path.lstat()

    def stamp(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink

    require(stamp(before) == stamp(opened) == stamp(after) == stamp(later))
    require(len(raw) == before.st_size)
    return raw


def replay_cadence(relay, raw, binding, *, prefix_bytes, prefix_sha256):
    """Replay every v1/v2 record without calling the append-owning constructor."""
    require(type(prefix_bytes) is int and 0 < prefix_bytes <= len(raw) <= CAP)
    require(raw[:prefix_bytes].endswith(b"\n") and sha(raw[:prefix_bytes]) == prefix_sha256)
    unsigned = {key: binding[key] for key in ("contract", "profile_root", "provider", "symbols")}
    require(set(binding) == set(unsigned) | {"source_key"})
    require(unsigned["contract"] == "monitor-source-cadence-binding/v1")
    require(unsigned["provider"] == "tencent" and unsigned["symbols"] == BASE)
    require(binding["source_key"] == sha(relay.encode(unsigned)))
    state = relay.CadenceStore.__new__(relay.CadenceStore)
    state.binding, state.source_key = binding, binding["source_key"]
    state.count, state.tail, state.mono_before = 0, None, 0
    state.epoch = state.pending = state.halt = state.last_wall = state.last_mono = None
    state.not_before = state.retry_at = state.active_symbols = None
    state.blocked = False
    records, offset, tail_offset = [], 0, 0
    for line in raw.splitlines(keepends=True):
        require(line.endswith(b"\n") and 1 < len(line) <= relay.CADENCE_CAP + 1)
        value = relay.strict_json(line[:-1])
        state._apply(value)
        tail_offset = offset
        offset += len(line)
        records.append((tail_offset, value))
        state.tail, state.count = sha(line[:-1]), state.count + 1
    require(offset == len(raw))
    return (
        state,
        records,
        {
            "contract": "monitor-source-cadence-head/v1",
            "source_key": state.source_key,
            "sequence": state.count - 1,
            "record_sha256": state.tail,
            "journal_bytes": len(raw),
            "tail_offset": tail_offset,
        },
    )


def raw_quotes(relay, raw, symbols):
    """Admit literal source prices/clocks without pretending lunch is trading."""
    _, mapping = relay.tencent_selection(symbols)
    rows, seen = [], set()
    for line in raw.decode("gb18030", errors="strict").splitlines():
        match = re.fullmatch(r'v_((?:sh|sz)[0-9]{6})="([^"\\\r\n]*)";', line)
        require(match is not None)
        wire, payload = match.groups()
        require(wire in mapping and wire not in seen)
        seen.add(wire)
        fields = payload.split("~")
        require(len(fields) == 88 and fields[0] == ("1" if wire.startswith("sh") else "51"))
        require(fields[-1] == "" and fields[2] == wire[2:])
        require(re.fullmatch(r"[0-9]{14}", fields[30]) is not None)
        clock = (
            datetime.strptime(fields[30], "%Y%m%d%H%M%S")
            .replace(tzinfo=relay.CHINA)
            .astimezone(UTC)
        )
        rows.append(
            {
                "instrument_id": mapping[wire],
                "price": relay.string_price(fields[3]),
                "previous_close": relay.string_price(fields[4]),
                "quote_at": clock.isoformat(),
            }
        )
    require(seen == set(mapping))
    return rows


def api_matches(relay, snapshot, batch, quotes, received_at):
    if batch is None or snapshot["source_id"] != relay.TENCENT_SOURCE_ID:
        return False
    if (
        snapshot["last_success_at"] is None
        or relay.CadenceStore._instant(snapshot["last_success_at"]) < received_at
    ):
        return False
    actual = {row["instrument_id"]: row for row in snapshot["instruments"]}
    if set(actual) != {row["instrument_id"] for row in quotes}:
        return False
    for quote in quotes:
        row = actual[quote["instrument_id"]]
        evidence = (
            row["last_known_quote"]
            if row["last_price"] is None
            else {
                "price": row["last_price"],
                "previous_close": row["previous_close"],
                "quote_at": row["quote_at"],
            }
        )
        if evidence is None or any(
            evidence[key] != quote[key] for key in ("price", "previous_close")
        ):
            return False
        if relay.CadenceStore._instant(evidence["quote_at"]) != relay.CadenceStore._instant(
            quote["quote_at"]
        ):
            return False
    return True


def later_summary_matches(
    relay, summary, snapshot, *, launch, symbols, records, epoch, after_attempt
):
    require(set(summary) == relay.SUMMARY_KEYS | {"contract", "run_id", "config_sha256"})
    require(summary["contract"] == "monitor-relay-summary/v1")
    require(
        summary["run_id"] == launch["run_id"]
        and summary["config_sha256"] == launch["config_sha256"]
    )
    require(summary["provider"] == "tencent")
    for key in ("attempts", "successes", "failures"):
        require(type(summary[key]) is int and 0 <= summary[key] <= 2**53 - 1)
    if (
        summary["successes"] < 1
        or summary["last_error_code"] is not None
        or type(summary["last_http_status"]) is not int
        or summary["last_http_status"] != 200
        or summary["blocked"] is not False
        or summary["last_received_at"] != summary["last_success_at"]
    ):
        return False
    started = relay.CadenceStore._instant(summary["last_attempt_at"])
    received = relay.CadenceStore._instant(summary["last_success_at"])
    require(started <= received)
    if started <= after_attempt:
        return False
    attempts = [
        value
        for _, value in records
        if value["kind"] == "attempt"
        and value["epoch"] == epoch
        and relay.CadenceStore._instant(value["recorded_at"]) == started
    ]
    require(len(attempts) == 1 and attempts[0]["contract"] == "monitor-source-cadence-record/v2")
    require(attempts[0]["requested_symbols"] == symbols)
    require(
        any(
            value["kind"] == "restriction"
            and value["attempt_id"] == attempts[0]["attempt_id"]
            and value["http_status"] == 200
            and value["restriction"] == "none"
            for _, value in records
        )
    )
    return (
        snapshot["source_id"] == relay.TENCENT_SOURCE_ID
        and snapshot["last_success_at"] is not None
        and received
        <= relay.CadenceStore._instant(snapshot["last_success_at"])
        <= relay.CadenceStore._instant(snapshot["checked_at"])
        and {row["instrument_id"] for row in snapshot["instruments"]}
        == set(relay.tencent_selection(symbols)[1].values())
    )


def verify(plan, output, *, original_plan=None):
    require(
        type(plan) is dict
        and set(plan)
        == {
            "contract",
            "profile_root",
            "run_id",
            "run_launch_sha256",
            "run_ready_sha256",
            "relay_config_sha256",
            "relay_script_sha256",
            "previous_journal_bytes",
            "previous_journal_sha256",
            "capture_dir",
            "api_body",
            "expected_analysis_id",
            "expected_candidates",
            "expected_epoch",
            "allow_later_summary_api",
        }
    )
    require(plan["contract"] == "opportunities-natural-witness-input/v1")
    require(Path(output).is_absolute())
    if original_plan is not None:
        require(decode_plan(original_plan) == plan)
    require(
        type(plan["expected_epoch"]) is str
        and re.fullmatch(r"[a-f0-9]{32}", plan["expected_epoch"])
    )
    require(type(plan["allow_later_summary_api"]) is bool)
    require(type(plan["run_id"]) is str and re.fullmatch(r"[a-f0-9]{32}", plan["run_id"]))
    require(re.fullmatch(r"[a-f0-9]{64}", plan["expected_analysis_id"]) is not None)
    candidates = plan["expected_candidates"]
    require(type(candidates) is list and len(candidates) == len(set(candidates)) == 5)
    require(
        all(type(item) is str and re.fullmatch(r"STOCK:SH\.6[0-9]{5}", item) for item in candidates)
    )
    relay_path = ROOT / "scripts/efinance_monitor_relay.py"
    require(sha(original(relay_path)) == plan["relay_script_sha256"])
    relay = load_module("natural_witness_approved_relay", relay_path)
    control = relay.load_control()
    root = control._private(Path(plan["profile_root"]))
    run = control._private(root / "runs" / plan["run_id"])
    require(not Path(output).absolute().is_relative_to(root))
    run_launch_raw = original(run / "launch.json", 32768)
    run_ready_raw = original(run / "ready.json", 32768)
    require(sha(run_launch_raw) == plan["run_launch_sha256"])
    require(sha(run_ready_raw) == plan["run_ready_sha256"])
    run_launch, run_ready = map(relay.strict_json, (run_launch_raw, run_ready_raw))
    launch_raw = original(run / "relay/config.json", 32768)
    launch = relay.strict_json(launch_raw)
    require(launch["contract"] == "monitor-relay-launch/v1" and launch["run_id"] == run.name)
    config = launch["relay"]
    require(launch["config_sha256"] == sha(relay.encode(config)) == plan["relay_config_sha256"])
    require(config["contract"] == relay.DYNAMIC_CONFIG and config["provider"] == "tencent")
    require(config["symbols"] == BASE and config["script_sha256"] == plan["relay_script_sha256"])
    require(sha(original(config["script"])) == plan["relay_script_sha256"])
    ready_raw = original(run / "relay/ready.json", 32768)
    ready = relay.strict_json(ready_raw)
    require(ready["contract"] == "monitor-relay-ready/v1")
    require(all(ready[key] == launch[key] for key in ("run_id", "nonce", "config_sha256")))
    require(run_launch["host"] == launch["host"])
    require(run_ready["relay"]["config_sha256"] == launch["config_sha256"])
    require(run_ready["relay"]["ready_sha256"] == sha(ready_raw))
    require(run_ready["relay"]["server"]["pid"] == ready["pid"])
    capture = control._private(Path(plan["capture_dir"]))
    require(
        capture.parent == run / "relay/captures" and re.fullmatch(r"[a-f0-9]{32}", capture.name)
    )
    metadata_raw = original(capture / "observation.json", 1024 * 1024)
    metadata = relay.strict_json(metadata_raw)
    require(metadata["contract"] == "efinance-relay-capture/v1")
    body = original(capture / "response-body.bin", relay.CAP)
    require(
        metadata["body_complete"] is True
        and type(metadata["http_status"]) is int
        and metadata["http_status"] == 200
    )
    require(
        metadata["provider"] == "tencent"
        and metadata["body_bytes"] == len(body)
        and metadata["body_sha256"] == sha(body)
    )
    symbols = relay.admit_symbols(metadata["requested_symbols"], expanded=True)
    require(set(symbols) == set(BASE) | {"1." + item.rsplit(".", 1)[1] for item in candidates})
    require(metadata["url"] == relay.tencent_url(symbols) and metadata["params"] == {})
    selection = metadata["candidate_selection"]
    require(selection["status"] == "current" and selection["requested_symbols"] == symbols)
    manifest_raw = selection["manifest_original"].encode("utf-8")
    require(sha(manifest_raw) == selection["manifest_sha256"])
    manifest = relay.strict_json(manifest_raw)
    require(set(manifest) == {"contract", "analysis_id", "created_at", "valid_until", "symbols"})
    require(
        manifest["contract"] == "opportunities-quote-selection/v1"
        and manifest["analysis_id"] == plan["expected_analysis_id"]
    )
    require(manifest["symbols"] == symbols)
    started, received = map(
        relay.CadenceStore._instant, (metadata["started_at"], metadata["received_at"])
    )
    require(
        relay.CadenceStore._instant(manifest["created_at"])
        <= started
        < relay.CadenceStore._instant(manifest["valid_until"])
    )
    require(started <= received <= datetime.now(UTC))
    directory = control._private(root / "source-cadence")
    require(not any((directory / name).exists() for name in ("record.pending", "head.pending")))
    binding_raw = original(directory / "binding.json", 32768)
    binding = relay.strict_json(binding_raw)
    require(binding["profile_root"] == str(root))
    journal_raw = original(directory / "journal.jsonl")
    state, records, head = replay_cadence(
        relay,
        journal_raw,
        binding,
        prefix_bytes=plan["previous_journal_bytes"],
        prefix_sha256=plan["previous_journal_sha256"],
    )
    head_raw = original(directory / "head.json", 32768)
    require(relay.strict_json(head_raw) == head)
    newer = [value for offset, value in records if offset >= plan["previous_journal_bytes"]]
    require(newer)
    attempts = [
        value
        for value in newer
        if value["kind"] == "attempt"
        and relay.CadenceStore._instant(value["recorded_at"]) == started
    ]
    require(len(attempts) == 1 and attempts[0]["contract"] == "monitor-source-cadence-record/v2")
    attempt = attempts[0]
    require(attempt["epoch"] == plan["expected_epoch"])
    require(attempt["requested_symbols"] == symbols)
    activation = next(
        value
        for value in reversed(newer)
        if value["kind"] == "activation" and value["epoch"] == attempt["epoch"]
    )
    require(
        activation["contract"] == "monitor-source-cadence-record/v2"
        and activation["requested_symbols"] == BASE
    )
    host_birth = datetime(1601, 1, 1, tzinfo=UTC) + timedelta(
        microseconds=int(launch["host"]["created_at_ticks"]) // 10
    )
    require(relay.CadenceStore._instant(activation["recorded_at"]) >= host_birth)
    require(
        started >= relay.CadenceStore._instant(activation["recorded_at"]) + timedelta(seconds=300)
    )
    require(int(attempt["monotonic_ns"]) >= int(activation["monotonic_ns"]) + 300 * 10**9)
    quotes = raw_quotes(relay, body, symbols)
    batch, source_error = None, None
    try:
        batch = relay.admit_tencent_body(body, received, symbols)
    except relay.RelayRejected as error:
        source_error = error.code
    require(metadata["batch"] == batch and metadata["error_code"] == source_error)
    api_raw = original(plan["api_body"], 1024 * 1024)
    snapshot = relay.strict_json(api_raw)
    bridge = load_module("natural_witness_public_bridge", ROOT / "scripts/public_monitor_bridge.py")
    parser_file = ROOT / "frontend/src/monitor/monitor-contract.ts"
    # Resolve only this known compiler dependency, never an evidence path. A
    # workspace may intentionally share node_modules through a directory link.
    package = json.loads(
        original((ROOT / "frontend/node_modules/typescript/package.json").resolve())
    )
    validator = bridge.Validator(
        {
            "node": shutil.which("node"),
            "dependency_seals": {str(parser_file): sha(original(parser_file))},
            "typescript_version": package["version"],
            "contract": "public-monitor-bridge-config/v2",
            "schema_revision": "0052_intraday_clock_skew",
            "monitor_contract": "intraday-monitor/v3",
        }
    )
    try:
        parser_receipt = validator.validate(api_raw)
    finally:
        validator.drain()
    matched = api_matches(relay, snapshot, batch, quotes, received)
    later_match, summary_raw = False, None
    if plan["allow_later_summary_api"]:
        summary_raw = original(run / "relay/summary.json", 32768)
        later_match = later_summary_matches(
            relay,
            relay.strict_json(summary_raw),
            snapshot,
            launch=launch,
            symbols=symbols,
            records=records,
            epoch=plan["expected_epoch"],
            after_attempt=started,
        )
    output = control._private(Path(output).absolute(), create=True)
    originals = {
        "run-launch.json": run_launch_raw,
        "run-ready.json": run_ready_raw,
        "relay-launch.json": launch_raw,
        "relay-ready.json": ready_raw,
        "capture-observation.json": metadata_raw,
        "source-response.bin": body,
        "cadence-binding.json": binding_raw,
        "cadence-journal.jsonl": journal_raw,
        "cadence-head.json": head_raw,
        "api-monitor.body": api_raw,
    }
    if summary_raw is not None:
        originals["later-relay-summary.json"] = summary_raw
    if original_plan is not None:
        originals["input.original.json"] = original_plan
    originals["runner.original.py"] = original(Path(__file__).absolute())
    for name, raw in originals.items():
        with (output / name).open("xb") as stream:
            stream.write(raw)
    result = {
        "contract": "opportunities-natural-collection-witness/v1",
        "status": "natural_source_and_saved_api_matched"
        if matched
        else "natural_raw_and_later_summary_api_observed"
        if later_match
        else "natural_raw_observed_api_pending",
        "source_requests_by_witness": 0,
        "api_requests_by_witness": 0,
        "database_connections": 0,
        "run_id": run.name,
        "analysis_id": manifest["analysis_id"],
        "source_id": relay.TENCENT_SOURCE_ID,
        "source_instruments": [q["instrument_id"] for q in quotes],
        "raw_quotes": quotes,
        "activation": activation,
        "attempt": attempt,
        "journal_records": state.count,
        "original_prefix_preserved": True,
        "full_v1_v2_replay": True,
        "cold_start_seconds_at_least": 300,
        "source_batch_admitted": batch is not None,
        "source_error": source_error,
        "saved_api_matches_capture": matched,
        "later_summary_api_separately_observed": later_match,
        "later_summary_raw_body_available": False if later_match and not matched else None,
        "api_quote_status": snapshot["quote_status"],
        "api_availability": snapshot["availability"],
        "monitor_parser_receipt": parser_receipt,
        "limitations": (
            "Saved files and normal API evidence only; no SQL/new-row, market-open/freshness, "
            "sole producer or uptime claim. Original lifecycle/ownership remains the "
            "independent rollout receipt."
        ),
        "originals": {
            name: {"bytes": len(raw), "sha256": sha(raw)} for name, raw in originals.items()
        },
    }
    with (output / "witness.json").open("xb") as stream:
        stream.write(relay.encode(result))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if not args.run:
        print('{"status":"inert","requires":"--run"}')
        return 0
    if args.input is None or args.output is None:
        parser.error("Explicit input and a new output directory are required")
    try:
        input_raw = original(args.input, 32768)
        result = verify(decode_plan(input_raw), args.output, original_plan=input_raw)
        print(json.dumps({"status": result["status"], "output": str(args.output)}))
        return (
            0
            if result["saved_api_matches_capture"]
            or result["later_summary_api_separately_observed"]
            else 4
        )
    except Exception:
        print('{"status":"unconfirmed","code":"NATURAL_COLLECTION_UNCONFIRMED"}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
