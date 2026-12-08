"""Seal snapshot membership at publication under a shared parent-row lock."""

from alembic import op

revision = "0005_seal_snapshot_members"
down_revision = "0004_research_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX ix_observations_snapshot_id ON observations(snapshot_id)")
    op.execute("""
        CREATE FUNCTION guard_snapshot_member_insert() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            -- Both writers lock the same row, so publication cannot race an append.
            PERFORM 1 FROM data_snapshots WHERE id = NEW.snapshot_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'snapshot parent does not exist';
            END IF;
            IF EXISTS (SELECT 1 FROM observations WHERE snapshot_id = NEW.snapshot_id) THEN
                RAISE EXCEPTION 'published snapshot membership is sealed';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER seal_snapshot_members BEFORE INSERT ON snapshot_bars
            FOR EACH ROW EXECUTE FUNCTION guard_snapshot_member_insert()
    """)
    op.execute("""
        CREATE FUNCTION guard_observation_snapshot_publish() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            snapshot_row data_snapshots%ROWTYPE;
            member_count bigint;
            first_position integer;
            last_position integer;
        BEGIN
            SELECT * INTO snapshot_row FROM data_snapshots
                WHERE id = NEW.snapshot_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'snapshot parent does not exist';
            END IF;
            IF NEW.instrument_id <> snapshot_row.instrument_id
                OR NEW.decision_date <> snapshot_row.decision_date
                OR NEW.input_hash <> snapshot_row.input_hash
                OR NEW.observed_at < snapshot_row.cutoff THEN
                RAISE EXCEPTION 'observation does not match its frozen snapshot';
            END IF;
            SELECT count(*), min(position), max(position)
                INTO member_count, first_position, last_position
                FROM snapshot_bars WHERE snapshot_id = NEW.snapshot_id;
            IF member_count = 0 OR first_position <> 0 OR last_position <> member_count - 1
                OR member_count IS DISTINCT FROM
                    (snapshot_row.quality->>'sample_count')::bigint THEN
                RAISE EXCEPTION 'snapshot membership is incomplete or unordered';
            END IF;
            IF EXISTS (
                SELECT 1 FROM snapshot_bars members
                JOIN bar_revisions bars ON bars.id = members.bar_id
                WHERE members.snapshot_id = NEW.snapshot_id AND (
                    bars.instrument_id <> snapshot_row.instrument_id
                    OR bars.data_mode <> snapshot_row.data_mode
                    OR bars.received_at > snapshot_row.cutoff
                    OR bars.completed_at > snapshot_row.cutoff
                    OR bars.trading_date > snapshot_row.decision_date
                )
            ) THEN
                RAISE EXCEPTION 'snapshot member is outside its identity or cutoff';
            END IF;
            IF EXISTS (
                SELECT 1 FROM (
                    SELECT bars.trading_date,
                        lag(bars.trading_date) OVER (ORDER BY members.position) AS previous_date
                    FROM snapshot_bars members JOIN bar_revisions bars ON bars.id = members.bar_id
                    WHERE members.snapshot_id = NEW.snapshot_id
                ) ordered WHERE previous_date >= trading_date
            ) OR (
                SELECT bars.trading_date
                FROM snapshot_bars members JOIN bar_revisions bars ON bars.id = members.bar_id
                WHERE members.snapshot_id = NEW.snapshot_id ORDER BY members.position DESC LIMIT 1
            ) <> snapshot_row.decision_date THEN
                RAISE EXCEPTION 'snapshot trading dates are unordered or incomplete';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER validate_snapshot_publication BEFORE INSERT ON observations
            FOR EACH ROW EXECUTE FUNCTION guard_observation_snapshot_publish()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER validate_snapshot_publication ON observations")
    op.execute("DROP TRIGGER seal_snapshot_members ON snapshot_bars")
    op.execute("DROP FUNCTION guard_observation_snapshot_publish()")
    op.execute("DROP FUNCTION guard_snapshot_member_insert()")
    op.execute("DROP INDEX ix_observations_snapshot_id")
