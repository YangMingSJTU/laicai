"""Account-bound corporate-action receipts and independent bounded scheduling."""

from alembic import op

revision = "0015_corporate_actions"
down_revision = "0014_valuation_sequence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE simulation_action_evidence (
            id varchar(64) PRIMARY KEY,
            account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            currency varchar(8) NOT NULL, source_id varchar(128) NOT NULL,
            data_mode varchar(16) NOT NULL,
            covered_from timestamptz NOT NULL, covered_through timestamptz NOT NULL,
            available_at timestamptz NOT NULL, recorded_at timestamptz NOT NULL,
            input_hash varchar(64) NOT NULL, payload jsonb NOT NULL,
            CONSTRAINT action_evidence_fixture
                CHECK(data_mode = 'fixture' AND instrument_id LIKE 'TEST:%'),
            CONSTRAINT action_evidence_chronology
                CHECK(covered_from <= covered_through AND available_at <= recorded_at),
            CONSTRAINT action_evidence_json CHECK(jsonb_typeof(payload) = 'object'),
            CONSTRAINT action_evidence_hashes
                CHECK(id ~ '^[0-9a-f]{64}$' AND input_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT action_evidence_source CHECK(length(btrim(source_id)) > 0)
        );
        CREATE INDEX ix_action_evidence_account
            ON simulation_action_evidence(account_id, recorded_at, id);
        CREATE TRIGGER immutable_action_evidence BEFORE UPDATE OR DELETE
            ON simulation_action_evidence
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE FUNCTION validate_action_evidence_account() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM simulation_accounts a WHERE a.id = NEW.account_id
                    AND a.instrument_id = NEW.instrument_id AND a.currency = NEW.currency
                    AND a.data_mode = NEW.data_mode
            ) THEN
                RAISE EXCEPTION 'action evidence must bind its own account identity';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER action_evidence_account BEFORE INSERT ON simulation_action_evidence
            FOR EACH ROW EXECUTE FUNCTION validate_action_evidence_account();
        CREATE TABLE action_jobs (
            account_id varchar(36) PRIMARY KEY REFERENCES simulation_accounts(id),
            last_seen_revision integer, last_input_hash varchar(64),
            next_check_at timestamptz NOT NULL, last_checked_at timestamptz,
            status varchar(16) NOT NULL, reason_code varchar(64),
            CONSTRAINT action_job_revision
                CHECK(last_seen_revision IS NULL OR last_seen_revision >= 0),
            CONSTRAINT action_job_status CHECK(status IN ('waiting', 'ready', 'blocked')),
            CONSTRAINT action_job_chronology
                CHECK(last_checked_at IS NULL OR last_checked_at <= next_check_at),
            CONSTRAINT action_job_input_hash
                CHECK(last_input_hash IS NULL OR last_input_hash ~ '^[0-9a-f]{64}$')
        );
        CREATE INDEX ix_action_jobs_due ON action_jobs(next_check_at, account_id);
        ALTER TABLE simulation_facts DROP CONSTRAINT simulation_fact_operation;
        ALTER TABLE simulation_facts ADD CONSTRAINT simulation_fact_operation
            CHECK(operation IN
                ('submit', 'cancel', 'state', 'archive', 'confirm', 'resume', 'action'));
        ALTER TABLE simulation_commands DROP CONSTRAINT simulation_command_operation;
        ALTER TABLE simulation_commands ADD CONSTRAINT simulation_command_operation
            CHECK(operation IN
                ('open', 'submit', 'cancel', 'state', 'archive', 'confirm', 'resume', 'action'));
        ALTER TABLE simulation_facts ADD CONSTRAINT simulation_action_payload CHECK(
            operation <> 'action' OR COALESCE(
                jsonb_typeof(payload->'action_key') = 'string'
                AND length(btrim(payload->>'action_key')) > 0
                AND jsonb_typeof(payload->'phase') = 'string'
                AND payload->>'phase' IN ('record', 'accrue', 'pay', 'split')
                AND jsonb_typeof(payload->'terms_hash') = 'string'
                AND payload->>'terms_hash' ~ '^[0-9a-f]{64}$', FALSE)
        );
        CREATE UNIQUE INDEX uq_simulation_action_phase ON simulation_facts
            (account_id, (payload->>'action_key'), (payload->>'phase'))
            WHERE operation = 'action';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM simulation_action_evidence)
                OR EXISTS (SELECT 1 FROM simulation_facts WHERE operation = 'action')
                OR EXISTS (SELECT 1 FROM simulation_commands WHERE operation = 'action') THEN
                RAISE EXCEPTION 'cannot downgrade immutable corporate-action history';
            END IF;
        END $$;
        DROP INDEX uq_simulation_action_phase;
        ALTER TABLE simulation_facts DROP CONSTRAINT simulation_action_payload;
        ALTER TABLE simulation_facts DROP CONSTRAINT simulation_fact_operation;
        ALTER TABLE simulation_facts ADD CONSTRAINT simulation_fact_operation
            CHECK(operation IN ('submit', 'cancel', 'state', 'archive', 'confirm', 'resume'));
        ALTER TABLE simulation_commands DROP CONSTRAINT simulation_command_operation;
        ALTER TABLE simulation_commands ADD CONSTRAINT simulation_command_operation
            CHECK(operation IN
                ('open', 'submit', 'cancel', 'state', 'archive', 'confirm', 'resume'));
        DROP TABLE action_jobs;
        DROP TABLE simulation_action_evidence;
        DROP FUNCTION validate_action_evidence_account();
    """)
