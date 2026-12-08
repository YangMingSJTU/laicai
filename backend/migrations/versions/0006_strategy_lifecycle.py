"""Versioned strategy drafts and immutable release metadata, separate from scheduling intent."""

from alembic import op

revision = "0006_strategy_lifecycle"
down_revision = "0005_seal_snapshot_members"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE strategy_drafts (
            id varchar(36) PRIMARY KEY, revision integer NOT NULL CHECK(revision >= 1),
            status varchar(16) NOT NULL CHECK(status IN ('draft','validated')),
            config jsonb NOT NULL, validation jsonb, origin_release_id varchar(36),
            created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE strategy_releases (
            id varchar(36) PRIMARY KEY,
            draft_id varchar(36) NOT NULL REFERENCES strategy_drafts(id),
            draft_revision integer NOT NULL CHECK(draft_revision >= 1),
            version integer NOT NULL CHECK(version >= 1),
            strategy_version_id varchar(64) NOT NULL UNIQUE REFERENCES strategy_versions(id),
            config jsonb NOT NULL, config_hash varchar(64) NOT NULL,
            code_hash varchar(64) NOT NULL, published_at timestamptz NOT NULL,
            UNIQUE(draft_id, draft_revision), UNIQUE(draft_id, version)
        )
    """)
    op.execute("""
        ALTER TABLE strategy_drafts ADD CONSTRAINT fk_strategy_draft_origin
            FOREIGN KEY(origin_release_id) REFERENCES strategy_releases(id)
    """)
    op.execute("""
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON strategy_releases
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite()
    """)
    op.execute("""
        CREATE TABLE strategy_instances (
            release_id varchar(36) PRIMARY KEY REFERENCES strategy_releases(id),
            revision integer NOT NULL CHECK(revision >= 1),
            desired_state varchar(16) NOT NULL
                CHECK(desired_state IN ('disabled','running','paused','stopped')),
            updated_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE strategy_commands (
            key varchar(128) PRIMARY KEY, request_hash varchar(64) NOT NULL,
            operation varchar(32) NOT NULL, response jsonb, created_at timestamptz NOT NULL
        )
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE strategy_drafts DROP CONSTRAINT fk_strategy_draft_origin")
    op.drop_table("strategy_commands")
    op.drop_table("strategy_instances")
    op.drop_table("strategy_releases")
    op.drop_table("strategy_drafts")
