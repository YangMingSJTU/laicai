"""Atomic, append-only task source delivery receipts; no business writes."""

from alembic import op

revision = "0031_task_source_deliveries"
down_revision = "0030_task_source_events"
branch_labels = None
depends_on = None

UPGRADE_SQL = """
CREATE TABLE platform_task_source_deliveries (
    source_event_id bigint PRIMARY KEY REFERENCES platform_task_source_events(id)
        CHECK(source_event_id BETWEEN 1 AND 9007199254740991),
    contract varchar(32) NOT NULL DEFAULT 'platform-task-delivery/v1'
        CHECK(contract = 'platform-task-delivery/v1'),
    source_fingerprint varchar(64) NOT NULL CHECK(source_fingerprint ~ '^[0-9a-f]{64}$'),
    outcome varchar(8) NOT NULL CHECK(outcome IN ('ignored','observed')),
    incident_id varchar(64) REFERENCES platform_incidents(id),
    event_id varchar(64) UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(incident_id,event_id) REFERENCES platform_incident_events(incident_id,id),
    CHECK((outcome = 'ignored' AND incident_id IS NULL AND event_id IS NULL) OR
        (outcome = 'observed' AND incident_id IS NOT NULL AND event_id IS NOT NULL))
);
CREATE FUNCTION validate_platform_task_source_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source platform_task_source_events%ROWTYPE; event platform_incident_events%ROWTYPE;
BEGIN
    PERFORM require_platform_incident_lock();
    SELECT * INTO source FROM platform_task_source_events WHERE id=NEW.source_event_id;
    IF NOT FOUND OR NEW.recorded_at < source.captured_at THEN
        RAISE EXCEPTION 'task source delivery reference invalid';
    END IF;
    IF NEW.outcome = 'observed' THEN
        SELECT * INTO event FROM platform_incident_events WHERE id=NEW.event_id;
        IF NOT FOUND OR event.incident_id IS DISTINCT FROM NEW.incident_id OR
            event.event_type != 'observed' OR NEW.recorded_at < event.recorded_at OR
            event.snapshot->>'contract' IS DISTINCT FROM 'platform-task-transition/v1' OR
            event.snapshot->'task_transition'->>'source_fingerprint'
                IS DISTINCT FROM NEW.source_fingerprint OR
            event.snapshot->'task_transition'->'source'->>'id'
                IS DISTINCT FROM NEW.source_event_id::text THEN
            RAISE EXCEPTION 'task source delivery reference invalid';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER task_source_delivery_insert BEFORE INSERT ON platform_task_source_deliveries
    FOR EACH ROW EXECUTE FUNCTION validate_platform_task_source_delivery();
CREATE FUNCTION reject_platform_task_source_delivery_rewrite() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'task source deliveries are immutable'; END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_task_source_deliveries
    FOR EACH ROW EXECUTE FUNCTION reject_platform_task_source_delivery_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_task_source_deliveries
    FOR EACH STATEMENT EXECUTE FUNCTION reject_platform_task_source_delivery_rewrite();
"""

DOWNGRADE_SQL = """
SELECT pg_advisory_xact_lock(91817,20261016);
LOCK TABLE platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_task_source_deliveries) THEN
        RAISE EXCEPTION 'cannot discard immutable task source deliveries';
    END IF;
END $$;
DROP TABLE platform_task_source_deliveries;
DROP FUNCTION validate_platform_task_source_delivery();
DROP FUNCTION reject_platform_task_source_delivery_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
