"""Independent immutable fund cash source facts and collection receipts."""

from alembic import op

revision = "0041_fund_cash_sources"
down_revision = "0040_stock_daily_display"
branch_labels = None
depends_on = None
UPGRADE_SQL = """
CREATE TABLE fund_cash_source_snapshots (
    id varchar(64) NOT NULL CONSTRAINT pk_fund_cash_source_snapshots PRIMARY KEY,
    instrument_id varchar(64) NOT NULL
        CONSTRAINT fk_fund_cash_snapshot_instrument REFERENCES instruments(id),
    first_receipt_id varchar(64) NOT NULL,
    started_at varchar(33) NOT NULL,
    completed_at varchar(33) NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT ck_fund_cash_source_snapshots_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_fund_cash_source_snapshots_exact_identity CHECK(instrument_id = 'XSHG:510300'),
    CONSTRAINT ck_fund_cash_source_snapshots_first_receipt_hash
        CHECK(first_receipt_id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_fund_cash_source_snapshots_payload_object CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_fund_cash_source_snapshots_payload_size
        CHECK(pg_column_size(payload) <= 16777216),
    CONSTRAINT ck_fund_cash_source_snapshots_started_utc
        CHECK(started_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_fund_cash_source_snapshots_completed_utc
        CHECK(completed_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_fund_cash_source_snapshots_times
        CHECK(CAST(started_at AS timestamptz) <= CAST(completed_at AS timestamptz)
              AND CAST(completed_at AS timestamptz) <= recorded_at),
    CONSTRAINT uq_fund_cash_snapshot_identity UNIQUE(id,instrument_id)
);
CREATE TABLE fund_cash_source_receipts (
    id varchar(64) NOT NULL CONSTRAINT pk_fund_cash_source_receipts PRIMARY KEY,
    instrument_id varchar(64) NOT NULL
        CONSTRAINT fk_fund_cash_receipt_instrument REFERENCES instruments(id),
    snapshot_id varchar(64) NOT NULL,
    ordinal bigint NOT NULL,
    started_at varchar(33) NOT NULL,
    completed_at varchar(33) NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT ck_fund_cash_source_receipts_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_fund_cash_source_receipts_exact_identity CHECK(instrument_id = 'XSHG:510300'),
    CONSTRAINT ck_fund_cash_source_receipts_ordinal_positive CHECK(ordinal > 0),
    CONSTRAINT ck_fund_cash_source_receipts_payload_object CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_fund_cash_source_receipts_payload_size CHECK(pg_column_size(payload) <= 16777216),
    CONSTRAINT ck_fund_cash_source_receipts_started_utc
        CHECK(started_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_fund_cash_source_receipts_completed_utc
        CHECK(completed_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_fund_cash_source_receipts_times
        CHECK(CAST(started_at AS timestamptz) <= CAST(completed_at AS timestamptz)
              AND CAST(completed_at AS timestamptz) <= recorded_at),
    CONSTRAINT uq_fund_cash_receipt_identity UNIQUE(id,instrument_id),
    CONSTRAINT uq_fund_cash_receipt_ordinal UNIQUE(instrument_id,ordinal),
    CONSTRAINT fk_fund_cash_receipt_snapshot FOREIGN KEY(snapshot_id,instrument_id)
        REFERENCES fund_cash_source_snapshots(id,instrument_id)
);
ALTER TABLE fund_cash_source_snapshots ADD CONSTRAINT fk_fund_cash_source_first_receipt
    FOREIGN KEY(first_receipt_id,instrument_id)
    REFERENCES fund_cash_source_receipts(id,instrument_id) DEFERRABLE INITIALLY DEFERRED;
CREATE FUNCTION reject_fund_cash_source_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'fund cash source history is immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON fund_cash_source_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_fund_cash_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON fund_cash_source_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION reject_fund_cash_source_rewrite();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON fund_cash_source_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_fund_cash_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON fund_cash_source_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_fund_cash_source_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE fund_cash_source_receipts, fund_cash_source_snapshots IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM fund_cash_source_receipts)
       OR EXISTS(SELECT 1 FROM fund_cash_source_snapshots) THEN
        RAISE EXCEPTION 'cannot discard immutable fund cash source history';
    END IF;
END $$;
ALTER TABLE fund_cash_source_snapshots DROP CONSTRAINT fk_fund_cash_source_first_receipt;
DROP TABLE fund_cash_source_receipts;
DROP TABLE fund_cash_source_snapshots;
DROP FUNCTION reject_fund_cash_source_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
