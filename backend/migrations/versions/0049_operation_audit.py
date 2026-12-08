"""Atomically capture completed strategy/account commands without a global audit lock."""

from alembic import op

revision = "0049_operation_audit"
down_revision = "0048_stock_share_evidence"
branch_labels = None
depends_on = None

UPGRADE_SQL = r"""
CREATE TABLE platform_operation_audit_events (
    id varchar(64) NOT NULL CONSTRAINT pk_platform_operation_audit_events PRIMARY KEY,
    ordinal bigint GENERATED ALWAYS AS IDENTITY (MAXVALUE 9007199254740991) NOT NULL,
    scope varchar(16) NOT NULL,
    source_ref varchar(64) NOT NULL DEFAULT
        encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex'),
    source_digest varchar(64) NOT NULL,
    strategy_command_key varchar(128),
    simulation_command_key varchar(128),
    occurred_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT ck_platform_operation_audit_events_id_hash CHECK(id ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_platform_operation_audit_events_source_ref_hash
        CHECK(source_ref ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_platform_operation_audit_events_source_digest_hash
        CHECK(source_digest ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_platform_operation_audit_events_ordinal_range
        CHECK(ordinal BETWEEN 1 AND 9007199254740991),
    CONSTRAINT ck_platform_operation_audit_events_scope CHECK(scope IN ('real','fixture')),
    CONSTRAINT ck_platform_operation_audit_events_one_source
        CHECK((strategy_command_key IS NULL) <> (simulation_command_key IS NULL)),
    CONSTRAINT ck_platform_operation_audit_events_clocks
        CHECK(isfinite(occurred_at) AND isfinite(recorded_at)),
    CONSTRAINT ck_platform_operation_audit_events_payload_object
        CHECK(jsonb_typeof(payload) = 'object'),
    CONSTRAINT ck_platform_operation_audit_events_payload_size
        CHECK(octet_length(payload::text) <= 8192),
    CONSTRAINT uq_operation_audit_ordinal UNIQUE(ordinal),
    CONSTRAINT uq_operation_audit_source_ref UNIQUE(source_ref),
    CONSTRAINT uq_operation_audit_strategy_command UNIQUE(strategy_command_key),
    CONSTRAINT uq_operation_audit_simulation_command UNIQUE(simulation_command_key),
    CONSTRAINT fk_operation_audit_strategy_command FOREIGN KEY(strategy_command_key)
        REFERENCES strategy_commands(key),
    CONSTRAINT fk_operation_audit_simulation_command FOREIGN KEY(simulation_command_key)
        REFERENCES simulation_commands(key)
);

CREATE FUNCTION operation_audit_utc(value timestamptz) RETURNS text
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF value IS NULL OR NOT isfinite(value) THEN
        RAISE EXCEPTION 'operation audit clock invalid';
    END IF;
    RETURN to_char(value AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US') || '+00:00';
END $$;

CREATE FUNCTION operation_audit_canonical(value jsonb) RETURNS text
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE result text;
BEGIN
    IF value IS NULL THEN RAISE EXCEPTION 'operation audit JSON invalid'; END IF;
    CASE jsonb_typeof(value)
        WHEN 'object' THEN
            SELECT '{' || coalesce(string_agg(to_jsonb(key)::text || ':' ||
                operation_audit_canonical(item),',' ORDER BY key COLLATE "C"),'') || '}'
            INTO result FROM jsonb_each(value) AS entry(key,item);
        WHEN 'array' THEN
            SELECT '[' || coalesce(string_agg(operation_audit_canonical(item),','
                ORDER BY number),'') || ']' INTO result
            FROM jsonb_array_elements(value) WITH ORDINALITY AS entry(item,number);
        ELSE result := value::text;
    END CASE;
    RETURN result;
END $$;

CREATE FUNCTION operation_audit_integer(value jsonb, minimum bigint) RETURNS bigint
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE result bigint;
BEGIN
    IF jsonb_typeof(value) IS DISTINCT FROM 'number' OR
       value::text !~ '^(0|[1-9][0-9]*)$' OR length(value::text)>16 THEN
        RAISE EXCEPTION 'operation audit version invalid';
    END IF;
    result := value::text::bigint;
    IF result < minimum OR result > 9007199254740991 THEN
        RAISE EXCEPTION 'operation audit version invalid';
    END IF;
    RETURN result;
END $$;

CREATE FUNCTION operation_audit_version(kind text, identifier text, number bigint) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF identifier IS NULL OR identifier !~
       '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' OR
       number IS NULL OR number < 0 OR number > 9007199254740991 OR kind IS NULL OR
       kind NOT IN ('draft_revision','release_version','instance_revision',
                    'visibility_revision','account_revision','benchmark_revision') OR
       (kind NOT IN ('account_revision','benchmark_revision') AND number=0) THEN
        RAISE EXCEPTION 'operation audit version invalid';
    END IF;
    RETURN jsonb_build_object('kind',kind,'object_id',identifier,'value',number);
END $$;

CREATE FUNCTION operation_audit_scope(config jsonb) RETURNS text
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF jsonb_typeof(config) IS DISTINCT FROM 'object' OR
       jsonb_typeof(config->'instrument_ids') IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'operation audit scope invalid';
    END IF;
    IF jsonb_array_length(config->'instrument_ids') != 1 OR
       jsonb_typeof(config->'instrument_ids'->0) IS DISTINCT FROM 'string' OR
       length(config->'instrument_ids'->>0)=0 THEN
        RAISE EXCEPTION 'operation audit scope invalid';
    END IF;
    RETURN CASE WHEN left(config->'instrument_ids'->>0,5)='TEST:'
        THEN 'fixture' ELSE 'real' END;
END $$;

CREATE FUNCTION operation_audit_actor() RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
DECLARE raw text; result jsonb; keys text[];
BEGIN
    raw := current_setting('laicai.operation_audit_actor',true);
    IF raw IS NULL OR raw='' THEN
        RETURN jsonb_build_object('kind','local_program','channel','local_program');
    END IF;
    BEGIN result := raw::jsonb;
    EXCEPTION WHEN OTHERS THEN RAISE EXCEPTION 'operation audit actor invalid'; END;
    IF jsonb_typeof(result) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'operation audit actor invalid';
    END IF;
    SELECT array_agg(key ORDER BY key) INTO keys FROM json_each(raw::json) AS entry(key,item);
    IF keys IS DISTINCT FROM ARRAY['channel','kind'] OR
       jsonb_typeof(result->'kind') IS DISTINCT FROM 'string' OR
       jsonb_typeof(result->'channel') IS DISTINCT FROM 'string' THEN
        RAISE EXCEPTION 'operation audit actor invalid';
    END IF;
    IF NOT ((result->>'kind'='local_program' AND result->>'channel'='local_program') OR
            (result->>'kind' IN ('authenticated_single_user','unauthenticated_request') AND
             result->>'channel'='http')) THEN
        RAISE EXCEPTION 'operation audit actor invalid';
    END IF;
    RETURN result;
END $$;

CREATE FUNCTION operation_audit_source_digest(relation text, source_key text) RETURNS text
LANGUAGE plpgsql VOLATILE AS $$
DECLARE source record; account text := NULL; body jsonb;
BEGIN
    IF relation='strategy_commands' THEN
        SELECT * INTO source FROM strategy_commands WHERE key=source_key;
        IF NOT FOUND THEN RAISE EXCEPTION 'operation audit source invalid'; END IF;
    ELSIF relation='simulation_commands' THEN
        SELECT * INTO source FROM simulation_commands WHERE key=source_key;
        IF NOT FOUND THEN RAISE EXCEPTION 'operation audit source invalid'; END IF;
        account := source.account_id;
    ELSE RAISE EXCEPTION 'operation audit source invalid';
    END IF;
    body := jsonb_build_object('relation',relation,'key',source.key,
        'request_hash',source.request_hash,'operation',source.operation,'response',source.response,
        'created_at',operation_audit_utc(source.created_at),'account_id',account);
    RETURN encode(sha256(convert_to(operation_audit_canonical(body),'UTF8')),'hex');
END $$;

CREATE FUNCTION operation_audit_projection(relation text, source_key text) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    source record; published record; account record; pair record; strategy record; fact record;
    response jsonb; operation text; identifier text; kind text; version_kind text; scope text;
    number bigint; previous jsonb := NULL; following jsonb; reason text := 'command_recorded';
BEGIN
    IF relation='strategy_commands' THEN
        SELECT * INTO source FROM strategy_commands WHERE key=source_key;
        IF NOT FOUND OR jsonb_typeof(source.response) IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'operation audit source invalid';
        END IF;
        response := source.response; operation := source.operation;
        IF operation IN ('create','update','validate','copy') THEN
            identifier := response->>'id'; kind := 'draft';
            number := operation_audit_integer(response->'revision',1);
            scope := operation_audit_scope(response->'config');
            following := operation_audit_version('draft_revision',identifier,number);
            IF operation IN ('create','copy') AND number != 1 THEN
                RAISE EXCEPTION 'operation audit source invalid';
            END IF;
            IF operation='create' THEN
                IF response->'origin_release_id' IS DISTINCT FROM 'null'::jsonb THEN
                    RAISE EXCEPTION 'operation audit source invalid';
                END IF;
            ELSIF operation='update' THEN
                IF number < 2 THEN RAISE EXCEPTION 'operation audit source invalid'; END IF;
            ELSIF operation='validate' THEN
                IF jsonb_typeof(response->'validation') IS DISTINCT FROM 'object' OR
                   jsonb_typeof(response->'validation'->'passed') IS DISTINCT FROM 'boolean' OR
                   operation_audit_integer(response->'validation'->'checked_revision',1) != number
                THEN
                    RAISE EXCEPTION 'operation audit source invalid';
                END IF;
                reason := 'validation_result_saved';
            ELSE
                SELECT * INTO published FROM strategy_releases
                    WHERE id=response->>'origin_release_id';
                IF NOT FOUND OR operation_audit_scope(published.config) IS DISTINCT FROM scope OR
                   published.config->'instrument_ids' IS DISTINCT FROM
                        response->'config'->'instrument_ids'
                THEN RAISE EXCEPTION 'operation audit source invalid'; END IF;
                previous := operation_audit_version(
                    'release_version',published.id,published.version);
            END IF;
        ELSIF operation='publish' THEN
            identifier := response->>'id'; kind := 'release';
            scope := operation_audit_scope(response->'config');
            previous := operation_audit_version('draft_revision',response->>'draft_id',
                operation_audit_integer(response->'draft_revision',1));
            following := operation_audit_version('release_version',identifier,
                operation_audit_integer(response->'version',1));
            SELECT * INTO published FROM strategy_releases WHERE id=identifier;
            IF NOT FOUND OR published.draft_id IS DISTINCT FROM response->>'draft_id' OR
               to_jsonb(published.draft_revision) IS DISTINCT FROM response->'draft_revision' OR
               to_jsonb(published.version) IS DISTINCT FROM response->'version' OR
               published.config IS DISTINCT FROM response->'config' THEN
                RAISE EXCEPTION 'operation audit source invalid';
            END IF;
        ELSIF operation IN ('instance','visibility') THEN
            identifier := response->>'release_id';
            SELECT * INTO published FROM strategy_releases WHERE id=identifier;
            IF NOT FOUND THEN RAISE EXCEPTION 'operation audit source invalid'; END IF;
            scope := operation_audit_scope(published.config);
            number := operation_audit_integer(response->'revision',1);
            IF operation='instance' THEN
                IF jsonb_typeof(response->'desired_state') IS DISTINCT FROM 'string' OR
                   response->>'desired_state' NOT IN ('disabled','running','paused','stopped') THEN
                    RAISE EXCEPTION 'operation audit source invalid';
                END IF;
                kind := 'instance'; version_kind := 'instance_revision';
            ELSE
                IF jsonb_typeof(response->'archived') IS DISTINCT FROM 'boolean' THEN
                    RAISE EXCEPTION 'operation audit source invalid';
                END IF;
                kind := 'release_visibility'; version_kind := 'visibility_revision';
            END IF;
            following := operation_audit_version(version_kind,identifier,number);
        ELSE RAISE EXCEPTION 'operation audit source invalid';
        END IF;
        operation := 'strategy.' || operation;
    ELSIF relation='simulation_commands' THEN
        SELECT * INTO source FROM simulation_commands WHERE key=source_key;
        IF NOT FOUND OR jsonb_typeof(source.response) IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'operation audit source invalid';
        END IF;
        response := source.response; operation := source.operation;
        SELECT * INTO account FROM simulation_accounts WHERE id=source.account_id;
        IF NOT FOUND OR account.id IS DISTINCT FROM response->>'id' OR
           account.role IS DISTINCT FROM response->>'role' OR
           account.data_mode IS DISTINCT FROM response->>'data_mode' OR
           account.release_id IS DISTINCT FROM response->>'release_id' OR
           account.instrument_id IS DISTINCT FROM response->>'instrument_id' OR
           account.currency IS DISTINCT FROM response->>'currency' OR
           account.binding_hash IS DISTINCT FROM response->>'binding_hash' OR
           response->>'processed_at' IS NULL OR
           (response->>'processed_at')::timestamptz IS DISTINCT FROM source.created_at OR
           account.role NOT IN ('strategy','benchmark') OR
           account.data_mode NOT IN ('real','fixture') OR
           ((account.data_mode='fixture') <> (left(account.instrument_id,5)='TEST:')) THEN
            RAISE EXCEPTION 'operation audit source invalid';
        END IF;
        number := operation_audit_integer(response->'revision',0);
        IF operation='open' THEN
            IF number != 0 OR source.created_at IS DISTINCT FROM account.created_at THEN
                RAISE EXCEPTION 'operation audit source invalid';
            END IF;
        ELSIF operation IN ('submit','cancel','state','archive','confirm','resume','action') THEN
            SELECT * INTO fact FROM simulation_facts WHERE command_key=source.key;
            IF NOT FOUND OR number=0 OR fact.account_id IS DISTINCT FROM account.id OR
               fact.operation IS DISTINCT FROM operation OR fact.sequence IS DISTINCT FROM number OR
               fact.result_hash IS DISTINCT FROM response->>'state_hash' OR
               fact.processed_at IS DISTINCT FROM source.created_at THEN
                RAISE EXCEPTION 'operation audit source invalid';
            END IF;
        ELSE RAISE EXCEPTION 'operation audit source invalid';
        END IF;
        scope := account.data_mode; identifier := account.id;
        kind := 'account'; version_kind := 'account_revision';
        IF account.role='benchmark' THEN
            SELECT * INTO pair FROM simulation_benchmark_pairs
                WHERE benchmark_account_id=account.id;
            IF NOT FOUND THEN RAISE EXCEPTION 'operation audit pair invalid'; END IF;
            SELECT * INTO strategy FROM simulation_accounts WHERE id=pair.strategy_account_id;
            IF NOT FOUND OR strategy.role IS DISTINCT FROM 'strategy' OR
               account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
               strategy.binding->>'pair_id' IS DISTINCT FROM pair.id OR
               account.release_id IS DISTINCT FROM strategy.release_id OR
               account.instrument_id IS DISTINCT FROM strategy.instrument_id OR
               account.currency IS DISTINCT FROM strategy.currency OR
               account.data_mode IS DISTINCT FROM strategy.data_mode THEN
                RAISE EXCEPTION 'operation audit pair invalid';
            END IF;
            identifier := strategy.id; kind := 'benchmark'; version_kind := 'benchmark_revision';
        END IF;
        following := operation_audit_version(version_kind,identifier,number);
        operation := 'account.' || operation;
    ELSE RAISE EXCEPTION 'operation audit source invalid';
    END IF;
    RETURN jsonb_build_object('scope',scope,'action',operation,
        'object',jsonb_build_object('kind',kind,'id',identifier),
        'before_version',previous,'after_version',following,'reason',reason,
        'occurred_at',operation_audit_utc(source.created_at));
END $$;

CREATE FUNCTION validate_operation_audit_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE relation text; source_key text; projection jsonb;
BEGIN
    IF pg_trigger_depth() != 2 OR
       ((NEW.strategy_command_key IS NULL) = (NEW.simulation_command_key IS NULL)) THEN
        RAISE EXCEPTION 'operation audit producer required';
    END IF;
    IF NEW.strategy_command_key IS NOT NULL THEN
        relation := 'strategy_commands'; source_key := NEW.strategy_command_key;
    ELSE relation := 'simulation_commands'; source_key := NEW.simulation_command_key;
    END IF;
    projection := operation_audit_projection(relation,source_key);
    NEW.scope := projection->>'scope';
    NEW.occurred_at := (projection->>'occurred_at')::timestamptz;
    NEW.recorded_at := clock_timestamp();
    NEW.source_digest := operation_audit_source_digest(relation,source_key);
    NEW.payload := projection || jsonb_build_object('contract','operation-audit-record/v1',
        'ordinal',NEW.ordinal,'actor',operation_audit_actor(),
        'recorded_at',operation_audit_utc(NEW.recorded_at),'result','recorded',
        'source_ref',NEW.source_ref);
    NEW.id := encode(sha256(convert_to(operation_audit_canonical(NEW.payload),'UTF8')),'hex');
    RETURN NEW;
END $$;

CREATE FUNCTION capture_operation_audit_command() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME='strategy_commands' THEN
        INSERT INTO platform_operation_audit_events(strategy_command_key) VALUES(NEW.key);
    ELSIF TG_TABLE_NAME='simulation_commands' THEN
        INSERT INTO platform_operation_audit_events(simulation_command_key) VALUES(NEW.key);
    ELSE RAISE EXCEPTION 'operation audit producer invalid';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION protect_operation_audit_strategy_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'strategy command history is immutable'; END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.response IS NOT NULL AND NEW.response != 'null'::jsonb THEN
            RAISE EXCEPTION 'strategy command must start pending';
        END IF;
    ELSIF OLD.response IS NOT NULL AND OLD.response != 'null'::jsonb THEN
        RAISE EXCEPTION 'strategy command history is immutable';
    ELSIF NEW IS DISTINCT FROM OLD THEN
        IF NEW.key IS DISTINCT FROM OLD.key OR NEW.operation IS DISTINCT FROM OLD.operation OR
           NEW.request_hash IS DISTINCT FROM OLD.request_hash OR
           NEW.created_at IS DISTINCT FROM OLD.created_at OR
           (NEW.response IS NOT NULL AND NEW.response != 'null'::jsonb AND
            jsonb_typeof(NEW.response) IS DISTINCT FROM 'object') THEN
            RAISE EXCEPTION 'strategy command history is immutable';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION reject_operation_audit_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'operation command audit history is immutable'; END $$;

CREATE TRIGGER operation_audit_insert BEFORE INSERT ON platform_operation_audit_events
    FOR EACH ROW EXECUTE FUNCTION validate_operation_audit_insert();
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_operation_audit_events
    FOR EACH ROW EXECUTE FUNCTION reject_operation_audit_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_operation_audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_operation_audit_rewrite();
CREATE TRIGGER operation_audit_strategy_source BEFORE INSERT OR UPDATE OR DELETE
    ON strategy_commands
    FOR EACH ROW EXECUTE FUNCTION protect_operation_audit_strategy_source();
CREATE TRIGGER operation_audit_strategy_truncate BEFORE TRUNCATE ON strategy_commands
    FOR EACH STATEMENT EXECUTE FUNCTION reject_operation_audit_rewrite();
CREATE TRIGGER operation_audit_strategy_completed AFTER UPDATE ON strategy_commands
    FOR EACH ROW WHEN ((OLD.response IS NULL OR OLD.response='null'::jsonb) AND
        NEW.response IS NOT NULL AND NEW.response != 'null'::jsonb)
    EXECUTE FUNCTION capture_operation_audit_command();
-- The normal benchmark opening command precedes its pair INSERT. Capture at
-- transaction completion so the original immutable visible owner exists.
CREATE CONSTRAINT TRIGGER operation_audit_simulation_created AFTER INSERT ON simulation_commands
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION capture_operation_audit_command();
CREATE TRIGGER operation_audit_simulation_truncate BEFORE TRUNCATE ON simulation_commands
    FOR EACH STATEMENT EXECUTE FUNCTION reject_operation_audit_rewrite();
"""

DOWNGRADE_SQL = """
LOCK TABLE platform_operation_audit_events, strategy_commands, simulation_commands
    IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_operation_audit_events) THEN
        RAISE EXCEPTION 'cannot discard immutable operation audit history';
    END IF;
END $$;
DROP TRIGGER operation_audit_strategy_source ON strategy_commands;
DROP TRIGGER operation_audit_strategy_truncate ON strategy_commands;
DROP TRIGGER operation_audit_strategy_completed ON strategy_commands;
DROP TRIGGER operation_audit_simulation_created ON simulation_commands;
DROP TRIGGER operation_audit_simulation_truncate ON simulation_commands;
DROP TABLE platform_operation_audit_events;
DROP FUNCTION capture_operation_audit_command();
DROP FUNCTION validate_operation_audit_insert();
DROP FUNCTION protect_operation_audit_strategy_source();
DROP FUNCTION reject_operation_audit_rewrite();
DROP FUNCTION operation_audit_projection(text,text);
DROP FUNCTION operation_audit_source_digest(text,text);
DROP FUNCTION operation_audit_actor();
DROP FUNCTION operation_audit_scope(jsonb);
DROP FUNCTION operation_audit_version(text,text,bigint);
DROP FUNCTION operation_audit_integer(jsonb,bigint);
DROP FUNCTION operation_audit_canonical(jsonb);
DROP FUNCTION operation_audit_utc(timestamptz);
"""


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
