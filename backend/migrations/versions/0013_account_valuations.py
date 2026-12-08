"""Append independent valuation reports and rebuildable per-account scan state."""

from alembic import op

revision = "0013_account_valuations"
down_revision = "0012_decision_windows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE account_valuations (
            id varchar(64) PRIMARY KEY,
            account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            account_revision integer NOT NULL,
            state_hash varchar(64) NOT NULL, binding_hash varchar(64) NOT NULL,
            last_fact_id varchar(64) REFERENCES simulation_facts(id),
            as_of timestamptz NOT NULL, known_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL,
            account_payload jsonb NOT NULL, inputs jsonb NOT NULL, input_hash varchar(64) NOT NULL,
            manifest jsonb NOT NULL, manifest_hash varchar(64) NOT NULL,
            payload jsonb NOT NULL, payload_hash varchar(64) NOT NULL, status varchar(16) NOT NULL,
            CONSTRAINT valuation_semantic_identity UNIQUE
                (account_id, account_revision, state_hash, binding_hash, as_of,
                 input_hash, manifest_hash),
            CONSTRAINT valuation_revision CHECK(account_revision >= 0),
            CONSTRAINT valuation_anchor CHECK((account_revision = 0) = (last_fact_id IS NULL)),
            CONSTRAINT valuation_chronology CHECK(as_of <= known_at AND known_at <= recorded_at),
            CONSTRAINT valuation_status CHECK(status IN ('complete', 'incomplete')),
            CONSTRAINT valuation_json CHECK(
                jsonb_typeof(account_payload) = 'object' AND jsonb_typeof(inputs) = 'object'
                AND jsonb_typeof(manifest) = 'object' AND jsonb_typeof(payload) = 'object'
            )
        );
        CREATE INDEX ix_account_valuations_account_time
            ON account_valuations(account_id, as_of, recorded_at);
        CREATE FUNCTION preserve_account_valuation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'account valuation reports are immutable';
        END $$;
        CREATE TRIGGER immutable_account_valuation BEFORE UPDATE OR DELETE ON account_valuations
            FOR EACH ROW EXECUTE FUNCTION preserve_account_valuation();
        CREATE FUNCTION validate_account_valuation_anchor() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM simulation_accounts a WHERE a.id = NEW.account_id
                    AND a.binding_hash = NEW.binding_hash AND a.created_at <= NEW.as_of
            ) THEN
                RAISE EXCEPTION 'valuation account binding is invalid';
            END IF;
            IF NEW.account_revision > 0 AND NOT EXISTS (
                SELECT 1 FROM simulation_facts f WHERE f.id = NEW.last_fact_id
                    AND f.account_id = NEW.account_id AND f.sequence = NEW.account_revision
                    AND f.result_hash = NEW.state_hash AND f.processed_at <= NEW.known_at
            ) THEN
                RAISE EXCEPTION 'valuation requires its own complete fact prefix anchor';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER account_valuation_anchor BEFORE INSERT ON account_valuations
            FOR EACH ROW EXECUTE FUNCTION validate_account_valuation_anchor();
        CREATE TABLE valuation_jobs (
            account_id varchar(36) PRIMARY KEY REFERENCES simulation_accounts(id),
            last_seen_revision integer, last_input_hash varchar(64),
            last_report_id varchar(64) REFERENCES account_valuations(id),
            next_check_at timestamptz NOT NULL, last_checked_at timestamptz,
            status varchar(16) NOT NULL, reason_code varchar(64),
            CONSTRAINT valuation_job_revision
                CHECK(last_seen_revision IS NULL OR last_seen_revision >= 0),
            CONSTRAINT valuation_job_status
                CHECK(status IN ('waiting', 'ready', 'incomplete', 'blocked')),
            CONSTRAINT valuation_job_chronology
                CHECK(last_checked_at IS NULL OR last_checked_at <= next_check_at)
        );
        CREATE INDEX ix_valuation_jobs_due ON valuation_jobs(next_check_at, account_id);
        CREATE FUNCTION validate_valuation_job_report() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.last_report_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM account_valuations v WHERE v.id = NEW.last_report_id
                    AND v.account_id = NEW.account_id
                    AND v.account_revision <= NEW.last_seen_revision
            ) THEN
                RAISE EXCEPTION 'valuation job report must belong to its account';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER valuation_job_report BEFORE INSERT OR UPDATE ON valuation_jobs
            FOR EACH ROW EXECUTE FUNCTION validate_valuation_job_report();
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM account_valuations) THEN
                RAISE EXCEPTION 'cannot downgrade immutable valuation history';
            END IF;
        END $$;
    """)
    op.drop_table("valuation_jobs")
    op.execute("DROP FUNCTION validate_valuation_job_report()")
    op.drop_table("account_valuations")
    op.execute("DROP FUNCTION validate_account_valuation_anchor()")
    op.execute("DROP FUNCTION preserve_account_valuation()")
