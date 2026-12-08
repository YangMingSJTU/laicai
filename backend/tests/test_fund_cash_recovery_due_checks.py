"""Synthetic stopped evidence only; no process, database, artifact or source IO."""

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import fund_cash_recovery_due_checks as checks
import pytest
from fund_cash_chain_checks import OutcomeUnconfirmed
from test_fund_cash_recovery_process_checks import catalogs, sample

from laicai.market import fund_cash_recovery_contract as contract
from laicai.market.fund_cash_recovery_store import RecoveryRequestState, _chain_digest
from laicai.market.fund_cash_refresh_contract import (
    KEYS,
    RefreshRecord,
    RefreshStatusV2,
    decode_record,
    next_check_at,
    project_status_v2,
)
from laicai.market.fund_cash_refresh_contract import encode_record as encode_refresh
from laicai.platform.scan_records import (
    PROFILE_KEY,
    decode_profile,
    encode_profile,
    metadata_key,
)
from laicai.platform.scan_records import (
    decode_record as decode_scan,
)
from laicai.platform.scan_records import (
    encode_record as encode_scan,
)

TARGET = datetime(2026, 10, 23, 16, 5, tzinfo=UTC)


def scenario(outcome="published", ordinal=1):
    pending = RefreshRecord(
        TARGET - timedelta(minutes=2),
        None,
        None,
        None,
        0,
        "in_progress",
        "FUND_CASH_REFRESH_IN_PROGRESS",
        None,
        None,
    )
    before = {"queue_schema_version": "installed-version", **encode_refresh(pending)}
    before, after, worker = sample(TARGET + timedelta(seconds=1), "1" * 32, before)
    slot = decode_scan(after[metadata_key("fund_cash_sources")])
    terminal = replace(
        pending,
        attempt=slot.started_at,
        finished=slot.finished_at,
        success=slot.finished_at if outcome == "published" else None,
        next_attempt=next_check_at(slot.finished_at)
        if outcome == "published"
        else slot.finished_at + timedelta(minutes=15),
        failures=0 if outcome == "published" else 1,
        outcome=outcome,
        reason="FUND_CASH_REFRESH_PUBLISHED"
        if outcome == "published"
        else "FUND_CASH_REFRESH_SOURCE_REJECTED",
        snapshot_id="d" * 64 if outcome == "published" else None,
        receipt_id="e" * 64 if outcome == "published" else None,
    )
    after.update(encode_refresh(terminal))
    guard = {
        "version": "fund-cash-process-guard/v1",
        "attempt_id": "a" * 32,
        "host_fingerprint": "f" * 64,
        "device": "0" * 15 + "1",
        "file_id": "0" * 31 + "2",
        "content_sha256": "c" * 64,
    }
    arguments = {
        "database_name": "laicai_test_process_" + "f" * 32,
        "database_oid": 1234,
        "source_head": None,
    }
    original = contract.build_started(pending, attempt_id="a" * 32, guard=guard, **arguments)
    at = TARGET - timedelta(minutes=1)
    state = {**arguments, "guard": guard, "guard_confirmed_exclusive": True, "now": at}
    view = contract.preview(pending, original, **state)
    rearm = contract.apply(view.token, pending, original, request_id="c" * 32, **state)
    new_pending = replace(pending, attempt=terminal.attempt)
    new_guard = {**guard, "attempt_id": "b" * 32, "file_id": "0" * 31 + "3"}
    new_started = contract.build_started(
        new_pending, attempt_id="b" * 32, guard=new_guard, **arguments
    )
    consumed = contract.build_consumed(original, rearm, new_started, now=terminal.attempt)
    rows = []
    for index, value in enumerate((original, rearm, consumed, new_started), 1):
        stamp = (
            value.attempt_at
            if isinstance(value, contract.Started)
            else value.approved_at
            if isinstance(value, contract.Rearm)
            else value.consumed_at
        )
        fields = {
            "instrument_id": "XSHG:510300",
            "ordinal": index,
            "previous_id": None if not rows else rows[-1]["id"],
            "event_digest": contract.event_digest(value),
            "recorded_at": datetime.fromisoformat(stamp),
        }
        rows.append(
            {
                "id": _chain_digest(**fields),
                **fields,
                "recorded_at": stamp,
                "kind": ("started", "rearmed", "consumed", "started")[index - 1],
                "attempt_id": value.attempt_id,
                "request_id": None if isinstance(value, contract.Started) else value.request_id,
                "payload": value.model_dump(mode="json"),
            }
        )

    def state_at(record, checked, current, request, count):
        return {
            "status": RefreshStatusV2.model_validate(
                project_status_v2(
                    record,
                    checked_at=checked,
                    enabled=True,
                    current_started=current,
                    last_request=request,
                )
            ).model_dump(mode="json"),
            "ordinal": count,
            "started": current.model_dump(mode="json"),
            "rearm": rearm.model_dump(mode="json"),
            "consumed": None if request.consumed is None else consumed.model_dump(mode="json"),
        }

    request = RecoveryRequestState(rearm, consumed, new_started, original)
    old_state = state_at(
        pending,
        TARGET - timedelta(seconds=1),
        original,
        RecoveryRequestState(rearm, original_started=original),
        2,
    )
    new_state = state_at(terminal, TARGET + timedelta(seconds=12), new_started, request, 4)
    if ordinal == 1:
        return before, after, worker, old_state, new_state, rows[:2], rows
    _, restarted, second = sample(TARGET + timedelta(seconds=21), "2" * 32, after)
    final_state = state_at(terminal, TARGET + timedelta(seconds=32), new_started, request, 4)
    return after, restarted, second, new_state, final_state, rows, deepcopy(rows)


def catalog_case(outcome="published", ordinal=1):
    before, after, old, new = catalogs(ordinal)
    for snap in (before, after):
        for key, item in snap["logical"].items():
            if key != "schema" and item["count"] == 0:
                item["sha256"] = hashlib.sha256(b"").hexdigest()
        protection = snap["protection_and_sequences"]
        triggers = [
            {
                "schema": "public",
                "table": "test_table",
                "name": f"trigger_{i}",
                "enabled": "O",
                "definition": f"CREATE TRIGGER test_{i}",
            }
            for i in range(106)
        ]
        protection["triggers"] = {
            "count": 106,
            "items": triggers,
            "sha256": checks._digest(triggers),
        }
        protection["sequences"]["sha256"] = checks._digest(protection["sequences"]["items"])
        snap["logical"]["fund_cash_recovery_events"] = {
            "count": 2 if snap is before and ordinal == 1 else 4,
            "sha256": "1" * 64 if snap is before and ordinal == 1 else "2" * 64,
        }
        for table in checks._SOURCE_TABLES:
            count = 1 if outcome == "published" and (ordinal == 2 or snap is after) else 0
            snap["logical"][table] = {
                "count": count,
                "sha256": "3" * 64 if count else hashlib.sha256(b"").hexdigest(),
            }
    return before, after, old, new


def test_due_first_worker_accepts_new_published_attempt():
    before, after, worker = sample()
    from laicai.market.fund_cash_refresh_contract import decode_record
    from laicai.platform.scan_records import decode_record as decode_scan
    from laicai.platform.scan_records import metadata_key

    pending = decode_record({key: before[key] for key in KEYS})
    cash = decode_scan(after[metadata_key("fund_cash_sources")])
    published = replace(
        pending,
        attempt=cash.started_at,
        finished=cash.finished_at,
        success=cash.finished_at,
        next_attempt=next_check_at(cash.finished_at),
        outcome="published",
        reason="FUND_CASH_REFRESH_PUBLISHED",
        snapshot_id="c" * 64,
        receipt_id="d" * 64,
    )
    after.update(encode_refresh(published))
    assert checks.worker_metadata(before, after, worker, ordinal=1)["outcome"] == "published"


@pytest.mark.parametrize("outcome", ["published", "failed"])
@pytest.mark.parametrize("ordinal", [1, 2])
def test_both_known_terminal_branches_and_independent_restart(outcome, ordinal):
    before, after, worker, old_state, state, old_rows, rows = scenario(outcome, ordinal)
    assert checks.worker_metadata(before, after, worker, ordinal=ordinal)["outcome"] == outcome
    result = checks.journal_projection(old_state, state, old_rows, rows, worker, ordinal=ordinal)
    assert result["original_attempt_id"] == "a" * 32 and result["new_attempt_id"] == "b" * 32
    assert result["outcome"] == outcome and result["next_attempt_at"] == TARGET.isoformat()
    assert (
        checks.catalog_delta(*catalog_case(outcome, ordinal), ordinal=ordinal, outcome=outcome)
        is None
    )
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("phase", ["raised", "running", "missing"])
@pytest.mark.parametrize("outcome", ["published", "failed"])
def test_unknown_source_owner_retains_even_with_terminal_keys_and_worker_zero(phase, outcome):
    before, after, worker, *_ = scenario(outcome)
    key = metadata_key("fund_cash_sources")
    if phase == "missing":
        del after[key]
    else:
        scan = decode_scan(after[key])
        after[key] = encode_scan(
            replace(scan, phase=phase, finished_at=None if phase == "running" else scan.finished_at)
        )
    with pytest.raises(OutcomeUnconfirmed):
        checks.worker_metadata(before, after, worker, ordinal=1)


@pytest.mark.parametrize(
    "field",
    [
        "status",
        "runner_exit_code",
        "runner_exit_confirmed",
        "descendants_confirmed",
        "direct_child_pid",
    ],
)
def test_native_exit_evidence_is_required(field):
    before, after, worker, *_ = scenario()
    worker.pop(field)
    with pytest.raises(OutcomeUnconfirmed):
        checks.worker_metadata(before, after, worker, ordinal=1)


@pytest.mark.parametrize(
    "field",
    [
        "market_enabled",
        "disclosures_enabled",
        "profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_enabled",
        "fixture_database",
    ],
)
def test_all_scan_gates_and_database_mode_are_exact(field):
    before, after, worker, *_ = scenario()
    profile = decode_profile(after[PROFILE_KEY])
    after[PROFILE_KEY] = encode_profile(replace(profile, **{field: not getattr(profile, field)}))
    with pytest.raises(AssertionError):
        checks.worker_metadata(before, after, worker, ordinal=1)


@pytest.mark.parametrize(
    "case",
    [
        "extra",
        "queue",
        "cursor",
        "profile-clock",
        "scan-order",
        "generation",
        "same-run",
        "restart-refresh",
        "pending",
        "unchanged",
    ],
)
def test_metadata_closed_keys_clocks_generation_and_terminal_result(case):
    ordinal = 2 if case in {"same-run", "restart-refresh"} else 1
    before, after, worker, *_ = scenario(ordinal=ordinal)
    if case == "extra":
        after["extra"] = "not allowed"
    elif case == "queue":
        after["queue_schema_version"] = "other"
    elif case == "cursor":
        after["prediction:issuance_cursor"] = "[1]"
    elif case == "profile-clock":
        after[PROFILE_KEY] = encode_profile(
            replace(decode_profile(after[PROFILE_KEY]), started_at=TARGET - timedelta(seconds=1))
        )
    elif case == "scan-order":
        key = metadata_key("backtest")
        item = decode_scan(after[key])
        after[key] = encode_scan(replace(item, started_at=TARGET, finished_at=TARGET))
    elif case == "generation":
        key = metadata_key("fund_cash_sources")
        after[key] = encode_scan(replace(decode_scan(after[key]), run_id="e" * 32))
    elif case == "same-run":
        after[PROFILE_KEY] = encode_profile(
            replace(decode_profile(after[PROFILE_KEY]), run_id="1" * 32)
        )
    else:
        record = decode_record({key: after[key] for key in KEYS})
        if case == "restart-refresh":
            record = replace(record, attempt=record.attempt + timedelta(microseconds=1))
        elif case == "pending":
            record = replace(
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
        else:
            record = replace(record, outcome="unchanged", reason="FUND_CASH_REFRESH_UNCHANGED")
        after.update(encode_refresh(record))
    with pytest.raises((AssertionError, OutcomeUnconfirmed)):
        checks.worker_metadata(before, after, worker, ordinal=ordinal)


@pytest.mark.parametrize(
    "case",
    [
        "prefix",
        "extra-column",
        "missing-column",
        "ordinal",
        "predecessor",
        "row-id",
        "digest",
        "attempt",
        "request",
        "kind",
        "recorded-offset",
        "recorded-future",
        "payload-extra",
        "new-guard",
        "old-success",
        "state-old-attempt",
        "missing-consumed",
        "changed-next",
        "before-clock",
        "after-clock",
        "repeated-consumption",
    ],
)
def test_journal_full_rows_prefix_projection_and_real_worker_window_reject(case):
    before, after, worker, old_state, state, old_rows, rows = scenario()
    if case == "prefix":
        old_rows[0]["payload"]["database_oid"] = 999
    elif case == "extra-column":
        rows[2]["extra"] = 1
    elif case == "missing-column":
        rows[2].pop("event_digest")
    elif case == "ordinal":
        rows[2]["ordinal"] = True
    elif case == "predecessor":
        rows[2]["previous_id"] = "0" * 64
    elif case == "row-id":
        rows[2]["id"] = "0" * 64
    elif case == "digest":
        rows[2]["event_digest"] = "0" * 64
    elif case == "attempt":
        rows[2]["attempt_id"] = "b" * 32
    elif case == "request":
        rows[2]["request_id"] = "e" * 32
    elif case == "kind":
        rows[2]["kind"] = "rearmed"
    elif case == "recorded-offset":
        rows[2]["recorded_at"] = "2026-10-24T00:05:02+08:00"
    elif case == "recorded-future":
        rows[2]["recorded_at"] = (TARGET + timedelta(days=1)).isoformat()
    elif case == "payload-extra":
        rows[2]["payload"]["extra"] = "bad"
    elif case == "new-guard":
        rows[3]["payload"]["guard"]["file_id"] = rows[0]["payload"]["guard"]["file_id"]
    elif case == "old-success":
        old_state["status"] = deepcopy(state["status"])
    elif case == "state-old-attempt":
        state["started"] = deepcopy(old_state["started"])
    elif case == "missing-consumed":
        state["consumed"] = None
    elif case == "changed-next":
        state["rearm"]["next_attempt_at"] = (TARGET + timedelta(days=1)).isoformat()
    elif case == "before-clock":
        worker["started_at"] = (TARGET - timedelta(seconds=2)).isoformat()
    elif case == "after-clock":
        worker["finished_at"] = (TARGET + timedelta(seconds=13)).isoformat()
    else:
        rows.append(deepcopy(rows[-1]))
    with pytest.raises(AssertionError):
        checks.journal_projection(old_state, state, old_rows, rows, worker, ordinal=1)


@pytest.mark.parametrize("case", ["prefix", "rows", "state", "next-due"])
def test_restart_cannot_mutate_consumed_or_launch_a_later_attempt(case):
    _, _, worker, old_state, state, old_rows, rows = scenario(ordinal=2)
    if case == "prefix":
        old_rows[2]["payload"]["request_id"] = "e" * 32
    elif case == "rows":
        rows.pop()
    elif case == "state":
        state["status"]["current_attempt_id"] = "e" * 32
    else:
        worker["finished_at"] = (TARGET + timedelta(days=1)).isoformat()
    with pytest.raises(AssertionError):
        checks.journal_projection(old_state, state, old_rows, rows, worker, ordinal=2)


@pytest.mark.parametrize("outcome", ["published", "failed"])
@pytest.mark.parametrize("ordinal", [1, 2])
@pytest.mark.parametrize(
    "case",
    [
        "head",
        "table-count",
        "protection",
        "trigger-item",
        "sequence-config",
        "extra-allocation",
        "other-sequence",
        "journal-count",
        "source-count",
        "finance",
        "worker-row",
        "structure",
        "metadata-count",
        "empty-hash",
    ],
)
def test_catalog_all_tables_protections_definitions_and_exact_sequence_delta(
    outcome, ordinal, case
):
    before, after, old, new = catalog_case(outcome, ordinal)
    if case == "head":
        after["protection_and_sequences"]["schema_revision"] = "0041_fund_cash_sources"
    elif case == "table-count":
        after["logical"].pop("simulation_facts")
    elif case == "protection":
        after["protection_and_sequences"]["triggers"]["count"] = 96
    elif case == "trigger-item":
        for snap in (before, after):
            snap["protection_and_sequences"]["triggers"]["items"][0]["enabled"] = "D"
    elif case == "sequence-config":
        after["protection_and_sequences"]["sequences"]["items"][0]["cache"] = 2
    elif case == "extra-allocation":
        new["procrastinate_workers_id_seq"]["last_value"] = 3
    elif case == "other-sequence":
        new["sequence_0"]["is_called"] = True
    elif case == "journal-count":
        after["logical"]["fund_cash_recovery_events"]["count"] = 5
    elif case == "source-count":
        after["logical"]["fund_cash_source_receipts"]["count"] = 2
    elif case == "finance":
        after["logical"]["simulation_facts"]["sha256"] = "e" * 64
    elif case == "worker-row":
        after["logical"]["procrastinate_workers"]["count"] = 1
    elif case == "structure":
        after["logical"]["schema"]["components"]["columns"] = "0" * 64
    elif case == "metadata-count":
        after["logical"]["platform_metadata"]["count"] = 25
    else:
        for snap in (before, after):
            snap["logical"]["simulation_facts"]["sha256"] = "e" * 64
    with pytest.raises(AssertionError):
        checks.catalog_delta(before, after, old, new, ordinal=ordinal, outcome=outcome)


@pytest.mark.parametrize("missing", [False, True])
def test_natural_catalog_requires_explicit_empty_security_audit_even_when_both_match(missing):
    before, after, old, new = catalog_case()
    for value in (before, after):
        if missing:
            del value["logical"]["platform_security_audit_events"]
            value["logical"]["replacement_stable"] = {
                "count": 0,
                "sha256": hashlib.sha256(b"").hexdigest(),
            }
        else:
            value["logical"]["platform_security_audit_events"] = {"count": 1, "sha256": "a" * 64}
    with pytest.raises(AssertionError):
        checks.catalog_delta(before, after, old, new, ordinal=1, outcome="published")


def test_restart_rejects_unknown_previous_source_owner_even_if_new_worker_returned():
    before, after, worker, *_ = scenario(ordinal=2)
    key = metadata_key("fund_cash_sources")
    before[key] = encode_scan(replace(decode_scan(before[key]), phase="raised"))
    with pytest.raises(OutcomeUnconfirmed):
        checks.worker_metadata(before, after, worker, ordinal=2)


def test_restart_old_profile_gates_must_also_be_admitted():
    before, after, worker, *_ = scenario(ordinal=2)
    before[PROFILE_KEY] = encode_profile(
        replace(decode_profile(before[PROFILE_KEY]), market_enabled=True)
    )
    with pytest.raises(AssertionError):
        checks.worker_metadata(before, after, worker, ordinal=2)


def _reseal(rows):
    for index, row in enumerate(rows, 1):
        value = contract.admit_event(row["payload"])
        row["event_digest"] = contract.event_digest(value)
        row["previous_id"] = None if index == 1 else rows[index - 2]["id"]
        row["id"] = _chain_digest(
            instrument_id=row["instrument_id"],
            ordinal=index,
            previous_id=row["previous_id"],
            event_digest=row["event_digest"],
            recorded_at=datetime.fromisoformat(row["recorded_at"]),
        )


@pytest.mark.parametrize(
    "case",
    [
        "consumed-request",
        "new-id",
        "new-database",
        "new-host",
        "same-file",
        "stale-pending-digest",
        "different-head",
    ],
)
def test_resealed_individually_valid_payloads_cannot_break_consumption_association(case):
    _, _, worker, old_state, state, old_rows, rows = scenario()
    if case == "consumed-request":
        rows[2]["payload"]["request_id"] = "e" * 32
    elif case == "new-id":
        rows[2]["payload"]["new_attempt_id"] = "e" * 32
    elif case == "new-database":
        rows[3]["payload"]["database_oid"] = 4321
    elif case == "new-host":
        rows[3]["payload"]["guard"]["host_fingerprint"] = "0" * 64
    elif case == "same-file":
        rows[3]["payload"]["guard"]["file_id"] = rows[0]["payload"]["guard"]["file_id"]
    elif case == "stale-pending-digest":
        rows[3]["payload"]["original_pending_digest"] = rows[0]["payload"][
            "original_pending_digest"
        ]
    else:
        rows[3]["payload"]["source_head"] = {
            "snapshot_id": "d" * 64,
            "receipt_id": "e" * 64,
            "ordinal": 1,
        }
    _reseal(rows)
    with pytest.raises(AssertionError):
        checks.journal_projection(old_state, state, old_rows, rows, worker, ordinal=1)


def test_forged_status_model_copy_does_not_drop_unknown_fields():
    _, _, worker, old_state, state, old_rows, rows = scenario()
    state["status"] = RefreshStatusV2.model_validate(state["status"]).model_copy(
        update={"extra": "bad"}
    )
    with pytest.raises(AssertionError):
        checks.journal_projection(old_state, state, old_rows, rows, worker, ordinal=1)


@pytest.mark.parametrize("ordinal", [True, 0, 3, "1"])
def test_all_three_entrypoints_require_exact_worker_ordinal(ordinal):
    before, after, worker, old_state, state, old_rows, rows = scenario()
    with pytest.raises(AssertionError):
        checks.worker_metadata(before, after, worker, ordinal=ordinal)
    with pytest.raises(AssertionError):
        checks.journal_projection(old_state, state, old_rows, rows, worker, ordinal=ordinal)
    with pytest.raises(AssertionError):
        checks.catalog_delta(*catalog_case(), ordinal=ordinal, outcome="published")
