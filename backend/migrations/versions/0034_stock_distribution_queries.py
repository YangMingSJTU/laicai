"""Independent display-only distribution query facts and complete receipts."""

from alembic import op

revision = "0034_stock_distribution_queries"
down_revision = "0033_stock_profiles"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE stock_distribution_query_snapshots (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    instrument_id varchar(64) NOT NULL REFERENCES instruments(id)
        CHECK(instrument_id = 'XSHG:600519'),
    started_at timestamptz NOT NULL,
    completed_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload) = 'object'),
    CHECK(started_at <= completed_at AND completed_at <= recorded_at),
    UNIQUE(id,instrument_id)
);
CREATE TABLE stock_distribution_query_receipts (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    instrument_id varchar(64) NOT NULL REFERENCES instruments(id)
        CHECK(instrument_id = 'XSHG:600519'),
    snapshot_id varchar(64) NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal > 0),
    started_at timestamptz NOT NULL,
    completed_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload) = 'object'),
    CHECK(started_at <= completed_at AND completed_at <= recorded_at),
    UNIQUE(instrument_id,ordinal),
    FOREIGN KEY(snapshot_id,instrument_id)
        REFERENCES stock_distribution_query_snapshots(id,instrument_id)
);
CREATE FUNCTION reject_stock_distribution_query_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'stock distribution query history is immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_distribution_query_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_stock_distribution_query_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_distribution_query_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_distribution_query_rewrite();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_distribution_query_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_stock_distribution_query_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_distribution_query_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_distribution_query_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE stock_distribution_query_receipts, stock_distribution_query_snapshots
    IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM stock_distribution_query_receipts)
       OR EXISTS(SELECT 1 FROM stock_distribution_query_snapshots) THEN
        RAISE EXCEPTION 'cannot discard immutable stock distribution query history';
    END IF;
END $$;
DROP TABLE stock_distribution_query_receipts;
DROP TABLE stock_distribution_query_snapshots;
DROP FUNCTION reject_stock_distribution_query_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
