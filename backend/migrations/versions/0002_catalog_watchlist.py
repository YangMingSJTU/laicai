"""Register the unverified candidate without overwriting data; persist local watchlists."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_catalog_watchlist"
down_revision = "0001_m0_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    catalog = sa.table(
        "instruments",
        sa.column("id", sa.String),
        sa.column("symbol", sa.String),
        sa.column("venue", sa.String),
        sa.column("name", sa.String),
        sa.column("asset_type", sa.String),
        sa.column("currency", sa.String),
        sa.column("timezone", sa.String),
        sa.column("verification_status", sa.String),
        sa.column("capabilities", postgresql.JSONB),
    )
    unavailable = {
        "status": "not_connected",
        "reason_code": "SOURCE_NOT_VERIFIED",
        "reason": "首批候选品种；身份、来源条件与数据覆盖尚待核验。",
    }
    # Keep this migration self-contained; future application catalog edits must not change DDL.
    op.execute(
        postgresql.insert(catalog)
        .values(
            id="XSHG:510300",
            symbol="510300",
            venue="XSHG",
            name="沪深300 ETF（接入候选）",
            asset_type="etf",
            currency="CNY",
            timezone="Asia/Shanghai",
            verification_status="unverified",
            capabilities={
                **dict.fromkeys(
                    ("daily_bars", "profile", "distributions", "research"), unavailable
                ),
                "simulation": {
                    "status": "disabled",
                    "reason_code": "SIMULATION_NOT_IMPLEMENTED",
                    "reason": "模拟盘尚未实现，自动数据门槛尚未通过。",
                },
            },
        )
        .on_conflict_do_nothing()
    )
    op.create_table(
        "watchlist_items",
        sa.Column(
            "instrument_id",
            sa.String(64),
            sa.ForeignKey("instruments.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "added_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("watchlist_items")
    # Leave identities intact: other business data may reference this candidate.
