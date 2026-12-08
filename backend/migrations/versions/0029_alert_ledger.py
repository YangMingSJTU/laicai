"""Append-only platform incident observations and independent review receipts."""

from alembic import op

revision = "0029_alert_ledger"
down_revision = "0028_decision_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE platform_incidents (
            id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
            source_scope varchar(16) NOT NULL CHECK(source_scope IN ('real','fixture','shared')),
            source_type varchar(16) NOT NULL CHECK(source_type IN ('task','scan','monitor')),
            source_key varchar(64) NOT NULL CHECK(source_key ~ '^[a-z_]{1,64}$'),
            source_id varchar(64) NOT NULL CHECK(source_id ~ '^[0-9a-f]{64}$'),
            instrument_id varchar(64), first_detected_at timestamptz NOT NULL,
            CHECK(source_scope != 'shared' OR source_type = 'scan'),
            UNIQUE(source_scope,source_type,source_key,source_id)
        );
        CREATE INDEX ix_platform_incidents_scope ON platform_incidents(source_scope,id);
        CREATE TABLE platform_incident_events (
            id varchar(64) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{64}$'),
            sequence bigint GENERATED ALWAYS AS IDENTITY NOT NULL UNIQUE
                CHECK(sequence BETWEEN 1 AND 9007199254740991),
            incident_id varchar(64) NOT NULL REFERENCES platform_incidents(id),
            ordinal bigint NOT NULL CHECK(ordinal BETWEEN 1 AND 9007199254740991),
            previous_event_id varchar(64) UNIQUE,
            event_type varchar(24) NOT NULL
                CHECK(event_type IN ('observed','not_reported','acknowledged')),
            state varchar(16) NOT NULL
                CHECK(state IN ('open','waiting','recovered','closed','unverified')),
            snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot) = 'object'),
            source_occurred_at timestamptz, detected_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL,
            signature varchar(64) NOT NULL CHECK(signature ~ '^[0-9a-f]{64}$'),
            request_id varchar(36) UNIQUE CHECK(request_id IS NULL OR request_id ~
                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
            request_scope varchar(16)
                CHECK(request_scope IS NULL OR request_scope IN ('real','fixture')),
            acknowledged_event_id varchar(64),
            UNIQUE(incident_id,id), UNIQUE(incident_id,ordinal),
            FOREIGN KEY(incident_id,previous_event_id)
                REFERENCES platform_incident_events(incident_id,id),
            FOREIGN KEY(incident_id,acknowledged_event_id)
                REFERENCES platform_incident_events(incident_id,id),
            CHECK(detected_at <= recorded_at AND
                (source_occurred_at IS NULL OR source_occurred_at <= detected_at)),
            CHECK((event_type = 'acknowledged') =
                (request_id IS NOT NULL AND request_scope IS NOT NULL
                    AND acknowledged_event_id IS NOT NULL)
                AND (event_type = 'acknowledged' OR
                (request_id IS NULL AND request_scope IS NULL AND acknowledged_event_id IS NULL)))
        );
        CREATE INDEX ix_platform_incident_events_head
            ON platform_incident_events(incident_id,sequence);
        CREATE FUNCTION require_platform_incident_lock() RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory'
                AND pid=pg_backend_pid() AND classid=91817 AND objid=20261016
                AND objsubid=2 AND mode='ExclusiveLock' AND granted) THEN
                RAISE EXCEPTION 'platform incident transaction lock required';
            END IF;
        END $$;
        CREATE FUNCTION validate_platform_incident_binding() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM require_platform_incident_lock();
            IF NEW.source_scope='fixture' AND
                current_database() !~* '(^|_)test(_|$)' THEN
                RAISE EXCEPTION 'platform fixture incident requires isolated database';
            END IF;
            IF NEW.instrument_id IS NOT NULL AND (
                length(NEW.instrument_id)>64 OR
                NEW.instrument_id !~ '^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$' OR
                (NEW.instrument_id LIKE 'TEST:%') != (NEW.source_scope='fixture')) THEN
                RAISE EXCEPTION 'platform incident instrument scope invalid';
            END IF;
            RETURN NEW;
        END $$;
        CREATE FUNCTION validate_platform_incident_event() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            binding platform_incidents%ROWTYPE;
            previous platform_incident_events%ROWTYPE;
        BEGIN
            PERFORM require_platform_incident_lock();
            SELECT * INTO binding FROM platform_incidents WHERE id=NEW.incident_id;
            IF NOT FOUND THEN RAISE EXCEPTION 'platform incident binding missing'; END IF;
            SELECT * INTO previous FROM platform_incident_events
                WHERE incident_id=NEW.incident_id ORDER BY ordinal DESC LIMIT 1;
            IF NOT FOUND THEN
                IF NEW.ordinal != 1 OR NEW.previous_event_id IS NOT NULL OR
                    NEW.event_type != 'observed' OR
                    NEW.detected_at != binding.first_detected_at THEN
                    RAISE EXCEPTION 'platform incident first event invalid';
                END IF;
            ELSE
                IF NEW.ordinal != previous.ordinal+1 OR
                    NEW.previous_event_id IS DISTINCT FROM previous.id
                    OR NEW.sequence <= previous.sequence OR NEW.detected_at < previous.detected_at
                    OR NEW.recorded_at < previous.recorded_at THEN
                    RAISE EXCEPTION 'platform incident event head invalid';
                END IF;
                IF NEW.event_type='acknowledged' THEN
                    IF previous.event_type='acknowledged' OR
                        NEW.acknowledged_event_id IS DISTINCT FROM previous.id OR
                        NEW.state IS DISTINCT FROM previous.state OR
                        NEW.snapshot IS DISTINCT FROM previous.snapshot OR
                        NEW.signature IS DISTINCT FROM previous.signature OR
                        NEW.source_occurred_at IS DISTINCT FROM previous.source_occurred_at OR
                        NEW.detected_at IS DISTINCT FROM previous.detected_at THEN
                        RAISE EXCEPTION 'platform incident acknowledgement invalid';
                    END IF;
                ELSIF NEW.signature = previous.signature THEN
                    RAISE EXCEPTION 'platform incident duplicate observation';
                END IF;
                IF NEW.event_type='not_reported' AND (
                    NEW.state != 'unverified' OR NEW.snapshot IS DISTINCT FROM previous.snapshot OR
                    NEW.source_occurred_at IS DISTINCT FROM previous.source_occurred_at) THEN
                    RAISE EXCEPTION 'platform incident missing source is not recovery';
                END IF;
            END IF;
            IF NEW.event_type='acknowledged' AND (
                NEW.request_scope IS NULL OR
                binding.source_scope NOT IN (NEW.request_scope,'shared') OR
                (NEW.request_scope='fixture' AND current_database() !~* '(^|_)test(_|$)')) THEN
                RAISE EXCEPTION 'platform incident acknowledgement scope invalid';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER incident_binding_insert BEFORE INSERT ON platform_incidents
            FOR EACH ROW EXECUTE FUNCTION validate_platform_incident_binding();
        CREATE TRIGGER incident_event_insert BEFORE INSERT ON platform_incident_events
            FOR EACH ROW EXECUTE FUNCTION validate_platform_incident_event();
        CREATE FUNCTION require_platform_incident_first_event()
            RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM platform_incident_events
                WHERE incident_id=NEW.id AND ordinal=1 AND event_type='observed'
                    AND detected_at=NEW.first_detected_at) THEN
                RAISE EXCEPTION 'platform incident binding requires its first observation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE CONSTRAINT TRIGGER incident_binding_requires_first_event
            AFTER INSERT ON platform_incidents DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION require_platform_incident_first_event();
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_incidents
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_incident_events
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM platform_incidents) OR
                EXISTS(SELECT 1 FROM platform_incident_events) THEN
                RAISE EXCEPTION 'cannot discard immutable platform incident history';
            END IF;
        END $$;
        DROP TABLE platform_incident_events;
        DROP TABLE platform_incidents;
        DROP FUNCTION validate_platform_incident_event();
        DROP FUNCTION validate_platform_incident_binding();
        DROP FUNCTION require_platform_incident_first_event();
        DROP FUNCTION require_platform_incident_lock();
    """)
