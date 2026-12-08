"""Immutable, display-only reported fund profiles."""

from alembic import op

revision = "0032_fund_profiles"
down_revision = "0031_task_source_deliveries"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE fund_profile_snapshots (
    id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
    instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
    received_at timestamptz NOT NULL,
    period_start date NOT NULL,
    period_end date NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT fund_profile_snapshots_period_order CHECK(period_start <= period_end),
    CONSTRAINT fund_profile_snapshots_payload_object CHECK(jsonb_typeof(payload) = 'object')
);
CREATE INDEX ix_fund_profile_snapshots_instrument_received
    ON fund_profile_snapshots(instrument_id,received_at);
CREATE FUNCTION reject_fund_profile_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'fund profile snapshots are immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON fund_profile_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_fund_profile_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON fund_profile_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION reject_fund_profile_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE fund_profile_snapshots IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM fund_profile_snapshots) THEN
        RAISE EXCEPTION 'cannot discard immutable fund profiles';
    END IF;
END $$;
DROP TABLE fund_profile_snapshots;
DROP FUNCTION reject_fund_profile_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
