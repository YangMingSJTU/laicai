"""Bind future account decisions to explicit calendars and immutable resume epochs."""

from alembic import op

revision = "0012_decision_windows"
down_revision = "0011_simulation_confirmation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE simulation_facts DROP CONSTRAINT simulation_fact_operation;
        ALTER TABLE simulation_facts ADD CONSTRAINT simulation_fact_operation
            CHECK(operation IN ('submit', 'cancel', 'state', 'archive', 'confirm', 'resume'));
        ALTER TABLE simulation_commands DROP CONSTRAINT simulation_command_operation;
        ALTER TABLE simulation_commands ADD CONSTRAINT simulation_command_operation
            CHECK(operation IN
                ('open', 'submit', 'cancel', 'state', 'archive', 'confirm', 'resume'));
        CREATE TABLE decision_windows (
            id varchar(64) PRIMARY KEY,
            account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            resume_fact_id varchar(64) NOT NULL REFERENCES simulation_facts(id),
            release_id varchar(36) NOT NULL REFERENCES strategy_releases(id),
            calendar jsonb NOT NULL, calendar_hash varchar(64) NOT NULL,
            decision_close timestamptz NOT NULL,
            window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
            opens_at timestamptz NOT NULL, execution_closes_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL, status varchar(24) NOT NULL,
            next_check_at timestamptz, last_checked_at timestamptz,
            reason_code varchar(64), order_id varchar(64),
            UNIQUE(account_id, resume_fact_id, decision_close),
            CONSTRAINT decision_window_calendar_json CHECK(jsonb_typeof(calendar) = 'object'),
            CONSTRAINT decision_window_chronology CHECK(
                created_at < decision_close AND decision_close <= window_start
                AND window_start < window_end AND window_end <= opens_at
                AND opens_at < execution_closes_at
            ),
            CONSTRAINT decision_window_status CHECK(status IN
                ('waiting', 'waiting_input', 'submitted', 'no_trade', 'missed',
                 'blocked', 'superseded', 'coverage_missing'))
        );
        CREATE INDEX ix_decision_windows_due ON decision_windows(next_check_at, id);
        CREATE INDEX ix_decision_windows_account ON decision_windows(account_id, decision_close);
        CREATE FUNCTION preserve_decision_window_binding() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'decision window history cannot be deleted';
            END IF;
            IF (to_jsonb(NEW) - ARRAY[
                    'status', 'next_check_at', 'last_checked_at', 'reason_code', 'order_id'])
                IS DISTINCT FROM
               (to_jsonb(OLD) - ARRAY[
                    'status', 'next_check_at', 'last_checked_at', 'reason_code', 'order_id']) THEN
                RAISE EXCEPTION 'decision window binding is immutable';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER immutable_decision_window_binding BEFORE UPDATE OR DELETE ON decision_windows
            FOR EACH ROW EXECUTE FUNCTION preserve_decision_window_binding();
        CREATE FUNCTION validate_decision_window_epoch() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM simulation_accounts a JOIN simulation_facts f ON f.account_id = a.id
                WHERE a.id = NEW.account_id AND a.release_id = NEW.release_id
                    AND f.id = NEW.resume_fact_id AND f.operation = 'resume'
                    AND f.processed_at <= NEW.created_at
            ) THEN
                RAISE EXCEPTION 'decision window requires its own account resume epoch';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER decision_window_epoch BEFORE INSERT ON decision_windows
            FOR EACH ROW EXECUTE FUNCTION validate_decision_window_epoch();
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM decision_windows)
                OR EXISTS (SELECT 1 FROM simulation_facts WHERE operation = 'resume')
                OR EXISTS (SELECT 1 FROM simulation_commands WHERE operation = 'resume') THEN
                RAISE EXCEPTION 'cannot downgrade persisted resume or decision history';
            END IF;
        END $$;
    """)
    op.drop_table("decision_windows")
    op.execute("DROP FUNCTION preserve_decision_window_binding()")
    op.execute("DROP FUNCTION validate_decision_window_epoch()")
    op.execute("""
        ALTER TABLE simulation_facts DROP CONSTRAINT simulation_fact_operation;
        ALTER TABLE simulation_facts ADD CONSTRAINT simulation_fact_operation
            CHECK(operation IN ('submit', 'cancel', 'state', 'archive', 'confirm'));
        ALTER TABLE simulation_commands DROP CONSTRAINT simulation_command_operation;
        ALTER TABLE simulation_commands ADD CONSTRAINT simulation_command_operation
            CHECK(operation IN ('open', 'submit', 'cancel', 'state', 'archive', 'confirm'));
    """)
