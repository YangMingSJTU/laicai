"""Opt-in real next-boundary recovery consumption, never an accelerated clock.

Only the controller waits for the original CLI permit. Two independent normal
finite Workers own consumption/collection and restart. Unknown outcomes retain
the new owned database and permanent guards, even after a zero Worker exit.
"""

import os
import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import test_fund_cash_recovery_process_pg as held
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.market import fund_cash_recovery_store as journal
from laicai.market import fund_cash_sources as storage
from laicai.market.fund_cash_recovery_contract import Preview, Rearm
from laicai.market.fund_cash_recovery_models import FundCashRecoveryEvent as Event
from laicai.market.fund_cash_refresh_contract import KEYS, decode_record, next_check_at
from laicai.market.fund_cash_source_contract import MAX_PAYLOAD_BYTES, received_ticks
from laicai.market.fund_cash_source_models import FundCashSourceReceipt as Receipt
from laicai.market.fund_cash_source_models import FundCashSourceSnapshot as Snapshot
from laicai.market.providers import _fund_cash_process_guard as guards
from laicai.platform.database import create_database_engine

FLAGS = ("LAICAI_FUND_CASH_RECOVERY_DUE_PG", "LAICAI_E2E_DATABASE_ISOLATED")
TARGET_ENV = "LAICAI_FUND_CASH_RECOVERY_DUE_TARGET"
# Evidence JSON uses ensure_ascii: valid UTF-8 source payloads may expand up to
# 3x. This representation bound changes no source/parse/process contract.
SOURCE_PROOF_CAP = 3 * MAX_PAYLOAD_BYTES + 16384
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(key) != "1" for key in FLAGS),
        reason="Explicit owned natural recovery boundary acceptance required",
    ),
]


def _now():
    return datetime.now(UTC)


def _target():
    raw = os.environ.get(TARGET_ENV)
    target = held.files.utc(raw)
    now = _now()
    assert raw == target.isoformat()
    assert target == next_check_at(now)
    assert 30 <= (target - now).total_seconds() <= 120
    return target


def _wait_due(target, deadline):
    """Bound actual UTC waiting by an independent monotonic controller deadline."""
    started, previous = _now(), None
    while True:
        now = _now()
        assert previous is None or now >= previous
        remaining = held._left(deadline, 0.1)
        if now >= target:
            return {
                "started_at": started.isoformat(),
                "finished_at": now.isoformat(),
                "target_at": target.isoformat(),
            }
        previous = now
        time.sleep(min(remaining, (target - now).total_seconds()))


def _events(engine):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SELECT 1"))
            checked = _now()
            with Session(connection, autoflush=False) as session:
                journal.load_read_projection(session, now=checked)
                rows = session.scalars(select(Event).order_by(Event.ordinal)).all()
                return [
                    {
                        column.name: journal._recorded(getattr(row, column.name)).isoformat()
                        if column.name == "recorded_at"
                        else getattr(row, column.name)
                        for column in Event.__table__.columns
                    }
                    for row in rows
                ]


def _capture(engine, output, label):
    snapshot, sequences, metadata, state = held._capture(engine, output, label)
    events = _events(engine)  # All DB writers are already stopped; still SELECT-only.
    held._save(output, label + "-events.json", events)
    return snapshot, sequences, metadata, state, events


def _source_proof(engine, metadata, worker):
    record = decode_record({key: metadata[key] for key in KEYS})
    assert record is not None and record.outcome in {"published", "failed"}
    assert (
        held.files.utc(worker["started_at"])
        <= record.attempt
        <= record.finished
        <= held.files.utc(worker["finished_at"])
    )
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            checked = _now()
            with Session(connection, autoflush=False) as session:
                counts = tuple(
                    session.scalar(select(func.count()).select_from(model))
                    for model in (Snapshot, Receipt)
                )
                assert all(type(count) is int for count in counts)
                loaded = storage.load_source(session, storage.INSTRUMENT_ID, now=checked)
                if record.outcome == "failed":
                    assert counts == (0, 0) and loaded is None
                    assert record.snapshot_id is record.receipt_id is record.success is None
                    return {
                        "outcome": "failed",
                        "source_rows": [0, 0],
                        "source_success": False,
                        "network_request_proven": False,
                        "reason_code": record.reason,
                        "failures": record.failures,
                        "attempt_at": record.attempt.isoformat(),
                        "finished_at": record.finished.isoformat(),
                        "next_attempt_at": record.next_attempt.isoformat(),
                    }
                assert counts == (1, 1) and loaded is not None
                snapshot, receipt, batch = loaded.snapshot, loaded.receipt, loaded.batch
                raw = batch.model_dump(mode="json")
                assert receipt.ordinal == 1 and type(receipt.ordinal) is int
                assert (
                    snapshot.id
                    == receipt.snapshot_id
                    == record.snapshot_id
                    == batch.semantic_digest
                )
                assert (
                    receipt.id
                    == snapshot.first_receipt_id
                    == record.receipt_id
                    == batch.receipt_digest
                )
                assert snapshot.instrument_id == receipt.instrument_id == storage.INSTRUMENT_ID
                assert snapshot.payload == receipt.payload == raw
                assert snapshot.started_at == receipt.started_at == batch.bundle.started_at
                assert snapshot.completed_at == receipt.completed_at == batch.bundle.completed_at
                assert snapshot.recorded_at == receipt.recorded_at
                registered = journal._recorded(receipt.recorded_at)
                assert (
                    received_ticks(held.files.utc(worker["started_at"]))
                    <= received_ticks(record.attempt)
                    <= received_ticks(batch.bundle.started_at)
                    <= received_ticks(batch.bundle.completed_at)
                    <= received_ticks(registered)
                    <= received_ticks(record.success)
                    <= received_ticks(held.files.utc(worker["finished_at"]))
                )
                return {
                    "outcome": "published",
                    "source_rows": [1, 1],
                    "source_success": True,
                    "snapshot_id": snapshot.id,
                    "receipt_id": receipt.id,
                    "recorded_at": registered.isoformat(),
                    "batch": raw,
                }


def _guard_proofs(output, events):
    result = []
    seen = set()
    for row in events:
        if row["kind"] != "started":
            continue
        anchor = row["payload"]["guard"]
        assert row["attempt_id"] == anchor["attempt_id"] and row["attempt_id"] not in seen
        seen.add(row["attempt_id"])
        proof = guards.probe_guard(output / "guards", anchor)
        try:
            assert proof.anchor() == anchor
            # Windows share=0 forbids even our own path reopen while this
            # exclusive proof is held. Read through that same admitted handle.
            raw = proof._backend.read(proof._handle)
            assert type(raw) is bytes and 0 < len(raw) <= guards._MAX_CONTENT
            assert held.files.digest_bytes(raw) == anchor["content_sha256"]
            result.append(
                {
                    "attempt_id": row["attempt_id"],
                    "guard": anchor,
                    "bytes": len(raw),
                    "sha256": held.files.digest_bytes(raw),
                    "exclusive_reopen_confirmed": True,
                }
            )
        finally:
            try:
                if proof.close() is not True:
                    raise held.normal.OutcomeUnconfirmed()
            except BaseException:
                raise held.normal.OutcomeUnconfirmed() from None
    assert len(result) == 2 and result[0]["attempt_id"] != result[1]["attempt_id"]
    return result


def _worker_budget(deadline, ordinal):
    assert type(ordinal) is int and ordinal in {1, 2}
    remaining = held._left(deadline, 65 if ordinal == 1 else 20)
    # Never start a source owner with less than its unchanged 55-second source
    # contract plus the normal runner's launch/exit margin.
    if (ordinal == 1 and remaining < 65) or remaining <= 5:
        raise held.normal.OutcomeUnconfirmed()
    return remaining


@held._safe_pg()
def test_natural_recovery_due_is_consumed_by_normal_worker_once_then_restarted(record_property):
    from fund_cash_recovery_due_checks import catalog_delta, journal_projection, worker_metadata

    assert os.name == "nt"
    target = _target()  # Before any test directory or database allocation.
    nonce = uuid4().hex
    output = held.ROOT / "artifacts" / ("fund-cash-recovery-process-" + nonce)
    output.mkdir(exist_ok=False)
    (output / "guards").mkdir()
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": "fund-cash-recovery-due-acceptance/v1",
        "status": "not_completed",
        "started_at": _now().isoformat(),
        "target_at": target.isoformat(),
        "normal_workers": [],
        "production_clock_override": False,
        "tcp_api": False,
    }
    descriptor = {}
    try:
        with held.isolated_process_database(
            held._settings(), preserve_on_error_codes=held.RETAIN
        ) as lease:
            engine = create_database_engine(lease.settings)
            outcome = held.normal.CollectionOutcome()
            failure = None
            try:
                identity = held.catalog_tools._identity(engine, lease.name)
                descriptor = {key: identity[key] for key in ("database", "oid")}
                descriptor.update(
                    schema_revision="0046_forward_simulation",
                    table_count=69,
                    protection_count=106,
                    sequence_count=13,
                )
                initial = _capture(engine, output, "fresh")
                definition = initial[0]["protection_and_sequences"]
                assert definition["schema_revision"] == descriptor["schema_revision"]
                assert (
                    definition["table_count"],
                    definition["triggers"]["count"],
                    definition["sequences"]["count"],
                ) == (69, 106, 13)
                assert initial[3]["ordinal"] == 0 and initial[4] == []
                held._save(output, "resource.json", descriptor)
                environment = held.normal._environment(lease, output)
                environment["PYTHONPATH"] = os.pathsep.join(
                    (str(held.ROOT / "backend/src"), str(held.PURELIB))
                )
                environment.pop("LAICAI_STATIC_DIR", None)
                prep_deadline = time.monotonic() + min(60, (target - _now()).total_seconds() - 5)
                held._left(prep_deadline, 1)
                outcome.begin()
                ready, _ = held._interrupted_fixture(
                    engine, lease, output, environment, nonce, prep_deadline
                )
                interrupted = _capture(engine, output, "fixture-stopped")
                assert interrupted[3]["started"] == ready["original_started"]
                assert interrupted[3]["ordinal"] == 1 and len(interrupted[4]) == 1
                outcome.confirm()
                outcome.begin()
                preview, view_evidence = held._cli(
                    output, environment, "preview", ["preview"], prep_deadline
                )
                assert set(preview) == {"status", "preview"} and preview["status"] == "preview"
                view = Preview.model_validate(preview["preview"])
                assert (
                    held.files.utc(view_evidence["started_at"])
                    <= held.files.utc(view.created_at)
                    <= held.files.utc(view_evidence["finished_at"])
                )
                assert held.files.utc(view.next_attempt_at) == target
                assert held.catalog.snapshot(engine) == interrupted[0]
                request_id = uuid4().hex
                applied, apply_evidence = held._cli(
                    output,
                    environment,
                    "apply",
                    ["apply", "--token", view.token, "--request-id", request_id],
                    prep_deadline,
                )
                assert set(applied) == {"status", "rearm"} and applied["status"] == "rearmed"
                rearm = Rearm.model_validate(applied["rearm"]).model_dump(mode="json")
                assert (
                    rearm["request_id"] == request_id
                    and held.files.utc(rearm["next_attempt_at"]) == target
                )
                assert (
                    held.files.utc(apply_evidence["started_at"])
                    <= held.files.utc(rearm["approved_at"])
                    <= held.files.utc(apply_evidence["finished_at"])
                    < target
                )
                permit = _capture(engine, output, "permitted")
                held._scheduled(permit[3], ready, rearm)
                assert permit[1:3] == interrupted[1:3]
                assert (
                    permit[0]["protection_and_sequences"]
                    == interrupted[0]["protection_and_sequences"]
                )
                assert {
                    key
                    for key in permit[0]["logical"]
                    if permit[0]["logical"][key] != interrupted[0]["logical"][key]
                } == {"fund_cash_recovery_events"}
                assert permit[4][:1] == interrupted[4] and len(permit[4]) == 2
                outcome.confirm()
                wait = _wait_due(target, time.monotonic() + 120)
                held._save(output, "natural-wait.json", wait)
                due = _capture(engine, output, "natural-due")
                assert due[:3] == permit[:3] and due[4] == permit[4]
                assert due[3]["started"] == ready["original_started"] and due[3]["rearm"] == rearm
                assert due[3]["ordinal"] == 2 and due[3]["consumed"] is None
                assert due[3]["status"]["recovery"]["state"] == "due"
                assert held.files.utc(due[3]["status"]["checked_at"]) >= target
                # The controller's natural wait is separate from the unchanged
                # finite Worker budget. No Worker sleeps across the boundary.
                worker_deadline = time.monotonic() + 90
                previous = due
                source = None
                for ordinal, label in enumerate(("first", "not-due-restart"), 1):
                    worker = {}
                    receipt["normal_workers"].append(worker)
                    outcome.begin()
                    assert _now() >= target
                    held.normal._run_worker(
                        output,
                        environment,
                        worker,
                        label=label,
                        timeout=_worker_budget(worker_deadline, ordinal),
                    )
                    current = _capture(engine, output, f"worker-{ordinal}")
                    worker["scan"] = worker_metadata(
                        previous[2], current[2], worker, ordinal=ordinal
                    )
                    worker["recovery"] = journal_projection(
                        previous[3], current[3], previous[4], current[4], worker, ordinal=ordinal
                    )
                    record = decode_record({key: current[2][key] for key in KEYS})
                    catalog_delta(
                        previous[0],
                        current[0],
                        previous[1],
                        current[1],
                        ordinal=ordinal,
                        outcome=record.outcome,
                    )
                    if ordinal == 1:
                        source = _source_proof(engine, current[2], worker)
                        held._save(output, "source-proof.json", source, SOURCE_PROOF_CAP)
                        held._save(output, "guard-proofs.json", _guard_proofs(output, current[4]))
                    else:
                        assert current[4] == previous[4]
                        assert current[3]["started"] == previous[3]["started"]
                        assert (
                            current[3]["rearm"] == previous[3]["rearm"]
                            and current[3]["consumed"] == previous[3]["consumed"]
                        )
                    assert held.files.utc(worker["finished_at"]) < record.next_attempt
                    outcome.confirm()
                    previous = current
                assert (
                    receipt["normal_workers"][0]["direct_child_pid"]
                    != receipt["normal_workers"][1]["direct_child_pid"]
                )
                outcome.begin()
                result, _ = held._cli(
                    output,
                    environment,
                    "result-after-workers",
                    ["result", "--request-id", request_id],
                    worker_deadline,
                )
                assert result == applied
                final = _capture(engine, output, "final")
                assert final[:3] == previous[:3] and final[4] == previous[4]
                assert (
                    final[3]["started"] == previous[3]["started"]
                    and final[3]["consumed"] == previous[3]["consumed"]
                )
                held._left(worker_deadline, 1)
                outcome.confirm()
                receipt.update(
                    request_id=request_id,
                    original_attempt_id=rearm["attempt_id"],
                    new_attempt_id=final[3]["started"]["attempt_id"],
                    natural_due=True,
                    consumed_once=True,
                    source_outcome=source["outcome"],
                    source_success=source["source_success"],
                    normal_worker_source_phase="returned_not_a_captured_return_payload",
                    worker_wait_cap_seconds=90,
                    first_worker_cap_seconds=65,
                    second_worker_cap_seconds=20,
                )
            except BaseException as error:
                failure = error
            finally:
                try:
                    held.resources.quiesce(engine)
                    engine.dispose()
                except BaseException:
                    if failure is None or not outcome.preserve(failure):
                        failure = held.normal.OutcomeUnconfirmed()
            if failure is not None:
                if outcome.preserve(failure):
                    receipt["owned_database_retained_for_unknown_outcome"] = True
                    raise held.normal.OutcomeUnconfirmed() from None
                raise failure
        held._save(output, "cleanup.json", {**descriptor, "owned_database_cleanup_confirmed": True})
        receipt.update(status="passed", owned_database_cleaned=True, finished_at=_now().isoformat())
    except BaseException:
        receipt.update(status="failed", finished_at=_now().isoformat())
        raise
    finally:
        held._save(output, "receipt.json", receipt)
