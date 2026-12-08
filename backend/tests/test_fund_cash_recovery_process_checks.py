"""Synthetic stopped inputs only; no database, source or process resources."""

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import fund_cash_recovery_process_checks as checks
import pytest
from fund_cash_chain_checks import CURSORS, DISABLED, REGISTERED_SCAN, SKIPPED, OutcomeUnconfirmed
from test_stock_daily_live_pg import _sequence_hash

from laicai.market.fund_cash_recovery_contract import pending_digest
from laicai.market.fund_cash_refresh_contract import KEYS, RefreshRecord
from laicai.market.fund_cash_refresh_contract import encode_record as encode_refresh
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    Profile,
    ScanRecord,
    decode_profile,
    decode_record,
    encode_profile,
    encode_record,
    metadata_key,
)
from laicai.platform.worker_scans import ORDER

BASE = datetime(2026, 10, 23, 10, tzinfo=UTC)
PENDING = RefreshRecord(
    BASE - timedelta(minutes=2),
    None,
    None,
    None,
    0,
    "in_progress",
    "FUND_CASH_REFRESH_IN_PROGRESS",
    None,
    None,
)


def sample(start=BASE, run_id="a" * 32, before=None):
    if before is None:
        before = {"queue_schema_version": "installed-version", **encode_refresh(PENDING)}
    profile = Profile(
        run_id, 1, "research_only", False, False, False, True, False, False, True, start
    )
    after = {**before, **CURSORS, PROFILE_KEY: encode_profile(profile)}
    offset = 1
    for key in ORDER:
        phase = "disabled" if key in DISABLED else "skipped" if key in SKIPPED else "returned"
        begin = start + timedelta(seconds=offset) if phase == "returned" else None
        finish = begin + timedelta(seconds=1) if begin is not None else None
        after[metadata_key(key)] = encode_record(ScanRecord(run_id, 1, phase, begin, finish))
        if begin is not None:
            offset += 1
    after[REGISTERED_SCAN] = decode_record(
        after[metadata_key("registered_observation")]
    ).started_at.isoformat()
    worker = {
        "status": "exited",
        "started_at": (start - timedelta(seconds=1)).isoformat(),
        "finished_at": (start + timedelta(seconds=10)).isoformat(),
        "runner_exit_code": 0,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
        "direct_child_pid": 100,
    }
    return before, after, worker


def test_first_and_distinct_restart_keep_pending_without_claiming_not_due():
    before, first, worker = sample()
    evidence = checks.held_worker_metadata(before, first, worker)
    assert evidence == {
        "run_id": "a" * 32,
        "cycle": 1,
        "coverage": list(COVERAGE),
        "registered_scan_at": first[REGISTERED_SCAN],
        "original_pending_digest": pending_digest(PENDING),
        "source_phase": "returned",
        "source_outcome": "original_pending_unchanged",
    }
    assert len(before) == 4 and len(first) == 24
    _, second, restarted = sample(BASE + timedelta(seconds=20), "b" * 32, first)
    assert (
        checks.held_worker_metadata(first, second, restarted, previous=first)["run_id"] == "b" * 32
    )
    assert all(second[key] == before[key] for key in KEYS)
    json.dumps(evidence, allow_nan=False)


@pytest.mark.parametrize(
    "field",
    [
        "market_enabled",
        "disclosures_enabled",
        "profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_enabled",
    ],
)
def test_every_wrong_source_gate_is_rejected(field):
    before, after, worker = sample()
    profile = decode_profile(after[PROFILE_KEY])
    after[PROFILE_KEY] = encode_profile(replace(profile, **{field: not getattr(profile, field)}))
    with pytest.raises(AssertionError):
        checks.held_worker_metadata(before, after, worker)


@pytest.mark.parametrize("phase", ["raised", "running", "missing"])
def test_unconfirmed_source_phase_keeps_top_level_retention(phase):
    before, after, worker = sample()
    key = metadata_key("fund_cash_sources")
    if phase == "missing":
        del after[key]
    else:
        after[key] = encode_record(
            replace(
                decode_record(after[key]),
                phase=phase,
                finished_at=None if phase == "running" else decode_record(after[key]).finished_at,
            )
        )
    with pytest.raises(OutcomeUnconfirmed):
        checks.held_worker_metadata(before, after, worker)


@pytest.mark.parametrize(
    "case",
    [
        "pending-changed",
        "extra-key",
        "bad-baseline",
        "cursor",
        "clock",
        "order",
        "worker-exit",
        "descendants",
        "legacy",
        "disabled-clock",
    ],
)
def test_metadata_evidence_rejects_partial_or_unrelated_changes(case):
    before, after, worker = sample()
    if case == "pending-changed":
        after.update(
            encode_refresh(replace(PENDING, attempt=PENDING.attempt + timedelta(seconds=1)))
        )
    elif case == "extra-key":
        after["unrelated"] = "changed"
    elif case == "bad-baseline":
        before["unexpected"] = "1"
    elif case == "cursor":
        after[next(iter(CURSORS))] = "[1]"
    elif case == "clock":
        worker["finished_at"] = BASE.isoformat()
    elif case == "order":
        key = metadata_key("backtest")
        item = decode_record(after[key])
        after[key] = encode_record(replace(item, started_at=BASE, finished_at=BASE))
    elif case == "worker-exit":
        worker["runner_exit_code"] = 1
    elif case == "descendants":
        worker["descendants_confirmed"] = False
    elif case == "legacy":
        after["worker_scan.v4.profile"] = after.pop(PROFILE_KEY)
    else:
        key = metadata_key("fund_profiles")
        # The encoder itself refuses forbidden disabled timestamps.
        raw = json.loads(after[key])
        raw[-2:] = json.loads(after[metadata_key("backtest")])[-2:]
        after[key] = json.dumps(raw, separators=(",", ":"))
    with pytest.raises((AssertionError, OutcomeUnconfirmed)):
        checks.held_worker_metadata(before, after, worker)


@pytest.mark.parametrize("case", ["same-run", "old-clock", "bad-previous"])
def test_restart_is_a_distinct_monotonic_scan(case):
    before, first, _ = sample()
    _, after, worker = sample(BASE + timedelta(seconds=20), "b" * 32, first)
    if case == "same-run":
        _, after, worker = sample(BASE + timedelta(seconds=20), "a" * 32, first)
    elif case == "old-clock":
        _, after, worker = sample(BASE, "b" * 32, first)
    else:
        before = {**first, "unexpected": "1"}
    with pytest.raises(AssertionError):
        checks.held_worker_metadata(
            first, after, worker, previous=before if case == "bad-previous" else first
        )


def catalogs(ordinal=1):
    names = ["procrastinate_workers_id_seq", *[f"sequence_{i}" for i in range(12)]]
    configs = [
        {
            "schema": "public",
            "name": name,
            "data_type": "bigint",
            "start": 1,
            "minimum": 1,
            "maximum": 9223372036854775807,
            "increment": 1,
            "cache": 1,
            "cycle": False,
            "owner": "laicai",
            "persistence": "p",
            "acl": None,
            "owned_by": [
                {
                    "schema": "public",
                    "table": "procrastinate_workers",
                    "column": "id",
                    "dependency": "i",
                }
            ]
            if name == names[0]
            else [],
        }
        for name in names
    ]
    old_states = {name: {"last_value": 1, "is_called": False} for name in names}
    old_states[names[0]]["is_called"] = ordinal == 2
    new_states = deepcopy(old_states)
    new_states[names[0]] = {"last_value": ordinal, "is_called": True}
    required = [
        "platform_metadata",
        "procrastinate_workers",
        "fund_cash_recovery_events",
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
        "simulation_facts",
    ]
    logical = {
        name: {"count": 0, "sha256": "a" * 64}
        for name in [*required, *[f"table_{i}" for i in range(69 - len(required))]]
    }
    logical["platform_metadata"]["count"] = 4 if ordinal == 1 else 24
    logical["platform_security_audit_events"]["sha256"] = hashlib.sha256(b"").hexdigest()
    for table in ("stock_cash_evidence_snapshots", "stock_cash_evidence_receipts"):
        logical[table]["sha256"] = hashlib.sha256(b"").hexdigest()
    logical["schema"] = {
        "sha256": "b" * 64,
        "trigger_count": 106,
        "components": {
            key: "c" * 64
            for key in ("columns", "triggers", "sequences", "constraints", "indexes", "functions")
        },
    }
    logical["schema"]["components"]["sequences"] = _sequence_hash(old_states)
    before = {
        "logical": logical,
        "protection_and_sequences": {
            "contract": "current-worker-restore-catalog/v1",
            "schema_revision": "0046_forward_simulation",
            "table_count": 69,
            "triggers": {"count": 106, "sha256": "d" * 64, "items": []},
            "sequences": {"count": 13, "sha256": "e" * 64, "items": configs},
        },
    }
    after = deepcopy(before)
    after["logical"]["platform_metadata"] = {"count": 24, "sha256": "f" * 64}
    after["logical"]["schema"]["sha256"] = "0" * 64
    after["logical"]["schema"]["components"]["sequences"] = _sequence_hash(new_states)
    return before, after, old_states, new_states


@pytest.mark.parametrize("ordinal", [1, 2])
def test_only_one_worker_id_allocation_changes_per_new_owner(ordinal):
    assert checks.sequence_delta(*catalogs(ordinal), ordinal) is None


@pytest.mark.parametrize("missing", [False, True])
def test_current_process_catalog_requires_explicit_empty_security_audit_when_both_match(missing):
    before, after, old, new = catalogs()
    for value in (before, after):
        if missing:
            del value["logical"]["platform_security_audit_events"]
            value["logical"]["replacement_stable"] = {"count": 0, "sha256": "a" * 64}
        else:
            value["logical"]["platform_security_audit_events"] = {"count": 1, "sha256": "a" * 64}
    with pytest.raises(AssertionError):
        checks.sequence_delta(before, after, old, new, 1)


@pytest.mark.parametrize(
    "case",
    [
        "head",
        "table-count",
        "trigger-count",
        "protection",
        "source",
        "journal",
        "finance",
        "worker-row",
        "other-sequence",
        "extra-allocation",
        "bad-sequence-type",
        "columns",
        "sequence-hash",
        "schema-hash",
        "metadata-count",
    ],
)
def test_current_schema_all_tables_and_exact_sequence_delta_are_closed(case):
    before, after, old, new = catalogs()
    if case == "head":
        before["protection_and_sequences"]["schema_revision"] = "0041_fund_cash_sources"
        after["protection_and_sequences"] = deepcopy(before["protection_and_sequences"])
    elif case in {"table-count", "trigger-count"}:
        key = "table_count" if case == "table-count" else "triggers"
        if key == "triggers":
            before["protection_and_sequences"][key]["count"] = 95
        else:
            before["protection_and_sequences"][key] = 64
        after["protection_and_sequences"] = deepcopy(before["protection_and_sequences"])
    elif case == "protection":
        after["protection_and_sequences"]["triggers"]["sha256"] = "0" * 64
    elif case in {"source", "journal", "finance", "worker-row"}:
        name = {
            "source": "fund_cash_source_receipts",
            "journal": "fund_cash_recovery_events",
            "finance": "simulation_facts",
            "worker-row": "procrastinate_workers",
        }[case]
        after["logical"][name]["count"] = 1
    elif case == "other-sequence":
        new["sequence_0"]["is_called"] = True
    elif case == "extra-allocation":
        new["procrastinate_workers_id_seq"]["last_value"] = 2
    elif case == "bad-sequence-type":
        new["procrastinate_workers_id_seq"]["last_value"] = True
    elif case == "columns":
        after["logical"]["schema"]["components"]["columns"] = "0" * 64
    elif case == "sequence-hash":
        after["logical"]["schema"]["components"]["sequences"] = "0" * 64
    elif case == "schema-hash":
        after["logical"]["schema"]["sha256"] = before["logical"]["schema"]["sha256"]
    else:
        after["logical"]["platform_metadata"]["count"] = 25
    with pytest.raises(AssertionError):
        checks.sequence_delta(before, after, old, new, 1)
