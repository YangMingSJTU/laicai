"""Explicit, finite normal-API monitor acceptance; never a daily-service entry.

Default import/help/offline tests do not start resources. Only --once with both
opt-ins and an exact private admin placeholder may create a fresh owned DB.
"""

import http.client
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_api_monitor_browser as browser
import current_api_monitor_checks as checks
import current_api_monitor_fixture as fixture
import current_api_monitor_process as process
import current_worker_restore_checks as catalog
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.execution import replay
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health
from laicai.platform.safe_logging import configure_safe_logging

CONTRACT = process.CONTRACT
ROOT = Path(__file__).resolve().parents[2]
ADMIN_VARIABLE = "LAICAI_CURRENT_API_MONITOR_TEST_ADMIN_URL"
FLAGS = process.FLAGS
UI_FLAG = "LAICAI_API_MONITOR_LIVE_E2E"
MAX_SECONDS = 300
PRESERVE_ERRORS = (
    process.PRESERVE_ERRORS
    | fixture.PRESERVE_ERRORS
    | browser.PRESERVE_ERRORS
    | frozenset(
        "CURRENT_API_MONITOR_" + key
        for key in (
            "PREPARATION_COMMIT_UNCONFIRMED",
            "ENGINE_CLEANUP_UNCONFIRMED",
            "CONNECTIONS_UNCONFIRMED",
            "NESTED_OUTCOME_UNCONFIRMED",
        )
    )
)
ERROR_CODES = (
    process.ERROR_CODES
    | fixture.ERROR_CODES
    | checks.ERROR_CODES
    | browser.ERROR_CODES
    | PRESERVE_ERRORS
    | frozenset(
        "CURRENT_API_MONITOR_" + key
        for key in (
            "ADMIN_INVALID",
            "CURRENT_CODE_REQUIRED",
            "OUTPUT_INVALID",
            "IDENTITY_INVALID",
            "HTTP_INVALID",
            "DEADLINE_EXCEEDED",
            "DIAGNOSTIC_FAILED",
            "UI_INVALID",
            "ACCEPTANCE_FAILED",
        )
    )
)


class AcceptanceRejected(ValueError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_API_MONITOR_ACCEPTANCE_FAILED"
        )
        super().__init__(self.code)


def reject(name):
    raise AcceptanceRejected("CURRENT_API_MONITOR_" + name)


def utc_now():
    return datetime.now(UTC)


def require_opt_in(*, ui=False):
    if any(os.environ.get(flag) != "1" for flag in FLAGS) or ui and os.environ.get(UI_FLAG) != "1":
        reject("OPT_IN_REQUIRED")
    if SCHEMA_REVISION != fixture.HEAD or process.HEAD != fixture.HEAD:
        reject("CURRENT_CODE_REQUIRED")


def source_settings(*, ui=False):
    require_opt_in(ui=ui)
    try:
        value = os.environ[ADMIN_VARIABLE]
        url = make_url(value)
        if (
            url.drivername != "postgresql+psycopg"
            or (url.host, url.port, url.username, url.database)
            != ("127.0.0.1", 15432, "laicai", "laicai_test_api_monitor_admin")
            or url.query
            or not url.password
        ):
            raise ValueError
        return Settings(
            database_url=SecretStr(value),
            static_dir=None,
            **dict.fromkeys(process.SETTING_GATES, False),
        )
    except Exception:
        reject("ADMIN_INVALID")


@contextmanager
def external_sources_disabled():
    keys = (
        *process.EXTERNAL_GATES,
        "LAICAI_INCIDENT_MONITOR_ENABLED",
        "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
    )
    removed = {
        key: value
        for key, value in os.environ.items()
        if key.upper().startswith("PG")
        or key.upper() in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE"}
        or key.upper().endswith("_PROXY")
    }
    old = {key: os.environ.get(key) for key in keys}
    try:
        for key in removed:
            os.environ.pop(key, None)
        os.environ.update(dict.fromkeys(keys, "0"))
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        os.environ.update(removed)


def safe_failure(error):
    code = vars(error).get("code")
    return {
        "code": code
        if type(code) is str and code in ERROR_CODES
        else "CURRENT_API_MONITOR_ACCEPTANCE_FAILED"
    }


def preserved(error):
    pending = [error]
    for _ in range(64):
        if not pending:
            return False
        item = pending.pop()
        code = vars(item).get("code")
        if type(code) is str and code in PRESERVE_ERRORS:
            return True
        if isinstance(item, BaseExceptionGroup):
            pending.extend(item.exceptions)
    return True


def source_context_error(error):
    code = vars(error).get("code")
    if preserved(error) and not (type(code) is str and code in PRESERVE_ERRORS):
        return AcceptanceRejected("CURRENT_API_MONITOR_NESTED_OUTCOME_UNCONFIRMED")
    return error


def write_json(path, value):
    process.write_new(path, value, cap=16 * 1024 * 1024)


def stage(output, receipt, name):
    if type(name) is not str or re.fullmatch(r"[a-z_]{1,48}", name) is None:
        reject("DIAGNOSTIC_FAILED")
    event = {"stage": name, "at": utc_now().isoformat()}
    receipt["stages"].append(event)
    write_json(output / f"stage-{len(receipt['stages']):03d}.json", event)


def identity(engine, expected=None):
    from current_api_monitor_child import GUARDS_SQL, IDENTITY_SQL

    url = engine.url
    if not process._target(url, url.database or ""):
        reject("IDENTITY_INVALID")
    with checks.read_session(engine) as session:
        row = tuple(session.execute(text(IDENTITY_SQL)).one())
        guards = session.execute(text(GUARDS_SQL)).all()
        if (
            row[0] != url.database
            or type(row[1]) is not int
            or not 0 < row[1] < 2**32
            or row[2:4] != ("laicai", "laicai")
            or type(row[4]) is not str
            or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", row[4]) is None
            or len(guards) != 112
            or database_health(engine).status != "ready"
        ):
            reject("IDENTITY_INVALID")
    value = {
        "database": row[0],
        "oid": row[1],
        "owner": row[2],
        "marker": row[4],
        "schema_revision": fixture.HEAD,
        "table_count": 72,
        "trigger_count": len(guards),
        "trigger_hash": replay.digest([list(item) for item in guards]),
    }
    if expected is not None and value != expected:
        reject("IDENTITY_INVALID")
    return value


def snapshot(engine):
    return catalog.snapshot(engine)


def operations(engine):
    with checks.read_session(engine) as session:
        return checks.operational_snapshot(session)


def quiesce(engine):
    try:
        engine.dispose()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with checks.read_session(engine) as session:
                present = session.scalar(
                    text(
                        "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                        "WHERE datname=current_database() AND pid<>pg_backend_pid())"
                    )
                )
            if present is False:
                engine.dispose()
                return
            time.sleep(0.1)
    except Exception:
        reject("ENGINE_CLEANUP_UNCONFIRMED")
    reject("CONNECTIONS_UNCONFIRMED")


def http_get(path):
    """Fixed loopback GET, no proxies/redirects, bounded response and safe errors."""
    allowed = {
        "/__acceptance/current-api-monitor",
        "/api/v1/system/incident-monitor?scope=fixture",
        "/api/v1/system/incidents?scope=fixture&status=all&limit=20",
    }
    timeline = re.fullmatch(
        r"/api/v1/system/incidents/[0-9a-f]{64}/events\?scope=fixture&head_event_id=[0-9a-f]{64}&watermark=[1-9][0-9]{0,15}&limit=20",
        path or "",
    )
    if path not in allowed and timeline is None:
        reject("HTTP_INVALID")
    connection = None
    try:
        connection = http.client.HTTPConnection(process.HOST, process.PORT, timeout=2)
        connection.request(
            "GET", path, headers={"Host": "127.0.0.1:8044", "Accept": "application/json"}
        )
        response = connection.getresponse()
        raw = response.read(256 * 1024 + 1)
        if (
            response.status != 200
            or len(raw) > 256 * 1024
            or response.getheader("cache-control") != "no-store"
        ):
            reject("HTTP_INVALID")
        return process.strict_json(raw)
    except Exception:
        reject("HTTP_INVALID")
    finally:
        if connection is not None:
            connection.close()


def diagnostic(body, manifest, digest):
    expected = {
        "contract": CONTRACT,
        "api_id": manifest["api_id"],
        "manifest_sha256": digest,
        "database": manifest["identity"]["database"],
        "oid": manifest["identity"]["oid"],
        "startup_catalog_sha256": process.digest_bytes(
            process.json_bytes(manifest["startup_catalog"])
        ),
        "static_catalog_sha256": process.digest_bytes(
            process.json_bytes(manifest["static_catalog"])
        ),
    }
    if not checks.same(body, expected):
        reject("IDENTITY_INVALID")


def _target_rows(engine, creation):
    from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
    from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery

    with checks.read_session(engine) as session:
        receipt = session.get(PlatformTaskSourceDelivery, creation["source"]["id"])
        if receipt is None:
            return None
        incident = session.get(PlatformIncident, receipt.incident_id)
        event = session.get(PlatformIncidentEvent, receipt.event_id)
        if incident is None or event is None:
            reject("EVIDENCE_INVALID")
        return {
            "receipt": fixture.columns(receipt),
            "incident": fixture.columns(incident),
            "event": fixture.columns(event),
        }


@contextmanager
def held_api(lease, path, *, timeout):
    body_error = None
    try:
        with process.owned_api(lease, path, timeout=timeout) as child:
            try:
                yield child
            except BaseException as error:
                body_error = error
                raise
    except process.ApiProcessError as error:
        if error.code == "CURRENT_API_MONITOR_BODY_FAILED" and body_error is not None:
            raise source_context_error(body_error) from None
        raise


def delivery_attempt(receipt, first, final, creation, target, history, timeline, *, observed_at):
    """Keep only the last actual HTTP/row sample and a closed rejection code."""
    attempt = {
        "contract": "current-api-monitor-delivery-attempt/v1",
        "observed_at": observed_at.isoformat(),
        "monitor": final,
        "target_rows": target,
        "http_history": history,
        "http_timeline": timeline,
        "reason_code": None,
    }
    receipt["last_delivery_attempt"] = attempt
    try:
        return checks.delivery(
            first, final, creation, target, history, timeline, observed_at=observed_at
        )
    except checks.ChecksRejected as error:
        attempt["reason_code"] = safe_failure(error)["code"]
        return None


def run_api(engine, lease, descriptor, output, receipt, *, ui=False, browser_runner=None):
    from current_api_monitor_child import static_catalog

    before_catalog, before_ops = snapshot(engine), operations(engine)
    manifest = {
        "contract": CONTRACT,
        "identity": receipt["identity"],
        "api_id": str(uuid4()),
        "stop_nonce": uuid4().hex + uuid4().hex,
        "startup_catalog": before_catalog,
        "static_catalog": static_catalog(),
        "created_at": utc_now().isoformat(),
    }
    path = output / "api-manifest.json"
    process.write_new(path, manifest, cap=process.MAX_MANIFEST_BYTES)
    digest = process.digest_bytes(process.read_bounded(path, process.MAX_MANIFEST_BYTES))
    receipt.update(
        before_catalog=before_catalog,
        before_operations=before_ops,
        manifest_sha256=digest,
        api_manifest=str(path),
        ui={"status": "not_run"},
    )
    api_started, deadline = utc_now(), time.monotonic() + MAX_SECONDS
    receipt["api_started_at"] = api_started.isoformat()
    last_http = api_started
    with held_api(lease, path, timeout=MAX_SECONDS) as child:
        receipt["api_pid"] = child.pid
        first = None
        while time.monotonic() < deadline:
            child.check()
            try:
                diagnostic_body = http_get("/__acceptance/current-api-monitor")
            except AcceptanceRejected as error:
                if error.code != "CURRENT_API_MONITOR_HTTP_INVALID":
                    raise
                time.sleep(0.2)
                continue
            diagnostic(diagnostic_body, manifest, digest)
            try:
                first = checks.first_cycle(
                    http_get("/api/v1/system/incident-monitor?scope=fixture"),
                    api_started_at=api_started,
                )
                break
            except checks.ChecksRejected:
                time.sleep(0.2)
        if first is None:
            reject("DEADLINE_EXCEEDED")
        receipt.update(
            api_ready_at=utc_now().isoformat(),
            first_monitor=first,
            first_operations=operations(engine),
        )
        stage(output, receipt, "first_cycle_confirmed")
        creation = fixture.create_blocked(
            engine, descriptor, first_confirmed_at=receipt["api_ready_at"]
        )
        receipt["creation"] = creation
        stage(output, receipt, "source_committed")
        proof = final = None
        while time.monotonic() < deadline - (125 if ui else 5):
            child.check()
            final = http_get("/api/v1/system/incident-monitor?scope=fixture")
            if (
                final.get("observer_context") != first["observer_context"]
                or final.get("process_started_at") != first["process_started_at"]
            ):
                reject("IDENTITY_INVALID")
            target = _target_rows(engine, creation)
            if target is not None:
                history = http_get("/api/v1/system/incidents?scope=fixture&status=all&limit=20")
                event_id, incident_id = target["event"]["id"], target["incident"]["id"]
                timeline = http_get(
                    f"/api/v1/system/incidents/{incident_id}/events?scope=fixture&head_event_id={event_id}&watermark={history['watermark']}&limit=20"
                )
                last_http = utc_now()
                proof = delivery_attempt(
                    receipt,
                    first,
                    final,
                    creation,
                    target,
                    history,
                    timeline,
                    observed_at=last_http,
                )
                if proof is not None:
                    receipt.update(
                        final_monitor=final,
                        delivery=proof,
                        http_history=history,
                        http_timeline=timeline,
                        target_rows=target,
                        delivery_observed_at=last_http.isoformat(),
                    )
                    break
            time.sleep(0.5)
        if proof is None:
            reject("DEADLINE_EXCEEDED")
        stage(output, receipt, "natural_delivery_confirmed")
        if ui:
            if browser_runner is None:
                from current_api_monitor_browser import run_browser

                browser_runner = run_browser
            browser_manifest = {
                "contract": "current-api-monitor-browser/v1",
                "schema_revision": fixture.HEAD,
                "api_origin": "http://127.0.0.1:8044",
                "created_at": utc_now().isoformat(),
                "assets": manifest["static_catalog"],
                "source": {
                    key: value
                    for key, value in (
                        ("id", creation["source"]["id"]),
                        ("source_fingerprint", proof["source_fingerprint"]),
                        ("captured_at", creation["source"]["captured_at"]),
                    )
                },
                "incident": proof["incident"],
                "monitor": final,
            }
            browser_path = output / "browser-manifest.json"
            write_json(browser_path, browser_manifest)
            remaining = min(120, deadline - time.monotonic() - 5)
            if remaining <= 0:
                reject("DEADLINE_EXCEEDED")
            result = browser_runner(
                output / "ui",
                browser_path,
                api_ready_at=checks.clock(receipt["api_ready_at"]),
                timeout=remaining,
            )
            if (
                type(result) is not dict
                or set(result)
                != {
                    "status",
                    "manifest_sha256",
                    "results_sha256",
                    "projects",
                    "proofs",
                    "runner_exit_code",
                    "runner_exit_confirmed",
                    "descendants_confirmed",
                }
                or result["status"] != "passed"
                or result["manifest_sha256"]
                != process.digest_bytes(process.read_bounded(browser_path, browser.MAX_MANIFEST))
                or not process.is_hash(result["results_sha256"])
                or result["projects"] != sorted(browser.PROJECTS)
                or type(result["proofs"]) is not list
                or sorted(
                    item.get("project", "") for item in result["proofs"] if type(item) is dict
                )
                != sorted(browser.PROJECTS)
                or type(result["runner_exit_code"]) is not int
                or result["runner_exit_code"] != 0
                or result["runner_exit_confirmed"] is not True
                or result["descendants_confirmed"] is not True
            ):
                reject("UI_INVALID")
            receipt["ui"] = result
            last_http = utc_now()
        diagnostic(http_get("/__acceptance/current-api-monitor"), manifest, digest)
        last_http = utc_now()
    checkpoint = child.shutdown_checkpoint
    stopped = utc_now()
    receipt["shutdown"] = checkpoint
    receipt.update(api_stopped_at=stopped.isoformat(), last_http_at=last_http.isoformat())
    quiesce(engine)
    identity(engine, receipt["identity"])
    after_catalog, after_ops = snapshot(engine), operations(engine)
    receipt.update(after_catalog=after_catalog, after_operations=after_ops)
    write_json(output / "stopped-evidence.json", receipt)
    result = checks.after_run(
        before_catalog,
        after_catalog,
        before=before_ops,
        after=after_ops,
        first_operations=receipt["first_operations"],
        creation=creation,
        proof=proof,
        target_rows=receipt["target_rows"],
        http_history=receipt["http_history"],
        http_timeline=receipt["http_timeline"],
        first_monitor=first,
        final_monitor=final,
        shutdown=checkpoint,
        started_at=api_started,
        stopped_at=stopped,
        last_http_at=last_http,
    )
    quiesce(engine)
    receipt["verification"] = result
    receipt["api_exit_confirmed"] = True


def run_acceptance(output, *, ui=False, browser_runner=None):
    settings = source_settings(ui=ui)
    process.require_port_free()
    output = process.local_path(output)
    if (
        output.exists()
        or output.parent != ROOT / "artifacts"
        or re.fullmatch(r"current-api-monitor-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}", output.name) is None
    ):
        reject("OUTPUT_INVALID")
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "status": "not_completed",
        "started_at": utc_now().isoformat(),
        "stages": [],
        "database": {"creation_attempted": False, "created": False, "cleanup_confirmed": None},
        "daily_services_changed": False,
        "worker_started": False,
        "ui": {"status": "not_run"},
    }
    try:
        with external_sources_disabled():
            receipt["database"].update(creation_attempted=True, created=None)
            try:
                with isolated_process_database(
                    settings, preserve_on_error_codes=PRESERVE_ERRORS
                ) as lease:
                    receipt["database"]["created"] = True
                    engine = None
                    try:
                        engine = create_database_engine(lease.settings)
                        receipt["identity"] = identity(engine)
                        prepared = False
                        try:
                            with Session(engine) as session, session.begin():
                                descriptor = fixture.prepare(
                                    session, token=uuid4().hex, now=utc_now()
                                )
                                prepared = True
                        except BaseException:
                            if prepared:
                                reject("PREPARATION_COMMIT_UNCONFIRMED")
                            raise
                        receipt["fixture"] = descriptor
                        quiesce(engine)
                        stage(output, receipt, "prepared")
                        run_api(
                            engine,
                            lease,
                            descriptor,
                            output,
                            receipt,
                            ui=ui,
                            browser_runner=browser_runner,
                        )
                    except BaseException as error:
                        receipt["primary_failure"] = safe_failure(error)
                        raise source_context_error(error) from None
                    finally:
                        if engine is not None:
                            try:
                                quiesce(engine)
                            except BaseException:
                                reject("ENGINE_CLEANUP_UNCONFIRMED")
                receipt["database"].update(cleanup_confirmed=True, removed=True)
            except BaseException as error:
                if preserved(error):
                    receipt["database"].update(cleanup_confirmed=False, retained=True)
                raise
        receipt["status"] = "passed"
    except BaseException as error:
        receipt.update(status="failed", terminal_failure=safe_failure(error))
    receipt["finished_at"] = utc_now().isoformat()
    write_json(output / "receipt.json", receipt)
    return receipt


def main(argv=None):
    configure_safe_logging()
    args = sys.argv[1:] if argv is None else argv
    if args in (["--help"], ["-h"]):
        print("Usage: current_api_monitor_acceptance.py --once [--with-ui]")
        return 0
    if args not in (["--once"], ["--once", "--with-ui"]):
        print("CURRENT_API_MONITOR_ACCEPTANCE_FAILED")
        return 1
    try:
        output = (
            ROOT / "artifacts" / f"current-api-monitor-{utc_now():%Y%m%dT%H%M%SZ}-{uuid4().hex}"
        )
        result = run_acceptance(output, ui="--with-ui" in args)
        print(
            "CURRENT_API_MONITOR_PASSED"
            if result["status"] == "passed"
            else "CURRENT_API_MONITOR_FAILED"
        )
        return 0 if result["status"] == "passed" else 1
    except BaseException:
        print("CURRENT_API_MONITOR_ACCEPTANCE_FAILED")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
