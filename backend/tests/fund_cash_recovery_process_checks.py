"""Pure evidence checks for finite Workers preserving an original cash hold."""

import hashlib
import re

from fund_cash_chain_checks import (
    CURSORS,
    DISABLED,
    REGISTERED_SCAN,
    SKIPPED,
    OutcomeUnconfirmed,
    _utc,
)
from test_stock_daily_live_pg import _sequence_hash

from laicai.market.fund_cash_recovery_contract import pending_digest
from laicai.market.fund_cash_refresh_contract import KEYS
from laicai.market.fund_cash_refresh_contract import decode_record as decode_refresh
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    encode_profile,
    encode_record,
    metadata_key,
)
from laicai.platform.worker_scans import ORDER


def _require(condition, suffix):
    assert condition, "FUND_CASH_RECOVERY_PROCESS_" + suffix


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def held_worker_metadata(before, after, worker, previous=None):
    # A zero process exit is insufficient if the cash producer did not return.
    try:
        source = decode_record(after[metadata_key("fund_cash_sources")])
        if source.phase != "returned":
            raise OutcomeUnconfirmed()
        pending = decode_refresh({key: before[key] for key in KEYS})
        current = decode_refresh({key: after[key] for key in KEYS})
        if pending is None or current is None:
            raise OutcomeUnconfirmed()
    except (KeyError, ValueError, TypeError, AttributeError):
        raise OutcomeUnconfirmed() from None
    _require(
        pending.outcome == current.outcome == "in_progress"
        and all(after[key] == before[key] for key in KEYS),
        "PENDING_CHANGED",
    )
    lower, upper = _utc(worker["started_at"]), _utc(worker["finished_at"])
    _require(
        lower < upper
        and worker["status"] == "exited"
        and type(worker["runner_exit_code"]) is int
        and worker["runner_exit_code"] == 0
        and worker["runner_exit_confirmed"] is True
        and worker["descendants_confirmed"] is True
        and type(worker["direct_child_pid"]) is int
        and worker["direct_child_pid"] > 0,
        "WORKER_EXIT_UNCONFIRMED",
    )
    _require(pending.attempt <= lower, "PENDING_CLOCK_INVALID")
    scan_keys = {PROFILE_KEY, *(metadata_key(key) for key in COVERAGE)}
    initial = {"queue_schema_version", *KEYS}
    complete = initial | scan_keys | set(CURSORS) | {REGISTERED_SCAN}
    _require(
        len(COVERAGE) == 15
        and PROFILE_KEY == "worker_scan.v5.profile"
        and len(complete) == 24
        and set(after) == complete
        and type(before["queue_schema_version"]) is str
        and 1 <= len(before["queue_schema_version"]) <= 128
        and after["queue_schema_version"] == before["queue_schema_version"],
        "METADATA_KEYS_INVALID",
    )
    _require(set(before) == (initial if previous is None else complete), "BASELINE_INVALID")
    _require(previous is None or previous == before, "RESTART_BASELINE_INVALID")
    _require(all(after[key] == value for key, value in CURSORS.items()), "CURSOR_CHANGED")
    try:
        profile = decode_profile(after[PROFILE_KEY])
        _require(encode_profile(profile) == after[PROFILE_KEY], "PROFILE_INVALID")
        _require(
            (
                profile.cycle,
                profile.mode,
                profile.market_enabled,
                profile.disclosures_enabled,
                profile.profiles_enabled,
                profile.fund_cash_sources_enabled,
                profile.stock_profiles_enabled,
                profile.stock_daily_enabled,
                profile.fixture_database,
            )
            == (1, "research_only", False, False, False, True, False, False, True),
            "PROFILE_GATES_INVALID",
        )
        _require(lower <= profile.started_at <= upper, "PROFILE_CLOCK_INVALID")
        records = {}
        for key in COVERAGE:
            item = decode_record(after[metadata_key(key)])
            _require(encode_record(item) == after[metadata_key(key)], "SCAN_INVALID")
            expected = (
                "disabled" if key in DISABLED else "skipped" if key in SKIPPED else "returned"
            )
            _require(
                (item.run_id, item.cycle, item.phase) == (profile.run_id, 1, expected),
                "SCAN_GENERATION_INVALID",
            )
            if expected == "returned":
                _require(
                    profile.started_at <= item.started_at <= item.finished_at <= upper,
                    "SCAN_CLOCK_INVALID",
                )
            else:
                _require(item.started_at is item.finished_at is None, "DISABLED_CLOCK_INVALID")
            records[key] = item
    except (KeyError, ValueError, TypeError, AttributeError):
        raise AssertionError("FUND_CASH_RECOVERY_PROCESS_SCAN_INVALID") from None
    last = profile.started_at
    for key in ORDER:
        item = records[key]
        if item.phase == "returned":
            _require(last <= item.started_at, "SCAN_ORDER_INVALID")
            last = item.finished_at
    registered = _utc(after[REGISTERED_SCAN])
    slot = records["registered_observation"]
    _require(
        after[REGISTERED_SCAN] == registered.isoformat()
        and slot.started_at <= registered <= slot.finished_at,
        "REGISTERED_CLOCK_INVALID",
    )
    if previous is not None:
        old = decode_profile(before[PROFILE_KEY])
        _require(
            profile.run_id != old.run_id
            and profile.started_at > old.started_at
            and registered > _utc(before[REGISTERED_SCAN])
            and all(before[key] == value for key, value in CURSORS.items()),
            "RESTART_IDENTITY_INVALID",
        )
        for key in COVERAGE:
            item = decode_record(before[metadata_key(key)])
            _require(
                item.run_id == old.run_id
                and item.cycle == 1
                and (item.finished_at is None or item.finished_at < profile.started_at),
                "RESTART_CLOCK_INVALID",
            )
    return {
        "run_id": profile.run_id,
        "cycle": 1,
        "coverage": list(COVERAGE),
        "registered_scan_at": after[REGISTERED_SCAN],
        "original_pending_digest": pending_digest(pending),
        "source_phase": "returned",
        "source_outcome": "original_pending_unchanged",
    }


def sequence_delta(before_snapshot, after_snapshot, old_states, new_states, ordinal):
    _require(type(ordinal) is int and ordinal in {1, 2}, "WORKER_ORDINAL_INVALID")
    _require(
        set(before_snapshot) == set(after_snapshot) == {"logical", "protection_and_sequences"},
        "CATALOG_INVALID",
    )
    guards = before_snapshot["protection_and_sequences"]
    _require(
        guards == after_snapshot["protection_and_sequences"]
        and guards["contract"] == "current-worker-restore-catalog/v1"
        and guards["schema_revision"] == "0046_forward_simulation"
        and type(guards["table_count"]) is int
        and guards["table_count"] == 69
        and type(guards["triggers"]["count"]) is int
        and guards["triggers"]["count"] == 106
        and type(guards["sequences"]["count"]) is int
        and guards["sequences"]["count"] == 13,
        "PROTECTIONS_CHANGED",
    )
    configs = guards["sequences"]["items"]
    names = {item["name"] for item in configs}
    _require(
        len(configs) == len(names) == 13 and set(old_states) == set(new_states) == names,
        "SEQUENCE_SET_CHANGED",
    )
    for states in (old_states, new_states):
        _require(
            all(
                set(value) == {"last_value", "is_called"}
                and type(value["last_value"]) is int
                and type(value["is_called"]) is bool
                for value in states.values()
            ),
            "SEQUENCE_STATE_INVALID",
        )
    worker = "procrastinate_workers_id_seq"
    config = next((item for item in configs if item["name"] == worker), {})
    _require(
        config.get("schema") == "public"
        and config.get("data_type") == "bigint"
        and all(
            type(config.get(key)) is int
            for key in ("start", "minimum", "maximum", "increment", "cache")
        )
        and tuple(config.get(key) for key in ("start", "minimum", "maximum", "increment", "cache"))
        == (1, 1, 9223372036854775807, 1, 1)
        and config.get("cycle") is False
        and config.get("persistence") == "p"
        and config.get("owner") == "laicai"
        and config.get("owned_by")
        == [
            {
                "schema": "public",
                "table": "procrastinate_workers",
                "column": "id",
                "dependency": "i",
            }
        ],
        "WORKER_SEQUENCE_CONFIG_INVALID",
    )
    _require(
        old_states[worker] == {"last_value": 1, "is_called": ordinal == 2}
        and new_states[worker] == {"last_value": ordinal, "is_called": True}
        and all(new_states[key] == value for key, value in old_states.items() if key != worker),
        "SEQUENCE_ALLOCATION_CHANGED",
    )
    before, after = before_snapshot["logical"], after_snapshot["logical"]
    _require(
        set(before) == set(after) and len(before) == 70 and "schema" in before, "TABLE_SET_CHANGED"
    )
    for table in (
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
    ):
        _require(
            before.get(table) == {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()},
            "UNRELATED_TABLE_CHANGED",
        )
    for name, value in before.items():
        if name == "schema":
            continue
        _require(
            set(value) == {"count", "sha256"}
            and type(value["count"]) is int
            and value["count"] >= 0
            and _hash(value["sha256"]),
            "TABLE_FINGERPRINT_INVALID",
        )
        current = after[name]
        _require(
            set(current) == {"count", "sha256"}
            and _hash(current["sha256"])
            and type(current["count"]) is int,
            "TABLE_FINGERPRINT_INVALID",
        )
        if name != "platform_metadata":
            _require(current == value, "UNRELATED_TABLE_CHANGED")
    _require(
        before["platform_metadata"]["count"] == (4 if ordinal == 1 else 24)
        and after["platform_metadata"]["count"] == 24
        and before["procrastinate_workers"]["count"]
        == after["procrastinate_workers"]["count"]
        == 0,
        "OPERATIONAL_ROWS_INVALID",
    )
    old, new = before["schema"], after["schema"]
    components = {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    _require(
        set(old) == set(new) == {"sha256", "trigger_count", "components"}
        and type(old["trigger_count"]) is int
        and type(new["trigger_count"]) is int
        and old["trigger_count"] == new["trigger_count"] == 106
        and set(old["components"]) == set(new["components"]) == components
        and all(_hash(value["sha256"]) for value in (old, new))
        and all(_hash(value["components"][key]) for value in (old, new) for key in components)
        and all(
            old["components"][key] == new["components"][key] for key in components - {"sequences"}
        )
        and old["components"]["sequences"] == _sequence_hash(old_states)
        and new["components"]["sequences"] == _sequence_hash(new_states)
        and old["sha256"] != new["sha256"],
        "SCHEMA_CHANGED",
    )
