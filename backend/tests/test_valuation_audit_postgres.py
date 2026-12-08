"""Independent report-integrity, pagination and provider-isolation regression audit."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import insert, text
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import counts, database, key, workspace
from valuation_fixtures import change_input, seed

from laicai.execution import (
    accounts,
    kernel,
    readiness,
    replay,
    valuation_audit,
    valuation_jobs,
    valuation_service,
    valuation_sources,
)
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport
from laicai.market.models import Instrument

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def refresh(session, item):
    result = valuation_service.refresh(session, item.account_id, test_scope=True)
    assert result["status"] in ("complete", "incomplete"), result
    return session.get(SimulationValuationReport, result["report_id"])


@pytest.mark.parametrize("field", ["account_id", "currency", "initial_cash", "created_at"])
def test_self_consistent_hashes_cannot_replace_revision_zero_opening_identity(
    workspace,
    monkeypatch,
    field,
):
    item = seed(workspace, monkeypatch, mode="cash")
    original = refresh(workspace, item)
    assert original.account_revision == 0 and original.last_fact_id is None
    values = {
        column.name: deepcopy(getattr(original, column.name))
        for column in SimulationValuationReport.__table__.columns
        if column.name != "sequence"
    }
    values["account_payload"][field] = {
        "account_id": str(uuid4()),
        "currency": "USD",
        "initial_cash": "200000",
        "created_at": replay.encode(item.clock.now - timedelta(days=1)),
    }[field]
    values["state_hash"] = replay.digest(values["account_payload"])
    row = workspace.get(SimulationAccount, item.account_id)
    values["id"] = replay.digest(
        valuation_service._identity(
            row,
            0,
            values["state_hash"],
            values["as_of"],
            values["input_hash"],
            values["manifest_hash"],
        )
    )
    values["payload"]["account_state_hash"] = values["state_hash"]
    values["payload"]["report_id"] = values["id"]
    values["payload_hash"] = replay.digest(values["payload"])
    # This corruption simulation is a new rollback-only report. It does not
    # disable immutable triggers or alter the valid report/account/facts.
    workspace.execute(insert(SimulationValuationReport).values(**values))
    with pytest.raises(accounts.AccountConflict, match="VALUATION_REPORT_INVALID"):
        valuation_service.history(workspace, item.account_id, scope="fixture")
    assert valuation_service.verify_report(row, original)["report_id"] == original.id


def two_reports(session, item, monkeypatch):
    refresh(session, item)
    change_input(item, monkeypatch, actions=None)
    refresh(session, item)
    return valuation_service.history(session, item.account_id, scope="fixture", limit=1)


@pytest.mark.parametrize("case", ["different_account", "different_scope", "foreign_watermark"])
def test_cursor_cannot_mix_account_or_scope_even_with_existing_global_sequences(
    workspace,
    monkeypatch,
    case,
):
    first_item = seed(workspace, monkeypatch, mode="missing")
    first_page = two_reports(workspace, first_item, monkeypatch)
    second_item = seed(workspace, monkeypatch, mode="missing")
    second_page = two_reports(workspace, second_item, monkeypatch)
    account_id = second_item.account_id
    cursor = first_page["next_cursor"]
    if case != "different_account":
        watermark, before = valuation_service._decode_cursor(
            cursor, first_item.account_id, "fixture"
        )
        cursor = valuation_service._cursor(
            account_id, "real" if case == "different_scope" else "fixture", watermark, before
        )
    with pytest.raises(accounts.AccountConflict, match="INVALID_VALUATION_CURSOR"):
        valuation_service.history(workspace, account_id, scope="fixture", limit=1, cursor=cursor)
    assert second_page["latest_report_id"] != first_page["latest_report_id"]


@pytest.mark.parametrize("transaction_action", ["none", "commit", "rollback"])
def test_provider_cannot_escape_readonly_transaction_and_write_shared_data(
    workspace,
    monkeypatch,
    transaction_action,
):
    item = seed(workspace, monkeypatch)
    identity = workspace.get(Instrument, item.instrument_id)
    before = identity.name

    def provider(loader, context, now):
        if transaction_action != "none":
            getattr(loader, transaction_action)()
        loader.execute(
            text("UPDATE instruments SET name = :name WHERE id = :id"),
            {"name": "must-not-write", "id": item.instrument_id},
        )
        return item.valuation_input

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: provider})
    result = valuation_service.refresh(workspace, item.account_id, test_scope=True)
    assert result == {
        "status": "blocked",
        "reason_code": "VALUATION_PROVIDER_STORAGE_UNAVAILABLE",
        "report_id": None,
    }
    workspace.refresh(identity)
    assert identity.name == before and workspace.scalar(text("SELECT 1")) == 1


def test_history_watermark_waits_for_preallocated_same_account_report_commit(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
    inserted, release, reading = Event(), Event(), Event()

    def writer():
        with Session(database) as session, session.begin():
            report_id = refresh(session, item).id
            inserted.set()
            assert release.wait(timeout=10), "test failed to release its owned account transaction"
        return report_id

    def reader():
        with Session(database) as session, session.begin():
            reading.set()
            return valuation_service.history(session, item.account_id, scope="fixture", limit=1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(writer)
        try:
            assert inserted.wait(timeout=10)
            read = pool.submit(reader)
            assert reading.wait(timeout=10)
            # Identity is allocated but uncommitted. The account lock must keep
            # the reader from capturing a watermark that ignores this report.
            assert not Event().wait(timeout=0.15)
            assert not read.done()
        finally:
            release.set()
        report_id = writing.result(timeout=10)
        page = read.result(timeout=10)
    assert page["latest_report_id"] == report_id
    assert [item["report_id"] for item in page["items"]] == [report_id]
    assert page["has_more"] is False


def test_reading_old_report_does_not_load_sources_or_validate_current_valuation_manifest(
    workspace,
    monkeypatch,
):
    item = seed(workspace, monkeypatch)
    original = refresh(workspace, item)
    expected = deepcopy(original.payload)

    def forbidden(*args, **kwargs):
        pytest.fail(
            "historical report read must not recompute with current sources or implementation"
        )

    monkeypatch.setattr(valuation_service, "manifest", forbidden)
    monkeypatch.setattr(valuation_sources, "load", forbidden)
    page = valuation_service.history(workspace, item.account_id, scope="fixture")
    assert page["items"] == [expected]


@pytest.mark.parametrize("case", ["missing", "foreign_id", "wrong_hash", "future_booking"])
def test_read_validation_requires_exact_original_fact_anchor(workspace, monkeypatch, case):
    item = seed(workspace, monkeypatch)
    report = refresh(workspace, item)
    row = workspace.get(SimulationAccount, item.account_id)
    _, facts, _ = accounts._reconstruct(workspace, row)
    assert report.account_revision > 0
    supplied = [
        SimpleNamespace(
            sequence=fact.sequence,
            id=fact.id,
            result_hash=fact.result_hash,
            processed_at=fact.processed_at,
        )
        for fact in facts
    ]
    anchor = next(fact for fact in supplied if fact.sequence == report.account_revision)
    if case == "missing":
        supplied.remove(anchor)
    elif case == "foreign_id":
        anchor.id = "a" * 64
    elif case == "wrong_hash":
        anchor.result_hash = "b" * 64
    else:
        anchor.processed_at = report.known_at + timedelta(microseconds=1)
    # Read-path defense is independent of insertion-time SQL constraints. Only
    # detached evidence is changed here; persistent account history is untouched.
    with pytest.raises(accounts.AccountConflict, match="VALUATION_REPORT_INVALID"):
        valuation_service.verify_report(row, report, facts=supplied)
    assert valuation_service.verify_report(row, report, facts=facts) == report.payload


def test_actual_dispatch_keeps_last_report_and_account_when_sources_or_runtime_fail(
    database,
    monkeypatch,
):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
        before = accounts.read_account(session, item.account_id, test_scope=True)
        before_counts = counts(session, item.account_id)
    assert valuation_jobs.dispatch(database, item.account_id) is True
    with Session(database) as session:
        original = valuation_service.history(session, item.account_id, scope="fixture")["items"]
        assert len(original) == 1 and original[0]["status"] == "complete"

    item.clock.now += timedelta(seconds=1)
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {})
    assert valuation_jobs.dispatch(database, item.account_id) is True
    with Session(database) as session:
        job = session.get(SimulationValuationJob, item.account_id)
        assert job.status == "blocked" and job.reason_code == "VALUATION_EVIDENCE_MISSING"
        assert job.last_report_id == original[0]["report_id"]

    def broken_manifest():
        raise accounts.AccountConflict("VALUATION_ARTIFACT_MISMATCH")

    item.clock.now += timedelta(seconds=1)
    monkeypatch.setattr(valuation_service, "manifest", broken_manifest)
    assert valuation_jobs.dispatch(database, item.account_id) is False
    with Session(database) as session:
        page = valuation_service.history(session, item.account_id, scope="fixture")
        assert page["items"] == original
        assert page["job"]["status"] == "blocked"
        assert page["job"]["reason_code"] == "VALUATION_ARTIFACT_MISMATCH"
        assert accounts.read_account(session, item.account_id, test_scope=True) == before
        assert counts(session, item.account_id) == before_counts


@pytest.mark.parametrize("mode", ["complete", "missing", "pending", "cash"])
def test_explicit_audit_replays_saved_reports_without_reading_sources_or_writing(
    workspace, monkeypatch, mode
):
    item = seed(workspace, monkeypatch, mode=mode)
    report = refresh(workspace, item)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    before_counts = counts(workspace, item.account_id)
    job = workspace.get(SimulationValuationJob, item.account_id)
    before_job = valuation_jobs._marker(job)

    def forbidden(*args, **kwargs):
        pytest.fail("explicit replay must not request new source inputs or publish reports")

    monkeypatch.setattr(valuation_sources, "load", forbidden)
    monkeypatch.setattr(valuation_service, "refresh", forbidden)
    result = valuation_audit.verify(workspace, item.account_id, report.id)
    assert result["status"] == "verified"
    assert (
        result["report_id"] == report.id and result["account_revision"] == report.account_revision
    )
    assert result["payload_hash"] == report.payload_hash
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == before
    assert counts(workspace, item.account_id) == before_counts
    assert valuation_jobs._marker(job) == before_job


def copy_report_values(report):
    return {
        column.name: deepcopy(getattr(report, column.name))
        for column in SimulationValuationReport.__table__.columns
        if column.name != "sequence"
    }


def insert_resealed_report(session, item, values):
    row = session.get(SimulationAccount, item.account_id)
    values["input_hash"] = replay.digest(values["inputs"])
    values["manifest_hash"] = replay.digest(values["manifest"])
    values["id"] = replay.digest(
        valuation_service._identity(
            row,
            values["account_revision"],
            values["state_hash"],
            values["as_of"],
            values["input_hash"],
            values["manifest_hash"],
        )
    )
    values["payload"]["report_id"] = values["id"]
    values["payload_hash"] = replay.digest(values["payload"])
    session.execute(insert(SimulationValuationReport).values(**values))
    return session.get(SimulationValuationReport, values["id"])


def test_explicit_audit_refuses_different_saved_runtime_but_history_remains_readable(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    original = refresh(workspace, item)
    values = copy_report_values(original)
    values["manifest"]["contract"] = "valuation-runtime/other"
    report = insert_resealed_report(workspace, item, values)
    assert valuation_service.history(workspace, item.account_id, scope="fixture")["items"]
    with pytest.raises(accounts.AccountConflict, match="VALUATION_RUNTIME_UNAVAILABLE"):
        valuation_audit.verify(workspace, item.account_id, report.id)
    assert valuation_audit.verify(workspace, item.account_id, original.id)["status"] == "verified"


@pytest.mark.parametrize("failure", ["changed", "missing_file"])
def test_explicit_audit_maps_unavailable_current_runtime_without_recomputing(
    workspace, monkeypatch, failure
):
    item = seed(workspace, monkeypatch)
    report = refresh(workspace, item)

    def broken_manifest():
        if failure == "missing_file":
            raise FileNotFoundError("missing runtime artifact")
        raise accounts.AccountConflict("VALUATION_ARTIFACT_MISMATCH")

    monkeypatch.setattr(valuation_service, "manifest", broken_manifest)
    with pytest.raises(accounts.AccountConflict, match="VALUATION_RUNTIME_UNAVAILABLE"):
        valuation_audit.verify(workspace, item.account_id, report.id)


def test_explicit_audit_detects_resealed_receipt_that_does_not_reproduce_report(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    original = refresh(workspace, item)
    values = copy_report_values(original)
    values["inputs"]["accepted_prices"][0]["price"]["amount"] = "123.456789"
    report = insert_resealed_report(workspace, item, values)
    row = workspace.get(SimulationAccount, item.account_id)
    assert valuation_service.verify_report(row, report) == report.payload
    with pytest.raises(accounts.AccountConflict, match="VALUATION_REPLAY_MISMATCH"):
        valuation_audit.verify(workspace, item.account_id, report.id)


@pytest.mark.parametrize(
    "case",
    [
        "extra_price_key",
        "number_amount",
        "decimal_exponent",
        "naive_time",
        "boolean_int",
        "ambiguous_action",
        "unknown_action",
    ],
)
def test_explicit_audit_strictly_decodes_accepted_receipt_shapes(workspace, monkeypatch, case):
    item = seed(workspace, monkeypatch)
    original = refresh(workspace, item)
    values = copy_report_values(original)
    price = values["inputs"]["accepted_prices"][0]
    if case == "extra_price_key":
        price["price"]["unrecognized"] = "reject"
    elif case == "number_amount":
        price["price"]["amount"] = 123
    elif case == "decimal_exponent":
        price["price"]["amount"] = "1e2"
    elif case == "naive_time":
        price["recorded_at"] = "2026-01-01T00:00:00"
    elif case == "boolean_int":
        values["inputs"]["accepted_actions"]["complete"] = 1
    else:
        action = {
            "action_id": "fixture-malformed-action",
            "instrument_id": item.instrument_id,
            "currency": "CNY",
            "effective_at": replay.encode(item.valuation_input.as_of),
            "available_at": replay.encode(item.valuation_input.actions.available_at),
            "ratio" if case == "ambiguous_action" else "unrecognized": "2",
            "kind": "merger",
        }
        values["inputs"]["accepted_actions"]["events"] = [action]
    report = insert_resealed_report(workspace, item, values)
    with pytest.raises(accounts.AccountConflict, match="VALUATION_REPORT_INVALID"):
        valuation_audit.verify(workspace, item.account_id, report.id)


@pytest.mark.parametrize("kind", ["dividend", "split", "unsupported"])
def test_explicit_audit_reconstructs_supported_typed_action_receipts(workspace, monkeypatch, kind):
    item = seed(workspace, monkeypatch)
    at = item.valuation_input.as_of
    common = {
        "action_id": f"fixture-audit-{kind}",
        "instrument_id": item.instrument_id,
        "currency": "CNY",
        "available_at": item.valuation_input.actions.available_at,
    }
    if kind == "dividend":
        action = kernel.Dividend(
            **common,
            record_at=at - timedelta(hours=1),
            ex_at=at + timedelta(days=1),
            pay_at=at + timedelta(days=2),
            gross_per_share=Decimal("1"),
            withholding_rate=Decimal("0.1"),
            money_quantum=Decimal("0.01"),
        )
    elif kind == "split":
        action = readiness.SplitEvent(**common, effective_at=at, ratio=Decimal("2"))
    else:
        action = readiness.UnsupportedAction(**common, effective_at=at, kind="merger")
    change_input(item, monkeypatch, actions=replace(item.valuation_input.actions, events=(action,)))
    report = refresh(workspace, item)
    assert report.status == "incomplete"
    assert valuation_audit.verify(workspace, item.account_id, report.id)["status"] == "verified"


def test_explicit_audit_uses_original_revision_after_equal_time_account_head_advances(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    report = refresh(workspace, item)
    accounts.set_state(
        workspace,
        item.account_id,
        state="stopped",
        expected_revision=report.account_revision,
        key=key(),
        test_scope=True,
    )
    result = valuation_audit.verify(workspace, item.account_id, report.id)
    assert result["account_revision"] == report.account_revision
    assert result["status"] == "verified"


def test_explicit_audit_cannot_read_foreign_report_or_disable_test_scope(workspace, monkeypatch):
    first = seed(workspace, monkeypatch)
    report = refresh(workspace, first)
    second = seed(workspace, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="VALUATION_REPORT_NOT_FOUND"):
        valuation_audit.verify(workspace, second.account_id, report.id)
    with pytest.raises(accounts.AccountConflict, match="ACCOUNT_SCOPE_MISMATCH"):
        valuation_audit.verify(workspace, first.account_id, report.id, test_scope=False)
