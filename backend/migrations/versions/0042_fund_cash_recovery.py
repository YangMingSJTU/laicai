"""Append-only attempts and one-use future cash-source recovery intents."""

from alembic import op

revision = "0042_fund_cash_recovery"
down_revision = "0041_fund_cash_sources"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE fund_cash_recovery_events (
    id varchar(64) NOT NULL CONSTRAINT pk_fund_cash_recovery_events PRIMARY KEY,
    instrument_id varchar(64) NOT NULL
        CONSTRAINT fk_fund_cash_recovery_instrument REFERENCES instruments(id),
    ordinal bigint NOT NULL,
    previous_id varchar(64),
    kind varchar(8) NOT NULL,
    attempt_id varchar(32) NOT NULL,
    request_id varchar(32),
    event_digest varchar(64) NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT ck_fund_cash_recovery_events_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_fund_cash_recovery_events_exact_identity CHECK(instrument_id = 'XSHG:510300'),
    CONSTRAINT ck_fund_cash_recovery_events_ordinal_positive CHECK(ordinal > 0),
    CONSTRAINT ck_fund_cash_recovery_events_kind CHECK(kind IN ('started','rearmed','consumed')),
    CONSTRAINT ck_fund_cash_recovery_events_attempt_uuid CHECK(attempt_id ~ '^[0-9a-f]{32}$'),
    CONSTRAINT ck_fund_cash_recovery_events_event_hash CHECK(event_digest ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_fund_cash_recovery_events_predecessor
        CHECK((ordinal = 1 AND previous_id IS NULL) OR
              (ordinal > 1 AND previous_id IS NOT NULL AND previous_id ~ '^[0-9a-f]{64}$')),
    CONSTRAINT ck_fund_cash_recovery_events_request_uuid
        CHECK((kind = 'started' AND request_id IS NULL) OR
              (kind IN ('rearmed','consumed') AND request_id IS NOT NULL
               AND request_id ~ '^[0-9a-f]{32}$')),
    CONSTRAINT ck_fund_cash_recovery_events_payload_object CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_fund_cash_recovery_events_payload_size CHECK(pg_column_size(payload) <= 8192),
    CONSTRAINT uq_fund_cash_recovery_identity UNIQUE(id,instrument_id),
    CONSTRAINT uq_fund_cash_recovery_ordinal UNIQUE(instrument_id,ordinal),
    CONSTRAINT uq_fund_cash_recovery_successor UNIQUE(instrument_id,previous_id),
    CONSTRAINT uq_fund_cash_recovery_attempt_kind UNIQUE(kind,attempt_id),
    CONSTRAINT uq_fund_cash_recovery_request_kind UNIQUE(kind,request_id),
    CONSTRAINT fk_fund_cash_recovery_previous FOREIGN KEY(previous_id,instrument_id)
        REFERENCES fund_cash_recovery_events(id,instrument_id)
);
CREATE UNIQUE INDEX uq_fund_cash_recovery_root ON fund_cash_recovery_events(instrument_id)
    WHERE previous_id IS NULL;
CREATE FUNCTION reject_fund_cash_recovery_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'fund cash recovery history is immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON fund_cash_recovery_events
    FOR EACH ROW EXECUTE FUNCTION reject_fund_cash_recovery_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON fund_cash_recovery_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_fund_cash_recovery_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE fund_cash_recovery_events IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM fund_cash_recovery_events) THEN
        RAISE EXCEPTION 'cannot discard immutable fund cash recovery history';
    END IF;
END $$;
DROP TABLE fund_cash_recovery_events;
DROP FUNCTION reject_fund_cash_recovery_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
