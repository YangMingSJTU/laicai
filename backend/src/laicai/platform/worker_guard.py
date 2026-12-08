"""Reject unsupported databases before any single-version worker starts.

This read-only operational check complements the financial services' per-account
binding checks. It does not migrate, rewrite or reinterpret existing accounts.
"""

import json

from sqlalchemy import text

from laicai.platform.health import SCHEMA_REVISION


class WorkerRejected(ValueError):
    """Expose only a fixed reason code, never connection or account details."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _environment_manifest() -> dict:
    from laicai.execution.accounts import environment_manifest

    return environment_manifest()


def assert_worker_safe(engine, *, research_only: bool = False) -> None:
    """Require this database schema, plus matching accounts for simulation work.

    Old experiment databases are not supported, even if someone has changed their
    schema label. Keep research-only operation separate from simulation queues.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            if connection.scalar(text("SELECT current_database()")) != engine.url.database:
                raise WorkerRejected("WORKER_DATABASE_IDENTITY_MISMATCH")
            revisions = (
                connection.execute(text("SELECT version_num FROM public.alembic_version"))
                .scalars()
                .all()
            )
            if revisions != [SCHEMA_REVISION]:
                raise WorkerRejected("WORKER_SCHEMA_UNSUPPORTED")
            if (
                connection.scalar(text("SELECT to_regclass('public.runtime_database_identity')"))
                is not None
            ):
                raise WorkerRejected("WORKER_EXPERIMENT_DATABASE_UNSUPPORTED")
            if research_only:
                return
            manifest = _environment_manifest()
            if connection.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM public.simulation_accounts "
                    "WHERE binding->'environment' IS DISTINCT FROM CAST(:manifest AS jsonb))"
                ),
                {"manifest": json.dumps(manifest, sort_keys=True, separators=(",", ":"))},
            ):
                raise WorkerRejected("WORKER_ACCOUNT_ENVIRONMENT_MISMATCH")
    except WorkerRejected:
        raise
    except Exception:
        raise WorkerRejected("WORKER_SAFETY_CHECK_UNAVAILABLE") from None
