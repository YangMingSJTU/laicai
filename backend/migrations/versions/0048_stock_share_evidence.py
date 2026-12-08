"""Immutable display-only stock share facts and independent collection receipts."""

from alembic import op

revision = "0048_stock_share_evidence"
down_revision = "0047_calendar_receipts"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE stock_share_evidence_snapshots (
    id varchar(64) NOT NULL CONSTRAINT pk_stock_share_evidence_snapshots PRIMARY KEY,
    instrument_id varchar(64) NOT NULL
        CONSTRAINT fk_stock_share_evidence_snapshot_instrument REFERENCES instruments(id),
    first_receipt_id varchar(64) NOT NULL,
    started_at varchar(33) NOT NULL,
    completed_at varchar(33) NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    CONSTRAINT ck_stock_share_evidence_snapshots_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_stock_share_evidence_snapshots_exact_identity
        CHECK(instrument_id = 'XSHG:600519'),
    CONSTRAINT ck_stock_share_evidence_snapshots_first_receipt_hash
        CHECK(first_receipt_id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_stock_share_evidence_snapshots_payload_object
        CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_stock_share_evidence_snapshots_payload_size
        CHECK(octet_length(payload::text) <= 6291456),
    CONSTRAINT ck_stock_share_evidence_snapshots_started_utc
        CHECK(started_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_stock_share_evidence_snapshots_completed_utc
        CHECK(completed_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_stock_share_evidence_snapshots_recorded_finite CHECK(isfinite(recorded_at)),
    CONSTRAINT ck_stock_share_evidence_snapshots_times
        CHECK(CAST(started_at AS timestamptz) <= CAST(completed_at AS timestamptz)
              AND CAST(completed_at AS timestamptz) <= recorded_at),
    CONSTRAINT uq_stock_share_evidence_snapshot_identity UNIQUE(id,instrument_id)
);
CREATE TABLE stock_share_evidence_receipts (
    id varchar(64) NOT NULL CONSTRAINT pk_stock_share_evidence_receipts PRIMARY KEY,
    instrument_id varchar(64) NOT NULL
        CONSTRAINT fk_stock_share_evidence_receipt_instrument REFERENCES instruments(id),
    snapshot_id varchar(64) NOT NULL,
    ordinal bigint NOT NULL,
    started_at varchar(33) NOT NULL,
    completed_at varchar(33) NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    CONSTRAINT ck_stock_share_evidence_receipts_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_stock_share_evidence_receipts_exact_identity CHECK(instrument_id = 'XSHG:600519'),
    CONSTRAINT ck_stock_share_evidence_receipts_ordinal_safe_positive
        CHECK(ordinal BETWEEN 1 AND 9007199254740991),
    CONSTRAINT ck_stock_share_evidence_receipts_payload_object
        CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_stock_share_evidence_receipts_payload_size
        CHECK(octet_length(payload::text) <= 6291456),
    CONSTRAINT ck_stock_share_evidence_receipts_started_utc
        CHECK(started_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_stock_share_evidence_receipts_completed_utc
        CHECK(completed_at ~
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$'),
    CONSTRAINT ck_stock_share_evidence_receipts_recorded_finite CHECK(isfinite(recorded_at)),
    CONSTRAINT ck_stock_share_evidence_receipts_times
        CHECK(CAST(started_at AS timestamptz) <= CAST(completed_at AS timestamptz)
              AND CAST(completed_at AS timestamptz) <= recorded_at),
    CONSTRAINT uq_stock_share_evidence_receipt_identity UNIQUE(id,instrument_id),
    CONSTRAINT uq_stock_share_evidence_receipt_snapshot_identity
        UNIQUE(id,instrument_id,snapshot_id),
    CONSTRAINT uq_stock_share_evidence_receipt_ordinal UNIQUE(instrument_id,ordinal),
    CONSTRAINT fk_stock_share_evidence_receipt_snapshot FOREIGN KEY(snapshot_id,instrument_id)
        REFERENCES stock_share_evidence_snapshots(id,instrument_id)
);
ALTER TABLE stock_share_evidence_snapshots ADD CONSTRAINT fk_stock_share_evidence_first_receipt
    FOREIGN KEY(first_receipt_id,instrument_id,id)
    REFERENCES stock_share_evidence_receipts(id,instrument_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED;
CREATE FUNCTION reject_stock_share_evidence_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'stock share evidence history is immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_share_evidence_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_stock_share_evidence_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_share_evidence_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_share_evidence_rewrite();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON stock_share_evidence_receipts
    FOR EACH ROW EXECUTE FUNCTION reject_stock_share_evidence_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON stock_share_evidence_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_stock_share_evidence_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE stock_share_evidence_receipts, stock_share_evidence_snapshots IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM stock_share_evidence_receipts)
       OR EXISTS(SELECT 1 FROM stock_share_evidence_snapshots) THEN
        RAISE EXCEPTION 'cannot discard immutable stock share evidence history';
    END IF;
END $$;
ALTER TABLE stock_share_evidence_snapshots DROP CONSTRAINT fk_stock_share_evidence_first_receipt;
DROP TABLE stock_share_evidence_receipts;
DROP TABLE stock_share_evidence_snapshots;
DROP FUNCTION reject_stock_share_evidence_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
