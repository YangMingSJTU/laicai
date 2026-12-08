"""Persistent business windows and fenced attempts, separate from queue delivery."""

from alembic import op

revision = "0004_research_runs"
down_revision = "0003_observation_pipeline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE research_runs (
            id varchar(36) PRIMARY KEY, idempotency_key varchar(64) NOT NULL UNIQUE,
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            source_id varchar(128) NOT NULL, decision_date date NOT NULL,
            kind varchar(32) NOT NULL, data_mode varchar(16) NOT NULL, request jsonb NOT NULL,
            window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
            created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
            next_attempt_at timestamptz, lease_until timestamptz,
            status varchar(24) NOT NULL, reason_code varchar(64), attempt integer NOT NULL,
            attempt_token varchar(36),
            observation_id varchar(64) REFERENCES observations(id),
            snapshot_id varchar(64) REFERENCES data_snapshots(id),
            CONSTRAINT ck_research_runs_window_order CHECK (window_start <= window_end),
            CONSTRAINT ck_research_runs_attempt_positive CHECK (attempt >= 0),
            CONSTRAINT ck_research_runs_status CHECK
                (status IN ('queued','running','retry_wait','succeeded',
                            'failed','missed','blocked')),
            CHECK (data_mode IN ('real','fixture')),
            CHECK (kind IN ('formal','initialization','backfill','revision'))
        )
    """)
    op.execute("""
        CREATE INDEX ix_research_runs_scan ON research_runs(status, next_attempt_at, lease_until)
    """)
    op.execute("""
        CREATE TABLE research_attempts (
            run_id varchar(36) NOT NULL REFERENCES research_runs(id), number integer NOT NULL,
            token varchar(36) NOT NULL UNIQUE, queued_at timestamptz NOT NULL,
            started_at timestamptz, finished_at timestamptz, status varchar(24) NOT NULL,
            reason_code varchar(64), queue_job_id bigint NOT NULL,
            PRIMARY KEY (run_id, number)
        )
    """)


def downgrade() -> None:
    op.drop_table("research_attempts")
    op.drop_table("research_runs")
