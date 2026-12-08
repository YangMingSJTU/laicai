"""Create only the M0 catalog and worker smoke-test receipt."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_m0_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instruments",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("venue", sa.String(16), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("asset_type", sa.String(16), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("verification_status", sa.String(32), nullable=False),
        sa.Column("capabilities", postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint("venue", "symbol", name="uq_instruments_venue"),
    )
    op.create_table(
        "worker_checks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "completed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "platform_metadata",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.String(128), nullable=False),
    )


def downgrade() -> None:
    # Queue objects are managed separately, never erase them in a business migration.
    op.drop_table("platform_metadata")
    op.drop_table("worker_checks")
    op.drop_table("instruments")
