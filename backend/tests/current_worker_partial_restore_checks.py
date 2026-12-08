"""Current partial product-restore oracle; shared primitives remain read-only.

This case accepts only its own financial contract and the actual product target.
It never changes the historical F/G fixture, marker or receipt expectations.
"""

import re
from datetime import timedelta

import current_worker_partial_checks as split
import current_worker_partial_journal as journal
import current_worker_report_restore_checks as shared

CONTRACT = "current-worker-partial-restore-checks/v1"
TABLES = shared.TABLES
operational_snapshot = shared.operational_snapshot
max_due = shared.max_due
_utc = shared._utc
_operations = shared._operations
_catalog = shared._catalog
_rows_hash = shared._rows_hash
_table_jobs = shared._table_jobs
_rechecked = shared._rechecked
_metadata = shared._metadata
_queue = shared._queue
_index = shared._index
_runtime_hash = shared._runtime_hash
_pairs = shared._pairs


class PartialRestoreChecksRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and re.fullmatch(r"CURRENT_[A-Z0-9_]{1,90}", code)
            else "CURRENT_PARTIAL_RESTORE_INVALID"
        )
        super().__init__(self.code)


def _reject(code):
    raise PartialRestoreChecksRejected("CURRENT_PARTIAL_RESTORE_" + code)


def validate_target_identity(value, source):
    if (
        type(value) is not dict
        or set(value) != {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
        or type(value["database"]) is not str
        or re.fullmatch(r"laicai_test_restore_[0-9a-f]{32}", value["database"]) is None
        or value["database"] == source
        or value["owner"] != "laicai"
        or type(value["system_identifier"]) is not str
        or re.fullmatch(r"[1-9][0-9]{0,19}", value["system_identifier"]) is None
        or int(value["system_identifier"]) >= 2**64
        or type(value["marker"]) is not str
        or re.fullmatch(r"laicai-local-backup-restore:[0-9a-f]{32}", value["marker"]) is None
        or value["marker"].removeprefix("laicai-local-backup-restore:")
        != value["database"].removeprefix("laicai_test_restore_")
        or any(type(value[k]) is not int or not 0 < value[k] < 2**32 for k in ("oid", "owner_oid"))
    ):
        _reject("TARGET_IDENTITY_INVALID")
    return value


def jobs_snapshot(session, descriptor):
    if split._state(session, descriptor) is None:
        _reject("BASELINE_NOT_READY")
    result = shared._capture_jobs(session, descriptor)
    chain = descriptor["chain"]
    for role in split.ROLES:
        revision = chain["prepared_accounts"][role]["revision"] + 5
        if (
            any(
                result[k][role]["account_id"] != chain[f"{role}_account_id"]
                or result[k][role]["last_seen_revision"] != revision
                for k in ("corporate", "valuation")
            )
            or result["comparison"][f"last_{role}_revision"] != revision
        ):
            _reject("JOB_HEAD_INVALID")
    if result["comparison"]["pair_id"] != chain["pair_id"]:
        _reject("JOB_HEAD_INVALID")
    return result


def rechecks_ready(session, descriptor, baseline_jobs, *, target_started_at):
    current = shared._capture_jobs(session, descriptor)
    return (
        _rechecked(current, baseline_jobs, target_started_at=target_started_at)
        and split._state(session, descriptor) is not None
    )


def after_run(
    baseline_catalog,
    after_catalog,
    *,
    baseline_operations,
    after_operations,
    descriptor,
    baseline_jobs,
    baseline_financial,
    target_started_at,
    target_stopped_at,
    health_check_id,
    target_identity,
):
    """Pure, closed explanation of every allowed post-restore operational delta."""
    try:
        before, after = _operations(baseline_operations), _operations(after_operations)
        validate_target_identity(target_identity, descriptor["database"])
        started, stopped = _utc(target_started_at), _utc(target_stopped_at)
        if stopped < started or stopped - started > timedelta(seconds=1050):
            _reject("TIME_INVALID")
        _catalog(baseline_catalog, after_catalog)
        split._sealed(descriptor)
        for table in TABLES:
            if baseline_catalog["logical"][table] != _rows_hash(
                before["tables"][table]
            ) or after_catalog["logical"][table] != _rows_hash(after["tables"][table]):
                _reject("OPERATIONS_CATALOG_MISMATCH")
        if _table_jobs(before, descriptor) != baseline_jobs:
            _reject("BASELINE_JOBS_CHANGED")
        current = _table_jobs(after, descriptor)
        if not _rechecked(current, baseline_jobs, target_started_at=started) or any(
            _utc(row["last_checked_at"]) > stopped for _, row in _pairs(current)
        ):
            _reject("RECHECKS_INCOMPLETE")
        journal_result = journal.verify(
            before,
            after,
            baseline_catalog=baseline_catalog,
            after_catalog=after_catalog,
            descriptor=descriptor,
            baseline_financial=baseline_financial,
            baseline_jobs=baseline_jobs,
            final_jobs=current,
            started_at=started,
            stopped_at=stopped,
        )
        # The original sealed corporate input has the same content-addressed ID.
        # A restored target may recheck it, not manufacture a new receipt clock.
        if (
            before["tables"]["simulation_action_evidence"]
            != after["tables"]["simulation_action_evidence"]
        ):
            _reject("ACTION_RECEIPT_CHANGED")
        for role in split.ROLES:
            if (
                current["corporate"][role]["last_input_hash"]
                != baseline_jobs["corporate"][role]["last_input_hash"]
            ):
                _reject("ACTION_RECEIPT_CHANGED")
            if _utc(current["comparison"]["last_checked_at"]) < _utc(
                current["valuation"][role]["last_checked_at"]
            ):
                _reject("JOB_ORDER_INVALID")
        _metadata(
            before["tables"]["platform_metadata"],
            after["tables"]["platform_metadata"],
            started=started,
            stopped=stopped,
        )
        queue = _queue(
            before["tables"],
            after["tables"],
            started=started,
            stopped=stopped,
            health_check_id=health_check_id,
        )
        event_start = before["sequence_runtime"]["procrastinate_events_id_seq"]
        first_event = event_start["last_value"] + int(event_start["is_called"])
        prior_events = _index(before["tables"]["procrastinate_events"], "id")
        final_events = _index(after["tables"]["procrastinate_events"], "id")
        if final_events.keys() - prior_events.keys() != {first_event, first_event + 1}:
            _reject("QUEUE_ALLOCATION_INVALID")
        prior_workers = _index(before["tables"]["procrastinate_workers"], "id")
        final_workers = _index(after["tables"]["procrastinate_workers"], "id")
        if final_workers.keys() - prior_workers.keys() not in (
            set(),
            {after["sequence_runtime"]["procrastinate_workers_id_seq"]["last_value"]},
        ):
            _reject("QUEUE_ALLOCATION_INVALID")
        queued_health = next(
            row
            for row in _index(before["tables"]["procrastinate_jobs"], "id").values()
            if row["args"] == {"check_id": health_check_id}
        )
        job_state = before["sequence_runtime"]["procrastinate_jobs_id_seq"]
        if not job_state["is_called"] or job_state["last_value"] != queued_health["id"]:
            _reject("QUEUE_ALLOCATION_INVALID")
        if before["sequence_runtime"].keys() != after["sequence_runtime"].keys():
            _reject("SEQUENCE_RUNTIME_INVALID")
        for catalog, operations in ((baseline_catalog, before), (after_catalog, after)):
            config = catalog["protection_and_sequences"]["sequences"]["items"]
            if {item["name"] for item in config} != operations["sequence_runtime"].keys():
                _reject("SEQUENCE_RUNTIME_INVALID")
            if catalog["logical"]["schema"]["components"]["sequences"] != _runtime_hash(
                operations["sequence_runtime"]
            ):
                _reject("SEQUENCE_RUNTIME_INVALID")
        for name, old in before["sequence_runtime"].items():
            new = after["sequence_runtime"][name]
            advance = (
                2
                if name == "procrastinate_events_id_seq"
                else 1
                if name == "procrastinate_workers_id_seq"
                else journal_result["new_events"]
                if name == journal.SEQUENCE
                else 0
            )
            if advance:
                expected = (
                    old["last_value"] + advance
                    if old["is_called"]
                    else old["last_value"] + advance - 1
                )
                if new != {"last_value": expected, "is_called": True}:
                    _reject("SEQUENCE_RUNTIME_CHANGED")
            elif new != old:
                _reject("SEQUENCE_RUNTIME_CHANGED")
        return {
            "contract": CONTRACT,
            "jobs_rechecked": 5,
            "new_action_receipts": 0,
            "stable_tables": len(set(baseline_catalog["logical"]) - {"schema"} - set(TABLES)) + 1,
            "queue": queue,
            "journal": journal_result,
        }
    except journal.JournalRejected as error:
        raise PartialRestoreChecksRejected(error.code) from None
    except PartialRestoreChecksRejected:
        raise
    except Exception:
        _reject("AFTER_RUN_INVALID")
