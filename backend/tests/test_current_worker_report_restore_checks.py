"""Resource-free restore recheck evidence: mocks and normal pure TEST receipts."""

import ast
import inspect
import json
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta, timezone
from types import SimpleNamespace

import current_worker_report_restore_checks as checks
import current_worker_split_chain_fixture as chain_fixture
import pytest
import test_current_worker_report_restore_journal as journal_test
import test_current_worker_split_chain_fixture as chain_test
import test_current_worker_split_fixture as fixture_test

from laicai.execution import corporate_sources, replay
from laicai.platform.scan_records import Profile, ScanRecord, encode_profile, encode_record

T = chain_test.ANCHOR + timedelta(seconds=20)
START = T + timedelta(seconds=10)
CHECKED = T + timedelta(minutes=15, seconds=15)
STOP = CHECKED + timedelta(seconds=3)
HEALTH = "00000000-0000-0000-0000-000000000099"
TARGET = {
    "database": "laicai_test_restore_" + "c" * 32,
    "oid": 700001,
    "owner": "laicai",
    "owner_oid": 16001,
    "marker": "laicai-current-worker-restore-owner:" + "d" * 32,
}


def raw(row):
    return json.dumps(replay.encode(row), ensure_ascii=False, sort_keys=True)


def rows(values):
    return sorted(raw(row) for row in values)


def job_values(descriptor, at=T):
    chain = descriptor["chain"]
    result = {"corporate": {}, "valuation": {}}
    for category in result:
        for index, role in enumerate(checks.split.ROLES):
            result[category][role] = {
                "account_id": chain[f"{role}_account_id"],
                "last_seen_revision": 9 if role == "strategy" else 6,
                "last_input_hash": "a" * 64,
                "last_checked_at": replay.encode(at),
                "next_check_at": replay.encode(at + timedelta(minutes=15)),
                "status": "ready",
                "reason_code": None,
            }
            if category == "valuation":
                result[category][role]["last_report_id"] = str(index + 1) * 64
    result["comparison"] = {
        "pair_id": chain["pair_id"],
        "last_strategy_revision": 9,
        "last_benchmark_revision": 6,
        "last_strategy_valuation_sequence": 4,
        "last_benchmark_valuation_sequence": 3,
        "last_input_hash": "b" * 64,
        "last_report_id": "c" * 64,
        "last_checked_at": replay.encode(at),
        "next_check_at": replay.encode(at + timedelta(minutes=15)),
        "status": "incomplete",
        "reason_code": "COMPARISON_INCOMPLETE",
    }
    return result


def put_jobs(tables, value):
    tables["action_jobs"] = rows(value["corporate"].values())
    tables["valuation_jobs"] = rows(value["valuation"].values())
    tables["comparison_jobs"] = rows([value["comparison"]])


def metadata(at, run_id):
    profile = Profile(run_id, 1, "full", False, False, False, False, False, False, True, at)
    values = [
        {"key": checks.PROFILE_KEY, "value": encode_profile(profile)},
        {"key": "queue_schema_version", "value": "3.9.0"},
        {"key": "prediction:issuance_cursor", "value": "[]"},
        {"key": "prediction:maturity_cursor", "value": "[]"},
        {"key": checks.REGISTERED_CURSOR_KEY, "value": ""},
        {
            "key": checks.REGISTERED_SCAN_KEY,
            "value": (at + timedelta(microseconds=100)).isoformat(),
        },
    ]
    for key in checks.COVERAGE:
        disabled = key in {
            "market_collection",
            "fund_distributions",
            "fund_profiles",
            "fund_cash_sources",
            "stock_profiles",
            "stock_daily",
        }
        record = ScanRecord(
            run_id,
            1,
            "disabled" if disabled else "returned",
            None if disabled else at,
            None if disabled else at + timedelta(seconds=1),
        )
        values.append({"key": checks.metadata_key(key), "value": encode_record(record)})
    return rows(values)


def receipt_rows(monkeypatch, descriptor, at, *, target=None):
    chain = descriptor["chain"]
    session, frame, _, _ = chain_test.persisted(monkeypatch, chain)
    result = []
    with chain_fixture.provide_inputs(session, chain, at):
        supplied = corporate_sources.PROVIDERS[chain["instrument_id"]](None, None, at)
        registry, finals = (
            corporate_sources.TRUSTED_REGISTRY,
            corporate_sources.FINALIZATION_APPROVALS,
        )
        if target is not None:
            import current_worker_report_restore_inputs as inputs

            _, bundle, original_registry = chain_fixture.readiness_bundle(
                chain_fixture._early(frame), checks._utc(chain["synthetic_times"]["benchmark_at"])
            )
            supplied, registry, finals = inputs._runtime_corporate(
                frame, bundle.actions, original_registry, at, target
            )
        for role in checks.split.ROLES:
            account = session.rows[chain_fixture.SimulationAccount, chain[f"{role}_account_id"]]
            _, payload = corporate_sources.validate(
                supplied,
                row=account,
                identity=frame.identity,
                now=at,
                registry=registry,
                finalization_approvals=finals,
            )
            input_hash = replay.digest(payload)
            proof = supplied.evidence.proof
            result.append(
                {
                    "id": replay.digest({"account_id": account.id, "input_hash": input_hash}),
                    "account_id": account.id,
                    "input_hash": input_hash,
                    "payload": payload,
                    **{
                        name: replay.encode(getattr(proof, name))
                        for name in (
                            "instrument_id",
                            "currency",
                            "source_id",
                            "data_mode",
                            "covered_from",
                            "covered_through",
                            "available_at",
                            "recorded_at",
                        )
                    },
                }
            )
    return result


def catalog(operations):
    logical = {table: checks._rows_hash(value) for table, value in operations["tables"].items()}
    for name in (
        "alembic_version",
        "simulation_facts",
        "simulation_commands",
        "account_valuations",
        "account_comparisons",
        "platform_incidents",
        "platform_incident_events",
        "platform_task_source_capture",
        "platform_task_source_deliveries",
        "procrastinate_periodic_defers",
        "stock_daily_snapshots",
        "stock_daily_receipts",
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
        "fund_cash_recovery_events",
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "stock_share_evidence_snapshots",
        "stock_share_evidence_receipts",
        "market_calendar_collection_receipts",
    ):
        logical[name] = (
            checks._rows_hash([])
            if name
            in {
                "stock_daily_snapshots",
                "stock_daily_receipts",
                "fund_cash_source_snapshots",
                "fund_cash_source_receipts",
                "fund_cash_recovery_events",
                "platform_security_audit_events",
                "stock_cash_evidence_snapshots",
                "stock_cash_evidence_receipts",
                "stock_share_evidence_snapshots",
                "stock_share_evidence_receipts",
                "market_calendar_collection_receipts",
            }
            else {"count": 0, "sha256": "a" * 64}
        )
    for values in (operations["capture_markers"], operations["proof_tables"]):
        logical.update({table: checks._rows_hash(value) for table, value in values.items()})
    for index in range(72 - len(logical)):
        logical["other_stable_" + str(index)] = {"count": 0, "sha256": "d" * 64}
    logical["schema"] = {
        "sha256": "e" * 64,
        "trigger_count": 112,
        "components": {
            key: checks._runtime_hash(operations["sequence_runtime"])
            if key == "sequences"
            else "f" * 64
            for key in ("columns", "triggers", "sequences", "constraints", "indexes", "functions")
        },
    }
    return {
        "logical": logical,
        "protection_and_sequences": {
            "contract": "current-worker-restore-catalog/v1",
            "schema_revision": "0048_stock_share_evidence",
            "table_count": 72,
            "triggers": {"count": 112, "sha256": "a" * 64, "items": list(range(112))},
            "sequences": {
                "count": 13,
                "sha256": "b" * 64,
                "items": [
                    journal_test.sequence_config()
                    if name == checks.journal.SEQUENCE
                    else {"name": name}
                    for name in operations["sequence_runtime"]
                ],
            },
        },
    }


@pytest.fixture
def scenario(monkeypatch):
    monkeypatch.setattr(chain_fixture.confirmation, "SCHEMA_REVISION", chain_fixture.HEAD)
    descriptor = fixture_test.descriptor()
    journal_test.prepare_descriptor(descriptor)
    old_receipts = receipt_rows(monkeypatch, descriptor, T - timedelta(seconds=1))
    new_receipts = receipt_rows(
        monkeypatch, descriptor, START + timedelta(microseconds=1), target=TARGET
    )
    jobs = job_values(descriptor)
    for role in checks.split.ROLES:
        jobs["corporate"][role]["last_input_hash"] = old_receipts[0]["input_hash"]
    current = job_values(descriptor, CHECKED)
    for role in checks.split.ROLES:
        current["corporate"][role]["last_input_hash"] = new_receipts[0]["input_hash"]
    before = {
        "contract": checks.CONTRACT,
        "tables": dict.fromkeys(checks.TABLES),
        "sequence_runtime": {
            name: {"last_value": 1, "is_called": True}
            for name in sorted(
                checks.QUEUE_SEQUENCES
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
    after["tables"]["simulation_action_evidence"] = rows([*old_receipts, *new_receipts])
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


def test_full_closed_operational_delta_matches_normal_test_receipts_and_queue(scenario):
    before = deepcopy(scenario)
    result = audit(scenario)
    assert result["jobs_rechecked"] == 5 and result["new_action_receipts"] == 2
    assert result["stable_tables"] == 62 and result["queue"]["workers_pruned"] == 1
    assert result["journal"]["new_events"] == 5
    assert scenario.__dict__ == before.__dict__


def test_exact_original_due_schedule_not_startup_or_returned_scan_is_required(scenario):
    assert checks.max_due(scenario.jobs) == T + timedelta(minutes=15)
    assert not checks._rechecked(scenario.jobs, scenario.jobs, target_started_at=START)
    assert checks._rechecked(scenario.current, scenario.jobs, target_started_at=START)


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
def test_each_of_five_jobs_must_actually_advance(scenario, key):
    original = dict(checks._pairs(scenario.jobs))[key]
    current = deepcopy(scenario.current)
    if key == "comparison":
        current[key] = deepcopy(original)
    else:
        category, role = key.split(".")
        current[category][role] = deepcopy(original)
    assert not checks._rechecked(current, scenario.jobs, target_started_at=START)


@pytest.mark.parametrize(
    "change",
    ["early", "regress", "reschedule", "status", "reason", "report", "head", "mark", "unknown"],
)
def test_bad_jobs_fail_closed_not_polled_as_success(scenario, change):
    value = deepcopy(scenario.current)
    target = value["valuation"]["strategy"]
    if change in {"early", "regress"}:
        at = T + timedelta(minutes=1) if change == "early" else T - timedelta(seconds=1)
        target.update(
            last_checked_at=replay.encode(at),
            next_check_at=replay.encode(at + timedelta(minutes=15)),
        )
    elif change == "reschedule":
        target["next_check_at"] = replay.encode(CHECKED + timedelta(minutes=1))
    elif change == "status":
        target["status"] = "blocked"
    elif change == "reason":
        target["reason_code"] = "PRICE_MISSING"
    elif change == "report":
        target["last_report_id"] = "d" * 64
    elif change == "head":
        target["last_seen_revision"] = 10
    elif change == "mark":
        value["comparison"]["last_strategy_valuation_sequence"] = 7
    else:
        target["unknown"] = "not accepted"
    with pytest.raises(checks.ReportRestoreChecksRejected):
        checks._rechecked(value, scenario.jobs, target_started_at=START)


@pytest.mark.parametrize(
    "table",
    [
        "simulation_facts",
        "simulation_commands",
        "account_valuations",
        "account_comparisons",
        "platform_incidents",
        "platform_incident_events",
        "platform_task_source_deliveries",
        "procrastinate_periodic_defers",
        "stock_daily_snapshots",
        "stock_daily_receipts",
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
        "fund_cash_recovery_events",
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "stock_share_evidence_snapshots",
        "stock_share_evidence_receipts",
        "market_calendar_collection_receipts",
        "other_stable_0",
    ],
)
def test_every_nonwhitelisted_table_remains_exact(scenario, table):
    after = catalog(scenario.after)
    after["logical"][table]["sha256"] = "0" * 64
    with pytest.raises(checks.ReportRestoreChecksRejected, match="STABLE_TABLE_CHANGED"):
        audit(scenario, after_catalog=after)


@pytest.mark.parametrize(
    "table",
    [
        "stock_daily_snapshots",
        "stock_daily_receipts",
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
        "fund_cash_recovery_events",
        "platform_security_audit_events",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "stock_share_evidence_snapshots",
        "stock_share_evidence_receipts",
        "market_calendar_collection_receipts",
    ],
)
def test_source_tables_are_empty_even_if_both_catalogs_claim_the_same_extra_data(scenario, table):
    before, after = catalog(scenario.before), catalog(scenario.after)
    before["logical"][table] = after["logical"][table] = {"count": 1, "sha256": "1" * 64}
    with pytest.raises(checks.ReportRestoreChecksRejected, match="STABLE_TABLE_CHANGED"):
        audit(scenario, before_catalog=before, after_catalog=after)


@pytest.mark.parametrize("missing", [("other_stable_0",), ("other_stable_0", "other_stable_1")])
def test_current_catalog_requires_72_real_tables_without_counting_schema(scenario, missing):
    before, after = catalog(scenario.before), catalog(scenario.after)
    for value in (before, after):
        assert len(value["logical"].keys() - {"schema"}) == 72
        for table in missing:
            value["logical"].pop(table)
    with pytest.raises(checks.ReportRestoreChecksRejected, match="CATALOG_INVALID"):
        audit(scenario, before_catalog=before, after_catalog=after)


def test_calendar_receipt_catalog_binds_the_real_current_model_table(scenario):
    from laicai.market.calendar_receipt_models import MarketCalendarCollectionReceipt

    table = MarketCalendarCollectionReceipt.__tablename__
    before, after = catalog(scenario.before), catalog(scenario.after)
    assert table in before["logical"]
    assert before["logical"][table] == checks._rows_hash([])
    before["logical"][table] = after["logical"][table] = {"count": 1, "sha256": "1" * 64}
    with pytest.raises(checks.ReportRestoreChecksRejected, match="STABLE_TABLE_CHANGED"):
        audit(scenario, before_catalog=before, after_catalog=after)


@pytest.mark.parametrize(
    "component", ["columns", "triggers", "constraints", "indexes", "functions"]
)
def test_all_ddl_components_except_runtime_sequence_state_remain_exact(scenario, component):
    after = catalog(scenario.after)
    after["logical"]["schema"]["components"][component] = "0" * 64
    with pytest.raises(checks.ReportRestoreChecksRejected, match="STRUCTURE_CHANGED"):
        audit(scenario, after_catalog=after)


@pytest.mark.parametrize(
    "change",
    ["old-receipt", "missing", "extra", "terms", "source", "early", "hash", "approval", "job-ref"],
)
def test_action_receipts_are_new_nonfinancial_exact_terms_without_touching_old_prefix(
    scenario, change
):
    table = "simulation_action_evidence"
    values = [json.loads(item) for item in scenario.after["tables"][table]]
    old_ids = {json.loads(item)["id"] for item in scenario.before["tables"][table]}
    new = next(item for item in values if item["id"] not in old_ids)
    if change == "old-receipt":
        next(item for item in values if item["id"] in old_ids)["source_id"] = "changed"
    elif change == "missing":
        values.remove(new)
    elif change == "extra":
        values.append({**new, "id": "0" * 64})
    elif change == "terms":
        new["payload"]["actions"][1]["ratio"] = "3"
    elif change == "source":
        new["source_id"] = "self-approved"
    elif change == "early":
        new["recorded_at"] = replay.encode(START - timedelta(seconds=1))
    elif change == "hash":
        new["input_hash"] = "0" * 64
    elif change == "approval":
        new["payload"]["registry"]["approvals"][0]["max_age"] = {"microseconds": 1}
    else:
        scenario.current["corporate"]["strategy"]["last_input_hash"] = "0" * 64
        put_jobs(scenario.after["tables"], scenario.current)
    scenario.after["tables"][table] = rows(values)
    with pytest.raises(checks.ReportRestoreChecksRejected):
        audit(scenario)


@pytest.mark.parametrize(
    "change",
    [
        "old-job",
        "new-job",
        "not-success",
        "retry",
        "event-old",
        "event-extra",
        "event-time",
        "old-worker-rewrite",
        "delete-fresh-worker",
        "check-old",
        "check-missing",
        "check-time",
    ],
)
def test_queue_allowance_is_tied_to_one_explicit_health_check_and_known_stale_workers(
    scenario, change
):
    table = "procrastinate_jobs"
    values = [json.loads(item) for item in scenario.after["tables"][table]]
    if change == "old-job":
        values[0]["args"] = {"secret": "not expected"}
    elif change == "new-job":
        values.append({**values[0], "id": 3})
    elif change == "not-success":
        values[-1]["status"] = "failed"
    elif change == "retry":
        values[-1]["attempts"] = 2
    elif change.startswith("event"):
        table = "procrastinate_events"
        values = [json.loads(item) for item in scenario.after["tables"][table]]
        if change == "event-old":
            values[0]["type"] = "changed"
        elif change == "event-extra":
            values.append({**values[-1], "id": 7})
        else:
            values[-1]["at"] = replay.encode(STOP + timedelta(seconds=1))
    elif change == "old-worker-rewrite":
        table = "procrastinate_workers"
        values = [
            {"id": 1, "last_heartbeat": replay.encode(START)},
            *[json.loads(item) for item in scenario.after["tables"][table]],
        ]
    elif change == "delete-fresh-worker":
        scenario.before["tables"]["procrastinate_workers"] = rows(
            [{"id": 1, "last_heartbeat": START}]
        )
    else:
        table = "worker_checks"
        values = [json.loads(item) for item in scenario.after["tables"][table]]
        if change == "check-old":
            values[0]["completed_at"] = replay.encode(START)
        elif change == "check-missing":
            values = values[:1]
        else:
            values[-1]["completed_at"] = replay.encode(STOP)
    scenario.after["tables"][table] = rows(values)
    with pytest.raises(checks.ReportRestoreChecksRejected):
        audit(scenario)


@pytest.mark.parametrize(
    "sequence",
    [
        "procrastinate_jobs_id_seq",
        "procrastinate_events_id_seq",
        "procrastinate_workers_id_seq",
        "other_sequence_0",
    ],
)
def test_only_exact_explained_sequence_allocation_is_allowed(scenario, sequence):
    scenario.after["sequence_runtime"][sequence]["last_value"] += 1
    with pytest.raises(
        checks.ReportRestoreChecksRejected,
        match="SEQUENCE_RUNTIME_CHANGED|QUEUE_ALLOCATION_INVALID",
    ):
        audit(scenario)


def test_sequence_component_digest_is_independently_bound(scenario):
    after = catalog(scenario.after)
    after["logical"]["schema"]["components"]["sequences"] = "0" * 64
    with pytest.raises(checks.ReportRestoreChecksRejected, match="SEQUENCE_RUNTIME_INVALID"):
        audit(scenario, after_catalog=after)


class Session:
    no_autoflush = nullcontext()

    def __init__(self, value):
        self.rows = {}
        for category, model in checks.JOB_MODELS.items():
            records = [value[category]] if category == "comparison" else value[category].values()
            for record in records:
                key = record.get("account_id", record.get("pair_id"))
                self.rows[model, key] = model(
                    **{
                        name: checks._utc(item)
                        if name in {"last_checked_at", "next_check_at"}
                        else item
                        for name, item in record.items()
                    }
                )

    def get(self, model, key):
        return self.rows.get((model, key))


def test_jobs_public_apis_read_all_model_columns_and_do_not_substitute_scan_returns(
    scenario, monkeypatch
):
    monkeypatch.setattr(checks.split, "_state", lambda *_: (True,))
    source = Session(scenario.jobs)
    assert checks.jobs_snapshot(source, scenario.descriptor) == scenario.jobs
    assert not checks.rechecks_ready(
        source, scenario.descriptor, scenario.jobs, target_started_at=START
    )
    restored = Session(scenario.current)
    assert checks.rechecks_ready(
        restored, scenario.descriptor, scenario.jobs, target_started_at=START
    )
    monkeypatch.setattr(checks.split, "_state", lambda *_: None)
    assert not checks.rechecks_ready(
        restored, scenario.descriptor, scenario.jobs, target_started_at=START
    )


def test_real_same_instant_non_utc_job_metadata_is_normalized_to_utc(scenario, monkeypatch):
    monkeypatch.setattr(checks.split, "_state", lambda *_: (True,))
    session = Session(scenario.jobs)
    for row in session.rows.values():
        row.last_checked_at = row.last_checked_at.astimezone(timezone(timedelta(hours=8)))
        row.next_check_at = row.next_check_at.astimezone(timezone(timedelta(hours=8)))
    assert checks.jobs_snapshot(session, scenario.descriptor) == scenario.jobs


def test_no_writer_process_source_clock_or_plan_mutation_is_called():
    tree = ast.parse(inspect.getsource(checks))
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not calls & {
        "commit",
        "rollback",
        "add",
        "flush",
        "refresh",
        "scan",
        "Popen",
        "create_engine",
        "provide_inputs",
        "patch",
    }
    assert "FOR UPDATE" not in inspect.getsource(checks)


class OpsSession:
    no_autoflush = nullcontext()

    def __init__(self, operations):
        self.value, self.calls = operations, []
        self.transaction = ("on", "repeatable read")
        self.names = sorted(operations["sequence_runtime"])

    def execute(self, query):
        statement = str(query)
        self.calls.append(statement)
        if statement == checks.TRANSACTION_SQL:
            return SimpleNamespace(one=lambda: self.transaction)
        if statement == "SET LOCAL TIME ZONE 'UTC'":
            return None
        name = statement.split('"')[1]
        state = self.value["sequence_runtime"][name]
        return SimpleNamespace(one=lambda: (state["last_value"], state["is_called"]))

    def scalars(self, query):
        statement = str(query)
        self.calls.append(statement)
        if statement == checks.SEQUENCE_NAMES_SQL:
            return SimpleNamespace(all=lambda: self.names)
        assert statement.startswith("SELECT CASE WHEN octet_length(to_jsonb(t)::text) <= ")
        assert statement.endswith(f"LIMIT {checks.MAX_ROWS + 1}")
        table = statement.split('"')[1]
        category = (
            "capture_markers"
            if table in checks.journal.MARKERS
            else "proof_tables"
            if table in checks.journal.PROOF_MODELS
            else "tables"
        )
        assert table in set(checks.TABLES) | set(checks.journal.MARKERS) | set(
            checks.journal.PROOF_MODELS
        )
        return SimpleNamespace(all=lambda: self.value[category][table])


def test_operational_snapshot_reads_closed_ten_tables_immutable_proof_and_thirteen_sequences(
    scenario,
):
    session = OpsSession(scenario.before)
    assert checks.operational_snapshot(session) == scenario.before
    assert session.calls[:2] == [checks.TRANSACTION_SQL, "SET LOCAL TIME ZONE 'UTC'"]
    assert len(session.calls) == 2 + 10 + 6 + 6 + 1 + 13
    assert all(
        statement.startswith("SELECT ") or statement == "SET LOCAL TIME ZONE 'UTC'"
        for statement in session.calls
    )


@pytest.mark.parametrize("transaction", [("off", "repeatable read"), ("on", "read committed")])
def test_snapshot_refuses_wrong_transaction_before_any_rows(scenario, transaction):
    session = OpsSession(scenario.before)
    session.transaction = transaction
    with pytest.raises(checks.ReportRestoreChecksRejected, match="READ_ONLY_REQUIRED"):
        checks.operational_snapshot(session)
    assert session.calls == [checks.TRANSACTION_SQL]


@pytest.mark.parametrize(
    "change",
    [
        "too-many-rows",
        "raw-limit",
        "null-limit",
        "duplicate-json",
        "nonfinite",
        "not-object",
        "rowtype",
        "sequence-count",
        "sequence-injection",
        "sequence-duplicate",
        "sequence-bool",
    ],
)
def test_operational_snapshot_limits_and_decoder_are_closed(scenario, change):
    session = OpsSession(deepcopy(scenario.before))
    if change == "too-many-rows":
        session.value["tables"]["action_jobs"] *= checks.MAX_ROWS
    elif change == "raw-limit":
        session.value["tables"]["action_jobs"] = ["x" * (checks.MAX_ROW_BYTES + 1)]
    elif change == "null-limit":
        session.value["tables"]["action_jobs"] = [None]
    elif change == "duplicate-json":
        session.value["tables"]["action_jobs"] = ['{"id":1,"id":2}']
    elif change == "nonfinite":
        session.value["tables"]["action_jobs"] = ['{"id":NaN}']
    elif change == "not-object":
        session.value["tables"]["action_jobs"] = ["[]"]
    elif change == "rowtype":
        session.value["tables"]["action_jobs"] = [{}]
    elif change == "sequence-count":
        session.names.pop()
    elif change == "sequence-injection":
        session.names[0] = 'unsafe";DROP TABLE facts'
    elif change == "sequence-duplicate":
        session.names[-1] = session.names[0]
    else:
        session.value["sequence_runtime"][session.names[0]]["is_called"] = 1
    with pytest.raises(checks.ReportRestoreChecksRejected):
        checks.operational_snapshot(session)
    assert not any(
        statement.startswith(("INSERT", "UPDATE", "DELETE", "DROP")) for statement in session.calls
    )


def test_operation_total_bytes_is_bounded_before_more_tables(scenario, monkeypatch):
    monkeypatch.setattr(checks, "MAX_TOTAL_BYTES", 1)
    session = OpsSession(scenario.before)
    with pytest.raises(checks.ReportRestoreChecksRejected, match="OPERATIONS_LIMIT_EXCEEDED"):
        checks.operational_snapshot(session)
    assert len(session.calls) == 3


def test_native_read_failure_is_static_without_private_sql_or_urls(scenario, monkeypatch, capsys):
    session = OpsSession(scenario.before)

    def fail(*_args):
        raise RuntimeError("postgresql://secret@private SELECT personal_value")

    monkeypatch.setattr(session, "scalars", fail)
    with pytest.raises(
        checks.ReportRestoreChecksRejected, match="^CURRENT_REPORT_RESTORE_OPERATIONS_READ_INVALID$"
    ):
        checks.operational_snapshot(session)
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(
    "key,value",
    [
        ("oid", True),
        ("oid", 0),
        ("oid", 2**32),
        ("owner_oid", "16001"),
        ("owner", "postgres"),
        ("database", "laicai_daily"),
        ("marker", "unowned"),
    ],
)
def test_restore_target_identity_is_independent_and_exact(scenario, key, value):
    target = {**TARGET, key: value}
    with pytest.raises(checks.ReportRestoreChecksRejected, match="TARGET_IDENTITY_INVALID"):
        checks.after_run(
            catalog(scenario.before),
            catalog(scenario.after),
            baseline_operations=scenario.before,
            after_operations=scenario.after,
            descriptor=scenario.descriptor,
            baseline_jobs=scenario.jobs,
            baseline_financial=scenario.financial,
            target_started_at=START,
            target_stopped_at=STOP,
            health_check_id=HEALTH,
            target_identity=target,
        )


def test_target_receipt_cannot_reuse_the_source_worker_envelope(scenario, monkeypatch):
    source_style = receipt_rows(monkeypatch, scenario.descriptor, START + timedelta(seconds=1))
    scenario.after["tables"]["simulation_action_evidence"] = sorted(
        [*scenario.before["tables"]["simulation_action_evidence"], *rows(source_style)]
    )
    with pytest.raises(checks.ReportRestoreChecksRejected, match="ACTION_RECEIPT_INVALID"):
        audit(scenario)


@pytest.mark.parametrize(
    "change", ["run", "phase", "gate", "other-key", "early", "record-mismatch"]
)
def test_metadata_replacement_is_one_closed_normal_generation(scenario, change):
    values = [json.loads(value) for value in scenario.after["tables"]["platform_metadata"]]
    profile = next(row for row in values if row["key"] == checks.PROFILE_KEY)
    if change == "run":
        profile["value"] = next(
            json.loads(row)["value"]
            for row in scenario.before["tables"]["platform_metadata"]
            if json.loads(row)["key"] == checks.PROFILE_KEY
        )
    elif change == "other-key":
        values.append({"key": "unreviewed-extra", "value": "x"})
    elif change == "gate":
        profile["value"] = encode_profile(
            Profile("b" * 32, 1, "full", True, False, False, False, False, False, True, CHECKED)
        )
    else:
        record = next(
            row for row in values if row["key"] == checks.metadata_key("account_valuation")
        )
        record["value"] = encode_record(
            ScanRecord(
                "c" * 32 if change == "record-mismatch" else "b" * 32,
                1,
                "running" if change == "phase" else "returned",
                T if change == "early" else CHECKED,
                None if change == "phase" else CHECKED + timedelta(seconds=1),
            )
        )
    scenario.after["tables"]["platform_metadata"] = rows(values)
    with pytest.raises(checks.ReportRestoreChecksRejected):
        audit(scenario)


def test_fresh_source_worker_row_can_remain_throughout_seventeen_minute_target(scenario):
    old = {"id": 1, "last_heartbeat": START - timedelta(seconds=10)}
    scenario.before["tables"]["procrastinate_workers"] = rows([old])
    scenario.after["tables"]["procrastinate_workers"] = sorted(
        [
            raw(old),
            *scenario.after["tables"]["procrastinate_workers"],
        ]
    )
    values = [json.loads(item) for item in scenario.after["tables"]["procrastinate_jobs"]]
    values[0]["worker_id"] = 1
    scenario.after["tables"]["procrastinate_jobs"] = rows(values)
    assert audit(scenario)["queue"]["workers_pruned"] == 0


def test_current_installed_library_prunes_only_at_worker_run_start_not_each_heartbeat():
    import procrastinate.worker as worker

    tree = ast.parse(inspect.getsource(worker))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "prune_stalled_workers"
    ]
    assert len(calls) == 1
    run = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "run"
    )
    assert calls[0] in list(ast.walk(run))
    assert calls[0].lineno < next(
        node.lineno
        for node in ast.walk(run)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "register_worker"
    )
    assert "prune_stalled_workers" not in inspect.getsource(worker.Worker._update_heartbeat)
    assert "prune_stalled_workers" not in inspect.getsource(worker.Worker._start_side_tasks)


@pytest.mark.parametrize("change", ["event-id", "worker-id", "job-sequence"])
def test_queue_ids_match_actual_sequence_allocations_not_merely_row_counts(scenario, change):
    if change == "event-id":
        values = [json.loads(item) for item in scenario.after["tables"]["procrastinate_events"]]
        next(item for item in values if item["id"] == 6)["id"] = 9
        scenario.after["tables"]["procrastinate_events"] = rows(values)
    elif change == "worker-id":
        scenario.after["tables"]["procrastinate_workers"] = rows(
            [{"id": 99, "last_heartbeat": STOP}]
        )
        values = [json.loads(item) for item in scenario.after["tables"]["procrastinate_jobs"]]
        values[-1]["worker_id"] = 99
        scenario.after["tables"]["procrastinate_jobs"] = rows(values)
    else:
        for value in (scenario.before, scenario.after):
            value["sequence_runtime"]["procrastinate_jobs_id_seq"]["last_value"] = 99
    with pytest.raises(checks.ReportRestoreChecksRejected, match="QUEUE_ALLOCATION_INVALID"):
        audit(scenario)


def test_full_target_identity_and_action_envelope_are_bound_to_the_actual_target_oid(scenario):
    with pytest.raises(checks.ReportRestoreChecksRejected, match="ACTION_RECEIPT_INVALID"):
        checks.after_run(
            catalog(scenario.before),
            catalog(scenario.after),
            baseline_operations=scenario.before,
            after_operations=scenario.after,
            descriptor=scenario.descriptor,
            baseline_jobs=scenario.jobs,
            baseline_financial=scenario.financial,
            target_started_at=START,
            target_stopped_at=STOP,
            health_check_id=HEALTH,
            target_identity={**TARGET, "oid": TARGET["oid"] + 1},
        )


def test_production_shaped_twenty_one_metadata_rows_allow_only_registered_scan_time(scenario):
    before = checks._index(scenario.before["tables"]["platform_metadata"], "key")
    after = checks._index(scenario.after["tables"]["platform_metadata"], "key")
    assert len(before) == len(after) == 21
    assert checks._utc(before[checks.REGISTERED_SCAN_KEY]["value"]) < checks._utc(
        after[checks.REGISTERED_SCAN_KEY]["value"]
    )
    assert (
        before[checks.REGISTERED_CURSOR_KEY]
        == after[checks.REGISTERED_CURSOR_KEY]
        == {"key": checks.REGISTERED_CURSOR_KEY, "value": ""}
    )
    assert audit(scenario)["jobs_rechecked"] == 5


@pytest.mark.parametrize(
    "change",
    [
        "unchanged",
        "regressed",
        "future",
        "outside-phase",
        "naive",
        "local-offset",
        "z-alias",
        "not-text",
        "malformed",
        "old-phase-mismatch",
        "cursor",
        "queue-version",
        "prediction-cursor",
        "unknown-prefix",
    ],
)
def test_registered_scan_allowance_is_utc_monotonic_inside_its_own_returned_phase(scenario, change):
    before = checks._index(scenario.before["tables"]["platform_metadata"], "key")
    after = checks._index(scenario.after["tables"]["platform_metadata"], "key")
    marker = after[checks.REGISTERED_SCAN_KEY]
    if change == "unchanged":
        marker["value"] = before[checks.REGISTERED_SCAN_KEY]["value"]
    elif change == "regressed":
        marker["value"] = (T - timedelta(seconds=1)).isoformat()
    elif change == "future":
        marker["value"] = (STOP + timedelta(microseconds=1)).isoformat()
    elif change == "outside-phase":
        marker["value"] = (CHECKED - timedelta(microseconds=1)).isoformat()
    elif change == "naive":
        marker["value"] = CHECKED.replace(tzinfo=None).isoformat()
    elif change == "local-offset":
        marker["value"] = (
            (CHECKED + timedelta(microseconds=100))
            .astimezone(timezone(timedelta(hours=8)))
            .isoformat()
        )
    elif change == "z-alias":
        marker["value"] = marker["value"].replace("+00:00", "Z")
    elif change == "not-text":
        marker["value"] = True
    elif change == "malformed":
        marker["value"] = "secret-unparseable-value"
    elif change == "old-phase-mismatch":
        before[checks.REGISTERED_SCAN_KEY]["value"] = (T - timedelta(seconds=1)).isoformat()
    elif change == "cursor":
        after[checks.REGISTERED_CURSOR_KEY]["value"] = "arbitrary-release-id"
    elif change == "queue-version":
        after["queue_schema_version"]["value"] = "other"
    elif change == "prediction-cursor":
        after["prediction:issuance_cursor"]["value"] = '["arbitrary"]'
    else:
        before["unknown:stable"] = {"key": "unknown:stable", "value": "original"}
        after["unknown:stable"] = {"key": "unknown:stable", "value": "changed"}
    scenario.before["tables"]["platform_metadata"] = rows(before.values())
    scenario.after["tables"]["platform_metadata"] = rows(after.values())
    with pytest.raises(checks.ReportRestoreChecksRejected) as refused:
        audit(scenario)
    assert refused.value.code in checks.ERROR_CODES
    assert "secret" not in str(refused.value)


def test_real_registered_scanner_unconditionally_records_time_even_with_no_eligible_releases(
    monkeypatch,
):
    from laicai.research.strategies import registered_observation_jobs as jobs

    statements = []

    class EmptySession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def begin(self):
            return nullcontext()

        def execute(self, statement):
            statements.append(statement)

        def scalar(self, _statement):
            return SimpleNamespace(value="")

        def scalars(self, _statement):
            return iter(())

    monkeypatch.setattr(jobs, "Session", lambda *_args: EmptySession())
    monkeypatch.setattr(jobs, "_mode_gate", lambda *_args: None)
    monkeypatch.setattr(jobs, "_recover", lambda *_args, **_kwargs: 0)
    assert jobs.scan(object(), object(), mode="real", now=CHECKED) == {
        "registered": 0,
        "recovered": 0,
        "blocked": 0,
        "visited": 0,
    }
    updates = [statement.compile().params for statement in statements]
    assert updates[-1]["key"] == checks.REGISTERED_SCAN_KEY
    assert updates[-1]["value"] == CHECKED.isoformat()
    assert updates[0]["key"] == checks.REGISTERED_CURSOR_KEY and updates[0]["value"] == ""


def test_closed_error_codes_exhaust_every_literal_rejection_without_prefix_trust():
    tree = ast.parse(inspect.getsource(checks))
    suffixes = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_reject"
    }
    assert checks.ERROR_CODES == checks.journal.ERROR_CODES | frozenset(
        "CURRENT_REPORT_RESTORE_" + suffix for suffix in suffixes
    )
    assert (
        checks.ReportRestoreChecksRejected("CURRENT_REPORT_RESTORE_ARBITRARY_secret").code
        == "CURRENT_REPORT_RESTORE_AFTER_RUN_INVALID"
    )
    assert (
        checks.ReportRestoreChecksRejected(["unhashable"]).code
        == "CURRENT_REPORT_RESTORE_AFTER_RUN_INVALID"
    )


@pytest.mark.parametrize("key", ["capture_markers", "proof_tables"])
def test_marker_and_financial_evidence_hashes_are_bound_to_pg_bytes_not_sorted_json(scenario, key):
    table = next(iter(scenario.before[key]))
    # This equivalent JSON is not the original catalog-bound PG row bytes.
    value = json.loads(scenario.before[key][table][0])
    scenario.before[key][table][0] = json.dumps(value, separators=(",", ":"))
    scenario.before[key][table].sort()
    before_catalog = catalog(scenario.before)
    before_catalog["logical"][table]["sha256"] = "0" * 64
    with pytest.raises(checks.ReportRestoreChecksRejected):
        audit(scenario, before_catalog=before_catalog)


@pytest.mark.parametrize("contract", ["current-worker-report-restore-checks/v1", "unknown", None])
def test_current_operations_accept_only_v2_and_never_fall_back(scenario, contract):
    value = deepcopy(scenario.before)
    value["contract"] = contract
    with pytest.raises(checks.ReportRestoreChecksRejected, match="OPERATIONS_INVALID"):
        checks._operations(value)


@pytest.mark.parametrize("key", ["capture_markers", "proof_tables"])
def test_all_evidence_is_counted_in_same_four_mib_budget(scenario, monkeypatch, key):
    value = deepcopy(scenario.before)
    preceding = [*value["tables"].values()]
    if key == "proof_tables":
        preceding.extend(value["capture_markers"].values())
    budget = sum(len(row.encode("utf-8")) for group in preceding for row in group)
    monkeypatch.setattr(checks, "MAX_TOTAL_BYTES", budget)
    with pytest.raises(checks.ReportRestoreChecksRejected, match="OPERATIONS_LIMIT_EXCEEDED"):
        checks._operations(value)
