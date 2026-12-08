"""Freeze explicit opening receipts and persist fenced confirmation delivery state."""

from alembic import op

revision = "0011_simulation_confirmation"
down_revision = "0010_simulation_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE simulation_facts DROP CONSTRAINT simulation_fact_operation;
        ALTER TABLE simulation_facts ADD CONSTRAINT simulation_fact_operation
            CHECK(operation IN ('submit', 'cancel', 'state', 'archive', 'confirm'));
        ALTER TABLE simulation_commands DROP CONSTRAINT simulation_command_operation;
        ALTER TABLE simulation_commands ADD CONSTRAINT simulation_command_operation
            CHECK(operation IN ('open', 'submit', 'cancel', 'state', 'archive', 'confirm'));
        CREATE TABLE simulation_open_evidence (
            id varchar(64) PRIMARY KEY,
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            data_mode varchar(16) NOT NULL, source_id varchar(128) NOT NULL,
            opens_at timestamptz NOT NULL, available_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL, input_hash varchar(64) NOT NULL,
            payload jsonb NOT NULL,
            CONSTRAINT simulation_open_fixture_only
                CHECK(data_mode = 'fixture' AND instrument_id LIKE 'TEST:%'),
            CONSTRAINT simulation_open_json CHECK(jsonb_typeof(payload) = 'object'),
            CONSTRAINT simulation_open_availability CHECK(opens_at <= available_at)
        );
        CREATE INDEX ix_simulation_open_identity_time
            ON simulation_open_evidence(instrument_id, opens_at, available_at);
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON simulation_open_evidence
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE TABLE confirmation_runs (
            id varchar(36) PRIMARY KEY,
            account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            order_id varchar(64) NOT NULL UNIQUE,
            submit_fact_id varchar(64) NOT NULL UNIQUE REFERENCES simulation_facts(id),
            due_at timestamptz NOT NULL, status varchar(24) NOT NULL,
            attempt integer NOT NULL, token varchar(36), lease_until timestamptz,
            next_attempt_at timestamptz, reason_code varchar(64),
            last_evidence_id varchar(64) REFERENCES simulation_open_evidence(id),
            created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
            CONSTRAINT confirmation_run_attempt CHECK(attempt >= 0),
            CONSTRAINT confirmation_run_status CHECK(status IN
                ('waiting', 'queued', 'running', 'retry_wait', 'waiting_evidence',
                 'succeeded', 'failed')),
            CONSTRAINT confirmation_run_due CHECK(created_at <= due_at)
        );
        CREATE INDEX ix_confirmation_runs_due ON confirmation_runs(status, next_attempt_at, due_at);
        CREATE INDEX ix_confirmation_runs_account ON confirmation_runs(account_id);
        CREATE TABLE confirmation_attempts (
            run_id varchar(36) NOT NULL REFERENCES confirmation_runs(id),
            number integer NOT NULL, token varchar(36) NOT NULL, status varchar(24) NOT NULL,
            queued_at timestamptz NOT NULL, started_at timestamptz, finished_at timestamptz,
            reason_code varchar(64),
            evidence_id varchar(64) REFERENCES simulation_open_evidence(id),
            PRIMARY KEY(run_id, number),
            CONSTRAINT confirmation_attempt_number CHECK(number >= 1),
            CONSTRAINT confirmation_attempt_status CHECK(status IN
                ('queued', 'running', 'waiting_evidence', 'succeeded', 'failed', 'expired'))
        );
        CREATE FUNCTION preserve_confirmation_binding() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'confirmation run history cannot be deleted';
            END IF;
            IF ROW(NEW.id, NEW.account_id, NEW.order_id,
                   NEW.submit_fact_id, NEW.due_at, NEW.created_at)
                IS DISTINCT FROM
               ROW(OLD.id, OLD.account_id, OLD.order_id,
                   OLD.submit_fact_id, OLD.due_at, OLD.created_at)
            THEN
                RAISE EXCEPTION 'confirmation run binding is immutable';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER immutable_confirmation_binding BEFORE UPDATE OR DELETE ON confirmation_runs
            FOR EACH ROW EXECUTE FUNCTION preserve_confirmation_binding();
    """)


def downgrade() -> None:
    # An intentional downgrade must not erase immutable confirmation facts.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM simulation_facts WHERE operation = 'confirm')
                OR EXISTS (SELECT 1 FROM simulation_commands WHERE operation = 'confirm')
                OR EXISTS (SELECT 1 FROM simulation_open_evidence)
                OR EXISTS (SELECT 1 FROM confirmation_runs) THEN
                RAISE EXCEPTION 'cannot downgrade persisted confirmation history';
            END IF;
        END $$;
    """)
    op.drop_table("confirmation_attempts")
    op.drop_table("confirmation_runs")
    op.drop_table("simulation_open_evidence")
    op.execute("DROP FUNCTION preserve_confirmation_binding()")
    op.execute("""
        ALTER TABLE simulation_facts DROP CONSTRAINT simulation_fact_operation;
        ALTER TABLE simulation_facts ADD CONSTRAINT simulation_fact_operation
            CHECK(operation IN ('submit', 'cancel', 'state', 'archive'));
        ALTER TABLE simulation_commands DROP CONSTRAINT simulation_command_operation;
        ALTER TABLE simulation_commands ADD CONSTRAINT simulation_command_operation
            CHECK(operation IN ('open', 'submit', 'cancel', 'state', 'archive'));
    """)
