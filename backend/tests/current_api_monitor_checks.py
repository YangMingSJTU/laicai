"""Read-only samples and closed pure proofs for a naturally delivered TEST edge."""

import hashlib
import json
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace

import current_api_monitor_fixture as fixture
from sqlalchemy import DateTime, Integer, String, text
from sqlalchemy.orm import Session

from laicai.execution import replay
from laicai.platform import incident_collection, incident_contract, incident_store, scans
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus
from laicai.platform.incident_schemas import (
    Finding,
    IncidentBinding,
    IncidentPage,
    IncidentSnapshot,
    MonitorEvidence,
)
from laicai.platform.incident_timeline_schemas import TimelinePage
from laicai.platform.models import ResearchRun
from laicai.platform.research_jobs import WindowSpec
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import PlatformTaskSourceEvent
from laicai.platform.task_transition_contract import TaskTransitionSnapshot, source_fingerprint

CONTRACT = "current-api-monitor-checks/v1"
MODELS = {
    model.__tablename__: model
    for model in (
        ResearchRun,
        PlatformTaskSourceEvent,
        PlatformTaskSourceDelivery,
        PlatformIncident,
        PlatformIncidentEvent,
    )
}
STABLE_EVIDENCE = ("platform_metadata", "platform_task_source_capture")
SEQUENCES = {
    "platform_task_source_events_id_seq": "platform_task_source_events",
    "platform_incident_events_sequence_seq": "platform_incident_events",
}
MAX_ROWS, MAX_ROW_BYTES, MAX_TOTAL_BYTES = 1024, 256 * 1024, 4 * 1024 * 1024
# Fixed Windows/Python 3.12 clock quantization, not caller-configurable grace.
# GetTickCount64 resolves at 15.625 ms; the asyncio timer and UTC observation
# are different clock reads. Allow at most two ticks, never a shorter schedule.
CYCLE_QUANTIZATION_MICROSECONDS = 31_250
CYCLE_LOWER_BOUND = timedelta(seconds=60, microseconds=-CYCLE_QUANTIZATION_MICROSECONDS)
ERROR_CODES = frozenset(
    "CURRENT_API_MONITOR_" + name
    for name in (
        "EVIDENCE_INVALID",
        "FIRST_CYCLE_INVALID",
        "DELIVERY_NOT_PROVEN",
        "CLOCK_INVALID",
        "HTTP_INVALID",
        "INCIDENT_INVALID",
        "STABLE_CHANGED",
        "SCHEMA_CHANGED",
        "SEQUENCE_INVALID",
        "PREFIX_CHANGED",
        "SOURCE_INVALID",
        "SHUTDOWN_INVALID",
        "READ_ONLY_REQUIRED",
    )
)


class ChecksRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_API_MONITOR_EVIDENCE_INVALID"
        )
        super().__init__(self.code)


def reject(name):
    raise ChecksRejected("CURRENT_API_MONITOR_" + name)


def clock(value):
    return fixture.clock(value)


def same(left, right):
    return replay.digest(left) == replay.digest(right)


def _pairs(values):
    result = {}
    for key, value in values:
        if key in result:
            reject("EVIDENCE_INVALID")
        result[key] = value
    return result


def _constant(_):
    reject("EVIDENCE_INVALID")


def decode(raw):
    if type(raw) is not str or len(raw.encode()) > MAX_ROW_BYTES:
        reject("EVIDENCE_INVALID")
    value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
    if type(value) is not dict:
        reject("EVIDENCE_INVALID")
    return value


def rows_hash(rows):
    digest = hashlib.sha256()
    for row in rows:
        raw = row.encode("utf-8")
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
    return {"count": len(rows), "sha256": digest.hexdigest()}


@contextmanager
def read_session(engine):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            with Session(connection, autoflush=False) as session:
                yield session


def operational_snapshot(session):
    """Same RR/read-only/UTC raw rows; caller freezes sequences only after stop."""
    try:
        if tuple(
            session.execute(
                text(
                    "SELECT current_setting('transaction_read_only'),"
                    "current_setting('transaction_isolation')"
                )
            ).one()
        ) != ("on", "repeatable read"):
            reject("READ_ONLY_REQUIRED")
        tables, stable, budget = {}, {}, 0
        with session.no_autoflush:
            session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            for table in (*MODELS, *STABLE_EVIDENCE):
                rows = session.scalars(
                    text(
                        f"SELECT CASE WHEN octet_length(to_jsonb(t)::text)<={MAX_ROW_BYTES} "
                        f'THEN to_jsonb(t)::text ELSE NULL END FROM public."{table}" t '
                        f"ORDER BY to_jsonb(t)::text LIMIT {MAX_ROWS + 1}"
                    )
                ).all()
                if len(rows) > MAX_ROWS:
                    reject("EVIDENCE_INVALID")
                for raw in rows:
                    decode(raw)
                    budget += len(raw.encode())
                    if budget > MAX_TOTAL_BYTES:
                        reject("EVIDENCE_INVALID")
                (tables if table in MODELS else stable)[table] = rows
            names = session.scalars(
                text(
                    "SELECT sequencename FROM pg_sequences WHERE schemaname='public' "
                    "ORDER BY sequencename"
                )
            ).all()
            if len(names) != 13 or len(set(names)) != 13:
                reject("SEQUENCE_INVALID")
            states = {}
            import re

            for name in names:
                if type(name) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,62}", name) is None:
                    reject("SEQUENCE_INVALID")
                number, called = session.execute(
                    text(f'SELECT last_value,is_called FROM public."{name}"')
                ).one()
                states[name] = {"last_value": number, "is_called": called}
        return {
            "contract": CONTRACT,
            "tables": tables,
            "stable_evidence": stable,
            "sequence_runtime": states,
        }
    except ChecksRejected:
        raise
    except Exception:
        reject("EVIDENCE_INVALID")


def typed(raw, model):
    fields = {column.name: column for column in model.__table__.columns}
    if set(raw) != set(fields):
        reject("EVIDENCE_INVALID")
    result = {}
    for key, value in raw.items():
        column = fields[key]
        if value is None:
            if not column.nullable:
                reject("EVIDENCE_INVALID")
        elif isinstance(column.type, DateTime):
            value = clock(value)
        elif isinstance(column.type, Integer):
            if type(value) is not int or not 0 <= value <= 9007199254740991:
                reject("EVIDENCE_INVALID")
        elif isinstance(column.type, String) and type(value) is not str:
            reject("EVIDENCE_INVALID")
        result[key] = value
    return result


def _indexed(raws, model, key="id"):
    if type(raws) is not list or len(raws) > MAX_ROWS or raws != sorted(raws):
        reject("EVIDENCE_INVALID")
    result = {}
    for raw in raws:
        row = typed(decode(raw), model)
        if row[key] in result:
            reject("EVIDENCE_INVALID")
        result[row[key]] = (raw, row)
    return result


def _operations(value):
    if (
        type(value) is not dict
        or set(value) != {"contract", "tables", "stable_evidence", "sequence_runtime"}
        or value["contract"] != CONTRACT
        or type(value["tables"]) is not dict
        or set(value["tables"]) != set(MODELS)
        or type(value["stable_evidence"]) is not dict
        or set(value["stable_evidence"]) != set(STABLE_EVIDENCE)
    ):
        reject("EVIDENCE_INVALID")
    budget = 0
    for raws in (*value["tables"].values(), *value["stable_evidence"].values()):
        if type(raws) is not list or len(raws) > MAX_ROWS or raws != sorted(raws):
            reject("EVIDENCE_INVALID")
        for raw in raws:
            decode(raw)
            budget += len(raw.encode())
            if budget > MAX_TOTAL_BYTES:
                reject("EVIDENCE_INVALID")


def first_cycle(body, *, api_started_at):
    try:
        result = IncidentMonitorStatus.model_validate(body)
        if not (
            result.scope == "fixture"
            and result.enabled is True
            and result.state in {"recorded", "source_unavailable", "delivery_pending"}
            and result.attempt is not None
            and result.last_commit is not None
            and result.attempt.cycle == result.last_commit.cycle == 1
            and clock(api_started_at) <= result.process_started_at <= result.attempt.queued_at
            and result.attempt.finished_at == result.last_commit.confirmed_at
            and result.last_commit.delivery_outcome == "no_pending"
        ):
            reject("FIRST_CYCLE_INVALID")
        return result.model_dump(mode="json")
    except ChecksRejected:
        raise
    except Exception:
        reject("FIRST_CYCLE_INVALID")


def delivery(first, current, creation, rows, history, timeline, *, observed_at):
    """Require the exact new source's receipt/event inside this confirmed cycle."""
    try:
        first, current = (
            IncidentMonitorStatus.model_validate(first),
            IncidentMonitorStatus.model_validate(current),
        )
        if (
            type(creation) is not dict
            or set(creation)
            != {
                "contract",
                "run_id",
                "run",
                "source",
                "first_confirmed_at",
                "create_started_at",
                "precommit_at",
                "commit_confirmed_at",
            }
            or creation["contract"] != fixture.CREATION_CONTRACT
        ):
            reject("SOURCE_INVALID")
        source = validate_source_event(creation["source"])
        started, confirmed = (
            clock(creation["create_started_at"]),
            clock(creation["commit_confirmed_at"]),
        )
        at = clock(observed_at)
        if (
            first.last_commit is None
            or first.attempt is None
            or current.last_commit is None
            or current.attempt is None
            or current.enabled is not True
            or current.scope != "fixture"
            or current.observer_context != first.observer_context
            or current.process_started_at != first.process_started_at
            or current.state not in {"recorded", "source_unavailable", "delivery_pending"}
            or current.attempt.cycle != current.last_commit.cycle
            or current.attempt.cycle <= 1
            or current.attempt.finished_at != current.last_commit.confirmed_at
            or current.attempt.queued_at < first.attempt.finished_at + CYCLE_LOWER_BOUND
            or not first.checked_at
            <= clock(creation["first_confirmed_at"])
            < started
            <= source.captured_at
            <= clock(creation["precommit_at"])
            <= confirmed
            or not confirmed
            < current.attempt.started_at
            <= current.last_commit.confirmed_at
            <= current.checked_at
            <= at
            or at - confirmed > timedelta(seconds=300)
        ):
            reject("DELIVERY_NOT_PROVEN")
        receipt = typed(rows["receipt"], PlatformTaskSourceDelivery)
        event = typed(rows["event"], PlatformIncidentEvent)
        binding = typed(rows["incident"], PlatformIncident)
        if (
            receipt["contract"] != "platform-task-delivery/v1"
            or receipt["source_event_id"] != source.id
            or receipt["source_fingerprint"] != source_fingerprint(source)
            or receipt["outcome"] != "observed"
            or receipt["event_id"] != event["id"]
            or receipt["incident_id"] != binding["id"]
            or event["incident_id"] != binding["id"]
            or event["event_type"] != "observed"
            or event["state"] != "open"
            or not current.attempt.started_at
            <= event["detected_at"]
            <= event["recorded_at"]
            <= receipt["recorded_at"]
            <= current.attempt.finished_at
            or event["detected_at"] <= confirmed
        ):
            reject("DELIVERY_NOT_PROVEN")
        expected = incident_store._validate_stream(
            SimpleNamespace(**binding), [SimpleNamespace(**event)], checked_at=at
        )
        snapshot = TaskTransitionSnapshot.model_validate(event["snapshot"])
        evidence = snapshot.task_transition
        if (
            evidence.source != source
            or evidence.source_fingerprint != source_fingerprint(source)
            or (
                evidence.assessment != "fault"
                or evidence.fault.source_event_id != source.id
                or evidence.fault.reason_code != "SOURCE_NOT_VERIFIED"
                or evidence.historical is not False
            )
        ):
            reject("SOURCE_INVALID")
        page, detail = IncidentPage.model_validate(history), TimelinePage.model_validate(timeline)
        matches = [item for item in page.items if item.incident_id == binding["id"]]
        if (
            page.scope != "fixture"
            or len(matches) != 1
            or matches[0] != expected
            or page.next_cursor is not None
            or len(page.items) > 20
            or detail.scope != "fixture"
            or detail.incident_id != binding["id"]
            or detail.watermark != page.watermark
            or detail.head_event_id != event["id"]
            or detail.total_events != 1
            or len(detail.items) != 1
            or detail.items[0].record != expected
            or detail.items[0].sequence != event["sequence"]
            or detail.next_cursor is not None
            or not confirmed <= page.checked_at <= detail.checked_at <= at
        ):
            reject("HTTP_INVALID")
        return {
            "contract": CONTRACT,
            "source_event_id": source.id,
            "source_fingerprint": source_fingerprint(source),
            "incident": expected.model_dump(mode="json"),
            "cycle": current.attempt.cycle,
            "confirmed_at": replay.encode(current.last_commit.confirmed_at),
            "http_observed_at": replay.encode(at),
            "history_watermark": page.watermark,
        }
    except ChecksRejected:
        raise
    except Exception:
        reject("DELIVERY_NOT_PROVEN")


def _sampler_findings(metadata, at):
    result = {}
    values = {decode(raw)["key"]: decode(raw)["value"] for raw in metadata}
    for scope in ("real", "fixture"):
        status = scans.project_scans(
            values,
            scope=scope,
            checked_at=at,
            market_enabled=False,
            distributions_enabled=False,
            profiles_enabled=False,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=False,
            stock_daily_enabled=False,
            fixture_database=True,
        )
        for finding in incident_collection.source_findings(
            [],
            status,
            scope=scope,
            record_fingerprints=incident_collection.scan_record_fingerprints(values),
        ):
            if finding.state == "open":
                result[incident_contract.binding_id(finding.binding)] = finding
        binding = IncidentBinding(
            source_scope=scope,
            source_type="monitor",
            source_key="source_snapshot",
            source_id=incident_contract.source_id("monitor", "source_snapshot"),
            instrument_id=None,
        )
        finding = Finding(
            binding=binding,
            state="unverified",
            source_occurred_at=None,
            snapshot=IncidentSnapshot(
                task=None,
                scan=None,
                monitor=MonitorEvidence(reason_code="INCIDENT_SOURCE_UNAVAILABLE"),
            ),
        )
        result[incident_contract.binding_id(binding)] = finding
    return result


def after_run(
    before_catalog,
    after_catalog,
    *,
    before,
    after,
    first_operations,
    creation,
    proof,
    target_rows,
    http_history,
    http_timeline,
    first_monitor,
    final_monitor,
    shutdown,
    started_at,
    stopped_at,
    last_http_at,
):
    """Only one normal run/source/receipt plus explicitly shaped sampler history."""
    try:
        started, stopped = clock(started_at), clock(stopped_at)
        if not started < stopped or stopped - started > timedelta(seconds=340):
            reject("CLOCK_INVALID")
        repeated = delivery(
            first_monitor,
            final_monitor,
            creation,
            target_rows,
            http_history,
            http_timeline,
            observed_at=proof["http_observed_at"],
        )
        if not same(repeated, proof):
            reject("DELIVERY_NOT_PROVEN")
        for value in (before_catalog, after_catalog):
            guard = value["protection_and_sequences"]
            if len(value["logical"].keys() - {"schema"}) != 72 or (
                guard["schema_revision"],
                guard["table_count"],
                guard["triggers"]["count"],
                guard["sequences"]["count"],
            ) != (fixture.HEAD, 72, 112, 13):
                reject("SCHEMA_CHANGED")
        if before_catalog["protection_and_sequences"] != after_catalog[
            "protection_and_sequences"
        ] or set(before_catalog["logical"]) != set(after_catalog["logical"]):
            reject("SCHEMA_CHANGED")
        old_schema, new_schema = (
            before_catalog["logical"]["schema"],
            after_catalog["logical"]["schema"],
        )
        components = {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
        if any(
            set(value) != {"sha256", "trigger_count", "components"}
            or value["trigger_count"] != 112
            or set(value["components"]) != components
            for value in (old_schema, new_schema)
        ):
            reject("SCHEMA_CHANGED")
        if any(
            old_schema["components"][key] != new_schema["components"][key]
            for key in old_schema["components"]
            if key != "sequences"
        ):
            reject("SCHEMA_CHANGED")
        for table in before_catalog["logical"].keys() - {"schema"} - set(MODELS):
            if before_catalog["logical"][table] != after_catalog["logical"][table]:
                reject("STABLE_CHANGED")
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
        ):
            if before_catalog["logical"].get(table) != rows_hash([]):
                reject("STABLE_CHANGED")
        for value in (before, first_operations, after):
            _operations(value)
        if first_operations["stable_evidence"] != before["stable_evidence"]:
            reject("STABLE_CHANGED")
        for value, fingerprint in ((before, before_catalog), (after, after_catalog)):
            for table, raws in (*value["tables"].items(), *value["stable_evidence"].items()):
                if fingerprint["logical"][table] != rows_hash(raws):
                    reject("EVIDENCE_INVALID")
        parsed = {}
        for table, model in MODELS.items():
            key = "source_event_id" if table == "platform_task_source_deliveries" else "id"
            old = _indexed(before["tables"][table], model, key)
            early = _indexed(first_operations["tables"][table], model, key)
            new = _indexed(after["tables"][table], model, key)
            if any(
                identifier not in new or raw != new[identifier][0]
                for previous in (old, early)
                for identifier, (raw, _) in previous.items()
            ):
                reject("PREFIX_CHANGED")
            parsed[table] = {identifier: value for identifier, (_, value) in new.items()}
        if any(before["tables"][name] for name in MODELS) or any(
            first_operations["tables"][name]
            for name in (
                "research_runs",
                "platform_task_source_events",
                "platform_task_source_deliveries",
            )
        ):
            reject("SOURCE_INVALID")
        source = validate_source_event(creation["source"])
        if (
            len(parsed["research_runs"]) != 1
            or len(parsed["platform_task_source_events"]) != 1
            or len(parsed["platform_task_source_deliveries"]) != 1
        ):
            reject("SOURCE_INVALID")
        run = parsed["research_runs"][source.run_id]
        spec = WindowSpec.model_validate(run["request"])
        if (
            not same(run, creation["run"])
            or run["status"] != "blocked"
            or run["reason_code"] != "PROVIDER_NOT_REGISTERED"
            or run["attempt"] != 0
            or run["attempt_token"] is not None
            or run["id"] != creation["run_id"]
            or run["idempotency_key"] != spec.identity()
            or spec.kind != "backfill"
            or spec.data_mode != "fixture"
            or any(
                run[key] != getattr(spec, key)
                for key in (
                    "instrument_id",
                    "source_id",
                    "kind",
                    "data_mode",
                    "window_start",
                    "window_end",
                )
            )
            or run["decision_date"] != spec.decision_date.isoformat()
            or run["created_at"] != clock(creation["create_started_at"])
            or run["updated_at"] != run["created_at"]
            or run["next_attempt_at"] != spec.window_start
            or run["lease_until"] is not None
            or run["observation_id"] is not None
            or run["snapshot_id"] is not None
        ):
            reject("SOURCE_INVALID")
        projected = {key: run[key] for key in type(source.after).model_fields if key in run}
        projected.update(
            reason_code="SOURCE_NOT_VERIFIED",
            job_type="market_research",
            release_id=None,
            instance_revision=None,
        )
        if (
            source.source_relation != "research_runs"
            or source.operation != "insert"
            or source.before is not None
            or source.context is not None
            or type(source.after).model_validate(projected) != source.after
        ):
            reject("SOURCE_INVALID")
        actual_source = validate_source_event(parsed["platform_task_source_events"][source.id])
        for field, table, key in (
            ("receipt", "platform_task_source_deliveries", source.id),
            ("incident", "platform_incidents", target_rows["incident"]["id"]),
            ("event", "platform_incident_events", target_rows["event"]["id"]),
        ):
            if not same(parsed[table][key], typed(target_rows[field], MODELS[table])):
                reject("SOURCE_INVALID")
        marker_rows = before["stable_evidence"]["platform_task_source_capture"]
        if len(marker_rows) != 1:
            reject("SOURCE_INVALID")
        marker = decode(marker_rows[0])
        if (
            set(marker) != {"singleton", "contract", "started_at"}
            or marker["singleton"] is not True
            or marker["contract"] != "platform-task-source/v1"
            or source.captured_at < clock(marker["started_at"])
        ):
            reject("SOURCE_INVALID")
        if (
            actual_source != source
            or parsed["platform_task_source_deliveries"][source.id]["event_id"]
            != proof["incident"]["event_id"]
        ):
            reject("SOURCE_INVALID")
        allowed = _sampler_findings(before["stable_evidence"]["platform_metadata"], started)
        target_id = proof["incident"]["incident_id"]
        for identifier, binding in parsed["platform_incidents"].items():
            events = sorted(
                (
                    row
                    for row in parsed["platform_incident_events"].values()
                    if row["incident_id"] == identifier
                ),
                key=lambda row: row["sequence"],
            )
            checked_row = incident_store._validate_stream(
                SimpleNamespace(**binding),
                [SimpleNamespace(**row) for row in events],
                checked_at=stopped,
            )
            if identifier == target_id:
                if len(events) != 1 or not same(
                    checked_row.model_dump(mode="json"), proof["incident"]
                ):
                    reject("INCIDENT_INVALID")
            elif identifier not in allowed:
                reject("INCIDENT_INVALID")
            else:
                expected = allowed[identifier]
                for event in events:
                    if (
                        event["event_type"] not in {"observed", "not_reported"}
                        or event["snapshot"] != expected.snapshot.model_dump(mode="json")
                        or event["source_occurred_at"] != expected.source_occurred_at
                        or not started <= event["detected_at"] <= event["recorded_at"] <= stopped
                    ):
                        reject("INCIDENT_INVALID")
                    if (
                        event["event_type"] == "observed"
                        and event["state"] != expected.state
                        or event["event_type"] == "not_reported"
                        and expected.binding.source_type != "monitor"
                    ):
                        reject("INCIDENT_INVALID")
        if any(
            row["incident_id"] not in parsed["platform_incidents"]
            for row in parsed["platform_incident_events"].values()
        ):
            reject("INCIDENT_INVALID")
        if (
            before["sequence_runtime"].keys() != after["sequence_runtime"].keys()
            or len(before["sequence_runtime"]) != 13
        ):
            reject("SEQUENCE_INVALID")
        for name, old in before["sequence_runtime"].items():
            new = after["sequence_runtime"][name]
            for state in (old, new):
                if (
                    type(state) is not dict
                    or set(state) != {"last_value", "is_called"}
                    or type(state["last_value"]) is not int
                    or not 1 <= state["last_value"] <= 9007199254740991
                    or type(state["is_called"]) is not bool
                ):
                    reject("SEQUENCE_INVALID")
            if name in SEQUENCES:
                key = SEQUENCES[name]
                identifiers = sorted(
                    row["sequence"] if key == "platform_incident_events" else row["id"]
                    for row in parsed[key].values()
                )
                first = old["last_value"] + int(old["is_called"])
                if identifiers != list(range(first, first + len(identifiers))) or new != {
                    "last_value": first + len(identifiers) - 1,
                    "is_called": True,
                }:
                    reject("SEQUENCE_INVALID")
            elif new != old:
                reject("SEQUENCE_INVALID")
        for sample, fingerprint in ((before, before_catalog), (after, after_catalog)):
            values = [
                (name, (state["last_value"], state["is_called"]))
                for name, state in sorted(sample["sequence_runtime"].items())
            ]
            if fingerprint["logical"]["schema"]["components"]["sequences"] != hashlib.sha256(
                json.dumps(values).encode()
            ).hexdigest() or {
                row["name"] for row in fingerprint["protection_and_sequences"]["sequences"]["items"]
            } != set(sample["sequence_runtime"]):
                reject("SEQUENCE_INVALID")
        final = IncidentMonitorStatus.model_validate(final_monitor)
        initial = IncidentMonitorStatus.model_validate(first_monitor)
        first_cycle(first_monitor, api_started_at=started)
        halted = IncidentMonitorStatus.model_validate(shutdown["monitor"])
        if (
            not started
            <= initial.checked_at
            <= clock(creation["first_confirmed_at"])
            < clock(creation["create_started_at"])
        ):
            reject("CLOCK_INVALID")
        receipt = parsed["platform_task_source_deliveries"][source.id]
        event = parsed["platform_incident_events"][receipt["event_id"]]
        if (
            type(proof) is not dict
            or set(proof)
            != {
                "contract",
                "source_event_id",
                "source_fingerprint",
                "incident",
                "cycle",
                "confirmed_at",
                "http_observed_at",
                "history_watermark",
            }
            or proof["contract"] != CONTRACT
            or type(proof["cycle"]) is not int
            or final.last_commit is None
            or final.attempt is None
            or proof["cycle"] != final.last_commit.cycle
            or proof["source_event_id"] != source.id
            or proof["source_fingerprint"] != source_fingerprint(source)
            or proof["confirmed_at"] != replay.encode(final.last_commit.confirmed_at)
            or final.observer_context != initial.observer_context
            or final.process_started_at != initial.process_started_at
            or final.attempt.finished_at != final.last_commit.confirmed_at
            or final.attempt.queued_at < initial.attempt.finished_at + CYCLE_LOWER_BOUND
            or not clock(creation["commit_confirmed_at"])
            < final.attempt.started_at
            <= event["detected_at"]
            <= event["recorded_at"]
            <= receipt["recorded_at"]
            <= final.attempt.finished_at
            <= final.checked_at
            <= clock(proof["http_observed_at"])
            <= clock(last_http_at)
            <= clock(shutdown["stop_requested_at"])
            or receipt["contract"] != "platform-task-delivery/v1"
            or receipt["outcome"] != "observed"
            or receipt["source_fingerprint"] != source_fingerprint(source)
        ):
            reject("DELIVERY_NOT_PROVEN")
        if (
            halted.state != "stopped"
            or halted.observer_context != initial.observer_context
            or halted.process_started_at != initial.process_started_at
            or halted.last_commit is None
            or halted.last_commit.cycle < final.last_commit.cycle
            or clock(shutdown["stop_requested_at"]) < clock(last_http_at)
            or not clock(shutdown["serve_returned_at"]) <= halted.checked_at <= stopped
        ):
            reject("SHUTDOWN_INVALID")
        return {
            "contract": CONTRACT,
            "stable_tables": len(set(before_catalog["logical"]) - {"schema"} - set(MODELS)),
            "new_research_runs": 1,
            "new_sources": 1,
            "new_deliveries": 1,
            "incidents": len(parsed["platform_incidents"]),
            "events": len(parsed["platform_incident_events"]),
            "delivery_cycle": proof["cycle"],
            "cycle_interval_microseconds": (final.attempt.queued_at - initial.attempt.finished_at)
            // timedelta(microseconds=1),
            "cycle_quantization_budget_microseconds": CYCLE_QUANTIZATION_MICROSECONDS,
            "get_only_requests": True,
            "graceful_shutdown_confirmed": True,
        }
    except ChecksRejected:
        raise
    except Exception:
        reject("EVIDENCE_INVALID")
