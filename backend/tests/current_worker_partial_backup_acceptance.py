"""Finite current partial financial chain through the normal product archive.

Only an explicitly opted-in caller may allocate a new owned TEST source. The
product creates its own target. No retained DB, daily service or real permission
is adopted. Original financial/source clocks stay fixed across every process.
"""

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_worker_confirmation_acceptance as common
import current_worker_partial_backup as backup
import current_worker_partial_checks as checks
import current_worker_partial_fixture as fixture
import current_worker_partial_process as process
import current_worker_partial_restore_checks as restored
from current_worker_process_support import external_sources_disabled
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url

from laicai.execution import (
    account_exports,
    account_views,
    accounts,
    comparison_exports,
    comparison_service,
    valuation_service,
)
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.market.profile_collection import _dispose
from laicai.platform import local_backup_files as files
from laicai.platform import local_backup_service as service
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    metadata_key,
)
from laicai.platform.worker_guard import assert_worker_safe

CONTRACT = "current-worker-partial-backup-acceptance/v1"
ROOT = Path(__file__).resolve().parents[2]
HEAD = "0048_stock_share_evidence"
FLAG = "LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_ACCEPTANCE"
ADMIN = "LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_TEST_ADMIN_URL"
UNKNOWN = "CURRENT_PARTIAL_BACKUP_OUTCOME_UNCONFIRMED"
SOURCE_SECONDS, TARGET_SECONDS = 90, 1050
read_session = common.read_session
_REJECTIONS = frozenset(
    {
        "ARTIFACT_INVALID",
        "OPT_IN_REQUIRED",
        "CODE_CHANGED",
        "ADMIN_INVALID",
        "SOURCE_IDENTITY_INVALID",
        "SOURCE_CHANGED",
        "SCAN_INVALID",
        "EXPORT_INVALID",
        "SOURCE_DEADLINE",
        "RESTART_CHANGED_FINANCE",
        "SOURCE_NOT_READY",
        "ARCHIVE_INVALID",
        "TARGET_WINDOW_INVALID",
        "TARGET_DEADLINE",
        "RESTORED_JOBS_CHANGED",
        "RESTORED_FINANCE_CHANGED",
        "OUTPUT_INVALID",
        "RESTORED_PREFIX_CHANGED",
        "EXPORT_CHANGED",
        "ACCEPTANCE_FAILED",
    }
)


class OutcomeUnconfirmed(RuntimeError):
    code = UNKNOWN

    def __init__(self):
        # The owned source context deliberately checks the instance dictionary.
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


class Rejected(ValueError):
    def __init__(self, code):
        self.code = "CURRENT_PARTIAL_BACKUP_" + (
            code if type(code) is str and code in _REJECTIONS else "ACCEPTANCE_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    raise Rejected(code) from None


def utc_now():
    return datetime.now(UTC)


def save(path, value):
    """Keep complete JSON originals, including PG bigint sequence definitions."""
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    if not 0 < len(raw) <= 16 * 1024 * 1024:
        reject("ARTIFACT_INVALID")
    with path.open("xb") as stream:
        if stream.write(raw) != len(raw):
            reject("ARTIFACT_INVALID")
        stream.flush()
        os.fsync(stream.fileno())
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def diagnostic(error):
    # Never retain arbitrary exception text, codes, SQL or credential-bearing reprs.
    result = common.safe_failure(error)
    if type(error) is Rejected:
        result["code"] = error.code
    elif isinstance(error, OutcomeUnconfirmed):
        result["code"] = UNKNOWN
    elif type(error) is process.WorkerProcessError and error.code in process.ERROR_CODES:
        result["code"] = error.code
    return result


def stage(output, receipt, name):
    if re.fullmatch(r"[a-z][a-z0-9_]{1,55}", name) is None:
        reject("ARTIFACT_INVALID")
    event = {"stage": name, "at": utc_now().isoformat()}
    receipt["stage"] = name
    receipt["stages"].append(event)
    save(output / f"stage-{len(receipt['stages']):03d}.json", event)


def settings():
    if os.environ.get(FLAG) != "1" or os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") != "1":
        reject("OPT_IN_REQUIRED")
    if SCHEMA_REVISION != HEAD or len(COVERAGE) != 15:
        reject("CODE_CHANGED")
    value = os.environ.get(ADMIN, "")
    try:
        url = make_url(value)
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_partial_backup_admin")
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        reject("ADMIN_INVALID")
    return Settings(
        database_url=SecretStr(value), static_dir=None, **dict.fromkeys(backup.GATES, False)
    )


def admin_settings(source):
    return Settings(
        database_url=SecretStr(
            make_url(source.require_database_url())
            .set(database="postgres")
            .render_as_string(hide_password=False)
        ),
        static_dir=None,
        **dict.fromkeys(backup.GATES, False),
    )


@contextmanager
def checked_engine(configuration, receipt=None):
    engine = create_database_engine(configuration)
    primary = None
    try:
        yield engine
    except BaseException as error:
        primary = error
        if receipt is not None:
            receipt.setdefault("primary_failure", diagnostic(error))
        raise
    finally:
        try:
            closed = _dispose(engine) is True
        except BaseException:
            closed = False
        if not closed:
            cleanup = OutcomeUnconfirmed()
            if primary is not None:
                raise BaseExceptionGroup(
                    "Owned engine outcome unconfirmed", [primary, cleanup]
                ) from None
            raise cleanup from None


def prepare_source(engine, anchor, token, receipt):
    """Witness the original body before transaction exit can add a cleanup failure."""
    original = None
    receipt["preparation_commit_confirmed"] = False
    try:
        with engine.begin() as connection:
            try:
                descriptor = fixture.prepare_submitted(connection, anchor, token)
            except BaseException as error:
                original = error
                receipt.setdefault("primary_failure", diagnostic(error))
                raise
    except BaseException as error:
        receipt.setdefault("primary_failure", diagnostic(original or error))
        if original is not None and error is not original:
            raise BaseExceptionGroup(
                "Owned preparation and transaction exit failed", [original, error]
            ) from None
        raise
    if original is not None:
        raise original from None
    receipt["preparation_commit_confirmed"] = True
    return descriptor


def quiet(engine):
    """No forced disconnect; dispose only our own parent pool before observing."""
    if _dispose(engine) is not True:
        raise OutcomeUnconfirmed()
    with read_session(engine) as session:
        other, doing, locks = session.execute(
            text(
                "SELECT (SELECT count(*) FROM pg_stat_activity "
                "WHERE datname=current_database() AND pid<>pg_backend_pid()),"
                "(SELECT count(*) FROM procrastinate_jobs WHERE status='doing'),"
                "(SELECT count(*) FROM pg_locks WHERE database="
                "(SELECT oid FROM pg_database WHERE datname=current_database()) "
                "AND locktype='advisory' AND pid<>pg_backend_pid())"
            )
        ).one()
    if (other, doing, locks) != (0, 0, 0) or _dispose(engine) is not True:
        raise OutcomeUnconfirmed()


def source_identity(engine, expected=None):
    with read_session(engine) as session:
        row = session.execute(text(backup.TARGET_IDENTITY_SQL)).one()
        revision = session.scalars(text("SELECT version_num FROM alembic_version")).all()
    result = dict(
        zip(
            (
                "database",
                "oid",
                "owner",
                "owner_oid",
                "current_user",
                "marker",
                "system_identifier",
                "version",
                "host",
                "port",
            ),
            row,
            strict=True,
        )
    )
    if (
        revision != [HEAD]
        or re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", result["database"]) is None
        or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", result["marker"] or "") is None
        or result["database"] != engine.url.database
        or (
            result["owner"],
            result["current_user"],
            result["version"],
            result["host"],
            result["port"],
        )
        != ("laicai", "laicai", 170011, "127.0.0.1", 15432)
        or any(
            type(result[k]) is not int or not 0 < result[k] < 2**32 for k in ("oid", "owner_oid")
        )
        or re.fullmatch(r"[1-9][0-9]{0,19}", result["system_identifier"]) is None
        or database_health(engine).status != "ready"
    ):
        reject("SOURCE_IDENTITY_INVALID")
    assert_worker_safe(engine)
    value = {key: result[key] for key in backup.IDENTITY_KEYS}
    if expected is not None and value != expected:
        reject("SOURCE_CHANGED")
    return value


def environments():
    return {
        "financial_environment": accounts.environment_manifest(),
        "valuation_environment": valuation_service.manifest(),
        "comparison_environment": comparison_service.manifest(),
    }


def manifest(output, source, descriptor, target=None):
    output.mkdir()
    path = output / "manifest.json"
    save(
        path,
        {
            "contract": CONTRACT,
            "source_identity": source,
            "target_identity": target,
            "fixture": descriptor,
            **environments(),
            "created_at": utc_now().isoformat(),
        },
    )
    return path


def scan_snapshot(engine, run):
    with read_session(engine) as session:
        rows = dict(session.execute(text("SELECT key,value FROM platform_metadata")).all())
    profile = decode_profile(rows[PROFILE_KEY])
    start, finish = (
        datetime.fromisoformat(run["started_at"]),
        datetime.fromisoformat(run["finished_at"]),
    )
    if (
        profile.mode != "full"
        or not profile.fixture_database
        or not start <= profile.started_at <= finish
        or profile.cycle != 1
    ):
        reject("SCAN_INVALID")
    records = {}
    disabled = {
        "market_collection",
        "fund_distributions",
        "fund_profiles",
        "fund_cash_sources",
        "stock_profiles",
        "stock_daily",
    }
    for key in COVERAGE:
        record = decode_record(rows[metadata_key(key)])
        expected = "disabled" if key in disabled else "returned"
        if record.run_id != profile.run_id or record.cycle != 1 or record.phase != expected:
            reject("SCAN_INVALID")
        if (
            expected == "returned"
            and not start <= record.started_at <= record.finished_at <= finish
        ):
            reject("SCAN_INVALID")
        records[key] = record.phase
    return {"run_id": profile.run_id, "cycle": 1, "records": records}


def financial(engine, descriptor, started):
    with read_session(engine) as session:
        return checks.snapshot(session, descriptor, started_at=started)


def run_worker_once(configuration, path, *, logfile, timeout, receipt):
    """Keep closed original child evidence before a higher layer bridges unknowns."""
    try:
        return process.run_once(configuration, path, logfile=logfile, timeout=timeout)
    except process.WorkerProcessError as error:
        failure = {"diagnostic": diagnostic(error), "retain_required": True}
        confirmed = getattr(error, "child_exit_confirmed", None)
        failure["child_exit_confirmed"] = confirmed if type(confirmed) is bool else None
        identity = getattr(error, "process_identity", None)
        if (
            type(identity) is dict
            and set(identity) == {"pid", "created_at_ticks", "witness"}
            and type(identity["pid"]) is int
            and 0 < identity["pid"] < 2**32
            and type(identity["created_at_ticks"]) is str
            and re.fullmatch(r"[1-9][0-9]{0,19}", identity["created_at_ticks"])
            and int(identity["created_at_ticks"]) < 2**64
            and identity["witness"] == "original_windows_process_handle"
        ):
            failure["process_identity"] = dict(identity)
        native = getattr(error, "native_output", None)
        if (
            type(native) is dict
            and native.keys() <= {"stdout", "stderr"}
            and all(
                type(item) is dict
                and set(item) == {"bytes", "sha256", "capture_complete"}
                and type(item["bytes"]) is int
                and 0 <= item["bytes"] <= 16 * 1024 * 1024
                and type(item["sha256"]) is str
                and re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
                and type(item["capture_complete"]) is bool
                for item in native.values()
            )
        ):
            failure["native_output"] = {key: dict(item) for key, item in native.items()}
        receipt.setdefault("failed_worker", failure)
        receipt.setdefault("primary_failure", diagnostic(error))
        raise


def export_files(engine, descriptor, state, output, prefix):
    originals = {}
    with read_session(engine) as session:
        row, rebuilt, facts, account = common._read_verified(
            session, descriptor["chain"], "strategy"
        )
        document = account_exports.document(
            {**account, "name": account_views._name(session, row)}, rebuilt, facts
        )
        report = session.get(SimulationComparisonReport, state["current"]["comparison_report_id"])
        for kind in ("json", "csv"):
            for family, renderer, value in (
                ("strategy", account_exports.render, document),
                ("comparison", comparison_exports.render, report.payload),
            ):
                content = renderer(value, kind).content
                path = output / f"{prefix}-{family}.{kind}"
                with path.open("xb") as stream:
                    if stream.write(content) != len(content):
                        reject("ARTIFACT_INVALID")
                    stream.flush()
                    os.fsync(stream.fileno())
                expected = (
                    state["financial"]["strategy"]["export_hashes"][kind]
                    if family == "strategy"
                    else state["comparison_export_hashes"][kind]
                )
                if hashlib.sha256(content).hexdigest() != expected or path.read_bytes() != content:
                    reject("EXPORT_INVALID")
                originals[family + "." + kind] = content
    return originals


def source_workers(engine, lease, path, descriptor, output, receipt):
    deadline, started = time.monotonic() + SOURCE_SECONDS, utc_now()
    result, seen = None, set()
    receipt["source_runs"] = []
    for number in (1, 2, 3):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reject("SOURCE_DEADLINE")
        run = run_worker_once(
            lease.settings,
            path,
            logfile=output / f"worker-source-{number}.log",
            timeout=remaining,
            receipt=receipt,
        )
        quiet(engine)
        scan = scan_snapshot(engine, run)
        if scan["run_id"] in seen:
            reject("SCAN_INVALID")
        seen.add(scan["run_id"])
        receipt["source_runs"].append({**run, "scan": scan})
        with read_session(engine) as session:
            ready = checks.ready_to_audit(session, descriptor)
        if ready:
            current = financial(engine, descriptor, started)
            if result is not None and current != result:
                reject("RESTART_CHANGED_FINANCE")
            result = current
        if time.monotonic() >= deadline:
            reject("SOURCE_DEADLINE")
        stage(output, receipt, f"source_worker_{number}_finished")
    if result is None:
        reject("SOURCE_NOT_READY")
    return started, result


def archive_files(options, witness, output):
    root = files.open_root(options.root, now=utc_now())
    manifests = files.list_archives(root)
    if len(manifests) != 1 or manifests[0].backup_id != witness.created["backup_id"]:
        reject("ARCHIVE_INVALID")
    archive = files.read_archive(root, witness.created["backup_id"])
    result = {}
    for name in (*files.FILES.values(), "started.json", "manifest.json"):
        path = archive / name
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                size += len(block)
                digest.update(block)
        result[name] = {"bytes": size, "sha256": digest.hexdigest()}
    save(output / "backup-manifest.json", manifests[0].model_dump(mode="json"))
    return result


def target_worker(engine, target, path, descriptor, original_started, state, jobs, output, receipt):
    deadline = time.monotonic() + TARGET_SECONDS
    due = restored.max_due(jobs)
    if (due - utc_now()).total_seconds() >= TARGET_SECONDS - 90:
        reject("TARGET_WINDOW_INVALID")
    receipt["target_wait"] = {
        "started_at": utc_now().isoformat(),
        "original_max_due": due.isoformat(),
        "budget_seconds": TARGET_SECONDS,
    }
    stage(output, receipt, "waiting_original_financial_due")
    while utc_now() < due:
        if time.monotonic() >= deadline - 90:
            reject("TARGET_DEADLINE")
        time.sleep(min(1, max(0.01, (due - utc_now()).total_seconds())))
    receipt["target_wait"]["finished_at"] = utc_now().isoformat()
    check_id = common._enqueue_health(target.settings)
    quiet(engine)
    before = backup.snapshot(engine)
    with read_session(engine) as session:
        operations = restored.operational_snapshot(session)
        if restored.jobs_snapshot(session, descriptor) != jobs:
            reject("RESTORED_JOBS_CHANGED")
    save(output / "target-startup-catalog.json", before)
    save(output / "target-startup-operations.json", operations)
    stage(output, receipt, "target_worker_starting")
    run = run_worker_once(
        target.settings,
        path,
        logfile=output / "worker-target.log",
        timeout=min(90, deadline - time.monotonic()),
        receipt=receipt,
    )
    quiet(engine)
    receipt["target_run"] = {**run, "scan": scan_snapshot(engine, run)}
    final = financial(engine, descriptor, original_started)
    if final != state:
        reject("RESTORED_FINANCE_CHANGED")
    with read_session(engine) as session:
        after_operations = restored.operational_snapshot(session)
    after = backup.snapshot(engine)
    save(output / "target-final-operations.json", after_operations)
    save(output / "target-final-catalog.json", after)
    receipt["target_delta"] = restored.after_run(
        before,
        after,
        baseline_operations=operations,
        after_operations=after_operations,
        descriptor=descriptor,
        baseline_jobs=jobs,
        baseline_financial=state,
        target_started_at=run["started_at"],
        target_stopped_at=run["finished_at"],
        health_check_id=check_id,
        target_identity=receipt["target_identity"],
    )
    if time.monotonic() >= deadline:
        reject("TARGET_DEADLINE")
    return final


def run(output):
    admin = settings()
    if (
        not isinstance(output, Path)
        or not output.is_absolute()
        or output.parent != ROOT / "artifacts"
        or output.exists()
        or any(p.is_symlink() or p.is_junction() for p in (output, *output.parents))
    ):
        reject("OUTPUT_INVALID")
    anchor, token = utc_now(), uuid4().hex.upper()
    preview = fixture.chain.synthetic_times(fixture.chain.scenario(anchor, token))
    common.check_runtime_window(preview["next_close"], seconds=1500, now=anchor)
    files.open_root(output, create=True, now=anchor)
    receipt = {
        "contract": CONTRACT,
        "status": "unconfirmed",
        "schema_revision": HEAD,
        "started_at": anchor.isoformat(),
        "stages": [],
        "source_cleanup_confirmed": False,
        "target_cleanup_confirmed": False,
        "daily_services_changed": False,
        "scope": {
            "synthetic_test": True,
            "product_backup_restore": True,
            "normal_once_worker": True,
            "continuous_worker": False,
            "tcp_api": False,
            "browser": False,
            "real_permissions": False,
        },
    }
    witness = backup.BackupWitness()
    options = service.BackupSettings(
        enabled=True,
        root=output / "backups",
        pg_bin_dir=ROOT / ".tools/postgresql-17.11/pgsql/bin",
        restore_admin_url=admin_settings(admin).database_url,
    )
    try:
        stage(output, receipt, "source_creating")
        with (
            external_sources_disabled(),
            isolated_process_database(admin, preserve_on_error_codes=frozenset({UNKNOWN})) as lease,
        ):
            try:
                with checked_engine(lease.settings, receipt) as source:
                    receipt["source_identity"] = source_identity(source)
                    descriptor = prepare_source(source, anchor, token, receipt)
                    with read_session(source) as session:
                        fixture.seal_after_commit(session, descriptor)
                        initial = checks.financial_snapshot(
                            session, descriptor["chain"], complete=False
                        )
                    save(output / "fixture.json", descriptor)
                    save(output / "financial-initial.json", initial)
                    source_manifest = manifest(
                        output / "source-run", receipt["source_identity"], descriptor
                    )
                    original_started, state = source_workers(
                        source, lease, source_manifest, descriptor, output, receipt
                    )
                    save(output / "financial-source.json", state)
                    originals = export_files(source, descriptor, state, output, "source")
                    with read_session(source) as session:
                        jobs = restored.jobs_snapshot(session, descriptor)
                    save(output / "original-financial-jobs.json", jobs)
                    quiet(source)
                    before = backup.snapshot(source)
                    save(output / "source-before.json", before)
                    stage(output, receipt, "product_backup")
                    backup.create_backup(lease.settings, options, workspace=ROOT, witness=witness)
                    receipt["archive_files"] = archive_files(options, witness, output)
                    quiet(source)
                    if backup.snapshot(source) != before:
                        reject("SOURCE_CHANGED")
                    stage(output, receipt, "product_restore")
                    target = backup.restore_backup(options, workspace=ROOT, witness=witness)
                    with checked_engine(target.settings, receipt) as engine:
                        with read_session(engine) as session:
                            receipt["target_identity"] = backup.assert_target(session, target)
                        quiet(engine)
                        target_before = backup.snapshot(engine)
                        save(output / "target-before.json", target_before)
                        if (
                            target_before != before
                            or financial(engine, descriptor, original_started) != state
                        ):
                            reject("RESTORED_PREFIX_CHANGED")
                        if export_files(engine, descriptor, state, output, "restored") != originals:
                            reject("EXPORT_CHANGED")
                        with read_session(engine) as session:
                            if restored.jobs_snapshot(session, descriptor) != jobs:
                                reject("RESTORED_JOBS_CHANGED")
                        target_manifest = manifest(
                            output / "target-run",
                            receipt["source_identity"],
                            descriptor,
                            receipt["target_identity"],
                        )
                        final = target_worker(
                            engine,
                            target,
                            target_manifest,
                            descriptor,
                            original_started,
                            state,
                            jobs,
                            output,
                            receipt,
                        )
                        save(output / "financial-restored-final.json", final)
                        if (
                            export_files(engine, descriptor, final, output, "processed")
                            != originals
                        ):
                            reject("EXPORT_CHANGED")
                        with read_session(engine) as session:
                            backup.assert_target(
                                session, target, expected=receipt["target_identity"]
                            )
                        quiet(engine)
                    source_identity(source, receipt["source_identity"])
                    quiet(source)
                    source_final = backup.snapshot(source)
                    save(output / "source-final.json", source_final)
                    if (
                        source_final != before
                        or financial(source, descriptor, original_started) != state
                    ):
                        reject("SOURCE_CHANGED")
                    quiet(source)
                # Both parent engines have now closed successfully. The two
                # independent DROP operations still have separate outcomes.
                stage(output, receipt, "target_cleanup")
                cleanup = backup.cleanup_target(
                    admin_settings(admin),
                    witness,
                    expected_identity=receipt["target_identity"],
                    verified=True,
                )
                if cleanup.get("status") != "removed":
                    raise OutcomeUnconfirmed()
                receipt["target_cleanup_confirmed"] = True
                stage(output, receipt, "source_cleanup")
            except BaseException as error:
                receipt.setdefault("primary_failure", diagnostic(error))
                # Bridge any nested unknown before the source context exits.
                # A previously confirmed target removal cannot be undone.
                raise OutcomeUnconfirmed() from None
        receipt.update(status="passed", source_cleanup_confirmed=True)
    except BaseException as error:
        receipt.update(status="failed", terminal_failure=diagnostic(error))
        receipt.setdefault("primary_failure", diagnostic(error))
        if witness.owned_target is not None and not receipt["target_cleanup_confirmed"]:
            backup.cleanup_target(
                admin_settings(admin),
                witness,
                expected_identity=receipt.get("target_identity"),
                verified=False,
                primary=error,
            )
    receipt["product_backup"] = witness.public()
    receipt["finished_at"] = utc_now().isoformat()
    save(output / "receipt.json", receipt)
    return receipt
