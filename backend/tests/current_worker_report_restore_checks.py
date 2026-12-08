"""Bounded, read-only restored-Worker evidence and pure delta oracles.

The caller owns/quiesces both TEST databases. No resource, writer, provider,
clock replacement or schedule modification is installed by this module.
"""

import hashlib
import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import current_worker_report_restore_journal as journal
import current_worker_split_chain_fixture as chain_fixture
import current_worker_split_checks as split
from sqlalchemy import text

from laicai.execution import (
    corporate_service,
    corporate_sources,
    readiness,
    replay,
)
from laicai.execution.comparison_models import SimulationComparisonJob
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence
from laicai.execution.valuation_models import SimulationValuationJob
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    metadata_key,
)

CONTRACT = "current-worker-report-restore-checks/v2"
ERROR_CODES = frozenset(
    {
        "CURRENT_REPORT_RESTORE_ACTION_RECEIPT_INVALID",
        "CURRENT_REPORT_RESTORE_AFTER_RUN_INVALID",
        "CURRENT_REPORT_RESTORE_BASELINE_JOBS_CHANGED",
        "CURRENT_REPORT_RESTORE_BASELINE_NOT_READY",
        "CURRENT_REPORT_RESTORE_CATALOG_INVALID",
        "CURRENT_REPORT_RESTORE_HEALTH_INVALID",
        "CURRENT_REPORT_RESTORE_IMMUTABLE_OPERATION_PREFIX_CHANGED",
        "CURRENT_REPORT_RESTORE_JOB_CHANGED_WITHOUT_RECHECK",
        "CURRENT_REPORT_RESTORE_JOB_CLOCK_REGRESSED",
        "CURRENT_REPORT_RESTORE_JOB_HEAD_INVALID",
        "CURRENT_REPORT_RESTORE_JOB_MISSING",
        "CURRENT_REPORT_RESTORE_JOB_ORDER_INVALID",
        "CURRENT_REPORT_RESTORE_JOB_RECHECK_BEFORE_DUE",
        "CURRENT_REPORT_RESTORE_JOB_REFERENCE_CHANGED",
        "CURRENT_REPORT_RESTORE_JOB_SCHEDULE_INVALID",
        "CURRENT_REPORT_RESTORE_JOB_STATUS_INVALID",
        "CURRENT_REPORT_RESTORE_JOBS_INVALID",
        "CURRENT_REPORT_RESTORE_JOBS_READ_INVALID",
        "CURRENT_REPORT_RESTORE_METADATA_CHANGED",
        "CURRENT_REPORT_RESTORE_OPERATIONS_CATALOG_MISMATCH",
        "CURRENT_REPORT_RESTORE_OPERATIONS_INVALID",
        "CURRENT_REPORT_RESTORE_OPERATIONS_LIMIT_EXCEEDED",
        "CURRENT_REPORT_RESTORE_OPERATIONS_READ_INVALID",
        "CURRENT_REPORT_RESTORE_QUEUE_ALLOCATION_INVALID",
        "CURRENT_REPORT_RESTORE_QUEUE_CHANGED",
        "CURRENT_REPORT_RESTORE_QUEUE_EVENTS_INVALID",
        "CURRENT_REPORT_RESTORE_READ_ONLY_REQUIRED",
        "CURRENT_REPORT_RESTORE_RECHECKS_INCOMPLETE",
        "CURRENT_REPORT_RESTORE_REGISTERED_SCAN_INVALID",
        "CURRENT_REPORT_RESTORE_SCAN_INVALID",
        "CURRENT_REPORT_RESTORE_SEQUENCE_RUNTIME_CHANGED",
        "CURRENT_REPORT_RESTORE_SEQUENCE_RUNTIME_INVALID",
        "CURRENT_REPORT_RESTORE_STABLE_TABLE_CHANGED",
        "CURRENT_REPORT_RESTORE_STRUCTURE_CHANGED",
        "CURRENT_REPORT_RESTORE_TARGET_IDENTITY_INVALID",
        "CURRENT_REPORT_RESTORE_TIME_INVALID",
        "CURRENT_REPORT_RESTORE_VALUE_INVALID",
        "CURRENT_REPORT_RESTORE_WORKER_JANITOR_INVALID",
    }
)
ERROR_CODES |= journal.ERROR_CODES
REGISTERED_SCAN_KEY = "registered_observation_scan.real"
REGISTERED_CURSOR_KEY = "registered_observation_cursor.real"
MAX_ROWS = 1024
MAX_ROW_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
TABLES = (
    "action_jobs",
    "valuation_jobs",
    "comparison_jobs",
    "simulation_action_evidence",
    "platform_metadata",
    "worker_checks",
    "procrastinate_jobs",
    "procrastinate_events",
    "procrastinate_workers",
    journal.TABLE,
)
QUEUE_SEQUENCES = frozenset(
    {"procrastinate_jobs_id_seq", "procrastinate_events_id_seq", "procrastinate_workers_id_seq"}
)
JOB_MODELS = {
    "corporate": CorporateActionJob,
    "valuation": SimulationValuationJob,
    "comparison": SimulationComparisonJob,
}
TRANSACTION_SQL = (
    "SELECT current_setting('transaction_read_only'),current_setting('transaction_isolation')"
)
SEQUENCE_NAMES_SQL = (
    "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename"
)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}\Z", re.ASCII)


class ReportRestoreChecksRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_REPORT_RESTORE_AFTER_RUN_INVALID"
        )
        super().__init__(self.code)


def _reject(code):
    raise ReportRestoreChecksRejected("CURRENT_REPORT_RESTORE_" + code)


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if type(value) is not datetime or value.utcoffset() is None:
        _reject("TIME_INVALID")
    return value.astimezone(UTC)


def _int(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= 9007199254740991:
        _reject("VALUE_INVALID")
    return value


def _hash(value):
    if type(value) is not str or not _HASH.fullmatch(value):
        _reject("VALUE_INVALID")
    return value


def _jobs(value):
    if type(value) is not dict or set(value) != set(JOB_MODELS):
        _reject("JOBS_INVALID")
    for category, model in JOB_MODELS.items():
        records = [value[category]] if category == "comparison" else list(value[category].values())
        if category != "comparison" and set(value[category]) != set(split.ROLES):
            _reject("JOBS_INVALID")
        for record in records:
            if type(record) is not dict or set(record) != {
                column.name for column in model.__table__.columns
            }:
                _reject("JOBS_INVALID")
            if record["status"] != (
                "incomplete" if category == "comparison" else "ready"
            ) or record["reason_code"] != (
                "COMPARISON_INCOMPLETE" if category == "comparison" else None
            ):
                _reject("JOB_STATUS_INVALID")
            checked, due = _utc(record["last_checked_at"]), _utc(record["next_check_at"])
            if due != checked + timedelta(minutes=15):
                _reject("JOB_SCHEDULE_INVALID")
            _hash(record["last_input_hash"])
            if category == "comparison":
                for role in split.ROLES:
                    _int(record[f"last_{role}_revision"], minimum=1)
                    _int(record[f"last_{role}_valuation_sequence"], minimum=1)
                _hash(record["last_report_id"])
            else:
                _int(record["last_seen_revision"], minimum=1)
                if category == "valuation":
                    _hash(record["last_report_id"])
    return value


def _capture_jobs(session, descriptor):
    original = descriptor["chain"]
    result = {}
    for category, model in JOB_MODELS.items():
        if category == "comparison":
            row = session.get(model, original["pair_id"])
            if row is None:
                _reject("JOB_MISSING")
            result[category] = split._columns(row)
        else:
            result[category] = {}
            for role in split.ROLES:
                row = session.get(model, original[f"{role}_account_id"])
                if row is None:
                    _reject("JOB_MISSING")
                result[category][role] = split._columns(row)
    return _jobs(result)


def jobs_snapshot(session, descriptor):
    """Five aligned ready jobs, including every model column, never a new due plan."""
    try:
        with session.no_autoflush:
            if split._state(session, descriptor) is None:
                _reject("BASELINE_NOT_READY")
            value = _capture_jobs(session, descriptor)
            chain = descriptor["chain"]
            for role in split.ROLES:
                revision = chain["prepared_accounts"][role]["revision"] + 5
                if any(
                    value[category][role]["account_id"] != chain[f"{role}_account_id"]
                    or value[category][role]["last_seen_revision"] != revision
                    for category in ("corporate", "valuation")
                ):
                    _reject("JOB_HEAD_INVALID")
                if value["comparison"][f"last_{role}_revision"] != revision:
                    _reject("JOB_HEAD_INVALID")
            if value["comparison"]["pair_id"] != chain["pair_id"]:
                _reject("JOB_HEAD_INVALID")
            return value
    except ReportRestoreChecksRejected:
        raise
    except Exception:
        _reject("JOBS_READ_INVALID")


def _pairs(jobs):
    return (
        [("corporate." + role, jobs["corporate"][role]) for role in split.ROLES]
        + [("valuation." + role, jobs["valuation"][role]) for role in split.ROLES]
        + [("comparison", jobs["comparison"])]
    )


def max_due(jobs):
    try:
        return max(_utc(record["next_check_at"]) for _, record in _pairs(_jobs(jobs)))
    except ReportRestoreChecksRejected:
        raise
    except Exception:
        _reject("JOBS_INVALID")


def _rechecked(current, baseline, *, target_started_at):
    _jobs(current)
    _jobs(baseline)
    started = _utc(target_started_at)
    complete = True
    for (key, before), (other, after) in zip(_pairs(baseline), _pairs(current), strict=True):
        if key != other:
            _reject("JOBS_INVALID")
        allowed = {"last_checked_at", "next_check_at"} | (
            {"last_input_hash"} if key.startswith("corporate.") else set()
        )
        if {k: v for k, v in before.items() if k not in allowed} != {
            k: v for k, v in after.items() if k not in allowed
        }:
            _reject("JOB_REFERENCE_CHANGED")
        old, new = _utc(before["last_checked_at"]), _utc(after["last_checked_at"])
        if new < old:
            _reject("JOB_CLOCK_REGRESSED")
        if new == old:
            if before != after:
                _reject("JOB_CHANGED_WITHOUT_RECHECK")
            complete = False
        elif new < max(started, _utc(before["next_check_at"])):
            dependency = (
                key == "comparison"
                and new >= started
                and any(
                    old < _utc(current["valuation"][role]["last_checked_at"]) <= new
                    for role in split.ROLES
                )
            )
            if not dependency:
                _reject("JOB_RECHECK_BEFORE_DUE")
    return complete


def rechecks_ready(session, descriptor, baseline_jobs, *, target_started_at):
    """Actual account-due/pair-dependency checks, not returned scan metadata.

    This is only the polling prefilter. The stopped journal oracle proves each
    pair edge's own-due or already-captured valuation-dependency cause.
    """
    try:
        with session.no_autoflush:
            current = _capture_jobs(session, descriptor)
            if not _rechecked(current, baseline_jobs, target_started_at=target_started_at):
                return False
            return split._state(session, descriptor) is not None
    except ReportRestoreChecksRejected:
        raise
    except Exception:
        _reject("JOBS_READ_INVALID")


def _duplicate(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _reject("OPERATIONS_INVALID")
        result[key] = value
    return result


def _invalid_constant(_value):
    _reject("OPERATIONS_INVALID")


def _decode(raw):
    if type(raw) is not str or len(raw.encode("utf-8")) > MAX_ROW_BYTES:
        _reject("OPERATIONS_LIMIT_EXCEEDED")
    value = json.loads(raw, object_pairs_hook=_duplicate, parse_constant=_invalid_constant)
    if type(value) is not dict:
        _reject("OPERATIONS_INVALID")
    return value


def _rows_hash(rows):
    result = hashlib.sha256()
    for row in rows:
        raw = row.encode("utf-8")
        result.update(len(raw).to_bytes(8, "big"))
        result.update(raw)
    return {"count": len(rows), "sha256": result.hexdigest()}


def _operations(value):
    if (
        type(value) is not dict
        or set(value)
        != {"contract", "tables", "sequence_runtime", "capture_markers", "proof_tables"}
        or value["contract"] != CONTRACT
        or type(value["tables"]) is not dict
        or set(value["tables"]) != set(TABLES)
    ):
        _reject("OPERATIONS_INVALID")
    total = 0
    for key, names in (
        ("capture_markers", journal.MARKERS),
        ("proof_tables", journal.PROOF_MODELS),
    ):
        if type(value[key]) is not dict or set(value[key]) != set(names):
            _reject("OPERATIONS_INVALID")
    for rows in [
        *value["tables"].values(),
        *value["capture_markers"].values(),
        *value["proof_tables"].values(),
    ]:
        if type(rows) is not list or len(rows) > MAX_ROWS or rows != sorted(rows):
            _reject("OPERATIONS_INVALID")
        for row in rows:
            _decode(row)
            total += len(row.encode("utf-8"))
            if total > MAX_TOTAL_BYTES:
                _reject("OPERATIONS_LIMIT_EXCEEDED")
    sequences = value["sequence_runtime"]
    if type(sequences) is not dict or len(sequences) != 13:
        _reject("SEQUENCE_RUNTIME_INVALID")
    for name, state in sequences.items():
        if (
            type(name) is not str
            or not _NAME.fullmatch(name)
            or type(state) is not dict
            or set(state) != {"last_value", "is_called"}
            or type(state["is_called"]) is not bool
        ):
            _reject("SEQUENCE_RUNTIME_INVALID")
        _int(state["last_value"], minimum=1)
    if not QUEUE_SEQUENCES | {journal.SEQUENCE} <= sequences.keys():
        _reject("SEQUENCE_RUNTIME_INVALID")
    return value


def operational_snapshot(session):
    """Ten explained tables, six immutable markers/proof tables and 13 sequences.

    The caller must stop all writers before this sample. RR does not freeze
    sequences. UTC is transaction-local formatting, not a clock replacement.
    """
    try:
        with session.no_autoflush:
            if tuple(session.execute(text(TRANSACTION_SQL)).one()) != ("on", "repeatable read"):
                _reject("READ_ONLY_REQUIRED")
            session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            tables, markers, proofs, budget = {}, {}, {}, 0
            for table in (*TABLES, *journal.MARKERS, *journal.PROOF_MODELS):
                rows = session.scalars(
                    text(
                        "SELECT CASE WHEN octet_length(to_jsonb(t)::text) <= "
                        f"{MAX_ROW_BYTES} THEN to_jsonb(t)::text ELSE NULL END "
                        f'FROM public."{table}" t '
                        f"ORDER BY to_jsonb(t)::text LIMIT {MAX_ROWS + 1}"
                    )
                ).all()
                if len(rows) > MAX_ROWS:
                    _reject("OPERATIONS_LIMIT_EXCEEDED")
                for row in rows:
                    _decode(row)
                    budget += len(row.encode("utf-8"))
                    if budget > MAX_TOTAL_BYTES:
                        _reject("OPERATIONS_LIMIT_EXCEEDED")
                selected = (
                    markers
                    if table in journal.MARKERS
                    else proofs
                    if table in journal.PROOF_MODELS
                    else tables
                )
                selected[table] = rows
            names = session.scalars(text(SEQUENCE_NAMES_SQL)).all()
            if len(names) != 13 or len(set(names)) != 13:
                _reject("SEQUENCE_RUNTIME_INVALID")
            states = {}
            for name in names:
                if type(name) is not str or not _NAME.fullmatch(name):
                    _reject("SEQUENCE_RUNTIME_INVALID")
                number, called = session.execute(
                    text(f'SELECT last_value,is_called FROM public."{name}"')
                ).one()
                states[name] = {"last_value": number, "is_called": called}
            return _operations(
                {
                    "contract": CONTRACT,
                    "tables": tables,
                    "sequence_runtime": states,
                    "capture_markers": markers,
                    "proof_tables": proofs,
                }
            )
    except ReportRestoreChecksRejected:
        raise
    except Exception:
        _reject("OPERATIONS_READ_INVALID")


def _index(rows, key):
    result = {}
    for raw in rows:
        value = _decode(raw)
        identity = value[key]
        if identity in result:
            _reject("OPERATIONS_INVALID")
        result[identity] = value
    return result


def _prefix(before, after, key):
    old, new = _index(before, key), _index(after, key)
    if any(new.get(identifier) != value for identifier, value in old.items()):
        _reject("IMMUTABLE_OPERATION_PREFIX_CHANGED")
    return old, new


def _receipt_row(value):
    names = {column.name for column in SimulationActionEvidence.__table__.columns}
    if set(value) != names:
        _reject("ACTION_RECEIPT_INVALID")
    times = {"covered_from", "covered_through", "available_at", "recorded_at"}
    return SimulationActionEvidence(
        **{key: _utc(item) if key in times else item for key, item in value.items()}
    )


def _target_identity(value, source):
    if (
        type(value) is not dict
        or set(value) != {"database", "oid", "owner", "owner_oid", "marker"}
        or type(value["database"]) is not str
        or not re.fullmatch(r"laicai_test_restore_[0-9a-f]{32}", value["database"])
        or value["database"] == source
        or value["owner"] != "laicai"
        or type(value["marker"]) is not str
        or not re.fullmatch(r"laicai-current-worker-restore-owner:[0-9a-f]{32}", value["marker"])
    ):
        _reject("TARGET_IDENTITY_INVALID")
    for key in ("oid", "owner_oid"):
        if type(value[key]) is not int or not 0 < value[key] < 2**32:
            _reject("TARGET_IDENTITY_INVALID")
    return value


def _receipts(before, after, descriptor, *, started, stopped, target):
    old, new = _prefix(before, after, "id")
    additions = [row for key, row in new.items() if key not in old]
    chain = descriptor["chain"]
    if (
        len(additions) != 2
        or len({row["input_hash"] for row in additions}) != 1
        or len({_utc(row["recorded_at"]) for row in additions}) != 1
        or {row["account_id"] for row in additions}
        != {chain[f"{role}_account_id"] for role in split.ROLES}
    ):
        _reject("ACTION_RECEIPT_INVALID")
    frame = chain_fixture.scenario(_utc(chain["anchor_utc"]), chain["token"])
    _, bundle, original_registry = chain_fixture.readiness_bundle(
        chain_fixture._early(frame), _utc(chain["synthetic_times"]["benchmark_at"])
    )
    original = bundle.actions
    for value in additions:
        receipt = _receipt_row(value)
        stamp = receipt.recorded_at
        if not started <= stamp <= stopped or value["payload"]["actions"] != [
            chain["action_terms"],
            chain["split_terms"],
        ]:
            _reject("ACTION_RECEIPT_INVALID")
        current = replace(
            original,
            proof=replace(
                original.proof,
                evidence_id="restore-runtime-"
                + str(target["oid"])
                + "-"
                + original.proof.evidence_id,
                as_of=stamp,
                available_at=stamp,
                recorded_at=stamp,
            ),
        )
        supplied = corporate_sources.CorporateInput(
            current,
            tuple(
                corporate_sources.Finalization(
                    event.action_id,
                    chain_fixture.corporate_actions.terms_hash(event),
                    event.available_at,
                    event.pay_at if isinstance(event, chain_fixture.kernel.Dividend) else None,
                )
                for event in current.events
            ),
        )
        registry = replace(
            original_registry,
            approvals=tuple(
                replace(item, normalized_payload_hash=readiness.evidence_digest(current))
                for item in original_registry.approvals
                if item.category == "actions"
            ),
        )
        approvals = (
            corporate_sources.FinalizationApproval(
                corporate_sources.input_digest(supplied),
                current.proof.source_id,
                frame.identity.id,
                frame.identity.currency,
                stamp,
                frame.calendar.covers_from,
                frame.calendar.covers_through,
            ),
        )
        row = SimpleNamespace(
            id=receipt.account_id,
            instrument_id=chain["instrument_id"],
            currency="CNY",
            data_mode="fixture",
            created_at=_utc(chain["synthetic_times"]["benchmark_at"]),
        )
        _, expected = corporate_sources.validate(
            supplied,
            row=row,
            identity=frame.identity,
            now=stamp,
            registry=registry,
            finalization_approvals=approvals,
        )
        if value["payload"] != expected:
            _reject("ACTION_RECEIPT_INVALID")
        corporate_service._validate_receipt(row, receipt)
    return additions


def _metadata(before, after, *, started, stopped):
    old, new = _index(before, "key"), _index(after, "key")
    if any(set(row) != {"key", "value"} for row in [*old.values(), *new.values()]):
        _reject("METADATA_CHANGED")
    keys = {PROFILE_KEY, REGISTERED_SCAN_KEY, *(metadata_key(key) for key in COVERAGE)}
    if (
        set(old) != set(new)
        or not keys <= old.keys()
        or any(old[key] != new[key] for key in old.keys() - keys)
    ):
        _reject("METADATA_CHANGED")
    if (
        old.get(REGISTERED_CURSOR_KEY) != {"key": REGISTERED_CURSOR_KEY, "value": ""}
        or new.get(REGISTERED_CURSOR_KEY) != old[REGISTERED_CURSOR_KEY]
    ):
        _reject("METADATA_CHANGED")
    profile, prior = (
        decode_profile(new[PROFILE_KEY]["value"]),
        decode_profile(old[PROFILE_KEY]["value"]),
    )
    if (
        profile.run_id == prior.run_id
        or profile.mode != "full"
        or not profile.fixture_database
        or any(
            (
                profile.market_enabled,
                profile.disclosures_enabled,
                profile.profiles_enabled,
                profile.fund_cash_sources_enabled,
                profile.stock_profiles_enabled,
                profile.stock_daily_enabled,
            )
        )
        or not started <= profile.started_at <= stopped
    ):
        _reject("SCAN_INVALID")
    for key in COVERAGE:
        record = decode_record(new[metadata_key(key)]["value"])
        if (
            record.run_id != profile.run_id
            or record.cycle != profile.cycle
            or record.phase
            != (
                "disabled"
                if key
                in {
                    "market_collection",
                    "fund_distributions",
                    "fund_profiles",
                    "fund_cash_sources",
                    "stock_profiles",
                    "stock_daily",
                }
                else "returned"
            )
        ):
            _reject("SCAN_INVALID")
        if (
            record.phase == "returned"
            and not profile.started_at <= record.started_at <= record.finished_at <= stopped
        ):
            _reject("SCAN_INVALID")
    timestamps = []
    for collection in (old, new):
        marker = collection[REGISTERED_SCAN_KEY]["value"]
        record = decode_record(collection[metadata_key("registered_observation")]["value"])
        if type(marker) is not str:
            _reject("REGISTERED_SCAN_INVALID")
        at = _utc(marker)
        if (
            marker != at.isoformat()
            or record.phase != "returned"
            or not record.started_at <= at <= record.finished_at
        ):
            _reject("REGISTERED_SCAN_INVALID")
        timestamps.append(at)
    if not timestamps[0] < timestamps[1] or not started <= timestamps[1] <= stopped:
        _reject("REGISTERED_SCAN_INVALID")


def _queue(before, after, *, started, stopped, health_check_id):
    old_jobs, new_jobs = (
        _index(before["procrastinate_jobs"], "id"),
        _index(after["procrastinate_jobs"], "id"),
    )
    expected_keys = {
        "id",
        "queue_name",
        "task_name",
        "priority",
        "lock",
        "queueing_lock",
        "args",
        "status",
        "scheduled_at",
        "attempts",
        "abort_requested",
        "worker_id",
    }
    for row in [*old_jobs.values(), *new_jobs.values()]:
        if set(row) != expected_keys or type(row["abort_requested"]) is not bool:
            _reject("QUEUE_CHANGED")
        _int(row["id"], minimum=1)
        _int(row["attempts"])
        if row["worker_id"] is not None:
            _int(row["worker_id"], minimum=1)
    if set(old_jobs) != set(new_jobs):
        _reject("QUEUE_CHANGED")
    matching = [row for row in old_jobs.values() if row["args"] == {"check_id": health_check_id}]
    if len(matching) != 1:
        _reject("HEALTH_INVALID")
    health = matching[0]
    result = new_jobs[health["id"]]
    if (
        (
            health["queue_name"],
            health["task_name"],
            health["status"],
            health["attempts"],
            health["worker_id"],
        )
        != ("platform", "platform.health_check", "todo", 0, None)
        or result["status"] != "succeeded"
        or result["attempts"] != 1
    ):
        _reject("HEALTH_INVALID")
    old_events, new_events = _prefix(
        before["procrastinate_events"], after["procrastinate_events"], "id"
    )
    for row in [*old_events.values(), *new_events.values()]:
        if set(row) != {"id", "job_id", "type", "at"}:
            _reject("QUEUE_EVENTS_INVALID")
        _int(row["id"], minimum=1)
        _int(row["job_id"], minimum=1)
    events = sorted(
        (row for key, row in new_events.items() if key not in old_events), key=lambda row: row["id"]
    )
    if (
        len(events) != 2
        or [row["type"] for row in events] != ["started", "succeeded"]
        or any(row["job_id"] != health["id"] for row in events)
        or not started <= _utc(events[0]["at"]) <= _utc(events[1]["at"]) <= stopped
    ):
        _reject("QUEUE_EVENTS_INVALID")
    old_workers, new_workers = (
        _index(before["procrastinate_workers"], "id"),
        _index(after["procrastinate_workers"], "id"),
    )
    for row in [*old_workers.values(), *new_workers.values()]:
        if set(row) != {"id", "last_heartbeat"}:
            _reject("WORKER_JANITOR_INVALID")
        _int(row["id"], minimum=1)
    removed = set(old_workers) - set(new_workers)
    for key, row in old_workers.items():
        if key in removed:
            if _utc(row["last_heartbeat"]) >= _utc(events[0]["at"]) - timedelta(seconds=30):
                _reject("WORKER_JANITOR_INVALID")
        elif new_workers[key] != row:
            _reject("WORKER_JANITOR_INVALID")
    inserted = set(new_workers) - set(old_workers)
    if len(inserted) > 1 or any(
        not started <= _utc(new_workers[key]["last_heartbeat"]) <= stopped for key in inserted
    ):
        _reject("WORKER_JANITOR_INVALID")
    for identifier, old in old_jobs.items():
        new = new_jobs[identifier]
        if identifier != health["id"] and old["status"] != "succeeded":
            _reject("QUEUE_CHANGED")
        mutable = (
            {"status", "attempts", "worker_id"} if identifier == health["id"] else {"worker_id"}
        )
        if {key: value for key, value in old.items() if key not in mutable} != {
            key: value for key, value in new.items() if key not in mutable
        }:
            _reject("QUEUE_CHANGED")
        if (
            identifier != health["id"]
            and new["worker_id"] != old["worker_id"]
            and not (old["worker_id"] in removed and new["worker_id"] is None)
        ):
            _reject("QUEUE_CHANGED")
    if result["worker_id"] is not None and result["worker_id"] not in inserted:
        _reject("HEALTH_INVALID")
    old_checks, new_checks = _prefix(before["worker_checks"], after["worker_checks"], "id")
    if any(
        set(row) != {"id", "completed_at"} for row in [*old_checks.values(), *new_checks.values()]
    ):
        _reject("HEALTH_INVALID")
    if (
        health_check_id in old_checks
        or set(new_checks) - set(old_checks) != {health_check_id}
        or not _utc(events[0]["at"])
        <= _utc(new_checks[health_check_id]["completed_at"])
        <= _utc(events[1]["at"])
    ):
        _reject("HEALTH_INVALID")
    return {
        "events_added": 2,
        "workers_pruned": len(removed),
        "workers_remaining_new": len(inserted),
    }


def _runtime_hash(states):
    rows = [
        (name, (value["last_value"], value["is_called"])) for name, value in sorted(states.items())
    ]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def _table_jobs(operations, descriptor):
    chain, result = descriptor["chain"], {}
    for category, table in (("corporate", "action_jobs"), ("valuation", "valuation_jobs")):
        records = _index(operations["tables"][table], "account_id")
        if set(records) != {chain[f"{role}_account_id"] for role in split.ROLES}:
            _reject("JOBS_INVALID")
        result[category] = {role: records[chain[f"{role}_account_id"]] for role in split.ROLES}
    pairs = _index(operations["tables"]["comparison_jobs"], "pair_id")
    if set(pairs) != {chain["pair_id"]}:
        _reject("JOBS_INVALID")
    result["comparison"] = pairs[chain["pair_id"]]
    return {
        key: {
            role: {
                name: replay.encode(_utc(value))
                if name in {"last_checked_at", "next_check_at"}
                else value
                for name, value in row.items()
            }
            for role, row in item.items()
        }
        if key != "comparison"
        else {
            name: replay.encode(_utc(value))
            if name in {"last_checked_at", "next_check_at"}
            else value
            for name, value in item.items()
        }
        for key, item in result.items()
    }


def _catalog(before, after):
    if (
        type(before) is not dict
        or type(after) is not dict
        or set(before) != {"logical", "protection_and_sequences"}
        or set(before) != set(after)
    ):
        _reject("CATALOG_INVALID")
    for value in (before, after):
        protection = value["protection_and_sequences"]
        if (
            protection["schema_revision"] != "0048_stock_share_evidence"
            or protection["table_count"] != 72
            or protection["triggers"]["count"] != 112
            or protection["sequences"]["count"] != 13
            or len(value["logical"].keys() - {"schema"}) != 72
        ):
            _reject("CATALOG_INVALID")
    if before["protection_and_sequences"] != after["protection_and_sequences"] or set(
        before["logical"]
    ) != set(after["logical"]):
        _reject("STRUCTURE_CHANGED")
    old_schema, new_schema = before["logical"]["schema"], after["logical"]["schema"]
    if (
        set(old_schema) != set(new_schema)
        or set(old_schema["components"])
        != {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
        or set(new_schema["components"]) != set(old_schema["components"])
        or old_schema["trigger_count"] != 112
        or new_schema["trigger_count"] != 112
        or any(
            old_schema["components"][key] != new_schema["components"][key]
            for key in old_schema["components"]
            if key != "sequences"
        )
    ):
        _reject("STRUCTURE_CHANGED")
    for table in before["logical"].keys() - {"schema"} - set(TABLES):
        if before["logical"][table] != after["logical"][table]:
            _reject("STABLE_TABLE_CHANGED")
    for table in (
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
        if before["logical"].get(table) != _rows_hash([]):
            _reject("STABLE_TABLE_CHANGED")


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
        target = _target_identity(target_identity, descriptor["database"])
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
        additions = _receipts(
            before["tables"]["simulation_action_evidence"],
            after["tables"]["simulation_action_evidence"],
            descriptor,
            started=started,
            stopped=stopped,
            target=target,
        )
        for role in split.ROLES:
            expected = next(
                row["input_hash"]
                for row in additions
                if row["account_id"] == descriptor["chain"][f"{role}_account_id"]
            )
            if current["corporate"][role]["last_input_hash"] != expected:
                _reject("ACTION_RECEIPT_INVALID")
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
            "new_action_receipts": len(additions),
            "stable_tables": len(set(baseline_catalog["logical"]) - {"schema"} - set(TABLES)),
            "queue": queue,
            "journal": journal_result,
        }
    except journal.JournalRejected as error:
        raise ReportRestoreChecksRejected(error.code) from None
    except ReportRestoreChecksRejected:
        raise
    except Exception:
        _reject("AFTER_RUN_INVALID")
