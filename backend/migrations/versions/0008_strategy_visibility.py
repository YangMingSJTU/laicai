"""Archiving is independent metadata; never edit immutable release configuration."""

from alembic import op

revision = "0008_strategy_visibility"
down_revision = "0007_backtest_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE strategy_release_visibility (
            release_id varchar(36) PRIMARY KEY REFERENCES strategy_releases(id),
            archived boolean NOT NULL DEFAULT false,
            revision integer NOT NULL CHECK(revision >= 1), updated_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        INSERT INTO strategy_release_visibility(release_id, archived, revision, updated_at)
            SELECT id, false, 1, published_at FROM strategy_releases
    """)


def downgrade() -> None:
    op.drop_table("strategy_release_visibility")
