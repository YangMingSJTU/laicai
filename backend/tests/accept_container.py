"""Guarded T02 container probe; pipe into ``compose exec -T app python -``.

This private helper never starts a worker, applies migrations, deletes data, or
connects to host databases. Only ``enqueue`` writes two owned health jobs, in one
transaction after validating the otherwise unused isolated acceptance database.
"""

import argparse
import json
import os
import sys
from importlib.metadata import version
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.tasks import create_task_app

DATABASE = "laicai_test_container20261002"
CHECK_ID = "59df941f-9d67-4b67-a27b-66c6b4601002"
FLAGS = ("LAICAI_CONTAINER_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
REQUIRED_TABLES = {
    "alembic_version",
    "instruments",
    "platform_metadata",
    "worker_checks",
    "watchlist_items",
    "research_runs",
    "simulation_accounts",
    "simulation_facts",
    "simulation_commands",
    "confirmation_runs",
    "decision_windows",
    "account_valuations",
    "account_comparisons",
}


class AcceptanceError(RuntimeError):
    """Only fixed safe codes, never database URLs or row contents."""


def require_context(settings, environ, *, platform, container_marker):
    if platform != "linux" or not container_marker:
        raise AcceptanceError("CONTAINER_REQUIRED")
    if any(environ.get(flag) != "1" for flag in FLAGS):
        raise AcceptanceError("ISOLATION_FLAGS_REQUIRED")
    url = make_url(settings.require_database_url())
    if (
        url.drivername != "postgresql+psycopg"
        or url.host != "db"
        or url.port != 5432
        or url.database != DATABASE
        or url.username != "laicai"
        or not url.password
        or url.query
    ):
        raise AcceptanceError("ISOLATED_CONTAINER_DATABASE_REQUIRED")


def read_snapshot(connection):
    database, port = connection.execute("SELECT current_database(), inet_server_port()").fetchone()
    if (database, port) != (DATABASE, 5432):
        raise AcceptanceError("CONNECTED_DATABASE_MISMATCH")
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' "
            "AND left(tablename, length('procrastinate_')) <> 'procrastinate_' "
            "ORDER BY tablename"
        ).fetchall()
    ]
    if not REQUIRED_TABLES <= set(tables):
        raise AcceptanceError("BUSINESS_SCHEMA_MISSING")
    counts = {
        table: connection.execute(
            sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(table))
        ).fetchone()[0]
        for table in tables
    }
    candidates = connection.execute(
        "SELECT id, verification_status FROM instruments ORDER BY id"
    ).fetchall()
    metadata = connection.execute(
        "SELECT key, value FROM platform_metadata ORDER BY key"
    ).fetchall()
    checks = connection.execute("SELECT id, completed_at FROM worker_checks ORDER BY id").fetchall()
    jobs = connection.execute(
        "SELECT id, queue_name, task_name, status::text, args FROM procrastinate_jobs ORDER BY id"
    ).fetchall()
    snapshot = {
        "database": database,
        "server_port": port,
        "schema_revision": connection.execute("SELECT version_num FROM alembic_version").fetchone()[
            0
        ],
        "queue_package_version": version("procrastinate"),
        "metadata": [list(row) for row in metadata],
        "application_counts": counts,
        "candidates": [list(row) for row in candidates],
        "checks": [{"id": row[0], "completed_at": row[1].isoformat()} for row in checks],
        "jobs": [
            dict(zip(("id", "queue", "task", "status", "args"), row, strict=True)) for row in jobs
        ],
        "postgres_system_identifier": str(
            connection.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
        ),
        "user_trigger_count": connection.execute(
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal"
        ).fetchone()[0],
    }
    validate_owned_snapshot(snapshot)
    return snapshot


def validate_owned_snapshot(snapshot):
    if (snapshot["database"], snapshot["server_port"]) != (DATABASE, 5432):
        raise AcceptanceError("CONNECTED_DATABASE_MISMATCH")
    metadata = snapshot["metadata"]
    allowed_metadata = {
        "queue_schema_version": snapshot["queue_package_version"],
        # The ordinary worker records these even while the new database is empty.
        # Only the exact empty cursor is acceptable: never real issuance history.
        "prediction:issuance_cursor": "[]",
        "prediction:maturity_cursor": "[]",
    }
    if (
        snapshot["schema_revision"] != SCHEMA_REVISION
        or ["queue_schema_version", snapshot["queue_package_version"]] not in metadata
        or len({row[0] for row in metadata}) != len(metadata)
        or any(
            key not in allowed_metadata or allowed_metadata[key] != value for key, value in metadata
        )
    ):
        raise AcceptanceError("SCHEMA_VERSION_MISMATCH")
    counts = snapshot["application_counts"]
    if not REQUIRED_TABLES <= set(counts):
        raise AcceptanceError("BUSINESS_SCHEMA_MISSING")
    permitted = {"alembic_version": 1, "platform_metadata": len(metadata), "instruments": 1}
    if any(
        count != permitted.get(table, 0)
        for table, count in counts.items()
        if table != "worker_checks"
    ):
        raise AcceptanceError("UNEXPECTED_BUSINESS_DATA")
    if snapshot["candidates"] != [["XSHG:510300", "unverified"]]:
        raise AcceptanceError("UNEXPECTED_CATALOG_DATA")
    checks = snapshot["checks"]
    if (
        len(checks) > 1
        or counts["worker_checks"] != len(checks)
        or any(row["id"] != CHECK_ID for row in checks)
    ):
        raise AcceptanceError("UNOWNED_WORKER_RECEIPT")
    for job in snapshot["jobs"]:
        if (
            job["queue"] != "platform"
            or job["task"] != "platform.health_check"
            or job["args"] != {"check_id": CHECK_ID}
            or job["status"] not in {"todo", "doing", "succeeded"}
        ):
            raise AcceptanceError("UNEXPECTED_QUEUE_JOB")


def verify_progress(snapshot, expected_jobs, *, require_succeeded):
    validate_owned_snapshot(snapshot)
    if len(snapshot["jobs"]) != expected_jobs:
        raise AcceptanceError("JOB_COUNT_MISMATCH")
    if expected_jobs == 0 and snapshot["checks"]:
        raise AcceptanceError("FRESH_DATABASE_REQUIRED")
    if require_succeeded and expected_jobs:
        if any(job["status"] != "succeeded" for job in snapshot["jobs"]):
            raise AcceptanceError("JOBS_NOT_FINISHED")
        if len(snapshot["checks"]) != 1:
            raise AcceptanceError("IDEMPOTENT_RECEIPT_MISSING")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, choices=("snapshot", "enqueue"))
    parser.add_argument("--expected-jobs", required=True, type=int, choices=(0, 2, 4, 6, 8))
    parser.add_argument("--require-succeeded", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = Settings()
        require_context(
            settings,
            os.environ,
            platform=sys.platform,
            container_marker=Path("/.dockerenv").is_file(),
        )
        with psycopg.connect(settings.psycopg_conninfo(), connect_timeout=3) as connection:
            connection.execute("SET LOCAL statement_timeout = '5s'")
            if args.stage == "snapshot":
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            else:
                # Serialize this helper only; the production worker remains independent.
                connection.execute("SELECT pg_advisory_xact_lock(2026100202)")
            before = read_snapshot(connection)
            verify_progress(
                before,
                args.expected_jobs,
                require_succeeded=args.require_succeeded or args.stage == "enqueue",
            )
            if args.stage == "enqueue":
                task_app = create_task_app(settings, synchronous=True)
                task = task_app.tasks["platform.health_check"].configure(connection=connection)
                job_ids = [task.defer(check_id=CHECK_ID), task.defer(check_id=CHECK_ID)]
                result = {"stage": "enqueued", "check_id": CHECK_ID, "job_ids": job_ids}
            else:
                result = {"stage": "snapshot", **before}
        print(json.dumps({"verified": True, **result}, sort_keys=True))
        return 0
    except AcceptanceError as exc:
        print(json.dumps({"verified": False, "code": str(exc)}))
    except Exception:
        print(json.dumps({"verified": False, "code": "CONTAINER_ACCEPTANCE_FAILED"}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
