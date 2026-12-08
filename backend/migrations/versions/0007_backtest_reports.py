"""Versioned historical runs, sealed execution inputs and immutable reports."""

from alembic import op

revision = "0007_backtest_reports"
down_revision = "0006_strategy_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE backtest_datasets (
            id varchar(64) PRIMARY KEY,
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            label varchar(160) NOT NULL, data_mode varchar(16) NOT NULL,
            input jsonb NOT NULL, evidence jsonb NOT NULL,
            derived_export_allowed boolean NOT NULL, created_at timestamptz NOT NULL,
            CHECK (data_mode IN ('fixture','real')),
            CHECK (data_mode <> 'fixture' OR instrument_id LIKE 'TEST:%')
        );
        CREATE TABLE backtest_runs (
            id varchar(36) PRIMARY KEY, idempotency_key varchar(128) NOT NULL UNIQUE,
            request_hash varchar(64) NOT NULL,
            release_id varchar(36) NOT NULL REFERENCES strategy_releases(id),
            dataset_id varchar(64) NOT NULL REFERENCES backtest_datasets(id),
            request jsonb NOT NULL, environment jsonb NOT NULL,
            status varchar(24) NOT NULL, reason_code varchar(64),
            attempt integer NOT NULL CHECK (attempt >= 0 AND attempt <= 3), token varchar(36),
            lease_until timestamptz, next_attempt_at timestamptz,
            created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
            report_id varchar(64) UNIQUE,
            CHECK (status IN ('queued','running','retry_wait','succeeded','failed','cancelled')),
            CHECK ((status = 'succeeded') = (report_id IS NOT NULL))
        );
        CREATE INDEX ix_backtest_runs_recovery ON backtest_runs(status,lease_until,next_attempt_at);
        CREATE TABLE backtest_attempts (
            run_id varchar(36) NOT NULL REFERENCES backtest_runs(id),
            number integer NOT NULL, token varchar(36) NOT NULL UNIQUE,
            status varchar(24) NOT NULL, queued_at timestamptz NOT NULL,
            started_at timestamptz, finished_at timestamptz, reason_code varchar(64),
            PRIMARY KEY (run_id,number)
        );
        CREATE TABLE backtest_reports (
            id varchar(64) PRIMARY KEY,
            run_id varchar(36) NOT NULL UNIQUE REFERENCES backtest_runs(id),
            payload jsonb NOT NULL, created_at timestamptz NOT NULL
        );
        ALTER TABLE backtest_runs ADD CONSTRAINT fk_backtest_runs_report
            FOREIGN KEY (report_id) REFERENCES backtest_reports(id);
        CREATE FUNCTION reject_backtest_history_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'backtest history is immutable'; END $$;
        CREATE TRIGGER seal_backtest_datasets BEFORE UPDATE OR DELETE ON backtest_datasets
            FOR EACH ROW EXECUTE FUNCTION reject_backtest_history_change();
        CREATE TRIGGER seal_backtest_reports BEFORE UPDATE OR DELETE ON backtest_reports
            FOR EACH ROW EXECUTE FUNCTION reject_backtest_history_change();
        CREATE FUNCTION protect_backtest_run() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'backtest runs are retained'; END IF;
            IF OLD.status IN ('succeeded','failed','cancelled') AND NEW IS DISTINCT FROM OLD THEN
                RAISE EXCEPTION 'finished backtest runs are immutable';
            END IF;
            IF ROW(NEW.id,NEW.idempotency_key,NEW.request_hash,NEW.release_id,NEW.dataset_id,
                   NEW.request,NEW.environment,NEW.created_at)
               IS DISTINCT FROM ROW(OLD.id,OLD.idempotency_key,OLD.request_hash,OLD.release_id,
                                    OLD.dataset_id,OLD.request,OLD.environment,OLD.created_at) THEN
                RAISE EXCEPTION 'backtest inputs are immutable';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER freeze_backtest_runs BEFORE UPDATE OR DELETE ON backtest_runs
            FOR EACH ROW EXECUTE FUNCTION protect_backtest_run();
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE backtest_runs DROP CONSTRAINT fk_backtest_runs_report")
    for table in ("backtest_reports", "backtest_attempts", "backtest_runs", "backtest_datasets"):
        op.drop_table(table)
    op.execute("DROP FUNCTION protect_backtest_run()")
    op.execute("DROP FUNCTION reject_backtest_history_change()")
