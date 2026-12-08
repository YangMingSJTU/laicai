"""Independent display-only stock daily facts and collection receipts."""

from alembic import op

revision = "0040_stock_daily_display"
down_revision = "0039_decision_source_events"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE stock_daily_snapshots (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    instrument_id varchar(64) NOT NULL REFERENCES instruments(id)
        CHECK(instrument_id = 'XSHG:600519'),
    first_receipt_id varchar(64) NOT NULL CHECK(first_receipt_id ~ '^[0-9a-f]{64}$'),
    started_at timestamptz NOT NULL,
    completed_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload) = 'object')
        CHECK(pg_column_size(payload) <= 2097152),
    CHECK(started_at <= completed_at AND completed_at <= recorded_at),
    UNIQUE(id,instrument_id)
);
CREATE TABLE stock_daily_receipts (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    instrument_id varchar(64) NOT NULL REFERENCES instruments(id)
        CHECK(instrument_id = 'XSHG:600519'),
    snapshot_id varchar(64) NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal > 0),
    started_at timestamptz NOT NULL,
    completed_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload) = 'object')
        CHECK(pg_column_size(payload) <= 2097152),
    CHECK(started_at <= completed_at AND completed_at <= recorded_at),
    UNIQUE(id,instrument_id),
    UNIQUE(instrument_id,ordinal),
    FOREIGN KEY(snapshot_id,instrument_id) REFERENCES stock_daily_snapshots(id,instrument_id)
);
ALTER TABLE stock_daily_snapshots ADD CONSTRAINT fk_stock_daily_first_receipt
    FOREIGN KEY(first_receipt_id,instrument_id) REFERENCES stock_daily_receipts(id,instrument_id)
    DEFERRABLE INITIALLY DEFERRED;
CREATE FUNCTION reject_stock_daily_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'stock daily display history is immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_daily_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_stock_daily_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_daily_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_daily_rewrite();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_daily_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_stock_daily_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_daily_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_daily_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE stock_daily_receipts, stock_daily_snapshots IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM stock_daily_receipts)
       OR EXISTS(SELECT 1 FROM stock_daily_snapshots) THEN
        RAISE EXCEPTION 'cannot discard immutable stock daily display history';
    END IF;
END $$;
ALTER TABLE stock_daily_snapshots DROP CONSTRAINT fk_stock_daily_first_receipt;
DROP TABLE stock_daily_receipts;
DROP TABLE stock_daily_snapshots;
DROP FUNCTION reject_stock_daily_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
