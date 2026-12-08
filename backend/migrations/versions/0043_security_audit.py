"""Independent append-only security audit with one committed global prefix."""

from alembic import op

revision = "0043_security_audit"
down_revision = "0042_fund_cash_recovery"
branch_labels = None
depends_on = None

# Frozen operational-clock vocabulary, independent of future runtime readers.
UTC_PATTERN = (
    r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])"
    r"T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"([.][0-9]{1,6})?(Z|[+]00:00)$"
)

UPGRADE_SQL = f"""
CREATE TABLE platform_security_audit_events (
    id varchar(64) NOT NULL CONSTRAINT pk_platform_security_audit_events PRIMARY KEY,
    ordinal bigint NOT NULL,
    previous_id varchar(64),
    occurrence_id varchar(32) NOT NULL,
    occurred_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT ck_platform_security_audit_events_id_hash CHECK(id ~ '^[0-9a-f]{{64}}$'),
    CONSTRAINT ck_platform_security_audit_events_ordinal_range
        CHECK(ordinal BETWEEN 1 AND 9007199254740991),
    CONSTRAINT ck_platform_security_audit_events_predecessor
        CHECK((ordinal = 1 AND previous_id IS NULL) OR
              (ordinal > 1 AND previous_id IS NOT NULL AND previous_id ~ '^[0-9a-f]{{64}}$')),
    CONSTRAINT ck_platform_security_audit_events_occurrence_uuid
        CHECK(occurrence_id ~ '^[0-9a-f]{{32}}$'),
    CONSTRAINT ck_platform_security_audit_events_chronology
        CHECK(isfinite(occurred_at) AND isfinite(recorded_at) AND occurred_at <= recorded_at),
    CONSTRAINT ck_platform_security_audit_events_payload_object
        CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_platform_security_audit_events_payload_size
        CHECK(pg_column_size(payload) <= 4096),
    CONSTRAINT uq_security_audit_ordinal UNIQUE(ordinal),
    CONSTRAINT uq_security_audit_successor UNIQUE(previous_id),
    CONSTRAINT uq_security_audit_occurrence UNIQUE(occurrence_id),
    CONSTRAINT fk_security_audit_previous FOREIGN KEY(previous_id)
        REFERENCES platform_security_audit_events(id)
);
CREATE UNIQUE INDEX uq_security_audit_root ON platform_security_audit_events ((true))
    WHERE previous_id IS NULL;

CREATE FUNCTION validate_security_audit_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    previous platform_security_audit_events%ROWTYPE;
    expected_keys text[] := ARRAY[
        'action','actor','after_version','before_version','contract','object_id',
        'object_kind','occurred_at','occurrence_id','reason'
    ];
    actual_keys text[];
    field text;
    payload_clock text;
    payload_occurred timestamptz;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory'
        AND pid=pg_backend_pid() AND classid=91817 AND objid=20261024
        AND objsubid=2 AND mode='ExclusiveLock' AND granted) THEN
        RAISE EXCEPTION 'security audit append lock required';
    END IF;
    SELECT * INTO previous FROM platform_security_audit_events ORDER BY ordinal DESC LIMIT 1;
    IF NOT FOUND THEN
        IF NEW.ordinal != 1 OR NEW.previous_id IS NOT NULL THEN
            RAISE EXCEPTION 'security audit root invalid';
        END IF;
    ELSE
        IF NEW.ordinal != previous.ordinal+1 OR
            NEW.previous_id IS DISTINCT FROM previous.id OR
            NEW.recorded_at < previous.recorded_at THEN
            RAISE EXCEPTION 'security audit head invalid';
        END IF;
    END IF;

    IF jsonb_typeof(NEW.payload) IS DISTINCT FROM 'object' OR
        pg_column_size(NEW.payload) > 4096 THEN
        RAISE EXCEPTION 'security audit payload invalid';
    END IF;
    SELECT array_agg(key ORDER BY key) INTO actual_keys
        FROM jsonb_object_keys(NEW.payload) AS fields(key);
    IF actual_keys IS DISTINCT FROM expected_keys THEN
        RAISE EXCEPTION 'security audit payload invalid';
    END IF;
    FOREACH field IN ARRAY ARRAY[
        'contract','occurrence_id','actor','action','object_kind','reason','occurred_at'
    ] LOOP
        IF jsonb_typeof(NEW.payload->field) IS DISTINCT FROM 'string' THEN
            RAISE EXCEPTION 'security audit payload invalid';
        END IF;
    END LOOP;
    IF NEW.payload->>'contract' IS DISTINCT FROM 'platform-security-audit-event/v1' OR
        NEW.payload->>'occurrence_id' IS DISTINCT FROM NEW.occurrence_id OR
        NEW.payload->>'actor' IS DISTINCT FROM 'unidentified_request' OR
        NEW.payload->>'action' IS DISTINCT FROM 'write_rejected' OR
        NEW.payload->>'object_kind' IS DISTINCT FROM 'local_write_boundary' OR
        NEW.payload->'object_id' IS DISTINCT FROM 'null'::jsonb OR
        NEW.payload->'before_version' IS DISTINCT FROM 'null'::jsonb OR
        NEW.payload->'after_version' IS DISTINCT FROM 'null'::jsonb OR
        NEW.payload->>'reason' NOT IN (
            'WRITE_HOST_REJECTED','CROSS_SITE_WRITE_REJECTED','WRITE_ORIGIN_REJECTED'
        ) THEN
        RAISE EXCEPTION 'security audit payload invalid';
    END IF;
    payload_clock := NEW.payload->>'occurred_at';
    IF payload_clock !~ '{UTC_PATTERN}' OR payload_clock ~ '[^0-9TZ:+.-]' THEN
        RAISE EXCEPTION 'security audit payload clock invalid';
    END IF;
    BEGIN
        payload_occurred := payload_clock::timestamptz;
    EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION 'security audit payload clock invalid';
    END;
    IF payload_occurred IS DISTINCT FROM NEW.occurred_at THEN
        RAISE EXCEPTION 'security audit payload clock invalid';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION reject_security_audit_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'security audit history is immutable'; END $$;
CREATE TRIGGER security_audit_insert BEFORE INSERT ON platform_security_audit_events
    FOR EACH ROW EXECUTE FUNCTION validate_security_audit_insert();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_security_audit_events
    FOR EACH ROW EXECUTE FUNCTION reject_security_audit_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_security_audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_security_audit_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE platform_security_audit_events IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_security_audit_events) THEN
        RAISE EXCEPTION 'cannot discard immutable security audit history';
    END IF;
END $$;
DROP TABLE platform_security_audit_events;
DROP FUNCTION validate_security_audit_insert();
DROP FUNCTION reject_security_audit_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
