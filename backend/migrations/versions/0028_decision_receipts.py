"""Immutable registered no-trade consumption, independent of financial balances."""

from alembic import op

revision = "0028_decision_receipts"
down_revision = "0027_fund_distributions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE decision_windows ADD COLUMN successor_reason_code varchar(64)
            CHECK(successor_reason_code IS NULL OR successor_reason_code = 'NEXT_COVERAGE_MISSING');
        CREATE OR REPLACE FUNCTION preserve_decision_window_binding()
            RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'decision window history cannot be deleted';
            END IF;
            IF (to_jsonb(NEW) - ARRAY[
                    'status', 'next_check_at', 'last_checked_at', 'reason_code', 'order_id',
                    'successor_reason_code'])
                IS DISTINCT FROM
               (to_jsonb(OLD) - ARRAY[
                    'status', 'next_check_at', 'last_checked_at', 'reason_code', 'order_id',
                    'successor_reason_code']) THEN
                RAISE EXCEPTION 'decision window binding is immutable';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TABLE decision_receipts (
            id varchar(64) PRIMARY KEY,
            sequence bigint GENERATED ALWAYS AS IDENTITY NOT NULL,
            account_id varchar(36) NOT NULL REFERENCES simulation_accounts(id),
            window_id varchar(64) NOT NULL REFERENCES decision_windows(id),
            resume_fact_id varchar(64) NOT NULL REFERENCES simulation_facts(id),
            release_id varchar(36) NOT NULL REFERENCES strategy_releases(id),
            registered_observation_id varchar(64) NOT NULL REFERENCES strategy_observations(id),
            decision_close timestamptz NOT NULL,
            consumed_at timestamptz NOT NULL,
            account_revision integer NOT NULL,
            head_fact_id varchar(64) NOT NULL REFERENCES simulation_facts(id),
            state_hash varchar(64) NOT NULL,
            payload jsonb NOT NULL,
            CONSTRAINT decision_receipt_sequence UNIQUE(sequence),
            CONSTRAINT decision_receipt_window UNIQUE(window_id),
            CONSTRAINT decision_receipt_close UNIQUE(account_id,decision_close),
            CONSTRAINT decision_receipt_id CHECK(id ~ '^[0-9a-f]{64}$'),
            CONSTRAINT decision_receipt_state_hash CHECK(state_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT decision_receipt_revision CHECK(account_revision >= 1),
            CONSTRAINT decision_receipt_chronology CHECK(decision_close < consumed_at),
            CONSTRAINT decision_receipt_payload CHECK(jsonb_typeof(payload) = 'object')
        );
        CREATE INDEX ix_decision_receipts_account_sequence
            ON decision_receipts(account_id,sequence);
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON decision_receipts
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM decision_receipts) THEN
                RAISE EXCEPTION 'cannot discard immutable decision consumption receipts';
            END IF;
        END $$;
        DROP TABLE decision_receipts;
        ALTER TABLE decision_windows DROP COLUMN successor_reason_code;
        CREATE OR REPLACE FUNCTION preserve_decision_window_binding()
            RETURNS trigger LANGUAGE plpgsql AS $$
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
    """)
