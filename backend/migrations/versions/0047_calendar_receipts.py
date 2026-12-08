"""Append independent metadata receipts without rewriting sealed calendars."""

from alembic import op

revision = "0047_calendar_receipts"
down_revision = "0046_forward_simulation"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE market_calendar_collection_receipts (
    id varchar(64) NOT NULL CONSTRAINT pk_market_calendar_collection_receipts PRIMARY KEY,
    calendar_snapshot_id varchar(64) NOT NULL,
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    CONSTRAINT fk_market_calendar_receipt_snapshot
        FOREIGN KEY(calendar_snapshot_id) REFERENCES calendar_snapshots(id) ON DELETE RESTRICT,
    CONSTRAINT ck_market_calendar_collection_receipts_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_market_calendar_collection_receipts_calendar_id_hash
        CHECK(calendar_snapshot_id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_market_calendar_collection_receipts_registered_finite
        CHECK(isfinite(registered_at)),
    CONSTRAINT ck_market_calendar_collection_receipts_payload_object
        CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_market_calendar_collection_receipts_payload_size
        CHECK(octet_length(payload::text) <= 4194304)
);
CREATE INDEX ix_market_calendar_receipts_calendar
    ON market_calendar_collection_receipts (calendar_snapshot_id, registered_at, id);

CREATE FUNCTION reject_calendar_collection_receipt_rewrite()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'calendar collection receipt history is immutable'; END $$;
CREATE TRIGGER immutable_history
    BEFORE UPDATE OR DELETE ON market_calendar_collection_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_calendar_collection_receipt_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON market_calendar_collection_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_calendar_collection_receipt_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE market_calendar_collection_receipts IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM market_calendar_collection_receipts) THEN
        RAISE EXCEPTION 'cannot discard immutable calendar collection receipt history';
    END IF;
END $$;
DROP TABLE market_calendar_collection_receipts;
DROP FUNCTION reject_calendar_collection_receipt_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
