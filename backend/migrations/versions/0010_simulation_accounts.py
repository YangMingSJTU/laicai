"""Freeze simulation openings and serialized command facts; keep heads rebuildable."""

from alembic import op

revision = "0010_simulation_accounts"
down_revision = "0009_predictions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE simulation_accounts (
            id varchar(36) PRIMARY KEY,
            release_id varchar(36) NOT NULL REFERENCES strategy_releases(id),
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            currency varchar(8) NOT NULL, data_mode varchar(16) NOT NULL,
            initial_cash numeric(38, 12) NOT NULL, created_at timestamptz NOT NULL,
            binding jsonb NOT NULL, binding_hash varchar(64) NOT NULL,
            revision integer NOT NULL, state_hash varchar(64) NOT NULL,
            projection jsonb NOT NULL, archived boolean NOT NULL DEFAULT false,
            CONSTRAINT simulation_initial_cash CHECK(initial_cash > 0),
            CONSTRAINT simulation_account_revision CHECK(revision >= 0),
            CONSTRAINT simulation_account_json
                CHECK(jsonb_typeof(binding) = 'object' AND jsonb_typeof(projection) = 'object'),
            CONSTRAINT simulation_fixture_only
                CHECK(data_mode = 'fixture' AND instrument_id LIKE 'TEST:%')
        );
        CREATE INDEX ix_simulation_accounts_release ON simulation_accounts(release_id);
        CREATE TABLE simulation_facts (
            id varchar(64) PRIMARY KEY,
            account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            sequence integer NOT NULL, command_key varchar(128) NOT NULL UNIQUE,
            operation varchar(16) NOT NULL, payload jsonb NOT NULL,
            payload_hash varchar(64) NOT NULL, processed_at timestamptz NOT NULL,
            event_id varchar(128) NOT NULL UNIQUE,
            previous_hash varchar(64) NOT NULL, result_hash varchar(64) NOT NULL,
            events jsonb NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(account_id, sequence),
            CONSTRAINT simulation_fact_sequence CHECK(sequence >= 1),
            CONSTRAINT simulation_fact_json
                CHECK(jsonb_typeof(payload) = 'object' AND jsonb_typeof(events) = 'array'),
            CONSTRAINT simulation_fact_operation
                CHECK(operation IN ('submit', 'cancel', 'state', 'archive'))
        );
        CREATE INDEX ix_simulation_facts_operation_time
            ON simulation_facts(operation, processed_at);
        CREATE TABLE simulation_commands (
            key varchar(128) PRIMARY KEY, request_hash varchar(64) NOT NULL,
            operation varchar(16) NOT NULL,
            account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            response jsonb NOT NULL, created_at timestamptz NOT NULL,
            CONSTRAINT simulation_command_json CHECK(jsonb_typeof(response) = 'object'),
            CONSTRAINT simulation_command_operation
                CHECK(operation IN ('open', 'submit', 'cancel', 'state', 'archive'))
        );
        CREATE INDEX ix_simulation_commands_account ON simulation_commands(account_id);
        CREATE FUNCTION preserve_simulation_opening() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'simulation account history cannot be deleted';
            END IF;
            -- Only disposable head/projection fields may change. New opening fields
            -- introduced by later migrations automatically remain protected.
            IF (to_jsonb(NEW) - ARRAY['revision', 'state_hash', 'projection', 'archived'])
                IS DISTINCT FROM
               (to_jsonb(OLD) - ARRAY['revision', 'state_hash', 'projection', 'archived']) THEN
                RAISE EXCEPTION 'simulation opening metadata is immutable';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER immutable_opening BEFORE UPDATE OR DELETE ON simulation_accounts
            FOR EACH ROW EXECUTE FUNCTION preserve_simulation_opening();
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON simulation_facts
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON simulation_commands
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE FUNCTION validate_simulation_fact_chain() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            opening simulation_accounts%ROWTYPE;
            previous simulation_facts%ROWTYPE;
        BEGIN
            -- The parent lock serializes independent command writers before inspecting
            -- the predecessor, including connections not using the application service.
            SELECT * INTO opening FROM simulation_accounts
                WHERE id = NEW.account_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'simulation fact requires an existing account';
            END IF;
            IF NEW.processed_at < opening.created_at THEN
                RAISE EXCEPTION 'simulation fact cannot precede account creation';
            END IF;
            SELECT * INTO previous FROM simulation_facts
                WHERE account_id = NEW.account_id ORDER BY sequence DESC LIMIT 1;
            IF NOT FOUND THEN
                IF NEW.sequence <> 1 OR NEW.previous_hash IS DISTINCT FROM opening.state_hash THEN
                    RAISE EXCEPTION 'simulation fact chain must start at the opening state';
                END IF;
            ELSE
                IF NEW.sequence <> previous.sequence + 1
                    OR NEW.previous_hash IS DISTINCT FROM previous.result_hash THEN
                    RAISE EXCEPTION 'simulation fact must extend its latest predecessor';
                END IF;
                IF NEW.processed_at < previous.processed_at THEN
                    RAISE EXCEPTION 'simulation fact processing time cannot move backwards';
                END IF;
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER simulation_fact_chain BEFORE INSERT ON simulation_facts
            FOR EACH ROW EXECUTE FUNCTION validate_simulation_fact_chain();
    """)


def downgrade() -> None:
    op.drop_table("simulation_commands")
    op.drop_table("simulation_facts")
    op.drop_table("simulation_accounts")
    op.execute("DROP FUNCTION validate_simulation_fact_chain()")
    op.execute("DROP FUNCTION preserve_simulation_opening()")
