"""Partial restoration uses the original corporate envelope and exact product identity."""

import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import current_worker_partial_fixture as fixture
import current_worker_partial_restore_checks as checks
import pytest
import test_current_worker_partial_fixture as fixture_test
import test_current_worker_partial_journal as journal_test
from test_current_worker_report_restore_checks import (
    catalog,
    job_values,
    metadata,
    put_jobs,
    raw,
    rows,
)

from laicai.execution import corporate_sources, replay

T = fixture_test.ANCHOR + timedelta(seconds=20)
START = T + timedelta(seconds=10)
CHECKED = T + timedelta(minutes=15, seconds=15)
STOP = CHECKED + timedelta(seconds=3)
HEALTH = "00000000-0000-0000-0000-000000000099"
TARGET = {
    "database": "laicai_test_restore_" + "c" * 32,
    "oid": 700001,
    "owner": "laicai",
    "owner_oid": 16001,
    "marker": "laicai-local-backup-restore:" + "c" * 32,
    "system_identifier": "7000000000000000000",
}


def receipt_rows(monkeypatch, descriptor, at):
    session, frame, _ = fixture_test.persisted(monkeypatch, descriptor)
    supplied, registry, finals = fixture.frozen_corporate_inputs(descriptor)
    result = []
    for role in checks.split.ROLES:
        account = session.rows[
            fixture.chain.SimulationAccount, descriptor["chain"][f"{role}_account_id"]
        ]
        _, payload = corporate_sources.validate(
            supplied,
            row=account,
            identity=frame.identity,
            now=at,
            registry=registry,
            finalization_approvals=finals,
        )
        digest = replay.digest(payload)
        proof = supplied.evidence.proof
        result.append(
            {
                "id": replay.digest({"account_id": account.id, "input_hash": digest}),
                "account_id": account.id,
                "input_hash": digest,
                "payload": payload,
                **{
                    key: replay.encode(getattr(proof, key))
                    for key in (
                        "instrument_id",
                        "currency",
                        "source_id",
                        "data_mode",
                        "source_id",
                        "covered_from",
                        "covered_through",
                        "available_at",
                        "recorded_at",
                    )
                },
            }
        )
    return result


@pytest.fixture
def scenario(monkeypatch):
    descriptor = fixture_test.descriptor()
    journal_test.prepare_descriptor(descriptor)
    old_receipts = receipt_rows(monkeypatch, descriptor, T)
    new_receipts = old_receipts
    jobs = job_values(descriptor)
    for role in checks.split.ROLES:
        jobs["corporate"][role]["last_input_hash"] = old_receipts[0]["input_hash"]
    current = job_values(descriptor, CHECKED)
    for role in checks.split.ROLES:
        current["corporate"][role]["last_input_hash"] = new_receipts[0]["input_hash"]
    before = {
        "contract": checks.shared.CONTRACT,
        "tables": dict.fromkeys(checks.TABLES),
        "sequence_runtime": {
            name: {"last_value": 1, "is_called": True}
            for name in sorted(
                checks.shared.QUEUE_SEQUENCES
                | {checks.journal.SEQUENCE}
                | {f"other_sequence_{index}" for index in range(9)}
            )
        },
    }
    before["sequence_runtime"]["procrastinate_jobs_id_seq"]["last_value"] = 2
    before["sequence_runtime"]["procrastinate_events_id_seq"]["last_value"] = 4
    put_jobs(before["tables"], jobs)
    old_health = "00000000-0000-0000-0000-000000000001"

    def queue_job(identifier, check, status, attempts, worker):
        return {
            "id": identifier,
            "queue_name": "platform",
            "task_name": "platform.health_check",
            "priority": 0,
            "lock": None,
            "queueing_lock": None,
            "args": {"check_id": check},
            "status": status,
            "scheduled_at": None,
            "attempts": attempts,
            "abort_requested": False,
            "worker_id": worker,
        }

    before["tables"].update(
        {
            "simulation_action_evidence": rows(old_receipts),
            "platform_metadata": metadata(T, "a" * 32),
            "worker_checks": rows([{"id": old_health, "completed_at": T}]),
            "procrastinate_jobs": rows(
                [queue_job(1, old_health, "succeeded", 1, 1), queue_job(2, HEALTH, "todo", 0, None)]
            ),
            "procrastinate_events": rows(
                [
                    {
                        "id": index,
                        "job_id": 1 if index < 4 else 2,
                        "type": ["deferred", "started", "succeeded", "deferred"][index - 1],
                        "at": T,
                    }
                    for index in range(1, 5)
                ]
            ),
            "procrastinate_workers": rows(
                [{"id": 1, "last_heartbeat": START - timedelta(seconds=60)}]
            ),
        }
    )
    after = deepcopy(before)
    put_jobs(after["tables"], current)
    after["tables"]["simulation_action_evidence"] = rows(old_receipts)
    after["tables"]["platform_metadata"] = metadata(CHECKED, "b" * 32)
    after["tables"]["worker_checks"] = rows(
        [
            {"id": old_health, "completed_at": T},
            {"id": HEALTH, "completed_at": START + timedelta(seconds=1, microseconds=1)},
        ]
    )
    after["tables"]["procrastinate_jobs"] = rows(
        [queue_job(1, old_health, "succeeded", 1, None), queue_job(2, HEALTH, "succeeded", 1, 2)]
    )
    after["tables"]["procrastinate_events"] = sorted(
        [
            *before["tables"]["procrastinate_events"],
            raw({"id": 5, "job_id": 2, "type": "started", "at": START + timedelta(seconds=1)}),
            raw({"id": 6, "job_id": 2, "type": "succeeded", "at": START + timedelta(seconds=2)}),
        ]
    )
    after["tables"]["procrastinate_workers"] = rows(
        [{"id": 2, "last_heartbeat": STOP - timedelta(seconds=1)}]
    )
    after["sequence_runtime"]["procrastinate_events_id_seq"]["last_value"] = 6
    after["sequence_runtime"]["procrastinate_workers_id_seq"]["last_value"] = 2
    financial, proof, markers, old_sources, new_sources = journal_test.evidence(
        descriptor, jobs, current
    )
    before.update(proof_tables=proof, capture_markers=markers)
    after.update(proof_tables=deepcopy(proof), capture_markers=deepcopy(markers))
    before["tables"][checks.journal.TABLE] = old_sources
    after["tables"][checks.journal.TABLE] = new_sources
    before["sequence_runtime"][checks.journal.SEQUENCE]["last_value"] = 5
    after["sequence_runtime"][checks.journal.SEQUENCE]["last_value"] = 10
    return SimpleNamespace(
        before=before,
        after=after,
        descriptor=descriptor,
        jobs=jobs,
        current=current,
        financial=financial,
    )


def audit(item, before_catalog=None, after_catalog=None):
    return checks.after_run(
        before_catalog or catalog(item.before),
        after_catalog or catalog(item.after),
        baseline_operations=item.before,
        after_operations=item.after,
        descriptor=item.descriptor,
        baseline_jobs=item.jobs,
        baseline_financial=item.financial,
        target_started_at=START,
        target_stopped_at=STOP,
        health_check_id=HEALTH,
        target_identity=TARGET,
    )


def test_closed_delta_reuses_original_receipts_and_captures_all_five_edges(scenario):
    before = deepcopy(scenario)
    result = audit(scenario)
    assert result["jobs_rechecked"] == 5
    assert result["new_action_receipts"] == 0
    assert result["stable_tables"] == 63
    assert result["journal"]["new_events"] == 5
    assert scenario.__dict__ == before.__dict__


@pytest.mark.parametrize("change", ["append", "edit", "delete", "clock"])
def test_corporate_receipt_table_remains_exact_even_when_catalog_is_rehashed(scenario, change):
    table = "simulation_action_evidence"
    values = [json.loads(item) for item in scenario.after["tables"][table]]
    if change == "append":
        values.append({**values[0], "id": "0" * 64})
    elif change == "delete":
        values.pop()
    elif change == "clock":
        values[0]["recorded_at"] = replay.encode(CHECKED)
    else:
        values[0]["payload"]["actions"][0]["gross_per_share"] = "2"
    scenario.after["tables"][table] = rows(values)
    with pytest.raises(checks.PartialRestoreChecksRejected):
        audit(scenario)


@pytest.mark.parametrize(
    "key,bad",
    [
        ("marker", "laicai-current-worker-restore-owner:" + "c" * 32),
        ("database", "retained"),
        ("oid", True),
        ("owner_oid", 0),
        ("owner", "other"),
        ("system_identifier", ""),
    ],
)
def test_product_target_is_distinct_and_exact(key, bad):
    value = {**TARGET, key: bad}
    with pytest.raises(checks.PartialRestoreChecksRejected, match="TARGET_IDENTITY_INVALID"):
        checks.validate_target_identity(value, "source")


@pytest.mark.parametrize(
    "key",
    [
        "corporate.strategy",
        "corporate.benchmark",
        "valuation.strategy",
        "valuation.benchmark",
        "comparison",
    ],
)
def test_all_original_jobs_must_recheck_at_the_original_due(scenario, key):
    original = dict(checks._pairs(scenario.jobs))[key]
    current = deepcopy(scenario.current)
    if key == "comparison":
        current[key] = original
    else:
        family, role = key.split(".")
        current[family][role] = original
    assert not checks._rechecked(current, scenario.jobs, target_started_at=START)


@pytest.mark.parametrize(
    "table",
    [
        "simulation_facts",
        "simulation_commands",
        "account_valuations",
        "account_comparisons",
        "platform_task_source_deliveries",
        "stock_daily_receipts",
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "stock_share_evidence_snapshots",
        "stock_share_evidence_receipts",
        "other_stable_0",
    ],
)
def test_no_unlisted_table_delta_is_allowed(scenario, table):
    after = catalog(scenario.after)
    after["logical"][table]["sha256"] = "0" * 64
    with pytest.raises(checks.PartialRestoreChecksRejected):
        audit(scenario, after_catalog=after)


@pytest.mark.parametrize("change", ["old", "insert", "no-due", "report", "sequence"])
def test_journal_cannot_hide_rewrites_or_unscheduled_work(scenario, change):
    table = checks.journal.TABLE
    values = [json.loads(item) for item in scenario.after["tables"][table]]
    target = next(row for row in values if row["id"] == 10)
    if change == "old":
        values[0]["captured_at"] = replay.encode(STOP)
    elif change == "insert":
        target.update(operation="insert", before=None)
    elif change == "no-due":
        target["after"]["last_checked_at"] = replay.encode(START)
    elif change == "report":
        target["context"]["strategy"]["valuation_report_id"] = "0" * 64
    else:
        scenario.after["sequence_runtime"][checks.journal.SEQUENCE]["last_value"] += 1
    scenario.after["tables"][table] = rows(values)
    with pytest.raises(checks.PartialRestoreChecksRejected):
        audit(scenario)
