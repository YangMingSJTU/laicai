"""Independent append-only official regular-session source reference."""

from alembic import op

revision = "0044_exchange_schedule"
down_revision = "0043_security_audit"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE market_exchange_schedule_receipts (
    id varchar(64) NOT NULL CONSTRAINT pk_market_exchange_schedule_receipts PRIMARY KEY,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    CONSTRAINT ck_market_exchange_schedule_receipts_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_market_exchange_schedule_receipts_recorded_finite CHECK(isfinite(recorded_at)),
    CONSTRAINT ck_market_exchange_schedule_receipts_payload_object
        CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_market_exchange_schedule_receipts_payload_size
        CHECK(octet_length(payload::text) <= 1048576)
);
CREATE INDEX ix_market_exchange_schedule_receipts_latest
    ON market_exchange_schedule_receipts (recorded_at, id);

CREATE FUNCTION reject_exchange_schedule_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'exchange schedule source history is immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON market_exchange_schedule_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_exchange_schedule_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON market_exchange_schedule_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_exchange_schedule_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE market_exchange_schedule_receipts IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM market_exchange_schedule_receipts) THEN
        RAISE EXCEPTION 'cannot discard immutable exchange schedule source history';
    END IF;
END $$;
DROP TABLE market_exchange_schedule_receipts;
DROP FUNCTION reject_exchange_schedule_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
