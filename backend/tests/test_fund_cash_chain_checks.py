"""Pure synthetic evidence only; no credentials, source IO, DB or processes."""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Inexact, localcontext
from types import SimpleNamespace

import fund_cash_chain_checks as checks
import pytest
from test_fund_cash_coverage import row as policy_row
from test_fund_cash_recovery_contract import GUARD
from test_fund_cash_source_storage import rows
from test_fund_cash_yield_read import source_batch
from test_sse_fund_cash_collection import bundle

from laicai.market.fund_cash_recovery_contract import build_started
from laicai.market.fund_cash_refresh_contract import (
    KEYS,
    RecoveryStatus,
    RefreshRecord,
    RefreshStatusV2,
    next_check_at,
    project_record,
)
from laicai.market.fund_cash_refresh_contract import encode_record as encode_refresh
from laicai.market.fund_cash_source_contract import assemble
from laicai.market.providers.sse_fund_cash_collection import CollectionBundle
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

BASE = datetime(2026, 10, 23, 5, 59, 58, tzinfo=UTC)
CURSORS = {
    "prediction:issuance_cursor": "[]",
    "prediction:maturity_cursor": "[]",
    "registered_observation_cursor.real": "",
}
REGISTERED = "registered_observation_scan.real"
BEFORE = {"queue_schema_version": "synthetic", "normal-quote-metadata": "fixed"}
DISABLED = {
    "market_collection",
    "fund_distributions",
    "fund_profiles",
    "stock_profiles",
    "stock_daily",
}
SKIPPED = {
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "decision_window",
    "order_confirmation",
}


def sample(start=BASE, *, run_id="a" * 32, refresh=None):
    profile = Profile(
        run_id,
        1,
        "research_only",
        False,
        False,
        False,
        True,
        False,
        False,
        True,
        start + timedelta(seconds=1),
    )
    values = {**BEFORE, **CURSORS, PROFILE_KEY: encode_profile(profile)}
    offset, scans = 2, {}
    for key in ORDER:
        phase = "disabled" if key in DISABLED else "skipped" if key in SKIPPED else "returned"
        begin = start + timedelta(seconds=offset) if phase == "returned" else None
        end = begin + timedelta(seconds=3 if key == "fund_cash_sources" else 1) if begin else None
        scans[key] = ScanRecord(run_id, 1, phase, begin, end)
        values[metadata_key(key)] = encode_record(scans[key])
        offset += (3 if key == "fund_cash_sources" else 1) if begin else 0
    if refresh is None:
        attempt = scans["fund_cash_sources"].started_at
        finished = attempt + timedelta(seconds=2)
        refresh = RefreshRecord(
            attempt,
            finished,
            finished,
            next_check_at(finished),
            0,
            "published",
            "FUND_CASH_REFRESH_PUBLISHED",
            "c" * 64,
            "d" * 64,
        )
    values.update(encode_refresh(refresh))
    values[REGISTERED] = scans["registered_observation"].started_at.isoformat()
    return (
        values,
        {
            "started_at": start.isoformat(),
            "finished_at": (start + timedelta(seconds=20)).isoformat(),
        },
        refresh,
    )


def test_first_and_distinct_not_due_restart_are_exact_v5_and_json_safe():
    first, worker, record = sample()
    result = checks.worker_metadata(BEFORE, first, worker)
    assert result["run_id"] == "a" * 32 and result["coverage"] == list(COVERAGE)
    json.dumps(result, allow_nan=False)
    assert len(set(first) - set(BEFORE)) == 23
    second, later, _ = sample(BASE + timedelta(seconds=30), run_id="b" * 32, refresh=record)
    assert checks.worker_metadata(first, second, later, previous=first)["run_id"] == "b" * 32


@pytest.mark.parametrize("phase", ["raised", "pending", "running", "missing"])
def test_exit_zero_and_even_published_rows_never_hide_an_unknown_source_phase(phase):
    values, worker, _ = sample()
    key = metadata_key("fund_cash_sources")
    item = decode_record(values[key])
    if phase == "missing":
        del values[key]
    else:
        values[key] = encode_record(
            replace(
                item,
                phase=phase,
                started_at=None if phase == "pending" else item.started_at,
                finished_at=None if phase in {"pending", "running"} else item.finished_at,
            )
        )
    with pytest.raises(checks.OutcomeUnconfirmed) as caught:
        checks.worker_metadata(BEFORE, values, worker)
    assert vars(caught.value)["code"] == checks.UNKNOWN and checks.UNKNOWN in checks.PRESERVE


@pytest.mark.parametrize("case", ["missing", "partial", "in_progress", "malformed"])
def test_unconfirmed_refresh_never_authorizes_database_drop(case):
    values, worker, record = sample()
    if case == "missing":
        for key in KEYS:
            del values[key]
    elif case == "partial":
        del values[KEYS[2]]
    elif case == "malformed":
        values[KEYS[0]] = "PRIVATE"
    else:
        values.update(
            encode_refresh(
                replace(
                    record,
                    finished=None,
                    success=None,
                    next_attempt=None,
                    outcome="in_progress",
                    reason="FUND_CASH_REFRESH_IN_PROGRESS",
                    snapshot_id=None,
                    receipt_id=None,
                )
            )
        )
    with pytest.raises(checks.OutcomeUnconfirmed):
        checks.worker_metadata(BEFORE, values, worker)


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
def test_every_wrong_profile_gate_rejects_without_expanding_source_permission(field):
    values, worker, _ = sample()
    profile = decode_profile(values[PROFILE_KEY])
    values[PROFILE_KEY] = encode_profile(replace(profile, **{field: not getattr(profile, field)}))
    with pytest.raises(AssertionError):
        checks.worker_metadata(BEFORE, values, worker)


@pytest.mark.parametrize(
    "case",
    [
        "extra",
        "baseline-change",
        "old-v4",
        "cursor",
        "order",
        "future",
        "noncanonical",
        "next-plan",
        "restart-receipt",
        "same-run",
    ],
)
def test_exact_metadata_plan_identity_and_scan_clock_boundaries(case):
    values, worker, record = sample()
    before, previous = BEFORE, None
    if case in {"restart-receipt", "same-run"}:
        first = values
        values, worker, _ = sample(
            BASE + timedelta(seconds=30),
            run_id="a" * 32 if case == "same-run" else "b" * 32,
            refresh=replace(record, receipt_id="e" * 64) if case == "restart-receipt" else record,
        )
        before = previous = first
    elif case == "extra":
        values["unknown"] = "1"
    elif case == "baseline-change":
        values["normal-quote-metadata"] = "changed"
    elif case == "old-v4":
        values[PROFILE_KEY] = values[PROFILE_KEY].replace("[5,", "[4,", 1)
    elif case == "cursor":
        values[next(iter(CURSORS))] = "[1]"
    elif case == "next-plan":
        # Deliberately malformed compact bytes; do not use the validating encoder.
        raw = json.loads(values[KEYS[0]])
        raw[3] += 1
        values[KEYS[0]] = json.dumps(raw, separators=(",", ":"))
    elif case == "noncanonical":
        values[REGISTERED] = values[REGISTERED].replace("+00:00", "Z")
    else:
        key = metadata_key("registered_observation")
        item = decode_record(values[key])
        stamp = BASE if case == "order" else BASE + timedelta(days=1)
        values[key] = encode_record(
            replace(item, started_at=stamp, finished_at=stamp + timedelta(seconds=1))
        )
        values[REGISTERED] = stamp.isoformat()
    expected = checks.OutcomeUnconfirmed if case == "next-plan" else AssertionError
    with pytest.raises(expected):
        checks.worker_metadata(before, values, worker, previous=previous)


def catalogs():
    logical = {
        key: {"count": 0, "sha256": "a" * 64}
        for key in [
            "fund_cash_source_snapshots",
            "fund_cash_source_receipts",
            "fund_cash_recovery_events",
            "platform_metadata",
            "instruments",
            "simulation_facts",
            *[f"table_{i}" for i in range(60)],
        ]
    }
    logical["schema"] = {
        "sha256": "b" * 64,
        "trigger_count": 106,
        "components": {
            key: "c" * 64
            for key in ("columns", "triggers", "sequences", "constraints", "indexes", "functions")
        },
    }
    logical["platform_security_audit_events"] = {
        "count": 0,
        "sha256": hashlib.sha256(b"").hexdigest(),
    }
    for table in ("stock_cash_evidence_snapshots", "stock_cash_evidence_receipts"):
        logical[table] = {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    before = {
        "logical": logical,
        "protection_and_sequences": {
            "schema_revision": "0046_forward_simulation",
            "table_count": 69,
            "triggers": {"count": 106},
            "sequences": {"count": 13},
        },
    }
    after = deepcopy(before)
    for key in (
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
        "fund_cash_recovery_events",
        "platform_metadata",
    ):
        after["logical"][key] = {"count": 1, "sha256": "d" * 64}
    after["logical"]["schema"]["sha256"] = "e" * 64
    after["logical"]["schema"]["components"]["sequences"] = "f" * 64
    return before, after


def test_only_two_source_tables_and_operational_metadata_change_with_separate_sequence_oracle():
    before, after = catalogs()
    assert checks.source_delta(before, after) is None


@pytest.mark.parametrize("missing", [False, True])
def test_current_cash_catalog_requires_explicit_empty_security_audit_even_if_both_match(missing):
    before, after = catalogs()
    for value in (before, after):
        if missing:
            del value["logical"]["platform_security_audit_events"]
            value["logical"]["replacement_stable"] = {"count": 0, "sha256": "a" * 64}
        else:
            value["logical"]["platform_security_audit_events"] = {"count": 1, "sha256": "a" * 64}
    with pytest.raises(AssertionError):
        checks.source_delta(before, after)


@pytest.mark.parametrize(
    "case",
    [
        "instruments",
        "simulation_facts",
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "extra-table",
        "missing-table",
        "guard",
        "columns",
        "duplicate-receipt",
    ],
)
def test_source_delta_does_not_hide_catalog_financial_identity_or_schema_changes(case):
    before, after = catalogs()
    if case == "extra-table":
        after["logical"]["unexplained"] = {"count": 0}
    elif case == "missing-table":
        del after["logical"]["table_0"]
    elif case == "guard":
        after["protection_and_sequences"]["triggers"]["count"] = 94
    elif case == "columns":
        after["logical"]["schema"]["components"]["columns"] = "0" * 64
    elif case == "duplicate-receipt":
        after["logical"]["fund_cash_source_receipts"]["count"] = 2
    else:
        after["logical"][case]["sha256"] = "0" * 64
    with pytest.raises(AssertionError):
        checks.source_delta(before, after)


@pytest.fixture
def source(monkeypatch):
    payload = bundle().model_dump(mode="json")
    payload["started_at"] = "2026-10-23T06:00:00.0000001+00:00"
    payload["completed_at"] = "2026-10-23T06:00:00.0000123Z"
    batch = assemble(CollectionBundle.model_validate_json(json.dumps(payload)))
    registered = datetime(2026, 10, 23, 6, 0, 1, tzinfo=UTC)
    snapshot, receipt = rows(batch, recorded=registered)
    record = RefreshRecord(
        BASE + timedelta(seconds=2),
        registered + timedelta(seconds=1),
        registered + timedelta(seconds=1),
        next_check_at(registered),
        0,
        "published",
        "FUND_CASH_REFRESH_PUBLISHED",
        snapshot.id,
        receipt.id,
    )
    worker = {
        "started_at": BASE.isoformat(),
        "finished_at": (BASE + timedelta(seconds=20)).isoformat(),
    }
    state = SimpleNamespace(
        snapshot=snapshot,
        receipt=receipt,
        batch=batch,
        counts=[1, 1],
        statements=[],
        checked=registered + timedelta(seconds=2),
        status_changes={},
    )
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
    state.attempts = SimpleNamespace(
        ordinal=1,
        rearm=None,
        consumed=None,
        started=build_started(
            pending,
            attempt_id=GUARD["attempt_id"],
            database_name="laicai_test_chain",
            database_oid=123,
            source_head=None,
            guard=GUARD,
        ),
    )
    monkeypatch.setattr(checks.recovery_store, "load_state", lambda *_a, **_kw: state.attempts)

    class Connection:
        @contextmanager
        def begin(self):
            yield self

        def execute(self, statement):
            state.statements.append(str(statement))
            assert "READ ONLY" in str(statement)

    class Engine:
        @contextmanager
        def connect(self):
            yield Connection()

    class FakeSession:
        def __init__(self, _connection, *, autoflush):
            assert autoflush is False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def scalar(self, statement):
            state.statements.append(str(statement))
            assert "count(" in str(statement)
            return state.counts.pop(0)

    monkeypatch.setattr(checks, "Session", FakeSession, raising=False)
    monkeypatch.setattr(checks, "utc_now", lambda: state.checked, raising=False)
    monkeypatch.setattr(
        checks,
        "storage",
        SimpleNamespace(INSTRUMENT_ID="XSHG:510300", load_source=lambda *_args, **_kw: state),
        raising=False,
    )
    monkeypatch.setattr(
        checks,
        "load_status",
        lambda *_args, **kw: RefreshStatusV2.model_validate(
            {
                **project_record(record, checked_at=kw["checked_at"], enabled=True),
                "contract": "fund-cash-refresh/v2",
                "current_attempt_id": state.attempts.started.attempt_id,
                "recovery": None,
            }
        ).model_copy(update=state.status_changes),
        raising=False,
    )
    return state, Engine(), record, worker


def test_source_rows_uses_read_only_counts_and_keeps_original_seventh_digit_strings(source):
    state, engine, record, worker = source
    value = checks.source_rows(engine, record, worker)
    assert value["batch"] == state.batch.model_dump(mode="json")
    assert value["batch"]["bundle"]["started_at"].endswith("0000001+00:00")
    assert value["batch"]["bundle"]["completed_at"].endswith("0000123Z")
    assert value["receipt_id"] == state.receipt.id and value["snapshot_id"] == state.snapshot.id
    assert value["refresh"]["contract"] == "fund-cash-refresh/v2"
    assert value["refresh"]["current_attempt_id"] == state.attempts.started.attempt_id
    assert value["refresh"]["recovery"] is None
    json.dumps(value, allow_nan=False)
    assert state.statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"


def test_database_registration_offset_is_normalized_without_rewriting_source_clocks(source):
    state, engine, record, worker = source
    original = state.receipt.recorded_at
    state.snapshot.recorded_at = state.receipt.recorded_at = original.astimezone(
        timezone(timedelta(hours=8))
    )
    value = checks.source_rows(engine, record, worker)
    assert value["recorded_at"] == original.isoformat()
    assert value["batch"]["bundle"]["started_at"] == state.batch.bundle.started_at


@pytest.mark.parametrize(
    "changes",
    [
        {"current_attempt_id": None},
        {"current_attempt_id": "f" * 32},
        {"contract": "fund-cash-refresh/v1"},
        {"unexpected": "private"},
    ],
)
def test_source_status_v2_cannot_ignore_attempt_identity_or_accept_legacy(source, changes):
    state, engine, record, worker = source
    state.status_changes = changes
    with pytest.raises((AssertionError, ValueError)):
        checks.source_rows(engine, record, worker)


def test_first_source_cannot_gain_a_valid_but_unrelated_recovery_projection(source):
    state, engine, record, worker = source
    state.status_changes["recovery"] = RecoveryStatus.model_validate(
        {
            "contract": "fund-cash-recovery-status/v1",
            "state": "consumed",
            "request_id": "b" * 32,
            "original_attempt_id": "f" * 32,
            "original_attempt_at": "2026-10-21T01:00:00Z",
            "approved_at": "2026-10-21T02:00:00Z",
            "next_attempt_at": "2026-10-21T16:05:00Z",
            "consumed_at": record.attempt,
            "new_attempt_id": state.attempts.started.attempt_id,
        }
    )
    with pytest.raises(AssertionError, match="SOURCE_STATE_CHANGED"):
        checks.source_rows(engine, record, worker)


@pytest.mark.parametrize(
    "case",
    [
        "two-rows",
        "ordinal",
        "wrong-anchor",
        "raw-clock",
        "outside-worker",
        "recorded-after-success",
    ],
)
def test_source_rows_rejects_nonfirst_unbound_or_retimed_sources(source, case):
    state, engine, record, worker = source
    if case == "two-rows":
        state.counts = [1, 2]
    elif case == "ordinal":
        state.receipt.ordinal = 2
    elif case == "wrong-anchor":
        state.receipt.id = "f" * 64
    elif case == "raw-clock":
        state.receipt.started_at = state.receipt.started_at.replace("0000001", "0000000")
    elif case == "outside-worker":
        worker["started_at"] = "2026-10-23T06:00:00.000001+00:00"
    elif case == "recorded-after-success":
        state.receipt.recorded_at = record.success + timedelta(microseconds=1)
    with pytest.raises(AssertionError):
        checks.source_rows(engine, record, worker)


def test_current_catalog_wraps_only_the_current_snapshot_without_relabelling(monkeypatch):
    before, _ = catalogs()
    calls = []
    monkeypatch.setattr(checks.structure, "snapshot", lambda engine: calls.append(engine) or before)
    engine = object()
    assert checks.current_catalog(engine) is before and calls == [engine]


@pytest.mark.parametrize(
    "key,bad",
    [
        ("schema_revision", "0041_fund_cash_sources"),
        ("table_count", 64),
        ("triggers", {"count": 95}),
        ("sequences", {"count": 12}),
    ],
)
def test_current_catalog_rejects_old_or_incomplete_structure(monkeypatch, key, bad):
    before, _ = catalogs()
    before["protection_and_sequences"][key] = bad
    monkeypatch.setattr(checks.structure, "snapshot", lambda _engine: before)
    with pytest.raises(AssertionError):
        checks.current_catalog(object())


def sequence_case(ordinal=1):
    before, _ = catalogs()
    logical = before["logical"]
    logical["procrastinate_workers"] = logical.pop("table_0")
    worker = {
        "name": "procrastinate_workers_id_seq",
        "schema": "public",
        "data_type": "bigint",
        "start": 1,
        "minimum": 1,
        "maximum": 9223372036854775807,
        "increment": 1,
        "cache": 1,
        "cycle": False,
        "persistence": "p",
        "owner": "laicai",
        "owned_by": [
            {
                "schema": "public",
                "table": "procrastinate_workers",
                "column": "id",
                "dependency": "i",
            }
        ],
    }
    configs = [worker, *[{"name": f"other_{i}_seq"} for i in range(12)]]
    before["protection_and_sequences"]["sequences"]["items"] = configs
    old = {c["name"]: {"last_value": 1, "is_called": False} for c in configs}
    old[worker["name"]]["is_called"] = ordinal == 2
    new = deepcopy(old)
    new[worker["name"]] = {"last_value": ordinal, "is_called": True}
    after = deepcopy(before)
    for snapshot, state, digest in ((before, old, "1"), (after, new, "2")):
        snapshot["logical"]["schema"]["components"]["sequences"] = checks._sequence_hash(state)
        snapshot["logical"]["schema"]["sha256"] = digest * 64
    return before, after, old, new


@pytest.mark.parametrize("ordinal", [1, 2])
def test_current_sequence_oracle_accepts_exact_first_and_distinct_restart(ordinal):
    assert checks.worker_sequence_delta(*sequence_case(ordinal), ordinal) is None


@pytest.mark.parametrize(
    "case",
    [
        "old-guard",
        "extra-config",
        "duplicate-config",
        "bool-ordinal",
        "worker-config",
        "unrelated-sequence",
        "two-worker-ids",
        "bool-state",
        "missing-state",
        "wrong-hash",
        "columns",
        "unchanged-schema",
        "retained-worker",
    ],
)
def test_sequence_oracle_rejects_every_unexplained_allocation_and_structure_change(case):
    before, after, old, new = sequence_case()
    ordinal = 1
    if case == "old-guard":
        before["logical"]["schema"]["trigger_count"] = 95
    elif case == "extra-config":
        before["protection_and_sequences"]["sequences"]["items"].append({"name": "extra"})
    elif case == "duplicate-config":
        items = before["protection_and_sequences"]["sequences"]["items"]
        items[-1] = deepcopy(items[-2])
    elif case == "bool-ordinal":
        ordinal = True
    elif case == "worker-config":
        before["protection_and_sequences"]["sequences"]["items"][0]["cache"] = 2
    elif case == "unrelated-sequence":
        new["other_0_seq"]["last_value"] = 2
    elif case == "two-worker-ids":
        new["procrastinate_workers_id_seq"]["last_value"] = 2
    elif case == "bool-state":
        new["other_0_seq"]["last_value"] = True
    elif case == "missing-state":
        del new["other_0_seq"]
    elif case == "wrong-hash":
        after["logical"]["schema"]["components"]["sequences"] = "f" * 64
    elif case == "columns":
        after["logical"]["schema"]["components"]["columns"] = "f" * 64
    elif case == "unchanged-schema":
        after["logical"]["schema"]["sha256"] = before["logical"]["schema"]["sha256"]
    else:
        after["logical"]["procrastinate_workers"]["count"] = 1
    with pytest.raises(AssertionError):
        checks.worker_sequence_delta(before, after, old, new, ordinal)


def ready_case():
    # The shared historical fixture was collected on Oct 23 and cannot claim
    # coverage through that same Beijing day. Build this new synthetic receipt
    # on Oct 24 instead, without changing the frozen shared fixture.
    payload = source_batch(end=date(2026, 10, 22)).bundle.model_dump(mode="json")
    for key in ("started_at", "completed_at"):
        payload[key] = payload[key].replace("2026-10-23T", "2026-10-24T")
    for key in ("round_one", "round_two"):
        for frame in payload[key]:
            if frame["start"] == "2026-01-01":
                frame["end"] = "2026-10-23"
            frame["received_at"] = frame["received_at"].replace("2026-10-23T", "2026-10-24T")
    for report in payload["reports"]:
        report["received_at"] = report["received_at"].replace("2026-10-23T", "2026-10-24T")
    batch = assemble(CollectionBundle.model_validate_json(json.dumps(payload)))
    context = {
        "id": "v1:" + "2" * 64 + ":none:1",
        "instrument_id": "XSHG:510300",
        "quote_cutoff": "2026-10-24T05:00:00Z",
        "strategy_result_id": None,
        "snapshot_id": "2" * 64,
    }
    overview = {
        "instrument": {"id": "XSHG:510300"},
        "data_mode": "real",
        "view_context": context,
        "quote": {
            "id": "1" * 64,
            "trading_date": "2026-10-23",
            "close": "4.178",
            "currency": "CNY",
            "price_basis": "unadjusted",
        },
        "provenance": {"snapshot_id": "2" * 64, "cutoff": context["quote_cutoff"]},
    }
    origin = {
        "batch": batch.model_dump(mode="json"),
        "snapshot_id": batch.semantic_digest,
        "receipt_id": batch.receipt_digest,
        "recorded_at": "2026-10-24T06:00:01Z",
    }
    reports = [
        {
            "kind": r.report_kind,
            "year": r.report_year,
            "published_on": r.published_on.isoformat(),
            "document_url": r.document_url,
            "document_sha256": r.document_sha256,
            "document_size": r.document_size,
            "page_count": r.page_count,
            "received_at": r.received_at,
        }
        for r in batch.bundle.reports
    ]
    events = [
        {
            "id": f"XSHG:510300:{year}:distribution:1",
            "ex_date": ex,
            "declared_on": declared,
            "cash_per_unit": amount,
            "kind": "ordinary",
            "included": included,
            "exclusion_reason": None if included else "outside_window",
            "report_url": reports[i]["document_url"],
        }
        for i, (year, ex, declared, amount, included) in enumerate(
            [
                (2025, "2025-06-18", "2025-06-11", "0.088", False),
                (2026, "2026-01-19", "2026-01-12", "0.123", True),
            ]
        )
    ]
    cash = {
        "contract": "fund-cash-yield/v1",
        "instrument_id": "XSHG:510300",
        "data_mode": "real",
        "status": "ready",
        "reason_code": None,
        "checked_at": "2026-10-24T06:00:02Z",
        "expires_at": "2026-10-24T06:01:02Z",
        "view_context": deepcopy(context),
        "price": {
            "bar_id": "1" * 64,
            "date": "2026-10-23",
            "close": "4.178",
            "cutoff": context["quote_cutoff"],
            "currency": "CNY",
            "basis": "unadjusted",
            "unit": "fund_unit",
        },
        "source": {
            "snapshot_id": batch.semantic_digest,
            "receipt_id": batch.receipt_digest,
            "ordinal": "1",
            "started_at": batch.bundle.started_at,
            "completed_at": batch.bundle.completed_at,
            "recorded_at": origin["recorded_at"],
            "ranges": [
                {"start": "2025-01-01", "end": "2025-12-31"},
                {"start": "2026-01-01", "end": "2026-10-23"},
            ],
            "row_count": 4,
            "pages_per_round": 2,
            "reports": reports,
        },
        "result": {
            "policy_id": "sse-510300-cash-coverage-policy/2026-10-23",
            "coverage_start": "2025-10-01",
            "coverage_end": "2026-10-23",
            "window_start_exclusive": "2025-10-23",
            "window_end_inclusive": "2026-10-23",
            "knowledge_cutoff": "2026-10-23T15:59:59.999999Z",
            "knowledge_rule": "earlier_quote_cutoff_or_price_day_end",
            "cash_per_unit": {"numerator": "123", "denominator": "1000"},
            "yield_ratio": {"numerator": "123", "denominator": "4178"},
            "yield_percent": "2.943992",
            "events": events,
        },
        "payment_status": "unverified",
    }
    return cash, overview, origin


def test_ready_yield_is_closed_json_safe_and_independent_of_decimal_context():
    cash, overview, source = ready_case()
    originals = deepcopy((cash, overview, source))
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.traps[Inexact] = True
        expected = checks.ready_yield(
            cash, overview, source, expected_price_date=date(2026, 10, 23)
        )
    assert set(expected) == {
        "contract",
        "view_context",
        "price",
        "source",
        "result",
        "summary_percent",
    }
    assert expected["contract"] == "fund-cash-ready-expected/v1"
    assert expected["summary_percent"] == "2.94%" and expected["result"] == cash["result"]
    assert expected["price"] == cash["price"] and expected["source"] == cash["source"]
    assert expected["source"]["started_at"].endswith("0000001Z")
    assert expected["source"]["completed_at"].endswith("0000008Z")
    assert [report["received_at"][-9:] for report in expected["source"]["reports"]] == [
        ".0000004Z",
        ".0000005Z",
    ]
    json.dumps(expected, allow_nan=False)
    assert (cash, overview, source) == originals


@pytest.mark.parametrize(
    "close,n,d,percent,summary",
    [
        ("2.56", "123", "2560", "4.804688", "4.80%"),
        ("0.16", "123", "160", "76.875000", "76.88%"),
        ("2000", "123", "2000000", "0.006150", "<0.01%"),
        ("1230", "1", "10000", "0.010000", "0.01%"),
        ("123000000", "1", "1000000000", "0.000000", "<0.01%"),
    ],
)
def test_ready_yield_half_up_and_small_positive_summary_are_exact(close, n, d, percent, summary):
    cash, overview, source = ready_case()
    cash["price"]["close"] = overview["quote"]["close"] = close
    cash["result"]["yield_ratio"] = {"numerator": n, "denominator": d}
    cash["result"]["yield_percent"] = percent
    expected = checks.ready_yield(cash, overview, source, expected_price_date=date(2026, 10, 23))
    assert expected["summary_percent"] == summary


def test_same_day_original_quote_cutoff_wins_over_day_end_without_borrowing_now():
    cash, overview, source = ready_case()
    stamp = "2026-10-23T10:00:00Z"
    cash["price"]["cutoff"] = overview["view_context"]["quote_cutoff"] = stamp
    cash["view_context"]["quote_cutoff"] = stamp
    overview["provenance"]["cutoff"] = stamp
    cash["result"]["knowledge_cutoff"] = stamp
    assert (
        checks.ready_yield(cash, overview, source, expected_price_date=date(2026, 10, 23))[
            "result"
        ]["knowledge_cutoff"]
        == stamp
    )


@pytest.mark.parametrize(
    "path,bad",
    [
        (("status",), "unknown"),
        (("reason_code",), "SOURCE_POLICY_UNVERIFIED"),
        (("data_mode",), "fixture"),
        (("payment_status",), "paid"),
        (("price", "bar_id"), "f" * 64),
        (("price", "date"), "2026-10-22"),
        (("price", "close"), "4.18"),
        (("price", "currency"), "USD"),
        (("price", "basis"), "adjusted"),
        (("price", "unit"), "share"),
        (("source", "receipt_id"), "f" * 64),
        (("source", "ordinal"), "2"),
        (("source", "row_count"), 0),
        (("source", "completed_at"), "2026-10-24T06:00:00.0000007Z"),
        (("result", "policy_id"), "other"),
        (("result", "coverage_end"), "2026-10-22"),
        (("result", "window_start_exclusive"), "2025-10-22"),
        (("result", "window_end_inclusive"), "2026-10-24"),
        (("result", "knowledge_cutoff"), "2026-10-24T06:00:02Z"),
        (("result", "knowledge_rule"), "now"),
        (("result", "cash_per_unit", "numerator"), "0"),
        (("result", "yield_ratio"), {"numerator": "246", "denominator": "8356"}),
        (("result", "yield_percent"), "2.943991"),
        (("result", "events", 0, "included"), True),
        (("result", "events", 1, "cash_per_unit"), "1.23"),
        (("source", "reports", 0, "document_sha256"), "f" * 64),
        (("source", "reports", 1, "received_at"), "2026-10-24T06:00:00.0000006Z"),
    ],
)
def test_ready_yield_rejects_math_anchor_event_unit_or_receipt_mismatches(path, bad):
    cash, overview, source = ready_case()
    target = cash
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = bad
    with pytest.raises(AssertionError):
        checks.ready_yield(cash, overview, source, expected_price_date=date(2026, 10, 23))


@pytest.mark.parametrize(
    "case",
    [
        "wrong-day",
        "fixture-overview",
        "nonfinite",
        "float",
        "future-record",
        "expired",
        "extra",
        "wrong-context",
        "changed-source-id",
        "bad-report",
        "missing-event",
    ],
)
def test_ready_yield_never_creates_expected_values_from_unbound_or_invalid_inputs(case):
    cash, overview, source = ready_case()
    expected_day = date(2026, 10, 23)
    if case == "wrong-day":
        expected_day = date(2026, 10, 22)
    elif case == "fixture-overview":
        overview["data_mode"] = "fixture"
    elif case in {"nonfinite", "float"}:
        cash["price"]["close"] = overview["quote"]["close"] = (
            "NaN" if case == "nonfinite" else 4.178
        )
    elif case == "future-record":
        source["recorded_at"] = "2026-10-24T06:01:00Z"
    elif case == "expired":
        cash["expires_at"] = cash["checked_at"]
    elif case == "extra":
        cash["unexpected"] = "not admitted"
    elif case == "wrong-context":
        cash["view_context"]["snapshot_id"] = "3" * 64
    elif case == "changed-source-id":
        source["receipt_id"] = "f" * 64
    elif case == "bad-report":
        source["batch"]["bundle"]["reports"][0]["events"][0]["cash_per_ten_units"] = "8.8"
    else:
        cash["result"]["events"].pop()
    with pytest.raises((AssertionError, ValueError)):
        checks.ready_yield(cash, overview, source, expected_price_date=expected_day)


def rebind_source(cash, source, payload):
    batch = assemble(CollectionBundle.model_validate_json(json.dumps(payload)))
    source.update(
        batch=batch.model_dump(mode="json"),
        snapshot_id=batch.semantic_digest,
        receipt_id=batch.receipt_digest,
    )
    cash["source"].update(
        snapshot_id=batch.semantic_digest,
        receipt_id=batch.receipt_digest,
        row_count=sum(len(json.loads(f.raw_utf8)["result"]) for f in batch.bundle.round_one),
    )


@pytest.mark.parametrize(
    "case",
    [
        "unreviewed-tail",
        "unreviewed-prewindow",
        "unit-conversion-tail",
        "report-reissued",
        "report-title",
        "report-missing",
        "cash-replaced",
        "cash-missing",
        "declaration-conflict",
        "unit-gap",
    ],
)
def test_ready_oracle_independently_rejects_unreviewed_catalog_or_unit_coverage(case):
    cash, overview, source = ready_case()
    payload = deepcopy(source["batch"]["bundle"])
    if case in {"unit-gap", "declaration-conflict"}:
        report = payload["reports"][1]
        if case == "unit-gap":
            report["unit_movement"].update(opening_units="101.00", closing_units="101.00")
        else:
            report["events"][0]["declared_on"] = "2026-01-13"
            cash["result"]["events"][1]["declared_on"] = "2026-01-13"
    else:
        for key in ("round_one", "round_two"):
            for frame in payload[key]:
                year = int(frame["start"][:4])
                if year != (2025 if case == "unreviewed-prewindow" else 2026):
                    continue
                raw = json.loads(frame["raw_utf8"])
                values = raw["result"]
                if case in {"unreviewed-tail", "unreviewed-prewindow", "unit-conversion-tail"}:
                    day = "2025-02-01" if case == "unreviewed-prewindow" else "2026-10-23"
                    values.append(
                        policy_row(
                            day,
                            "ZZZZ",
                            "基金份额折算公告" if case == "unit-conversion-tail" else "未审核事项",
                            "其他事项",
                            "临时报告(基金)",
                        )
                    )
                elif case == "report-reissued":
                    duplicate = deepcopy(next(v for v in values if "2025年年度报告" in v["TITLE"]))
                    duplicate["URL"] = duplicate["URL"].replace("W6CZ", "ZZZZ")
                    values.append(duplicate)
                else:
                    target = next(
                        v
                        for v in values
                        if (
                            "2025年年度报告" in v["TITLE"]
                            if case.startswith("report")
                            else v["SSEDATE"] == "2026-01-12"
                        )
                    )
                    if case.endswith("missing"):
                        values.remove(target)
                    elif case == "report-title":
                        target["TITLE"] += "更正"
                    else:
                        target["URL"] = target["URL"].replace("VTCZ", "ZZZZ")
                values.sort(key=lambda v: v["SSEDATE"], reverse=True)
                for i, value in enumerate(values, 1):
                    value["NUM"] = str(i)
                raw["pageHelp"].update(data=values, total=len(values))
                frame["raw_utf8"] = json.dumps(raw)
    # Missing/retitled required report anchors already fail structural source
    # admission; the other cases expose the separate ready-policy oracle gap.
    with pytest.raises((AssertionError, ValueError)):
        rebind_source(cash, source, payload)
        checks.ready_yield(cash, overview, source, expected_price_date=date(2026, 10, 23))


@pytest.mark.parametrize(
    "case",
    [
        "bad-context-token",
        "wrong-knowledge-day",
        "float-page-count",
        "integer-included",
        "bool-included",
        "long-watermark",
        "overflow-watermark",
    ],
)
def test_ready_oracle_rejects_valid_equal_python_but_invalid_public_json(case):
    cash, overview, source = ready_case()
    if case == "bad-context-token":
        cash["view_context"]["id"] = overview["view_context"]["id"] = "not-a-context"
    elif case in {"long-watermark", "overflow-watermark"}:
        value = "1" * 20 if case == "long-watermark" else "9223372036854775808"
        token = "v1:" + "2" * 64 + ":none:" + value
        cash["view_context"]["id"] = overview["view_context"]["id"] = token
    elif case == "wrong-knowledge-day":
        stamp = "2026-09-01T10:00:00Z"
        cash["price"]["cutoff"] = cash["view_context"]["quote_cutoff"] = stamp
        overview["view_context"]["quote_cutoff"] = overview["provenance"]["cutoff"] = stamp
        cash["result"]["knowledge_cutoff"] = stamp
    elif case == "float-page-count":
        cash["source"]["pages_per_round"] = 2.0
    elif case == "integer-included":
        cash["result"]["events"][1]["included"] = 1
    else:
        cash["result"]["events"][0]["included"] = 0
    with pytest.raises(AssertionError):
        checks.ready_yield(cash, overview, source, expected_price_date=date(2026, 10, 23))


@pytest.mark.parametrize(
    "day", [date(2026, 9, 30), date(2027, 1, 1), datetime(2026, 10, 23, tzinfo=UTC), "2026-10-23"]
)
def test_ready_oracle_price_epoch_and_exact_date_type_cannot_expand(day):
    cash, overview, source = ready_case()
    with pytest.raises(AssertionError, match="READY_PRICE_DATE_INVALID"):
        checks.ready_yield(cash, overview, source, expected_price_date=day)
