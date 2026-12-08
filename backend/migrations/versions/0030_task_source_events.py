"""Capture selected task SQL row edges, without backfill or incident delivery."""

from alembic import op

revision = "0030_task_source_events"
down_revision = "0029_alert_ledger"
branch_labels = None
depends_on = None

# Frozen migration vocabulary, deliberately independent of future Python readers.
CONTRACT = "platform-task-source/v1"
PUBLIC_REASONS = (
    "WINDOW_EXPIRED",
    "ATTEMPTS_EXHAUSTED",
    "LEASE_EXPIRED",
    "SOURCE_TEMPORARILY_UNAVAILABLE",
    "SOURCE_NOT_VERIFIED",
    "INPUT_NOT_READY",
    "INVALID_FROZEN_INPUT",
    "RESEARCH_DISABLED",
    "INSTANCE_REVISION_CHANGED",
    "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "COMPUTE_TIME_LIMIT",
    "PROCESSING_FAILED",
    "TASK_FAILURE_UNKNOWN",
)
NON_FAILURE_REASONS = (
    "INSUFFICIENT_SAMPLES",
    "OBSERVATION_ALREADY_EFFECTIVE",
    "USER_CANCELLED",
)
REASON_ALIASES = {
    "DELIVERY_LEASE_EXPIRED": "LEASE_EXPIRED",
    "PROCESSING_LEASE_EXPIRED": "LEASE_EXPIRED",
    "WORKER_LEASE_EXPIRED": "LEASE_EXPIRED",
    "CALENDAR_NOT_APPROVED": "SOURCE_NOT_VERIFIED",
    "PROVIDER_NOT_REGISTERED": "SOURCE_NOT_VERIFIED",
    "EXECUTION_DATA_NOT_APPROVED": "SOURCE_NOT_VERIFIED",
    "SOURCE_NOT_VERIFIED": "SOURCE_NOT_VERIFIED",
    "FORMAL_SNAPSHOT_REQUIRED": "INPUT_NOT_READY",
    "SNAPSHOT_NOT_SEALED": "INPUT_NOT_READY",
    "INCOMPLETE_BAR": "INPUT_NOT_READY",
    "TRADING_DAY_GAP": "INPUT_NOT_READY",
    "STRATEGY_NOT_RUNNING": "INSTANCE_REVISION_CHANGED",
    "FROZEN_STRATEGY_UNAVAILABLE": "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "FROZEN_STRATEGY_MISMATCH": "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "CALCULATION_FAILED": "PROCESSING_FAILED",
    **{
        code: "INVALID_FROZEN_INPUT"
        for code in (
            "FUTURE_INPUT",
            "SEALED_INPUT_MISMATCH",
            "SNAPSHOT_MEMBERSHIP_MISMATCH",
            "REGISTERED_REQUEST_INVALID",
            "REGISTERED_RELEASE_INVALID",
            "REGISTERED_CALENDAR_INVALID",
            "REGISTERED_CONFIG_INVALID",
            "REGISTERED_WINDOW_INVALID",
            "REGISTERED_WINDOW_MISMATCH",
            "REGISTERED_CONTEXT_MISMATCH",
            "REGISTERED_VALIDITY_EXPIRED",
            "DAY_ALREADY_EFFECTIVE",
            "BATCH_RUN_CONTEXT_MISMATCH",
            "REPORT_CONTEXT_MISMATCH",
            "DATASET_TIMING_MISMATCH",
            "DATASET_INTERVAL_MISMATCH",
            "CALENDAR_COVERAGE_EXPIRED",
        )
    },
}
_REASON_CASES = (
    "\n".join(
        f"WHEN value = '{value}' THEN '{value}'"
        for value in (*PUBLIC_REASONS, *NON_FAILURE_REASONS)
    )
    + "\n"
    + "\n".join(
        f"WHEN value = '{alias}' THEN '{canonical}'" for alias, canonical in REASON_ALIASES.items()
    )
)

UPGRADE_SQL = f"""
CREATE TABLE platform_task_source_capture (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton IS TRUE),
    contract varchar(32) NOT NULL DEFAULT '{CONTRACT}' CHECK(contract = '{CONTRACT}'),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE platform_task_source_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY CHECK(id BETWEEN 1 AND 9007199254740991),
    contract varchar(32) NOT NULL DEFAULT '{CONTRACT}' CHECK(contract = '{CONTRACT}'),
    source_relation varchar(32) NOT NULL CHECK(source_relation IN
        ('research_runs','research_attempts','backtest_runs','backtest_attempts')),
    run_id varchar(36) NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    operation varchar(8) NOT NULL CHECK(operation IN ('insert','update')),
    context jsonb,
    "before" jsonb,
    "after" jsonb NOT NULL CHECK(jsonb_typeof("after") = 'object'),
    CHECK((operation = 'insert' AND "before" IS NULL) OR
        (operation = 'update' AND "before" IS NOT NULL AND jsonb_typeof("before") = 'object')),
    CHECK((source_relation IN ('research_runs','backtest_runs') AND context IS NULL) OR
        (source_relation IN ('research_attempts','backtest_attempts') AND context IS NOT NULL
            AND jsonb_typeof(context) = 'object'))
);
CREATE INDEX ix_platform_task_source_events_run
    ON platform_task_source_events(source_relation,run_id,id);

CREATE FUNCTION platform_task_source_utc(value text) RETURNS text LANGUAGE sql STABLE STRICT AS $$
    SELECT to_char(value::timestamptz AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
$$;
CREATE FUNCTION platform_task_source_reason(value text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN value IS NULL THEN NULL
        {_REASON_CASES}
        ELSE 'TASK_REASON_UNRECOGNIZED' END
$$;
CREATE FUNCTION platform_task_source_enum(value text, choices text[]) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN value = ANY(choices) THEN value ELSE 'unknown' END
$$;
CREATE FUNCTION platform_task_source_job_type(request jsonb) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN jsonb_typeof(request->'job_type') = 'string'
        AND request->>'job_type' = 'registered_strategy_observation/v1'
        THEN 'registered_strategy_observation/v1' ELSE 'market_research' END
$$;
CREATE FUNCTION platform_task_source_release(request jsonb) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN platform_task_source_job_type(request) = 'registered_strategy_observation/v1'
        AND jsonb_typeof(request->'release_id') = 'string'
        AND request->>'release_id' ~
            '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$'
        THEN request->>'release_id' ELSE NULL END
$$;
CREATE FUNCTION platform_task_source_revision(request jsonb) RETURNS bigint
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN platform_task_source_job_type(request) = 'registered_strategy_observation/v1'
        AND jsonb_typeof(request->'instance_revision') = 'number'
        AND request->>'instance_revision' ~ '^[1-9][0-9]{{0,15}}$'
        THEN CASE WHEN (request->>'instance_revision')::bigint <= 9007199254740991
            THEN (request->>'instance_revision')::bigint ELSE NULL END
        ELSE NULL END
$$;

CREATE FUNCTION platform_task_source_identifier(value jsonb, kind text, nullable boolean)
RETURNS void LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE identifier text;
BEGIN
    IF value IS NULL OR value = 'null'::jsonb THEN
        IF nullable THEN RETURN; END IF;
        RAISE EXCEPTION 'task source identity invalid';
    END IF;
    IF jsonb_typeof(value) IS DISTINCT FROM 'string' THEN
        RAISE EXCEPTION 'task source identity invalid';
    END IF;
    identifier := value #>> '{{}}';
    IF position(chr(10) in identifier) > 0 OR position(chr(13) in identifier) > 0 THEN
        RAISE EXCEPTION 'task source identity invalid';
    END IF;
    IF kind = 'uuid' THEN
        IF length(identifier) != 36 OR identifier !~
            '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$' THEN
            RAISE EXCEPTION 'task source identity invalid';
        END IF;
    ELSIF kind = 'hash' THEN
        IF length(identifier) != 64 OR identifier !~ '^[0-9a-f]{{64}}$' THEN
            RAISE EXCEPTION 'task source identity invalid';
        END IF;
    ELSIF kind = 'instrument' THEN
        IF length(identifier) > 64 OR identifier !~
            '^[A-Z][A-Z0-9_]{{0,15}}:[A-Za-z0-9._-]{{1,47}}$' THEN
            RAISE EXCEPTION 'task source identity invalid';
        END IF;
    ELSE
        RAISE EXCEPTION 'task source identity invalid';
    END IF;
END $$;
CREATE FUNCTION platform_task_source_counter(value jsonb, minimum bigint)
RETURNS void LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF jsonb_typeof(value) IS DISTINCT FROM 'number' OR
        value::text !~ '^(0|[1-9][0-9]{{0,15}})$' THEN
        RAISE EXCEPTION 'task source identity invalid';
    END IF;
    IF (value::text)::bigint < minimum OR (value::text)::bigint > 9007199254740991 THEN
        RAISE EXCEPTION 'task source identity invalid';
    END IF;
END $$;
CREATE FUNCTION platform_task_source_validate_identity(relation text, r jsonb, parent jsonb)
RETURNS void LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF relation IN ('research_attempts','backtest_attempts') THEN
        PERFORM platform_task_source_identifier(r->'run_id','uuid',false);
        PERFORM platform_task_source_counter(r->'number',1);
        IF parent IS NULL OR jsonb_typeof(parent) IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'task source identity invalid';
        END IF;
        PERFORM platform_task_source_identifier(parent->'instrument_id','instrument',false);
        IF relation = 'research_attempts' THEN
            PERFORM platform_task_source_identifier(parent->'release_id','uuid',true);
            IF parent->'instance_revision' IS NOT NULL AND
                parent->'instance_revision' != 'null'::jsonb THEN
                PERFORM platform_task_source_counter(parent->'instance_revision',1);
            END IF;
        ELSE
            PERFORM platform_task_source_identifier(parent->'release_id','uuid',false);
            PERFORM platform_task_source_identifier(parent->'dataset_id','hash',false);
        END IF;
    ELSIF relation IN ('research_runs','backtest_runs') THEN
        IF parent IS NOT NULL THEN RAISE EXCEPTION 'task source identity invalid'; END IF;
        PERFORM platform_task_source_identifier(r->'id','uuid',false);
        PERFORM platform_task_source_counter(r->'attempt',0);
        PERFORM platform_task_source_identifier(r->'instrument_id','instrument',false);
        IF relation = 'research_runs' THEN
            PERFORM platform_task_source_identifier(r->'observation_id','hash',true);
            PERFORM platform_task_source_identifier(r->'snapshot_id','hash',true);
            PERFORM platform_task_source_identifier(r->'release_id','uuid',true);
            IF r->'instance_revision' IS NOT NULL AND r->'instance_revision' != 'null'::jsonb THEN
                PERFORM platform_task_source_counter(r->'instance_revision',1);
            END IF;
        ELSE
            PERFORM platform_task_source_identifier(r->'report_id','hash',true);
            PERFORM platform_task_source_identifier(r->'release_id','uuid',false);
            PERFORM platform_task_source_identifier(r->'dataset_id','hash',false);
        END IF;
    ELSE
        RAISE EXCEPTION 'task source identity invalid';
    END IF;
END $$;

CREATE FUNCTION platform_task_source_project(relation text, r jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
DECLARE result jsonb; dataset_identity jsonb;
BEGIN
    IF relation IN ('research_attempts','backtest_attempts') THEN
        RETURN jsonb_build_object(
            'run_id',r->'run_id', 'number',r->'number',
            'status',platform_task_source_enum(r->>'status', ARRAY[
                'queued','running','retry_wait','succeeded','failed','missed','blocked',
                'cancelled','expired','unknown']),
            'reason_code',platform_task_source_reason(r->>'reason_code'),
            'queued_at',platform_task_source_utc(r->>'queued_at'),
            'started_at',platform_task_source_utc(r->>'started_at'),
            'finished_at',platform_task_source_utc(r->>'finished_at'));
    END IF;
    result := jsonb_build_object(
        'id',r->'id',
        'status',platform_task_source_enum(r->>'status', ARRAY[
            'queued','running','retry_wait','succeeded','failed','missed','blocked',
            'cancelled','expired','unknown']),
        'reason_code',platform_task_source_reason(r->>'reason_code'), 'attempt',r->'attempt',
        'created_at',platform_task_source_utc(r->>'created_at'),
        'updated_at',platform_task_source_utc(r->>'updated_at'),
        'next_attempt_at',platform_task_source_utc(r->>'next_attempt_at'),
        'lease_until',platform_task_source_utc(r->>'lease_until'));
    IF relation = 'research_runs' THEN
        RETURN result || jsonb_build_object(
            'observation_id',r->'observation_id', 'snapshot_id',r->'snapshot_id',
            'instrument_id',r->'instrument_id',
            'data_mode',platform_task_source_enum(r->>'data_mode', ARRAY['real','fixture']),
            'kind',platform_task_source_enum(r->>'kind', ARRAY[
                'formal','initialization','backfill','revision']),
            'decision_date',to_char((r->>'decision_date')::date, 'YYYY-MM-DD'),
            'window_start',platform_task_source_utc(r->>'window_start'),
            'window_end',platform_task_source_utc(r->>'window_end'),
            'job_type',platform_task_source_job_type(r->'request'),
            'release_id',platform_task_source_release(r->'request'),
            'instance_revision',platform_task_source_revision(r->'request'));
    ELSIF relation = 'backtest_runs' THEN
        SELECT jsonb_build_object('instrument_id',d.instrument_id,
            'data_mode',platform_task_source_enum(d.data_mode, ARRAY['real','fixture']))
        INTO dataset_identity FROM backtest_datasets d WHERE d.id = r->>'dataset_id';
        IF NOT FOUND THEN RAISE EXCEPTION 'task source dataset identity missing'; END IF;
        RETURN result || dataset_identity || jsonb_build_object(
            'report_id',r->'report_id', 'release_id',r->'release_id', 'dataset_id',r->'dataset_id');
    END IF;
    RAISE EXCEPTION 'task source relation invalid';
END $$;

CREATE FUNCTION platform_task_source_context(relation text, r jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
DECLARE result jsonb;
BEGIN
    IF relation = 'research_attempts' THEN
        SELECT jsonb_build_object(
            'job_type',platform_task_source_job_type(p.request),
            'instrument_id',p.instrument_id,
            'data_mode',platform_task_source_enum(p.data_mode, ARRAY['real','fixture']),
            'kind',platform_task_source_enum(p.kind, ARRAY[
                'formal','initialization','backfill','revision']),
            'decision_date',to_char(p.decision_date,'YYYY-MM-DD'),
            'window_start',platform_task_source_utc(p.window_start::text),
            'window_end',platform_task_source_utc(p.window_end::text),
            'release_id',platform_task_source_release(p.request),
            'instance_revision',platform_task_source_revision(p.request))
        INTO result FROM research_runs p WHERE p.id = r->>'run_id';
    ELSIF relation = 'backtest_attempts' THEN
        SELECT jsonb_build_object('release_id',p.release_id, 'dataset_id',p.dataset_id,
            'instrument_id',d.instrument_id,
            'data_mode',platform_task_source_enum(d.data_mode, ARRAY['real','fixture']))
        INTO result FROM backtest_runs p JOIN backtest_datasets d ON d.id = p.dataset_id
            WHERE p.id = r->>'run_id';
    ELSE
        RETURN NULL;
    END IF;
    IF NOT FOUND THEN RAISE EXCEPTION 'task source parent identity missing'; END IF;
    RETURN result;
END $$;

CREATE FUNCTION capture_platform_task_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_projection jsonb; new_projection jsonb; observed_context jsonb; source_run_id text;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF TG_TABLE_NAME IN ('research_runs','backtest_runs') THEN
            IF OLD.id IS DISTINCT FROM NEW.id THEN
                RAISE EXCEPTION 'task source row identity cannot change';
            END IF;
        ELSIF OLD.run_id IS DISTINCT FROM NEW.run_id OR OLD.number IS DISTINCT FROM NEW.number THEN
            RAISE EXCEPTION 'task source row identity cannot change';
        END IF;
        old_projection := platform_task_source_project(TG_TABLE_NAME,to_jsonb(OLD));
    END IF;
    new_projection := platform_task_source_project(TG_TABLE_NAME,to_jsonb(NEW));
    observed_context := platform_task_source_context(TG_TABLE_NAME,to_jsonb(NEW));
    PERFORM platform_task_source_validate_identity(TG_TABLE_NAME,new_projection,observed_context);
    IF old_projection IS NOT NULL THEN
        PERFORM platform_task_source_validate_identity(
            TG_TABLE_NAME,old_projection,observed_context);
    END IF;
    IF TG_OP = 'UPDATE' AND old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW;
    END IF;
    source_run_id := CASE WHEN TG_TABLE_NAME IN ('research_runs','backtest_runs')
        THEN new_projection->>'id' ELSE new_projection->>'run_id' END;
    INSERT INTO platform_task_source_events(
        source_relation,run_id,operation,context,"before","after")
        VALUES(TG_TABLE_NAME,source_run_id,lower(TG_OP),observed_context,old_projection,new_projection);
    RETURN NEW;
END $$;

CREATE FUNCTION reject_platform_task_source_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'task source history is immutable'; END $$;
CREATE FUNCTION guard_platform_task_source_insert() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF pg_trigger_depth() < 2 THEN RAISE EXCEPTION 'task source insert requires source trigger';
    END IF;
    PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false);
    PERFORM platform_task_source_validate_identity(NEW.source_relation,NEW."after",NEW.context);
    IF NEW."before" IS NOT NULL THEN
        PERFORM platform_task_source_validate_identity(
            NEW.source_relation,NEW."before",NEW.context);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER task_source_insert BEFORE INSERT ON platform_task_source_events
    FOR EACH ROW EXECUTE FUNCTION guard_platform_task_source_insert();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_task_source_events
    FOR EACH ROW EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_task_source_capture
    FOR EACH ROW EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_task_source_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_task_source_capture
    FOR EACH STATEMENT EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER task_source_capture AFTER INSERT OR UPDATE ON research_runs
    FOR EACH ROW EXECUTE FUNCTION capture_platform_task_source();
CREATE TRIGGER task_source_capture AFTER INSERT OR UPDATE ON research_attempts
    FOR EACH ROW EXECUTE FUNCTION capture_platform_task_source();
CREATE TRIGGER task_source_capture AFTER INSERT OR UPDATE ON backtest_runs
    FOR EACH ROW EXECUTE FUNCTION capture_platform_task_source();
CREATE TRIGGER task_source_capture AFTER INSERT OR UPDATE ON backtest_attempts
    FOR EACH ROW EXECUTE FUNCTION capture_platform_task_source();
-- Only this installation boundary is recorded. Existing source rows are not replayed.
INSERT INTO platform_task_source_capture(singleton) VALUES(true);
"""

DOWNGRADE_SQL = """
LOCK TABLE research_runs,research_attempts,backtest_runs,backtest_attempts
    IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_task_source_events) THEN
        RAISE EXCEPTION 'cannot discard immutable task source history';
    END IF;
END $$;
DROP TRIGGER task_source_capture ON research_runs;
DROP TRIGGER task_source_capture ON research_attempts;
DROP TRIGGER task_source_capture ON backtest_runs;
DROP TRIGGER task_source_capture ON backtest_attempts;
DROP TABLE platform_task_source_events;
DROP TABLE platform_task_source_capture;
DROP FUNCTION capture_platform_task_source();
DROP FUNCTION guard_platform_task_source_insert();
DROP FUNCTION reject_platform_task_source_rewrite();
DROP FUNCTION platform_task_source_context(text,jsonb);
DROP FUNCTION platform_task_source_project(text,jsonb);
DROP FUNCTION platform_task_source_validate_identity(text,jsonb,jsonb);
DROP FUNCTION platform_task_source_counter(jsonb,bigint);
DROP FUNCTION platform_task_source_identifier(jsonb,text,boolean);
DROP FUNCTION platform_task_source_revision(jsonb);
DROP FUNCTION platform_task_source_release(jsonb);
DROP FUNCTION platform_task_source_job_type(jsonb);
DROP FUNCTION platform_task_source_enum(text,text[]);
DROP FUNCTION platform_task_source_reason(text);
DROP FUNCTION platform_task_source_utc(text);
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
