"""Pure evidence oracles for one natural recovery consumption and later restart."""

import hashlib
import json
import re
from dataclasses import replace
from datetime import timedelta
from functools import wraps

from fund_cash_chain_checks import CURSORS, DISABLED, REGISTERED_SCAN, SKIPPED, OutcomeUnconfirmed
from test_stock_daily_live_pg import _sequence_hash

from laicai.market import fund_cash_recovery_contract as contract
from laicai.market.fund_cash_recovery_store import RecoveryRequestState, _chain_digest
from laicai.market.fund_cash_refresh_contract import (
    KEYS,
    RefreshRecord,
    RefreshStatusV2,
    project_status_v2,
)
from laicai.market.fund_cash_refresh_contract import (
    decode_record as decode_refresh,
)
from laicai.market.fund_cash_refresh_contract import (
    encode_record as encode_refresh,
)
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

_ROW_KEYS = {
    "id",
    "instrument_id",
    "ordinal",
    "previous_id",
    "kind",
    "attempt_id",
    "request_id",
    "event_digest",
    "recorded_at",
    "payload",
}
_SOURCE_TABLES = {"fund_cash_source_snapshots", "fund_cash_source_receipts"}


def _closed(function):
    @wraps(function)
    def checked(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except OutcomeUnconfirmed:
            raise
        except (
            AssertionError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OverflowError,
            IndexError,
            StopIteration,
        ):
            raise AssertionError("FUND_CASH_RECOVERY_DUE_EVIDENCE_INVALID") from None

    return checked


def _ordinal(value):
    assert type(value) is int and value in {1, 2}


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def _worker(worker):
    try:
        confirmed = (
            type(worker) is dict
            and worker["status"] == "exited"
            and type(worker["runner_exit_code"]) is int
            and worker["runner_exit_code"] == 0
            and worker["runner_exit_confirmed"] is True
            and worker["descendants_confirmed"] is True
            and type(worker["direct_child_pid"]) is int
            and worker["direct_child_pid"] > 0
        )
    except (KeyError, TypeError, AttributeError):
        confirmed = False
    if not confirmed:
        raise OutcomeUnconfirmed()
    lower, upper = contract._moment(worker["started_at"]), contract._moment(worker["finished_at"])
    assert lower < upper
    return lower, upper


def _terminal(record):
    if record is None or record.outcome == "in_progress":
        raise OutcomeUnconfirmed()
    assert record.outcome in {"published", "failed"}
    if record.outcome == "published":
        assert record.failures == 0 and record.success == record.finished
    else:
        assert (
            record.failures == 1
            and record.success is record.snapshot_id is record.receipt_id is None
        )
        assert record.next_attempt == record.finished + timedelta(minutes=15)
    return record.outcome


def _metadata_record(values):
    record = decode_refresh({key: values[key] for key in KEYS})
    assert record is not None and encode_refresh(record) == {key: values[key] for key in KEYS}
    return record


@_closed
def worker_metadata(before, after, worker, *, ordinal):
    _ordinal(ordinal)
    # Raised/missing/unfinished source ownership remains top-level retention,
    # including a Worker exit0 after the producer's unknown exception.
    try:
        cash = decode_record(after[metadata_key("fund_cash_sources")])
        if cash.phase != "returned":
            raise OutcomeUnconfirmed()
        if (
            ordinal == 2
            and decode_record(before[metadata_key("fund_cash_sources")]).phase != "returned"
        ):
            raise OutcomeUnconfirmed()
        old, current = _metadata_record(before), _metadata_record(after)
        outcome = _terminal(current)
    except (KeyError, ValueError, TypeError, AttributeError):
        raise OutcomeUnconfirmed() from None
    lower, upper = _worker(worker)
    scan_keys = {PROFILE_KEY, *(metadata_key(key) for key in COVERAGE)}
    initial = {"queue_schema_version", *KEYS}
    complete = initial | scan_keys | set(CURSORS) | {REGISTERED_SCAN}
    assert len(COVERAGE) == 15 and PROFILE_KEY == "worker_scan.v5.profile" and len(complete) == 24
    assert type(before) is type(after) is dict
    assert set(before) == (initial if ordinal == 1 else complete) and set(after) == complete
    assert (
        type(before["queue_schema_version"]) is str
        and 1 <= len(before["queue_schema_version"]) <= 128
    )
    assert after["queue_schema_version"] == before["queue_schema_version"]
    assert all(after[key] == value for key, value in CURSORS.items())
    profile = decode_profile(after[PROFILE_KEY])
    assert encode_profile(profile) == after[PROFILE_KEY]
    assert (
        profile.cycle,
        profile.mode,
        profile.market_enabled,
        profile.disclosures_enabled,
        profile.profiles_enabled,
        profile.fund_cash_sources_enabled,
        profile.stock_profiles_enabled,
        profile.stock_daily_enabled,
        profile.fixture_database,
    ) == (1, "research_only", False, False, False, True, False, False, True)
    assert lower <= profile.started_at <= upper
    records = {}
    for key in COVERAGE:
        item = decode_record(after[metadata_key(key)])
        assert encode_record(item) == after[metadata_key(key)]
        expected = "disabled" if key in DISABLED else "skipped" if key in SKIPPED else "returned"
        assert (item.run_id, item.cycle, item.phase) == (profile.run_id, 1, expected)
        if expected == "returned":
            assert profile.started_at <= item.started_at <= item.finished_at <= upper
        else:
            assert item.started_at is item.finished_at is None
        records[key] = item
    previous_finish = profile.started_at
    for key in ORDER:
        item = records[key]
        if item.phase == "returned":
            assert previous_finish <= item.started_at
            previous_finish = item.finished_at
    registered = contract._moment(after[REGISTERED_SCAN])
    assert after[REGISTERED_SCAN] == registered.isoformat()
    slot = records["registered_observation"]
    assert slot.started_at <= registered <= slot.finished_at
    if ordinal == 1:
        assert old.outcome == "in_progress" and old.failures == 0 and old.success is None
        assert old.attempt < lower and old.attempt < current.attempt
        assert cash.started_at <= current.attempt <= current.finished <= cash.finished_at
    else:
        assert _terminal(old) == outcome and all(
            before[key] == after[key] for key in (*KEYS, *CURSORS)
        )
        assert old.finished < lower and cash.finished_at < current.next_attempt
        previous = decode_profile(before[PROFILE_KEY])
        assert encode_profile(previous) == before[PROFILE_KEY]
        assert (
            previous.cycle,
            previous.mode,
            previous.market_enabled,
            previous.disclosures_enabled,
            previous.profiles_enabled,
            previous.fund_cash_sources_enabled,
            previous.stock_profiles_enabled,
            previous.stock_daily_enabled,
            previous.fixture_database,
        ) == (1, "research_only", False, False, False, True, False, False, True)
        assert profile.run_id != previous.run_id and profile.started_at > previous.started_at
        assert registered > contract._moment(before[REGISTERED_SCAN])
        previous_finish = previous.started_at
        for key in ORDER:
            item = decode_record(before[metadata_key(key)])
            assert encode_record(item) == before[metadata_key(key)]
            assert item.run_id == previous.run_id and item.cycle == 1
            expected = (
                "disabled" if key in DISABLED else "skipped" if key in SKIPPED else "returned"
            )
            assert item.phase == expected
            if expected == "returned":
                assert previous_finish <= item.started_at <= item.finished_at < profile.started_at
                previous_finish = item.finished_at
            else:
                assert item.started_at is item.finished_at is None
        old_slot = decode_record(before[metadata_key("registered_observation")])
        old_stamp = contract._moment(before[REGISTERED_SCAN])
        assert before[REGISTERED_SCAN] == old_stamp.isoformat()
        assert old_slot.started_at <= old_stamp <= old_slot.finished_at
        old_cash = decode_record(before[metadata_key("fund_cash_sources")])
        assert old_cash.started_at <= old.attempt <= old.finished <= old_cash.finished_at
        assert {key for key in after if before[key] != after[key]} == scan_keys | {REGISTERED_SCAN}
    return {
        "run_id": profile.run_id,
        "cycle": 1,
        "coverage": list(COVERAGE),
        "registered_scan_at": after[REGISTERED_SCAN],
        "source_phase": "returned",
        "outcome": outcome,
    }


@_closed
def catalog_delta(before, after, old_states, new_states, *, ordinal, outcome):
    _ordinal(ordinal)
    assert outcome in {"published", "failed"}
    assert type(before) is type(after) is dict
    assert set(before) == set(after) == {"logical", "protection_and_sequences"}
    guard = before["protection_and_sequences"]
    assert guard == after["protection_and_sequences"]
    assert set(guard) == {"contract", "schema_revision", "table_count", "triggers", "sequences"}
    assert guard["contract"] == "current-worker-restore-catalog/v1"
    assert guard["schema_revision"] == "0046_forward_simulation"
    assert type(guard["table_count"]) is int and guard["table_count"] == 69
    for key, count in (("triggers", 106), ("sequences", 13)):
        group = guard[key]
        assert set(group) == {"count", "sha256", "items"}
        assert type(group["count"]) is int and group["count"] == len(group["items"]) == count
        assert _hash(group["sha256"]) and group["sha256"] == _digest(group["items"])
    triggers = guard["triggers"]["items"]
    assert len({(x["schema"], x["table"], x["name"]) for x in triggers}) == 106
    for trigger in triggers:
        assert set(trigger) == {"schema", "table", "name", "enabled", "definition"}
        assert trigger["schema"] == "public" and trigger["enabled"] == "O"
        assert all(type(x) is str and x for x in trigger.values())
    configs = guard["sequences"]["items"]
    names = {item["name"] for item in configs}
    assert len(names) == 13 and set(old_states) == set(new_states) == names
    for item in configs:
        assert set(item) == {
            "schema",
            "name",
            "data_type",
            "start",
            "minimum",
            "maximum",
            "increment",
            "cache",
            "cycle",
            "owner",
            "persistence",
            "acl",
            "owned_by",
        }
        assert (
            item["schema"] == "public" and item["owner"] == "laicai" and item["persistence"] == "p"
        )
        assert item["data_type"] in {"smallint", "integer", "bigint"}
        assert all(
            type(item[x]) is int for x in ("start", "minimum", "maximum", "increment", "cache")
        )
        assert item["minimum"] <= item["start"] <= item["maximum"]
        assert item["increment"] != 0 and item["cache"] > 0 and type(item["cycle"]) is bool
        assert item["acl"] is None or type(item["acl"]) is str
        assert type(item["owned_by"]) is list
        for owner in item["owned_by"]:
            assert set(owner) == {"schema", "table", "column", "dependency"}
            assert all(type(x) is str and x for x in owner.values()) and owner["dependency"] in {
                "a",
                "i",
            }
    for states in (old_states, new_states):
        assert all(
            set(x) == {"last_value", "is_called"}
            and type(x["last_value"]) is int
            and type(x["is_called"]) is bool
            for x in states.values()
        )
    worker = "procrastinate_workers_id_seq"
    config = next(x for x in configs if x["name"] == worker)
    assert (
        config["start"],
        config["minimum"],
        config["maximum"],
        config["increment"],
        config["cache"],
    ) == (1, 1, 9223372036854775807, 1, 1)
    assert config["data_type"] == "bigint" and config["cycle"] is False
    assert config["owned_by"] == [
        {"schema": "public", "table": "procrastinate_workers", "column": "id", "dependency": "i"}
    ]
    assert old_states[worker] == {"last_value": 1, "is_called": ordinal == 2}
    assert new_states[worker] == {"last_value": ordinal, "is_called": True}
    assert all(new_states[key] == value for key, value in old_states.items() if key != worker)
    old, new = before["logical"], after["logical"]
    assert set(old) == set(new) and len(old) == 70 and "schema" in old
    for table in (
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
    ):
        assert old.get(table) == {
            "count": 0,
            "sha256": hashlib.sha256(b"").hexdigest(),
        }
    assert _SOURCE_TABLES <= set(old)
    assert old["platform_metadata"]["count"] == (4 if ordinal == 1 else 24)
    assert new["platform_metadata"]["count"] == 24
    assert old["fund_cash_recovery_events"]["count"] == (2 if ordinal == 1 else 4)
    assert new["fund_cash_recovery_events"]["count"] == 4
    assert old["procrastinate_workers"]["count"] == new["procrastinate_workers"]["count"] == 0
    for name, item in old.items():
        if name == "schema":
            continue
        current = new[name]
        for value in (item, current):
            assert set(value) == {"count", "sha256"} and type(value["count"]) is int
            assert value["count"] >= 0 and _hash(value["sha256"])
            if value["count"] == 0:
                assert value["sha256"] == hashlib.sha256(b"").hexdigest()
        if name in _SOURCE_TABLES:
            assert item["count"] == (0 if ordinal == 1 or outcome == "failed" else 1)
            assert current["count"] == (1 if outcome == "published" else 0)
            assert (current != item) == (ordinal == 1 and outcome == "published")
        elif name == "fund_cash_recovery_events":
            assert (current != item) == (ordinal == 1)
        elif name == "platform_metadata":
            assert current["sha256"] != item["sha256"]
        else:
            assert current == item
    old, new = old["schema"], new["schema"]
    components = {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    for schema in (old, new):
        assert set(schema) == {"sha256", "trigger_count", "components"}
        assert type(schema["trigger_count"]) is int and schema["trigger_count"] == 106
        assert _hash(schema["sha256"]) and set(schema["components"]) == components
        assert all(_hash(x) for x in schema["components"].values())
    assert all(
        old["components"][key] == new["components"][key] for key in components - {"sequences"}
    )
    assert old["components"]["sequences"] == _sequence_hash(old_states)
    assert new["components"]["sequences"] == _sequence_hash(new_states)
    assert old["sha256"] != new["sha256"]


def _rows(rows, *, checked_at):
    assert type(rows) is list and len(rows) in {2, 4}
    values, previous, last = [], None, None
    for ordinal, row in enumerate(rows, 1):
        assert type(row) is dict and set(row) == _ROW_KEYS
        value = contract.admit_event(row["payload"])
        at = contract._moment(row["recorded_at"])
        event_at = contract._moment(
            value.attempt_at
            if isinstance(value, contract.Started)
            else value.approved_at
            if isinstance(value, contract.Rearm)
            else value.consumed_at
        )
        assert type(row["ordinal"]) is int and row["ordinal"] == ordinal
        assert row["instrument_id"] == "XSHG:510300" and row["previous_id"] == previous
        assert row["kind"] == ("started", "rearmed", "consumed", "started")[ordinal - 1]
        assert row["attempt_id"] == value.attempt_id
        assert row["request_id"] == (
            None if isinstance(value, contract.Started) else value.request_id
        )
        assert row["event_digest"] == contract.event_digest(value)
        assert row["payload"] == value.model_dump(mode="json") and event_at == at <= checked_at
        assert last is None or last <= at
        assert row["id"] == _chain_digest(
            instrument_id=row["instrument_id"],
            ordinal=ordinal,
            previous_id=previous,
            event_digest=row["event_digest"],
            recorded_at=at,
        )
        previous, last = row["id"], at
        values.append(value)
    assert type(values[0]) is contract.Started and type(values[1]) is contract.Rearm
    contract.validate_rearm(*values[:2])
    assert values[0].source_head is None
    if len(values) == 4:
        contract.validate_consumed(*values)
    return values


def _state(state, events):
    assert type(state) is dict and set(state) == {
        "status",
        "ordinal",
        "started",
        "rearm",
        "consumed",
    }
    assert type(state["ordinal"]) is int and state["ordinal"] == len(events)
    status = RefreshStatusV2.model_validate(state["status"])
    assert status.collection_enabled is True
    original, rearm = events[:2]
    consumed, current = (None, original) if len(events) == 2 else events[2:]
    assert state["started"] == current.model_dump(mode="json")
    assert state["rearm"] == rearm.model_dump(mode="json")
    assert state["consumed"] == (None if consumed is None else consumed.model_dump(mode="json"))
    record = RefreshRecord(
        status.last_attempt_at,
        status.last_finished_at,
        status.last_success_at,
        status.next_attempt_at,
        status.consecutive_failures,
        status.outcome,
        status.reason_code,
        status.snapshot_id,
        status.receipt_id,
    )
    request = RecoveryRequestState(rearm, consumed, None if consumed is None else current, original)
    expected = RefreshStatusV2.model_validate(
        project_status_v2(
            record,
            checked_at=status.checked_at,
            enabled=True,
            current_started=current,
            last_request=request,
        )
    )
    assert status == expected and record.attempt == contract._moment(current.attempt_at)
    pending = replace(
        record,
        finished=None,
        success=None,
        next_attempt=None,
        failures=0,
        outcome="in_progress",
        reason="FUND_CASH_REFRESH_IN_PROGRESS",
        snapshot_id=None,
        receipt_id=None,
    )
    assert current.original_pending_digest == contract.pending_digest(pending)
    return status, record


@_closed
def journal_projection(before, after, old_rows, new_rows, worker, *, ordinal):
    _ordinal(ordinal)
    lower, upper = _worker(worker)
    before_status = RefreshStatusV2.model_validate(before["status"])
    after_status = RefreshStatusV2.model_validate(after["status"])
    assert before_status.checked_at <= lower < upper <= after_status.checked_at
    old = _rows(old_rows, checked_at=before_status.checked_at)
    new = _rows(new_rows, checked_at=after_status.checked_at)
    old_status, old_record = _state(before, old)
    status, record = _state(after, new)
    outcome = _terminal(record)
    assert len(old_rows) == (2 if ordinal == 1 else 4) and len(new_rows) == 4
    assert new_rows[: len(old_rows)] == old_rows
    original, rearm, consumed, started = new
    assert status.recovery.state == "consumed" and status.current_attempt_id == started.attempt_id
    target = contract._moment(rearm.next_attempt_at)
    consumed_at = contract._moment(consumed.consumed_at)
    if ordinal == 1:
        assert (
            old_status.recovery.state in {"scheduled", "due"}
            and old_record.outcome == "in_progress"
        )
        assert target <= lower <= consumed_at <= record.finished <= upper
    else:
        assert old_rows == new_rows and old_record == record and _terminal(old_record) == outcome
        assert old_status.recovery.state == "consumed" and record.finished < lower
        assert upper < record.next_attempt
    original_pending = RefreshRecord(
        contract._moment(original.attempt_at),
        None,
        None,
        None,
        0,
        "in_progress",
        "FUND_CASH_REFRESH_IN_PROGRESS",
        None,
        None,
    )
    assert original.original_pending_digest == contract.pending_digest(original_pending)
    return {
        "original_attempt_id": original.attempt_id,
        "new_attempt_id": started.attempt_id,
        "request_id": rearm.request_id,
        "consumed_at": consumed.consumed_at,
        "next_attempt_at": rearm.next_attempt_at,
        "outcome": outcome,
    }
