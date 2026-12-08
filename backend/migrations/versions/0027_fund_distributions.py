"""Display-only official fund-distribution disclosure snapshots."""

from alembic import op

revision = "0027_fund_distributions"
down_revision = "0026_strategy_observations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE fund_distribution_snapshots (
            id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            received_at timestamptz NOT NULL,
            coverage_start date NOT NULL,
            coverage_end date NOT NULL,
            payload jsonb NOT NULL,
            CONSTRAINT fund_distribution_snapshots_coverage_order
                CHECK(coverage_start <= coverage_end),
            CONSTRAINT fund_distribution_snapshots_payload_object
                CHECK(jsonb_typeof(payload) = 'object')
        );
        CREATE INDEX ix_fund_distribution_snapshots_instrument_received
            ON fund_distribution_snapshots(instrument_id,received_at);
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON fund_distribution_snapshots
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM fund_distribution_snapshots) THEN
                RAISE EXCEPTION 'cannot discard immutable fund-distribution disclosures';
            END IF;
        END $$;
        DROP TABLE fund_distribution_snapshots;
    """)
