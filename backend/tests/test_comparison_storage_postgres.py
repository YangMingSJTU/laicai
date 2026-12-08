"""Rollback-only comparison storage checks using minimal, UUID-owned TEST rows.

These are DDL fixtures, not approved comparison inputs or replayable reports.
"""

import importlib.util
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from test_benchmark_storage_postgres import paired
from test_execution_storage_postgres import AT, opened
from test_execution_storage_postgres import workspace as workspace  # noqa: F401

from laicai.execution import replay
from laicai.execution.comparison_models import SimulationComparisonJob, SimulationComparisonReport
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationReport

pytestmark = pytest.mark.integration
PAIR_KEYS = (
    "id",
    "strategy_account_id",
    "benchmark_account_id",
    "instrument_id",
    "currency",
    "initial_cash",
    "created_at",
    "strategy_binding_hash",
    "benchmark_binding_hash",
    "policy_hash",
)
PAYLOAD_KEYS = (
    "contract",
    "report_id",
    "pair_id",
    "start_at",
    "end_at",
    "known_at",
    "published_at",
    "status",
)


def report_values(session, *, pair=None, **changes):
    pair = pair or paired(session)
    strategy = session.get(SimulationAccount, pair.strategy_account_id)
    benchmark = session.get(SimulationAccount, pair.benchmark_account_id)
    identity = {
        "id": pair.id,
        "strategy_account_id": strategy.id,
        "benchmark_account_id": benchmark.id,
        "instrument_id": strategy.instrument_id,
        "currency": strategy.currency,
        "initial_cash": replay.encode(strategy.initial_cash),
        "created_at": replay.encode(pair.created_at),
        "strategy_binding_hash": strategy.binding_hash,
        "benchmark_binding_hash": benchmark.binding_hash,
        "policy_hash": pair.policy_hash,
    }
    values = {
        "id": uuid4().hex * 2,
        "pair_id": pair.id,
        "strategy_watermark": 0,
        "benchmark_watermark": 0,
        "start_at": pair.created_at,
        "end_at": pair.created_at + timedelta(hours=6),
        "known_at": pair.created_at + timedelta(hours=7),
        "recorded_at": pair.created_at + timedelta(hours=7, seconds=1),
        "inputs": {
            "contract": "comparison-input/v1",
            "valuation_blocks": {"strategy": None, "benchmark": None},
            "pair": identity,
            "heads": {
                "strategy": {"revision": strategy.revision, "state_hash": strategy.state_hash},
                "benchmark": {"revision": benchmark.revision, "state_hash": benchmark.state_hash},
            },
            "watermarks": {
                "strategy": changes.get("strategy_watermark", 0),
                "benchmark": changes.get("benchmark_watermark", 0),
            },
            "calendar": {"contract": "comparison-calendar/v1"},
            "points": [
                {
                    "as_of": replay.encode(AT + timedelta(hours=6)),
                    "strategy": None,
                    "benchmark": None,
                }
            ],
        },
        "manifest": {"contract": "synthetic-storage/v1"},
        "status": "incomplete",
        **changes,
    }
    values["input_hash"] = changes.get("input_hash", replay.digest(values["inputs"]))
    values["manifest_hash"] = changes.get("manifest_hash", replay.digest(values["manifest"]))
    values["payload"] = changes.get(
        "payload",
        {
            "contract": "account-comparison/v1",
            "report_id": values["id"],
            "pair_id": values["pair_id"],
            "status": values["status"],
            **{name: replay.encode(values[name]) for name in ("start_at", "end_at", "known_at")},
            "published_at": replay.encode(values["recorded_at"]),
        },
    )
    values["payload_hash"] = changes.get("payload_hash", replay.digest(values["payload"]))
    return values


def report(session, **changes):
    values = report_values(session, **changes)
    session.execute(insert(SimulationComparisonReport).values(**values))
    return session.get(SimulationComparisonReport, values["id"])


def job_values(pair_id, **changes):
    return {
        "pair_id": pair_id,
        "next_check_at": AT + timedelta(hours=8),
        "last_checked_at": AT + timedelta(hours=7),
        "status": "waiting",
        **changes,
    }


def test_report_binds_existing_pair_and_both_immutable_openings(workspace):
    value = report(workspace)
    assert value.sequence > 0
    assert value.inputs["pair"]["id"] == value.pair_id
    assert value.payload["report_id"] == value.id
    assert value.start_at == AT
    assert value.strategy_watermark == value.benchmark_watermark == 0


@pytest.mark.parametrize(
    "field", [column.name for column in SimulationComparisonReport.__table__.columns]
)
def test_every_report_field_rejects_even_no_op_update(workspace, field):
    value = report(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(
            update(SimulationComparisonReport)
            .where(SimulationComparisonReport.id == value.id)
            .values(**{field: getattr(value, field)})
        )


def test_report_cannot_be_deleted(workspace):
    value = report(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(
            delete(SimulationComparisonReport).where(SimulationComparisonReport.id == value.id)
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"strategy_watermark": -1},
        {"benchmark_watermark": -1},
        {"strategy_watermark": None},
        {"benchmark_watermark": None},
        {"start_at": AT - timedelta(seconds=1)},
        {"start_at": AT + timedelta(seconds=1)},
        {"end_at": AT - timedelta(seconds=1)},
        {"known_at": AT + timedelta(hours=5)},
        {"recorded_at": AT + timedelta(hours=6)},
        {"status": "ready"},
        {"status": ""},
        {"status": None},
        {"inputs": []},
        {"inputs": None},
        {"manifest": []},
        {"payload": []},
        {"id": "g" * 64},
        {"id": "a" * 63},
        {"input_hash": "A" * 64},
        {"manifest_hash": "x" * 64},
        {"payload_hash": ""},
    ],
)
def test_report_shape_hash_time_and_watermark_constraints(workspace, changes):
    supplied = report_values(workspace, **changes)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**supplied))


@pytest.mark.parametrize("field", PAIR_KEYS)
def test_each_pair_identity_field_is_required(workspace, field):
    values = report_values(workspace)
    values["inputs"]["pair"].pop(field)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


@pytest.mark.parametrize("field", PAIR_KEYS)
def test_each_pair_identity_field_must_be_a_string(workspace, field):
    values = report_values(workspace)
    values["inputs"]["pair"][field] = None
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "f" * 64),
        ("strategy_account_id", str(uuid4())),
        ("benchmark_account_id", str(uuid4())),
        ("instrument_id", "TEST:OTHER"),
        ("currency", "USD"),
        ("initial_cash", "10001"),
        ("initial_cash", "NaN"),
        ("created_at", replay.encode(AT + timedelta(seconds=1))),
        ("strategy_binding_hash", "f" * 64),
        ("benchmark_binding_hash", "f" * 64),
        ("policy_hash", "f" * 64),
        ("unexpected", "value"),
    ],
)
def test_input_pair_cannot_relabel_real_opening_metadata(workspace, field, value):
    values = report_values(workspace)
    values["inputs"]["pair"][field] = value
    values["input_hash"] = replay.digest(values["inputs"])
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


@pytest.mark.parametrize("target", ["missing", "standalone", "another_pair"])
def test_report_requires_its_own_pair_not_a_standalone_account(workspace, target):
    values = report_values(workspace)
    replacement = "f" * 64
    if target == "standalone":
        replacement = opened(workspace)["id"]
    elif target == "another_pair":
        replacement = paired(workspace).id
    values["pair_id"] = values["payload"]["pair_id"] = replacement
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


@pytest.mark.parametrize(
    "field", ["contract", "pair", "heads", "watermarks", "calendar", "points", "valuation_blocks"]
)
def test_frozen_input_envelope_has_no_missing_fields(workspace, field):
    values = report_values(workspace)
    values["inputs"].pop(field)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


@pytest.mark.parametrize(
    "path,value",
    [
        (("unexpected",), True),
        (("valuation_blocks",), None),
        (("valuation_blocks",), {}),
        (("valuation_blocks",), {"strategy": None}),
        (("valuation_blocks",), {"benchmark": None}),
        (("valuation_blocks", "strategy"), []),
        (("valuation_blocks", "benchmark"), "blocked"),
        (("valuation_blocks", "extra"), None),
        (("heads",), None),
        (("heads", "strategy"), None),
        (("heads", "strategy", "revision"), True),
        (("heads", "strategy", "revision"), "0"),
        (("heads", "strategy", "revision"), -1),
        (("heads", "benchmark", "state_hash"), "x" * 64),
        (("heads", "benchmark", "extra"), 0),
        (("heads", "extra"), {}),
        (("watermarks",), []),
        (("watermarks", "strategy"), "0"),
        (("watermarks", "benchmark"), True),
        (("watermarks", "benchmark"), -1),
        (("watermarks", "strategy"), 1),
        (("watermarks", "extra"), 0),
        (("calendar",), None),
        (("calendar", "contract"), "unknown"),
        (("points",), None),
        (("points",), [{}]),
        (("points",), [{"as_of": replay.encode(AT), "strategy": None}]),
        (("points",), [{"as_of": replay.encode(AT), "strategy": [], "benchmark": None}]),
        (("points",), [{"as_of": None, "strategy": None, "benchmark": None}]),
    ],
)
def test_frozen_input_structure_rejects_null_and_type_bypasses(workspace, path, value):
    values = report_values(workspace)
    target = values["inputs"]
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


def valuation_reference(session, account_id):
    from test_valuation_storage_postgres import values

    account = session.get(SimulationAccount, account_id)
    supplied = values(session, account={"id": account.id, "binding_hash": account.binding_hash})
    session.execute(insert(SimulationValuationReport).values(**supplied))
    return session.get(SimulationValuationReport, supplied["id"])


def test_watermarks_belong_to_the_exact_account_and_zero_remains_a_valid_old_capture(workspace):
    pair = paired(workspace)
    old = report(workspace, pair=pair)
    strategy = valuation_reference(workspace, pair.strategy_account_id)
    benchmark = valuation_reference(workspace, pair.benchmark_account_id)
    result = report(
        workspace,
        pair=pair,
        strategy_watermark=strategy.sequence,
        benchmark_watermark=benchmark.sequence,
    )
    assert result.sequence > old.sequence
    assert result.inputs["watermarks"] == {
        "strategy": strategy.sequence,
        "benchmark": benchmark.sequence,
    }
    assert workspace.get(SimulationComparisonReport, old.id).strategy_watermark == 0
    # Later available valuations cannot invalidate a frozen earlier zero-watermark report.
    another_zero = report(workspace, pair=pair, input_hash="d" * 64)
    assert another_zero.benchmark_watermark == 0
    for changes in (
        {"strategy_watermark": benchmark.sequence},
        {"benchmark_watermark": strategy.sequence},
        {"strategy_watermark": 9223372036854775807},
    ):
        with pytest.raises(DBAPIError, match="respective accounts"), workspace.begin_nested():
            report(workspace, pair=pair, **changes)


@pytest.mark.parametrize("field", PAYLOAD_KEYS)
def test_payload_envelope_requires_all_typed_fields(workspace, field):
    values = report_values(workspace)
    values["payload"].pop(field)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "account-comparison/v2"),
        ("report_id", "f" * 64),
        ("pair_id", "f" * 64),
        ("status", "complete"),
        *(
            (field, replay.encode(AT + timedelta(days=1)))
            for field in ("start_at", "end_at", "known_at", "published_at")
        ),
    ],
)
def test_payload_cannot_disagree_with_report_columns(workspace, field, value):
    values = report_values(workspace)
    values["payload"][field] = value
    values["payload_hash"] = replay.digest(values["payload"])
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values))


def test_semantic_identity_retains_new_versions_without_overwriting_old_report(workspace):
    pair = paired(workspace)
    first = report(workspace, pair=pair)
    with pytest.raises(DBAPIError, match="comparison_semantic_identity"), workspace.begin_nested():
        report(
            workspace,
            pair=pair,
            known_at=first.known_at + timedelta(seconds=1),
            recorded_at=first.recorded_at + timedelta(seconds=2),
        )
    second = report(workspace, pair=pair, input_hash="e" * 64)
    assert second.sequence > first.sequence and first.recorded_at == second.recorded_at
    assert first.id != second.id
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationComparisonReport)
            .where(SimulationComparisonReport.pair_id == pair.id)
        )
        == 2
    )
    values = report_values(workspace, pair=pair, input_hash="d" * 64)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonReport).values(**values, sequence=999999))


@pytest.mark.parametrize(
    "changes",
    [
        {"last_strategy_revision": -1},
        {"last_benchmark_revision": -1},
        {"last_strategy_valuation_sequence": -1},
        {"last_benchmark_valuation_sequence": -1},
        {"last_input_hash": "x" * 64},
        {"status": "done"},
        {"status": None},
        {"last_checked_at": AT + timedelta(days=1)},
        {"next_check_at": None},
        {"last_report_id": "f" * 64},
    ],
)
def test_job_checks_and_foreign_keys(workspace, changes):
    pair = paired(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationComparisonJob).values(**job_values(pair.id, **changes)))


def test_mutable_job_preserves_its_pair_and_cannot_point_at_another_report(workspace):
    value = report(workspace)
    other = report(workspace)
    workspace.execute(
        insert(SimulationComparisonJob).values(
            **job_values(
                value.pair_id,
                last_report_id=value.id,
                last_input_hash=value.input_hash,
            )
        )
    )
    workspace.execute(
        update(SimulationComparisonJob)
        .where(SimulationComparisonJob.pair_id == value.pair_id)
        .values(
            status="blocked",
            reason_code="EVIDENCE_MISSING",
            last_strategy_revision=3,
            last_benchmark_revision=4,
            last_strategy_valuation_sequence=10,
            last_benchmark_valuation_sequence=11,
        )
    )
    job = workspace.get(SimulationComparisonJob, value.pair_id)
    assert job.status == "blocked" and job.last_report_id == value.id
    for replacement in ({"last_report_id": other.id}, {"pair_id": other.pair_id}):
        with pytest.raises(DBAPIError), workspace.begin_nested():
            workspace.execute(
                update(SimulationComparisonJob)
                .where(SimulationComparisonJob.pair_id == value.pair_id)
                .values(**replacement)
            )


def test_report_and_job_rollback_as_one_unit(workspace):
    pair = paired(workspace)
    identifier = None
    with pytest.raises(RuntimeError), workspace.begin_nested():
        value = report(workspace, pair=pair)
        identifier = value.id
        workspace.execute(
            insert(SimulationComparisonJob).values(**job_values(pair.id, last_report_id=identifier))
        )
        raise RuntimeError("injected transaction failure")
    assert (
        workspace.scalar(
            select(SimulationComparisonReport.id).where(SimulationComparisonReport.id == identifier)
        )
        is None
    )
    assert (
        workspace.scalar(
            select(SimulationComparisonJob.pair_id).where(
                SimulationComparisonJob.pair_id == pair.id
            )
        )
        is None
    )


def test_downgrade_refuses_any_persisted_report_before_issuing_drop(workspace, monkeypatch):
    value = report(workspace)
    location = (
        Path(__file__).resolve().parents[1] / "migrations/versions/0017_comparison_reports.py"
    )
    spec = importlib.util.spec_from_file_location("comparison_storage_migration", location)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    monkeypatch.setattr(
        migration, "op", SimpleNamespace(execute=lambda sql: workspace.execute(text(sql)))
    )
    with (
        pytest.raises(DBAPIError, match="cannot discard immutable comparison"),
        workspace.begin_nested(),
    ):
        migration.downgrade()
    assert workspace.get(SimulationComparisonReport, value.id) is not None


def test_required_storage_triggers_and_due_index_exist(workspace):
    triggers = set(
        workspace.scalars(
            text("""
        SELECT tgname FROM pg_trigger WHERE NOT tgisinternal
          AND tgrelid IN ('account_comparisons'::regclass, 'comparison_jobs'::regclass)
    """)
        )
    )
    assert triggers == {
        "immutable_account_comparison",
        "account_comparison_binding",
        "comparison_job_report",
    }
    assert workspace.scalar(text("SELECT to_regclass('ix_comparison_jobs_due')")) is not None
