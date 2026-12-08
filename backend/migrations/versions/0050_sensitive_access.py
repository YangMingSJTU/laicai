"""Immutable observations of actual server access decisions, with no command fiction."""

from alembic import op

revision = "0050_sensitive_access"
down_revision = "0049_operation_audit"
branch_labels = None
depends_on = None

UPGRADE_SQL = r"""
CREATE TABLE platform_sensitive_access_events (
    id varchar(64) NOT NULL CONSTRAINT pk_platform_sensitive_access_events PRIMARY KEY,
    ordinal bigint GENERATED ALWAYS AS IDENTITY (MAXVALUE 9007199254740991) NOT NULL,
    occurrence_id varchar(32) NOT NULL,
    source_kind varchar(32) NOT NULL,
    occurred_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    CONSTRAINT ck_platform_sensitive_access_events_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_platform_sensitive_access_events_ordinal_range
        CHECK(ordinal BETWEEN 1 AND 9007199254740991),
    CONSTRAINT ck_platform_sensitive_access_events_occurrence_uuid
        CHECK(occurrence_id ~ '^[0-9a-f]{32}$'),
    CONSTRAINT ck_platform_sensitive_access_events_source_kind
        CHECK(source_kind = 'server_access_decision'),
    CONSTRAINT ck_platform_sensitive_access_events_clocks
        CHECK(isfinite(occurred_at) AND isfinite(recorded_at)),
    CONSTRAINT ck_platform_sensitive_access_events_payload_object
        CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_platform_sensitive_access_events_payload_size
        CHECK(octet_length(payload::text) <= 8192),
    CONSTRAINT uq_sensitive_access_ordinal UNIQUE(ordinal),
    CONSTRAINT uq_sensitive_access_occurrence UNIQUE(occurrence_id)
);

CREATE FUNCTION seal_sensitive_access_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE e jsonb; keys text[]; item text; action text; outcome text; reason text;
    successful boolean; occurred timestamptz;
BEGIN
    e := NEW.payload;
    IF jsonb_typeof(e) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    SELECT array_agg(key ORDER BY key) INTO keys FROM jsonb_object_keys(e) AS entry(key);
    IF keys IS DISTINCT FROM ARRAY['action','actor','after_version','before_version','context',
        'contract','object','occurred_at','occurrence_id','outcome','reason','source_kind'] THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    FOREACH item IN ARRAY ARRAY['contract','source_kind','occurrence_id','action','outcome',
                               'reason','occurred_at'] LOOP
        IF jsonb_typeof(e->item) IS DISTINCT FROM 'string' THEN
            RAISE EXCEPTION 'sensitive access event invalid';
        END IF;
    END LOOP;
    IF e->>'contract' != 'sensitive-access-event/v1' OR
       e->>'source_kind' != 'server_access_decision' OR
       (e->>'occurrence_id') !~ '^[0-9a-f]{32}$' OR
       e->'before_version' IS DISTINCT FROM 'null'::jsonb OR
       e->'after_version' IS DISTINCT FROM 'null'::jsonb THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    IF jsonb_typeof(e->'actor') IS DISTINCT FROM 'object' OR
       jsonb_typeof(e->'object') IS DISTINCT FROM 'object' OR
       jsonb_typeof(e->'context') IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    SELECT array_agg(key ORDER BY key) INTO keys
        FROM jsonb_object_keys(e->'actor') AS entry(key);
    IF keys IS DISTINCT FROM ARRAY['channel','kind'] OR
       jsonb_typeof(e#>'{actor,channel}') IS DISTINCT FROM 'string' OR
       jsonb_typeof(e#>'{actor,kind}') IS DISTINCT FROM 'string' OR
       e#>>'{actor,channel}' != 'http' THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    SELECT array_agg(key ORDER BY key) INTO keys
        FROM jsonb_object_keys(e->'object') AS entry(key);
    IF keys IS DISTINCT FROM ARRAY['id','kind'] OR
       jsonb_typeof(e#>'{object,id}') IS DISTINCT FROM 'string' OR
       jsonb_typeof(e#>'{object,kind}') IS DISTINCT FROM 'string' OR
       e#>>'{object,kind}' != 'api_instance' OR
       (e#>>'{object,id}') !~
           '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    SELECT array_agg(key ORDER BY key) INTO keys
        FROM jsonb_object_keys(e->'context') AS entry(key);
    IF keys IS DISTINCT FROM ARRAY['access_policy_fingerprint','schema_revision',
                                  'source_fingerprint'] THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    FOREACH item IN ARRAY ARRAY['schema_revision','source_fingerprint','access_policy_fingerprint']
    LOOP
        IF jsonb_typeof(e->'context'->item) IS DISTINCT FROM 'string' THEN
            RAISE EXCEPTION 'sensitive access event invalid';
        END IF;
    END LOOP;
    IF length(e#>>'{context,schema_revision}') > 128 OR
       (e#>>'{context,schema_revision}') !~ '^[0-9]{4}_[a-z][a-z0-9_]*$' OR
       (e#>>'{context,source_fingerprint}') !~ '^[0-9a-f]{64}$' OR
       (e#>>'{context,access_policy_fingerprint}') !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    action := e->>'action'; outcome := e->>'outcome'; reason := e->>'reason';
    IF action NOT IN ('access.login','access.logout') OR
       outcome NOT IN ('session_created','logout_processed','rejected','unavailable') THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    successful := outcome IN ('session_created','logout_processed');
    IF e#>>'{actor,kind}' != (CASE WHEN successful THEN 'authenticated_single_user'
                                 ELSE 'unauthenticated_request' END) THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    IF outcome='session_created' THEN
        IF action!='access.login' OR reason!='ACCESS_SESSION_CREATED' THEN
            RAISE EXCEPTION 'sensitive access event invalid';
        END IF;
    ELSIF outcome='logout_processed' THEN
        IF action!='access.logout' OR reason!='ACCESS_LOGOUT_PROCESSED' THEN
            RAISE EXCEPTION 'sensitive access event invalid';
        END IF;
    ELSIF outcome='unavailable' THEN
        IF NOT (reason='ACCESS_RUNTIME_UNAVAILABLE' OR
                (action='access.login' AND reason='ACCESS_LOGIN_UNAVAILABLE')) THEN
            RAISE EXCEPTION 'sensitive access event invalid';
        END IF;
    ELSIF NOT (reason IN ('ACCESS_DISABLED','ACCESS_REQUEST_REJECTED','ACCESS_REQUEST_TIMED_OUT',
                          'ACCESS_ORIGIN_REJECTED','ACCESS_AUTHENTICATION_REQUIRED') OR
              (action='access.login' AND reason IN ('ACCESS_LOGIN_REJECTED',
                                                   'ACCESS_LOGIN_THROTTLED')) OR
              (action='access.logout' AND reason='ACCESS_CSRF_REJECTED')) THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    occurred := (e->>'occurred_at')::timestamptz;
    IF NOT isfinite(occurred) OR e->>'occurred_at' != operation_audit_utc(occurred) OR
       NEW.occurred_at IS DISTINCT FROM occurred OR
       NEW.occurrence_id IS DISTINCT FROM e->>'occurrence_id' OR
       NEW.source_kind IS DISTINCT FROM e->>'source_kind' THEN
        RAISE EXCEPTION 'sensitive access event invalid';
    END IF;
    NEW.recorded_at := clock_timestamp();
    NEW.id := encode(sha256(convert_to(operation_audit_canonical(jsonb_build_object(
        'contract','sensitive-access-record/v1','ordinal',NEW.ordinal,'event',e,
        'recorded_at',operation_audit_utc(NEW.recorded_at))),'UTF8')),'hex');
    RETURN NEW;
END $$;

CREATE FUNCTION reject_sensitive_access_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'sensitive access history is immutable'; END $$;
CREATE TRIGGER sensitive_access_insert BEFORE INSERT ON platform_sensitive_access_events
    FOR EACH ROW EXECUTE FUNCTION seal_sensitive_access_insert();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_sensitive_access_events
    FOR EACH ROW EXECUTE FUNCTION reject_sensitive_access_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_sensitive_access_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_sensitive_access_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE platform_sensitive_access_events IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_sensitive_access_events) THEN
        RAISE EXCEPTION 'cannot discard immutable sensitive access history';
    END IF;
END $$;
DROP TABLE platform_sensitive_access_events;
DROP FUNCTION seal_sensitive_access_insert();
DROP FUNCTION reject_sensitive_access_rewrite();
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
