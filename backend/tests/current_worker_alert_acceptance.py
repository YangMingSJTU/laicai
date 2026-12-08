"""Opted-in, finite current Worker -> normal API -> already-open page acceptance.

No resources on import. Every run owns a fresh TEST database. The API's original
monitor and the Worker's original scan/retry intervals remain unchanged.
"""

import hashlib
import http.client
import json
import os
import re
import time
import traceback
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_api_monitor_checks as monitor_checks
import current_api_monitor_process as api_process
import current_worker_alert_checks as checks
import current_worker_partial_backup_acceptance as shared
import current_worker_partial_checks as partial
import current_worker_partial_fixture as fixture
import current_worker_partial_process as native
import current_worker_restore_checks as catalog
from current_worker_process_support import external_sources_disabled
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from laicai.execution import account_exports, account_views, comparison_exports, replay
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.models import (
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
    SimulationOpenEvidence,
)
from laicai.platform.config import Settings
from laicai.platform.confirmation_source_contract import (
    validate_confirmation_source_event,
)
from laicai.platform.confirmation_source_results import prove_confirmation_result
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus
from laicai.platform.incident_schemas import IncidentPage
from laicai.platform.incident_timeline_schemas import TimelinePage
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import PlatformTaskSourceEvent

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "worker-alert-recovery-acceptance/v1"
FLAG = "LAICAI_WORKER_ALERT_RECOVERY_ACCEPTANCE"
ADMIN = "LAICAI_WORKER_ALERT_TEST_ADMIN_URL"
UNKNOWN = "WORKER_ALERT_OUTCOME_UNCONFIRMED"
HEAD = "0048_stock_share_evidence"
save = shared.save
read_session = shared.read_session
MUTABLE_TABLES = frozenset(
    {
        "simulation_accounts",
        "simulation_facts",
        "simulation_commands",
        "confirmation_runs",
        "confirmation_attempts",
        "simulation_action_evidence",
        "action_jobs",
        "valuation_jobs",
        "account_valuations",
        "comparison_jobs",
        "account_comparisons",
        "decision_windows",
        "procrastinate_jobs",
        "procrastinate_events",
        "procrastinate_workers",
        "platform_metadata",
        "platform_task_source_events",
        "platform_task_source_deliveries",
        "platform_incidents",
        "platform_incident_events",
    }
)


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def require(value):
    if not value:
        raise OutcomeUnconfirmed() from None


def now():
    return datetime.now(UTC)


def settings():
    require(
        os.environ.get(FLAG) == "1"
        and os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") == "1"
        and os.environ.get("LAICAI_WORKER_ALERT_LIVE_E2E") == "1"
        and os.environ.get("LAICAI_CURRENT_API_MONITOR_ACCEPTANCE") == "1"
        and not any(key.upper().startswith("PG") for key in os.environ)
    )
    try:
        value = os.environ[ADMIN]
        url = make_url(value)
        require(
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_worker_alert_admin")
            and url.password
            and not url.query
        )
        return Settings(
            database_url=SecretStr(value),
            static_dir=None,
            **dict.fromkeys(api_process.SETTING_GATES, False),
        )
    except BaseException:
        raise OutcomeUnconfirmed() from None


def stage(output, receipt, name):
    require(type(name) is str and re.fullmatch(r"[a-z_]{1,48}", name) is not None)
    value = {"stage": name, "at": now().isoformat()}
    receipt["stage"] = name
    receipt["stages"].append(value)
    save(output / f"stage-{len(receipt['stages']):03}.json", value)


def fault_spec(engine, descriptor):
    chain = descriptor["chain"]
    with read_session(engine) as session:
        run = session.scalars(
            select(SimulationConfirmationRun).where(
                SimulationConfirmationRun.account_id == chain["strategy_account_id"]
            )
        ).one()
        evidence = session.get(SimulationOpenEvidence, chain["evidence_id"])
        require(run.status == "waiting" and run.attempt == 0 and evidence is not None)
        return {
            "run_id": run.id,
            "account_id": run.account_id,
            "order_id": run.order_id,
            "submit_fact_id": run.submit_fact_id,
            "evidence_id": evidence.id,
            "input_hash": evidence.input_hash,
            "instrument_id": evidence.instrument_id,
            "opens_at": replay.encode(evidence.opens_at),
            "due_at": replay.encode(run.due_at),
        }


def api_manifest(engine, source, output):
    from current_api_monitor_child import GUARDS_SQL, static_catalog

    with read_session(engine) as session:
        guards = session.execute(text(GUARDS_SQL)).all()
    require(len(guards) == 112)
    identity = {
        **{key: source[key] for key in ("database", "oid", "owner", "marker")},
        "schema_revision": HEAD,
        "table_count": 72,
        "trigger_count": 112,
        "trigger_hash": replay.digest([list(item) for item in guards]),
    }
    value = {
        "contract": api_process.CONTRACT,
        "identity": identity,
        "api_id": str(uuid4()),
        "stop_nonce": uuid4().hex + uuid4().hex,
        "startup_catalog": catalog.snapshot(engine),
        "static_catalog": static_catalog(),
        "created_at": now().isoformat(),
    }
    path = output / "api-manifest.json"
    save(path, value)
    api_process.load_manifest(path, database=source["database"])
    return path, value


def http_get(output, name, path):
    """Actual body bytes; never substitute a planned DTO/hash for a failed read."""
    require(re.fullmatch(r"[a-z][a-z0-9-]{0,60}", name or "") is not None)
    allowed = {
        "/__acceptance/current-api-monitor",
        "/api/v1/system/incident-monitor?scope=fixture",
        "/api/v1/system/incidents?scope=fixture&status=all&limit=20",
        "/api/v1/system/alerts?scope=fixture&status=all&limit=20",
    }
    require(
        path in allowed
        or re.fullmatch(
            r"/api/v1/system/incidents/[0-9a-f]{64}/events\?scope=fixture&head_event_id="
            r"[0-9a-f]{64}&watermark=[1-9][0-9]{0,15}&limit=20",
            path or "",
        )
        is not None
    )
    started = now()
    connection = http.client.HTTPConnection("127.0.0.1", 8044, timeout=2)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(512 * 1024 + 1)
        require(len(raw) <= 512 * 1024)
        proof = {
            "path": path,
            "started_at": started.isoformat(),
            "received_at": now().isoformat(),
            "status": response.status,
            "cache_control": response.getheader("cache-control"),
            "body_collected": True,
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "body_file": name + ".body",
        }
        with (output / proof["body_file"]).open("xb") as stream:
            require(stream.write(raw) == len(raw))
        save(output / (name + ".http.json"), proof)
        require(response.status == 200 and proof["cache_control"] == "no-store")
        return api_process.strict_json(raw)
    finally:
        connection.close()


def _target(row, run_id):
    transition = row.get("snapshot", {}).get("confirmation_transition")
    return (
        transition if transition and transition["source_projection"]["run_id"] == run_id else None
    )


def target_rows(engine, spec):
    with read_session(engine) as session:
        sources = session.scalars(
            select(PlatformTaskSourceEvent)
            .where(PlatformTaskSourceEvent.run_id == spec["run_id"])
            .order_by(PlatformTaskSourceEvent.id)
            .limit(65)
        ).all()
        require(len(sources) <= 64)
        ids = [item.id for item in sources]
        deliveries = session.scalars(
            select(PlatformTaskSourceDelivery)
            .where(PlatformTaskSourceDelivery.source_event_id.in_(ids))
            .order_by(PlatformTaskSourceDelivery.source_event_id)
        ).all()
        events = [
            session.get(PlatformIncidentEvent, item.event_id)
            for item in deliveries
            if item.event_id
        ]
        require(all(item is not None for item in events))
        runs = session.get(SimulationConfirmationRun, spec["run_id"])
        attempts = session.scalars(
            select(SimulationConfirmationAttempt)
            .where(SimulationConfirmationAttempt.run_id == spec["run_id"])
            .order_by(SimulationConfirmationAttempt.number)
        ).all()
        result = {
            "sources": [partial._columns(item) for item in sources],
            "deliveries": [partial._columns(item) for item in deliveries],
            "events": [partial._columns(item) for item in events],
            "run": partial._columns(runs),
            "attempts": [partial._columns(item) for item in attempts],
        }
        recovered = [
            item
            for item in events
            if item.state == "recovered" and _target(partial._columns(item), spec["run_id"])
        ]
        if recovered:
            event = recovered[-1]
            transition = event.snapshot["confirmation_transition"]
            admitted = [
                validate_confirmation_source_event(partial._columns(item))
                for item in sources
                if item.id <= transition["source_projection"]["id"]
            ]
            proof = prove_confirmation_result(
                session, admitted, fault=transition["fault"], checked_at=event.detected_at
            )
            require(
                proof.status == "verified" and proof.model_dump(mode="json") == transition["result"]
            )
            result["verified_result"] = proof.model_dump(mode="json")
            result["incident"] = partial._columns(session.get(PlatformIncident, event.incident_id))
        return result


def _exports(engine, descriptor, state, output, prefix):
    result = {}
    with read_session(engine) as session:
        for role in ("strategy",):
            row, rebuilt, facts, account = partial.common._read_verified(
                session, descriptor["chain"], role
            )
            document = account_exports.document(
                {**account, "name": account_views._name(session, row)}, rebuilt, facts
            )
            for kind in ("json", "csv"):
                result[f"{role}.{kind}"] = account_exports.render(document, kind).content
        report = session.get(SimulationComparisonReport, state["current"]["comparison_report_id"])
        for kind in ("json", "csv"):
            result[f"comparison.{kind}"] = comparison_exports.render(report.payload, kind).content
    for key, raw in result.items():
        expected = (
            state["comparison_export_hashes"][key.split(".")[1]]
            if key.startswith("comparison.")
            else state["financial"][key.split(".")[0]]["export_hashes"][key.split(".")[1]]
        )
        require(hashlib.sha256(raw).hexdigest() == expected)
        with (output / f"{prefix}-{key}").open("xb") as stream:
            require(stream.write(raw) == len(raw))
            stream.flush()
            os.fsync(stream.fileno())
    return {key: hashlib.sha256(raw).hexdigest() for key, raw in result.items()}


@contextmanager
def held_api(lease, path):
    original = None
    try:
        with api_process.owned_api(lease, path, timeout=300) as child:
            try:
                yield child
            except BaseException as error:
                original = error
                raise
    except BaseException as error:
        if original is not None:
            if (
                type(error) is api_process.ApiProcessError
                and error.code == "CURRENT_API_MONITOR_BODY_FAILED"
            ):
                raise original from None
            raise BaseExceptionGroup(
                "Owned API body and cleanup unconfirmed", [original, error]
            ) from None
        raise


@contextmanager
def held_worker(configuration, base_path, *, output, spec, receipt):
    import current_worker_alert_process as process

    try:
        with process.owned_worker(
            configuration, base_path, output_dir=output / "worker", fault=spec, timeout=280
        ) as worker:
            receipt["worker_native_start"] = dict(worker.birth)
            yield worker
    except BaseException as original:
        pending = [original]
        while pending:
            error = pending.pop()
            if isinstance(error, BaseExceptionGroup):
                pending.extend(error.exceptions)
            if type(error) is process.WorkerProcessError:
                failure = {"code": error.code, "retain_required": True}
                confirmed = error.child_exit_confirmed
                failure["child_exit_confirmed"] = confirmed if type(confirmed) is bool else None
                try:
                    _native_identity(error.process_identity)
                    failure["process_identity"] = dict(error.process_identity)
                except (TypeError, ValueError, OutcomeUnconfirmed):
                    pass
                native_output = error.native_output
                if (
                    type(native_output) is dict
                    and set(native_output) <= {"stdout", "stderr"}
                    and all(
                        type(item) is dict
                        and set(item) == {"bytes", "sha256", "capture_complete"}
                        and type(item["bytes"]) is int
                        and 0 <= item["bytes"] <= 16 * 1024 * 1024
                        and type(item["capture_complete"]) is bool
                        and type(item["sha256"]) is str
                        and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) is not None
                        for item in native_output.values()
                    )
                ):
                    failure["native_output"] = api_process.strict_json(
                        api_process.json_bytes(native_output)
                    )
                receipt.setdefault("worker_failures", []).append(failure)
        raise


def _stable(before, after):
    require(before["logical"].keys() == after["logical"].keys())
    require(len(before["logical"].keys() - {"schema"}) == 72)
    for table in (
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "stock_share_evidence_snapshots",
        "stock_share_evidence_receipts",
    ):
        require(
            before["logical"].get(table) == {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()}
        )
    stable = set(before["logical"]) - MUTABLE_TABLES - {"schema"}
    require(all(before["logical"][name] == after["logical"][name] for name in stable))
    left, right = before["protection_and_sequences"], after["protection_and_sequences"]
    require(left == right and left["schema_revision"] == HEAD and left["triggers"]["count"] == 112)
    require(left["table_count"] == right["table_count"] == 72)
    require(left["sequences"]["count"] == right["sequences"]["count"] == 13)
    old, new = before["logical"]["schema"], after["logical"]["schema"]
    components = {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    require(
        all(
            set(item["components"]) == components and item["trigger_count"] == 112
            for item in (old, new)
        )
    )
    require(
        all(old["components"][key] == new["components"][key] for key in components - {"sequences"})
    )
    return sorted(stable)


def diagnostic(body, manifest, digest):
    require(
        body
        == {
            "contract": api_process.CONTRACT,
            "api_id": manifest["api_id"],
            "manifest_sha256": digest,
            "database": manifest["identity"]["database"],
            "oid": manifest["identity"]["oid"],
            "startup_catalog_sha256": api_process.digest_bytes(
                api_process.json_bytes(manifest["startup_catalog"])
            ),
            "static_catalog_sha256": api_process.digest_bytes(
                api_process.json_bytes(manifest["static_catalog"])
            ),
        }
    )


def first_monitor(body, *, started_at):
    status = IncidentMonitorStatus.model_validate(body)
    if status.attempt is None or status.last_commit is None:
        return None
    require(
        status.scope == "fixture"
        and status.enabled is True
        and status.state in {"recorded", "source_unavailable", "delivery_pending"}
        and status.attempt.cycle == status.last_commit.cycle == 1
        and checks.clock(started_at)
        <= status.process_started_at
        <= status.attempt.queued_at
        <= status.attempt.started_at
        <= status.attempt.finished_at
        == status.last_commit.confirmed_at
        <= status.checked_at
    )
    return status.model_dump(mode="json")


def operations(engine):
    with read_session(engine) as session:
        return monitor_checks.operational_snapshot(session)


def sequences(ops, fingerprint):
    states = ops["sequence_runtime"]
    require(type(states) is dict and len(states) == 13)
    require(
        set(states)
        == {row["name"] for row in fingerprint["protection_and_sequences"]["sequences"]["items"]}
    )
    require(
        all(
            set(row) == {"last_value", "is_called"}
            and type(row["last_value"]) is int
            and type(row["is_called"]) is bool
            for row in states.values()
        )
    )
    values = [(key, (row["last_value"], row["is_called"])) for key, row in sorted(states.items())]
    require(
        hashlib.sha256(json.dumps(values).encode()).hexdigest()
        == fingerprint["logical"]["schema"]["components"]["sequences"]
    )


def failure_diagnostic(error, current_stage, depth=0):
    """Only local code locations and a closed category, never exception text."""
    category = "other"
    for error_type, label in (
        (OutcomeUnconfirmed, "unconfirmed"),
        (checks.CheckRejected, "financial_evidence"),
        (ValueError, "validation"),
        (OSError, "io"),
        (TypeError, "shape"),
    ):
        if isinstance(error, error_type):
            category = label
            break
    frames = []
    for frame in traceback.extract_tb(error.__traceback__):
        file = Path(frame.filename)
        if file.is_relative_to(ROOT) and file.suffix == ".py":
            frames.append({"file": file.relative_to(ROOT).as_posix(), "line": frame.lineno})
    result = {"stage": current_stage, "category": category, "local_frames": frames[-12:]}
    if isinstance(error, BaseExceptionGroup) and depth < 3:
        result["children"] = [
            failure_diagnostic(item, current_stage, depth + 1) for item in error.exceptions[:4]
        ]
    return result


def http_bindings(output, receipt, public, manifest, digest):
    """Bind public copies back to the original actual HTTP body files."""
    page = IncidentPage.model_validate(document(output, "recovery-incidents.body"))
    rows = [
        row.model_dump(mode="json")
        for row in page.items
        if _target(row.model_dump(mode="json"), public["run_id"])
    ]
    require(rows == [public["incident"]])
    require(document(output, "recovery-timeline.body") == public["timeline"])
    row = public["incident"]
    expected = (
        f"/api/v1/system/incidents/{row['incident_id']}/events?scope=fixture"
        f"&head_event_id={row['event_id']}&watermark={page.watermark}&limit=20"
    )
    require(document(output, "recovery-timeline.http.json")["path"] == expected)
    require(
        document(output, "recovery-incidents.http.json")["path"]
        == "/api/v1/system/incidents?scope=fixture&status=all&limit=20"
    )
    ready_files = sorted(output.glob("ready-*.body"))
    require(bool(ready_files))
    for file in (*ready_files, output / "final-diagnostic.body"):
        diagnostic(document(output, file.name), manifest, digest)
    require(
        first_monitor(receipt["first_monitor"], started_at=receipt["api_started_at"])
        == receipt["first_monitor"]
    )
    require(
        any(
            document(output, file.name) == receipt["first_monitor"]
            for file in output.glob("monitor-*.body")
        )
    )


def latencies(receipt):
    """Signed platform offsets stay distinct from failure-to-DOM elapsed time."""
    source = receipt["source_proof"]
    failed = checks.clock(source["original_failure_finished_at"])
    detected = checks.clock(source["first_platform_detected_at"])
    recovered = checks.clock(source["recovered_at"])
    values, projects = [], set()
    for item in receipt["ui"]["proofs"]:
        path = api_process.local_path(item["path"])
        require(hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"])
        proof = api_process.strict_json(api_process.read_bounded(path, 2 * 1024 * 1024))
        require(
            proof["completed"] is True
            and proof["project"] == item["project"]
            and item["project"] not in projects
        )
        fault_dom, recovery_dom = (
            checks.clock(proof["fault"]["at"]),
            checks.clock(proof["recovery"]["at"]),
        )
        fault_elapsed = (fault_dom - failed).total_seconds()
        require(0 <= fault_elapsed <= 300 and fault_dom < recovery_dom)
        values.append(
            {
                "project": item["project"],
                "original_failure_finished_at": failed.isoformat(),
                "first_platform_detected_at": detected.isoformat(),
                "fault_dom_at": fault_dom.isoformat(),
                "fault_from_failure_seconds": fault_elapsed,
                "fault_from_platform_seconds": (fault_dom - detected).total_seconds(),
                "platform_recovered_at": recovered.isoformat(),
                "recovery_dom_at": recovery_dom.isoformat(),
                "recovery_from_platform_seconds": (recovery_dom - recovered).total_seconds(),
            }
        )
        projects.add(item["project"])
    require(projects == {"desktop", "tablet", "mobile", "engineering-305"})
    return sorted(values, key=lambda item: item["project"])


def recovery_http(output, spec):
    body = http_get(
        output, "recovery-incidents", "/api/v1/system/incidents?scope=fixture&status=all&limit=20"
    )
    page = IncidentPage.model_validate(body)
    rows = [row for row in page.items if _target(row.model_dump(mode="json"), spec["run_id"])]
    require(len(rows) == 1 and rows[0].state == "recovered" and page.next_cursor is None)
    row = rows[0]
    path = (
        f"/api/v1/system/incidents/{row.incident_id}/events?scope=fixture"
        f"&head_event_id={row.event_id}&watermark={page.watermark}&limit=20"
    )
    timeline_body = http_get(output, "recovery-timeline", path)
    timeline = TimelinePage.model_validate(timeline_body)
    require(
        timeline.incident_id == row.incident_id
        and timeline.head_event_id == row.event_id
        and timeline.watermark == page.watermark
        and timeline.next_cursor is None
        and timeline.items[0].record == row
        and any(item.record.state == "open" for item in timeline.items)
    )
    return row.model_dump(mode="json"), timeline.model_dump(mode="json")


def publish_recovery(output, spec, row, timeline):
    """A browser must never see a partly written readiness/control document."""
    temporary, target = output / "service-recovery.tmp", output / "service-recovery.json"
    require(not target.exists() and not temporary.exists())
    raw = api_process.json_bytes(
        {
            "contract": "worker-alert-service-recovery/v1",
            "run_id": spec["run_id"],
            "incident": row,
            "timeline": timeline,
        }
    )
    with temporary.open("xb") as stream:
        require(stream.write(raw) == len(raw))
        stream.flush()
        os.fsync(stream.fileno())
    temporary.rename(target)


def run_pipeline(engine, lease, path, manifest, base_path, descriptor, spec, output, receipt):
    import current_api_monitor_browser as generic_browser
    import current_worker_alert_browser as browser
    import current_worker_alert_evidence as evidence

    api_started, deadline = now(), time.monotonic() + 255
    receipt["api_started_at"] = api_started.isoformat()
    with held_api(lease, path) as api:
        birth = native._birth(api._process)
        require(birth["pid"] == api.pid)
        receipt["api_native_start"] = dict(birth)
        first, index = None, 0
        readiness_deadline = time.monotonic() + 20
        while first is None and time.monotonic() < readiness_deadline:
            api.check()
            index += 1
            try:
                body = http_get(output, f"ready-{index}", "/__acceptance/current-api-monitor")
            except (ConnectionError, TimeoutError, OSError):
                time.sleep(0.1)
                continue
            diagnostic(body, manifest, receipt["api_manifest_sha256"])
            first = first_monitor(
                http_get(
                    output, f"monitor-{index}", "/api/v1/system/incident-monitor?scope=fixture"
                ),
                started_at=api_started,
            )
            if first is None:
                time.sleep(0.1)
        require(first is not None)
        receipt.update(api_ready_at=now().isoformat(), first_monitor=first)
        stage(output, receipt, "normal_api_first_cycle")
        public = {
            "contract": "worker-alert-browser/v1",
            "schema_revision": HEAD,
            "origin": "http://127.0.0.1:8044",
            "created_at": now().isoformat(),
            "assets": generic_browser.asset_manifest(),
            **{key: spec[key] for key in ("run_id", "account_id", "order_id", "instrument_id")},
            "control_dir": str(output),
        }
        public_path = output / "browser-manifest.json"
        save(public_path, public)
        with browser.owned_browser(
            output / "ui", public_path, api_ready_at=receipt["api_ready_at"], timeout=280
        ) as ui:
            receipt["browser_baselines"] = ui.wait_baselines(timeout=30)
            require(all(checks.clock(item["at"]) <= now() for item in receipt["browser_baselines"]))
            stage(output, receipt, "four_open_page_baselines")
            receipt["worker_started_at"] = now().isoformat()
            published = audited = False
            with held_worker(
                lease.settings, base_path, output=output, spec=spec, receipt=receipt
            ) as worker:
                receipt["worker_ready"] = worker.wait_ready()
                stage(output, receipt, "persistent_worker_ready")
                fault_seen = False
                while time.monotonic() < deadline:
                    api.check()
                    worker.check()
                    ui.check()
                    rows = target_rows(engine, spec)
                    if not fault_seen and any(
                        item["status"] == "failed" for item in rows["attempts"]
                    ):
                        save(output / "source-fault.json", rows)
                        fault_seen = True
                        stage(output, receipt, "original_attempt_failed")
                    if not published and "verified_result" in rows:
                        require(fault_seen)
                        incident, timeline = recovery_http(output, spec)
                        save(output / "source-recovery.json", rows)
                        publish_recovery(output, spec, incident, timeline)
                        published = True
                        stage(output, receipt, "normal_monitor_recovery_verified")
                    if published and not audited:
                        with read_session(engine) as session:
                            ready = partial.ready_to_audit(session, descriptor)
                            state = (
                                checks.snapshot(
                                    session,
                                    descriptor,
                                    started_at=checks.clock(receipt["worker_started_at"]),
                                )
                                if ready
                                else None
                            )
                        if state is not None:
                            save(output / "financial-live.json", state)
                            receipt["export_hashes"] = _exports(
                                engine, descriptor, state, output, "live"
                            )
                            fault = api_process.strict_json(worker.fault_path.read_bytes())
                            receipt["source_proof"] = evidence.verify(
                                rows,
                                state,
                                spec,
                                fault,
                                incident,
                                timeline,
                                receipt["worker_started_at"],
                                now().isoformat(),
                            )
                            audited = True
                            stage(output, receipt, "financial_replay_verified")
                    if (
                        audited
                        and ui.done
                        and all(
                            (output / f"browser-{name}-fault.json").is_file()
                            for name in browser.PROJECTS
                        )
                    ):
                        receipt["ui"] = ui.finish()
                        break
                    time.sleep(0.25)
                require(published and audited and "ui" in receipt)
            receipt["worker"] = worker.receipt
            require(receipt["worker"] is not None)
            stage(output, receipt, "worker_graceful_exit")
        diagnostic(
            http_get(output, "final-diagnostic", "/__acceptance/current-api-monitor"),
            manifest,
            receipt["api_manifest_sha256"],
        )
        require(native._birth(api._process) == birth)
    require(api._process.returncode == 0)
    receipt["api"] = {
        "pid": birth["pid"],
        "process_identity": birth,
        "exit_code": 0,
        "graceful": True,
        "checkpoint": api.shutdown_checkpoint,
        "started_at": api_started.isoformat(),
        "finished_at": now().isoformat(),
        "log_sha256": hashlib.sha256(path.with_name("api.log").read_bytes()).hexdigest(),
    }
    stage(output, receipt, "normal_api_lifespan_exit")


def run(output):
    admin = settings()
    require(
        isinstance(output, Path)
        and output.is_absolute()
        and output.parent == ROOT / "artifacts"
        and not output.exists()
    )
    anchor, token = now(), uuid4().hex.upper()
    preview = fixture.chain.synthetic_times(fixture.chain.scenario(anchor, token))
    shared.common.check_runtime_window(preview["next_close"], seconds=420, now=anchor)
    shared.files.open_root(output, create=True, now=anchor)
    receipt = {
        "contract": CONTRACT,
        "schema_revision": HEAD,
        "status": "unknown",
        "started_at": anchor.isoformat(),
        "stages": [],
        "cleanup_confirmed": False,
        "daily_services_changed": False,
    }
    try:
        with (
            external_sources_disabled(),
            isolated_process_database(admin, preserve_on_error_codes=frozenset({UNKNOWN})) as lease,
        ):
            try:
                with shared.checked_engine(lease.settings) as engine:
                    receipt["source_identity"] = shared.source_identity(engine)
                    descriptor = shared.prepare_source(engine, anchor, token, receipt)
                    with read_session(engine) as session:
                        fixture.seal_after_commit(session, descriptor)
                        initial = partial.financial_snapshot(
                            session, descriptor["chain"], complete=False
                        )
                    save(output / "fixture.json", descriptor)
                    save(output / "financial-initial.json", initial)
                    spec = fault_spec(engine, descriptor)
                    save(output / "fault-spec.json", spec)
                    base_path = shared.manifest(
                        output / "base-inputs", receipt["source_identity"], descriptor
                    )
                    before = catalog.snapshot(engine)
                    save(output / "catalog-before.json", before)
                    before_ops = operations(engine)
                    sequences(before_ops, before)
                    save(output / "operations-before.json", before_ops)
                    path, manifest = api_manifest(engine, receipt["source_identity"], output)
                    receipt["api_manifest_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                    stage(output, receipt, "prepared")
                    run_pipeline(
                        engine, lease, path, manifest, base_path, descriptor, spec, output, receipt
                    )
                    http_bindings(
                        output,
                        receipt,
                        document(output, "service-recovery.json"),
                        manifest,
                        receipt["api_manifest_sha256"],
                    )
                    receipt["ui_latencies"] = latencies(receipt)
                    shared.quiet(engine)
                    final = catalog.snapshot(engine)
                    save(output / "catalog-final.json", final)
                    final_ops = operations(engine)
                    sequences(final_ops, final)
                    save(output / "operations-final.json", final_ops)
                    with read_session(engine) as session:
                        state = checks.snapshot(
                            session,
                            descriptor,
                            started_at=checks.clock(receipt["worker_started_at"]),
                        )
                    save(output / "financial-final.json", state)
                    financial_prefix(initial, state, descriptor)
                    require(
                        state
                        == api_process.strict_json((output / "financial-live.json").read_bytes())
                    )
                    require(
                        _exports(engine, descriptor, state, output, "final")
                        == receipt["export_hashes"]
                    )
                    shared.source_identity(engine, receipt["source_identity"])
                    shared.quiet(engine)
                    after_reads = catalog.snapshot(engine)
                    save(output / "catalog-after-reads.json", after_reads)
                    require(final == after_reads)
                    require(operations(engine) == final_ops)
                    receipt["stable_tables"] = _stable(before, final)
                    shared.quiet(engine)
                stage(output, receipt, "owned_database_cleanup")
            except BaseException as error:
                receipt["failure"] = failure_diagnostic(error, receipt.get("stage", "initializing"))
                raise OutcomeUnconfirmed() from None
        receipt.update(status="passed", cleanup_confirmed=True)
    except BaseException:
        receipt.update(status="unknown", reason_code=UNKNOWN)
    receipt["finished_at"] = now().isoformat()
    save(output / "receipt.json", receipt)
    return receipt


def document(output, name, cap=16 * 1024 * 1024):
    require(type(name) is str and re.fullmatch(r"[a-z0-9][a-z0-9.-]*", name) is not None)
    path = api_process.local_path(output / name)
    return api_process.strict_json(api_process.read_bounded(path, cap))


def _native_identity(value):
    require(type(value) is dict and set(value) == {"pid", "created_at_ticks", "witness"})
    require(
        type(value["pid"]) is int
        and 0 < value["pid"] < 2**32
        and value["witness"] == "original_windows_process_handle"
        and type(value["created_at_ticks"]) is str
        and re.fullmatch(r"[1-9][0-9]{0,19}", value["created_at_ticks"]) is not None
        and int(value["created_at_ticks"]) < 2**64
    )


def financial_prefix(initial, final, descriptor):
    for role in partial.ROLES:
        before, after = initial[role], final["financial"][role]
        prepared = descriptor["chain"]["prepared_accounts"][role]
        require(
            before["account"]["revision"] == prepared["revision"]
            and before["account"]["state_hash"] == prepared["state_hash"]
            and after["account"]["revision"] == prepared["revision"] + 5
        )
        for item in (before, after):
            revision, facts = item["account"]["revision"], item["facts"]
            require(
                type(revision) is int
                and revision > 0
                and type(facts) is list
                and len(facts) == revision
                and all(type(fact["sequence"]) is int for fact in facts)
                and [fact["sequence"] for fact in facts] == list(range(1, revision + 1))
                and len({fact["id"] for fact in facts}) == len(facts)
            )
        require(after["facts"][: len(before["facts"])] == before["facts"])
        for family, key in (("commands", "key"), ("fact_receipts", "id")):
            actual = {item[key]: item for item in after[family]}
            require(
                len(actual) == len(after[family])
                and len({item[key] for item in before[family]}) == len(before[family])
                and all(actual.get(item[key]) == item for item in before[family])
            )


def _http_documents(output, lower, upper):
    files = sorted(output.glob("*.http.json"))
    require(3 <= len(files) <= 420)
    for file in files:
        value = document(output, file.name)
        require(value["body_file"] == file.name.removesuffix(".http.json") + ".body")
        raw = api_process.read_bounded(output / value["body_file"], 512 * 1024)
        require(
            value["body_collected"] is True
            and value["status"] == 200
            and value["cache_control"] == "no-store"
            and type(value["bytes"]) is int
            and len(raw) == value["bytes"]
            and hashlib.sha256(raw).hexdigest() == value["sha256"]
            and lower
            <= checks.clock(value["started_at"])
            <= checks.clock(value["received_at"])
            <= upper
        )
        api_process.strict_json(raw)


def revalidate(output):
    """Reopen original artifacts only; never start/adopt a service or a database."""
    import current_worker_alert_browser as browser
    import current_worker_alert_evidence as evidence
    import current_worker_alert_process as process

    output = api_process.local_path(output)
    require(
        output.parent == ROOT / "artifacts"
        and output.is_dir()
        and re.fullmatch(r"worker-alert-recovery-[0-9a-f]{32}", output.name) is not None
    )
    receipt = document(output, "receipt.json")
    require(
        receipt["contract"] == CONTRACT
        and receipt["status"] == "passed"
        and receipt["schema_revision"] == HEAD
        and receipt["cleanup_confirmed"] is True
        and receipt["daily_services_changed"] is False
    )
    lower, upper = checks.clock(receipt["started_at"]), checks.clock(receipt["finished_at"])
    require(
        lower
        <= checks.clock(receipt["api_started_at"])
        <= checks.clock(receipt["api_ready_at"])
        <= checks.clock(receipt["worker_started_at"])
        <= upper
    )
    descriptor, spec = document(output, "fixture.json"), document(output, "fault-spec.json")
    source, state = (
        document(output, "source-recovery.json"),
        document(output, "financial-final.json"),
    )
    require(
        state == document(output, "financial-live.json")
        and state["context_hash"] == descriptor["context_hash"]
    )
    financial_prefix(document(output, "financial-initial.json"), state, descriptor)
    require(
        spec["run_id"] == state["financial"]["strategy"]["run"]["id"]
        and spec["account_id"] == descriptor["chain"]["strategy_account_id"]
        and spec["due_at"] == state["financial"]["strategy"]["run"]["due_at"]
    )
    for role in partial.ROLES:
        item = state["financial"][role]
        checks.confirmation(
            item["run"],
            item["attempts"],
            descriptor["chain"],
            role,
            started_at=checks.clock(receipt["worker_started_at"]),
            observed_at=upper,
        )
    worker, api = receipt["worker"], receipt["api"]
    for child in (worker, api):
        _native_identity(child["process_identity"])
        require(
            type(child["exit_code"]) is int
            and child["exit_code"] == 0
            and child["graceful"] is True
            and child["pid"] == child["process_identity"]["pid"]
            and lower
            <= checks.clock(child["started_at"])
            <= checks.clock(child["finished_at"])
            <= upper
        )
    worker_dir = output / "worker"
    worker_manifest, original = process._manifest(
        worker_dir / "manifest.json", worker["manifest_sha256"]
    )
    require(
        original["source_identity"] == receipt["source_identity"]
        and worker_manifest["fault"] == spec
        and original["fixture"] == descriptor
        and worker["status"] == "stopped_verified"
    )
    actor = process.control.actor_for(
        worker_manifest, worker["manifest_sha256"], worker["process_identity"]
    )
    ready = process._ready(worker_dir / "ready.json", actor)
    require(ready == worker["ready"] == receipt["worker_ready"])
    ready_hash = hashlib.sha256((worker_dir / "ready.json").read_bytes()).hexdigest()
    stop_hash = process.control.read_stop(
        worker_dir / "STOP", process.control.stop_value(worker_manifest, actor, ready_hash)
    )
    require(
        process._checkpoint(
            worker_dir / "shutdown-checkpoint.json", actor, ready, ready_hash, stop_hash, spec
        )
        == worker["checkpoint"]
    )
    fault, fault_hash = process._fault(worker_dir / "fault.json", actor, spec)
    require(fault_hash == worker["checkpoint"]["fault_sha256"])
    require(
        hashlib.sha256((worker_dir / "worker.log").read_bytes()).hexdigest()
        == worker["stderr"]["sha256"]
    )
    public = document(output, "service-recovery.json")
    require(
        set(public) == {"contract", "run_id", "incident", "timeline"}
        and public["contract"] == "worker-alert-service-recovery/v1"
        and public["run_id"] == spec["run_id"]
    )
    require(
        evidence.verify(
            source,
            state,
            spec,
            fault,
            public["incident"],
            public["timeline"],
            receipt["worker_started_at"],
            receipt["finished_at"],
        )
        == receipt["source_proof"]
    )
    manifest, digest = api_process.load_manifest(
        output / "api-manifest.json", database=receipt["source_identity"]["database"]
    )
    require(digest == receipt["api_manifest_sha256"])
    stop_hash = api_process.digest_bytes(
        api_process.read_bounded(output / "STOP", api_process.MAX_CONTROL_BYTES)
    )
    require(
        api_process.validate_checkpoint(
            output / "shutdown-checkpoint.json", manifest, digest, api["pid"], stop_hash
        )
        == api["checkpoint"]
    )
    require(hashlib.sha256((output / "api.log").read_bytes()).hexdigest() == api["log_sha256"])
    _http_documents(output, lower, upper)
    http_bindings(output, receipt, public, manifest, digest)
    require(
        browser.revalidate_saved(output / "ui", output / "browser-manifest.json", receipt["ui"])
        == receipt["ui"]
    )
    require(latencies(receipt) == receipt["ui_latencies"])
    for role in ("strategy", "comparison"):
        for kind in ("json", "csv"):
            key = f"{role}.{kind}"
            left, right = (
                (output / f"live-{key}").read_bytes(),
                (output / f"final-{key}").read_bytes(),
            )
            require(
                left == right and hashlib.sha256(left).hexdigest() == receipt["export_hashes"][key]
            )
    before, final = document(output, "catalog-before.json"), document(output, "catalog-final.json")
    require(final == document(output, "catalog-after-reads.json"))
    require(_stable(before, final) == receipt["stable_tables"])
    sequences(document(output, "operations-before.json"), before)
    sequences(document(output, "operations-final.json"), final)
    require(
        all(
            checks.clock(item["at"]) < checks.clock(receipt["worker_started_at"])
            for item in receipt["browser_baselines"]
        )
    )
    return receipt["source_identity"]
