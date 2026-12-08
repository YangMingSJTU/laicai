"""Stable per-account report pagination watermark without rewriting report contents."""

from alembic import op

revision = "0014_valuation_sequence"
down_revision = "0013_account_valuations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE account_valuations
            ADD COLUMN sequence bigint GENERATED ALWAYS AS IDENTITY NOT NULL;
        ALTER TABLE account_valuations
            ADD CONSTRAINT valuation_sequence UNIQUE(sequence);
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM account_valuations) THEN
                RAISE EXCEPTION 'cannot discard persisted valuation report pagination identity';
            END IF;
        END $$;
        ALTER TABLE account_valuations DROP COLUMN sequence;
    """)
