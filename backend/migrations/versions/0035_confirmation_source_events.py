"""Capture confirmation row edges in the shared journal, without financial writes."""

from alembic import op

revision = "0035_confirmation_source_events"
down_revision = "0034_stock_distribution_queries"
branch_labels = None
depends_on = None

CONTRACT = "platform-confirmation-source/v1"
DELIVERY_CONTRACT = "platform-task-delivery/v2"
# Frozen aliases, not a dependency on future runtime exception vocabularies.
REASON_ALIASES = {
    "CONFIRMATION_TRANSIENT_FAILURE": "SOURCE_TEMPORARILY_UNAVAILABLE",
    "INVALID_CONFIRMATION_INPUT": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_LEASE_EXPIRED": "LEASE_EXPIRED",
    "CONFIRMATION_CLOCK_INVALID": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_ACCOUNT_INVALID": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_SUBMIT_FACT_INVALID": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_INTENT_MISMATCH": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_INTENT_CONFLICT": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_DATABASE_MISMATCH": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_ATTEMPT_INVALID": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_RESULT_INVALID": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_WAIT_REASON_INVALID": "INVALID_FROZEN_INPUT",
    "CONFIRMATION_FAILED": "PROCESSING_FAILED",
    **{
        code: "CORPORATE_EVIDENCE_WAIT"
        for code in (
            "CORPORATE_EVIDENCE_MISSING",
            "CORPORATE_PROVIDER_UNAVAILABLE",
            "RESUME_PROVIDER_UNAVAILABLE",
            "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
            "CORPORATE_APPROVAL_EXPIRED",
            "ACTION_FINALIZATION_APPROVAL_EXPIRED",
            "ACTION_FINALIZATION_NOT_APPROVED",
            "SOURCE_NOT_APPROVED",
            "APPROVAL_NOT_YET_AVAILABLE",
            "APPROVAL_WINDOW_INCOMPLETE",
            "EVIDENCE_STALE",
            "COVERAGE_UNPROVEN",
            "COVERAGE_INCOMPLETE",
            "ACTION_ORDER_UNSETTLED",
        )
    },
}
_REASON_CASES = "\n".join(
    f"WHEN value = '{alias}' THEN '{canonical}'" for alias, canonical in REASON_ALIASES.items()
)

LEGACY_SOURCE_GUARD = """
CREATE OR REPLACE FUNCTION guard_platform_task_source_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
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
"""
LEGACY_DELIVERY_GUARD = """
CREATE OR REPLACE FUNCTION validate_platform_task_source_delivery() RETURNS trigger
LANGUAGE plpgsql AS $$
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
"""

UPGRADE_SQL = """
SELECT pg_advisory_xact_lock(91817,20261016);
LOCK TABLE confirmation_runs,confirmation_attempts IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
CREATE TABLE platform_confirmation_source_capture (
    singleton boolean PRIMARY KEY DEFAULT true
        CONSTRAINT confirmation_capture_singleton CHECK(singleton IS TRUE),
    contract varchar(32) NOT NULL DEFAULT 'platform-confirmation-source/v1'
        CONSTRAINT confirmation_capture_contract
            CHECK(contract = 'platform-confirmation-source/v1'),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE platform_task_source_events
    DROP CONSTRAINT platform_task_source_events_contract_check,
    DROP CONSTRAINT platform_task_source_events_source_relation_check,
    DROP CONSTRAINT platform_task_source_events_check1,
    ADD CONSTRAINT task_source_contract CHECK(
        (contract = 'platform-task-source/v1' AND source_relation IN
            ('research_runs','research_attempts','backtest_runs','backtest_attempts')) OR
        (contract = 'platform-confirmation-source/v1' AND source_relation IN
            ('confirmation_runs','confirmation_attempts'))),
    ADD CONSTRAINT task_source_relation CHECK(source_relation IN
        ('research_runs','research_attempts','backtest_runs','backtest_attempts',
         'confirmation_runs','confirmation_attempts')),
    ADD CONSTRAINT task_source_context CHECK(
        (contract = 'platform-task-source/v1' AND
            source_relation IN ('research_runs','backtest_runs') AND context IS NULL) OR
        (contract = 'platform-task-source/v1' AND
            source_relation IN ('research_attempts','backtest_attempts') AND
            context IS NOT NULL AND jsonb_typeof(context) = 'object') OR
        (contract = 'platform-confirmation-source/v1' AND
            source_relation IN ('confirmation_runs','confirmation_attempts') AND
            context IS NOT NULL AND jsonb_typeof(context) = 'object'));
ALTER TABLE platform_task_source_deliveries
    DROP CONSTRAINT platform_task_source_deliveries_contract_check,
    ADD CONSTRAINT delivery_contract CHECK(contract IN
        ('platform-task-delivery/v1','platform-task-delivery/v2'));

CREATE FUNCTION platform_confirmation_source_time(value jsonb, nullable boolean)
RETURNS timestamptz LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE result timestamptz;
BEGIN
    IF value IS NULL OR value = 'null'::jsonb THEN
        IF nullable THEN RETURN NULL; END IF;
        RAISE EXCEPTION 'confirmation source clock invalid';
    END IF;
    IF jsonb_typeof(value) IS DISTINCT FROM 'string' OR
        (value #>> '{}') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\\.[0-9]{6}Z$'
    THEN RAISE EXCEPTION 'confirmation source clock invalid'; END IF;
    BEGIN result := (value #>> '{}')::timestamptz;
    EXCEPTION WHEN OTHERS THEN RAISE EXCEPTION 'confirmation source clock invalid'; END;
    IF NOT isfinite(result) THEN RAISE EXCEPTION 'confirmation source clock invalid'; END IF;
    RETURN result;
END $$;
CREATE FUNCTION platform_confirmation_source_reason(value text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN value IN ('OPEN_EVIDENCE_MISSING','CORPORATE_EVIDENCE_WAIT') THEN value
        REASON_CASES_PLACEHOLDER
        ELSE platform_task_source_reason(value) END
$$;
CREATE FUNCTION platform_confirmation_source_project(relation text, r jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF relation = 'confirmation_runs' THEN
        RETURN jsonb_build_object(
            'id',r->'id',
            'status',platform_task_source_enum(r->>'status',ARRAY[
                'waiting','queued','running','retry_wait','waiting_evidence','succeeded','failed']),
            'reason_code',platform_confirmation_source_reason(r->>'reason_code'),
            'attempt',r->'attempt',
            'created_at',platform_task_source_utc(r->>'created_at'),
            'updated_at',platform_task_source_utc(r->>'updated_at'),
            'next_attempt_at',platform_task_source_utc(r->>'next_attempt_at'),
            'lease_until',platform_task_source_utc(r->>'lease_until'),
            'last_evidence_id',r->'last_evidence_id');
    ELSIF relation = 'confirmation_attempts' THEN
        RETURN jsonb_build_object(
            'run_id',r->'run_id','number',r->'number',
            'status',platform_task_source_enum(r->>'status',ARRAY[
                'queued','running','waiting_evidence','succeeded','failed','expired']),
            'reason_code',platform_confirmation_source_reason(r->>'reason_code'),
            'queued_at',platform_task_source_utc(r->>'queued_at'),
            'started_at',platform_task_source_utc(r->>'started_at'),
            'finished_at',platform_task_source_utc(r->>'finished_at'),
            'evidence_id',r->'evidence_id');
    END IF;
    RAISE EXCEPTION 'confirmation source relation invalid';
END $$;

CREATE FUNCTION platform_confirmation_source_context(relation text, r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE parent jsonb; account simulation_accounts%ROWTYPE; fact simulation_facts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; visible simulation_accounts%ROWTYPE;
    opening jsonb; result jsonb; decision timestamptz; due timestamptz;
    covers_from timestamptz; covers_through timestamptz;
BEGIN
    IF relation = 'confirmation_runs' THEN parent := r;
    ELSIF relation = 'confirmation_attempts' THEN
        SELECT to_jsonb(p) INTO parent FROM confirmation_runs p WHERE p.id = r->>'run_id';
        IF NOT FOUND THEN RAISE EXCEPTION 'confirmation source parent missing'; END IF;
    ELSE RAISE EXCEPTION 'confirmation source relation invalid'; END IF;
    PERFORM platform_task_source_identifier(parent->'id','uuid',false);
    PERFORM platform_task_source_identifier(parent->'account_id','uuid',false);
    PERFORM platform_task_source_identifier(parent->'order_id','hash',false);
    PERFORM platform_task_source_identifier(parent->'submit_fact_id','hash',false);
    SELECT * INTO account FROM simulation_accounts WHERE id = parent->>'account_id';
    IF NOT FOUND OR account.data_mode IS DISTINCT FROM 'fixture' OR
        account.instrument_id NOT LIKE 'TEST:%' OR account.role NOT IN ('strategy','benchmark') OR
        current_database() !~ '(^|_)test(_|$)' OR
        account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'confirmation source account scope invalid';
    END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    IF NOT EXISTS(SELECT 1 FROM instruments i WHERE i.id = account.instrument_id
        AND i.currency = account.currency AND i.verification_status = 'fixture') THEN
        RAISE EXCEPTION 'confirmation source instrument scope invalid';
    END IF;
    SELECT * INTO fact FROM simulation_facts WHERE id = parent->>'submit_fact_id';
    IF NOT FOUND OR fact.account_id IS DISTINCT FROM account.id OR fact.operation != 'submit' OR
        jsonb_typeof(fact.payload->'request') IS DISTINCT FROM 'object' OR
        jsonb_typeof(fact.payload->'calendar') IS DISTINCT FROM 'object' OR
        jsonb_typeof(fact.payload->'calendar'->'sessions') IS DISTINCT FROM 'array' OR
        fact.payload->'request'->>'order_id' IS DISTINCT FROM parent->>'order_id' OR
        fact.payload->'request'->>'instrument_id' IS DISTINCT FROM account.instrument_id THEN
        RAISE EXCEPTION 'confirmation source original submit invalid';
    END IF;
    BEGIN
        decision := (fact.payload->'request'->>'decision_at')::timestamptz;
        due := (parent->>'due_at')::timestamptz;
        covers_from := (fact.payload->'calendar'->>'covers_from')::timestamptz;
        covers_through := (fact.payload->'calendar'->>'covers_through')::timestamptz;
        IF decision IS NULL OR due IS NULL OR NOT isfinite(decision) OR NOT isfinite(due) OR
            covers_from IS NULL OR covers_through IS NULL OR NOT isfinite(covers_from) OR
            NOT isfinite(covers_through) OR decision < covers_from OR
            decision >= covers_through THEN
            RAISE EXCEPTION 'confirmation source original submit invalid';
        END IF;
        SELECT s.value INTO opening FROM
            jsonb_array_elements(fact.payload->'calendar'->'sessions') WITH ORDINALITY s(value,n)
            WHERE (s.value->>'opens_at')::timestamptz > decision ORDER BY s.n LIMIT 1;
        IF NOT FOUND OR (opening->>'closes_at')::timestamptz IS DISTINCT FROM due OR
            (parent->>'created_at')::timestamptz < greatest(account.created_at,fact.processed_at) OR
            (parent->>'created_at')::timestamptz > due THEN
            RAISE EXCEPTION 'confirmation source original submit invalid';
        END IF;
    EXCEPTION WHEN OTHERS THEN RAISE EXCEPTION 'confirmation source original submit invalid'; END;
    IF account.role = 'benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id = account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'confirmation source benchmark ownership invalid';
        END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id = pair.strategy_account_id;
        IF NOT FOUND OR visible.role != 'strategy' OR visible.id = account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            visible.data_mode IS DISTINCT FROM 'fixture' OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'confirmation source benchmark ownership invalid';
        END IF;
    ELSE visible := account; END IF;
    result := jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode','fixture',
        'submit_fact_id',parent->'submit_fact_id','order_id',parent->'order_id',
        'due_at',platform_task_source_utc(parent->>'due_at'));
    RETURN result;
END $$;

CREATE FUNCTION platform_confirmation_source_validate_identity(
    relation text, r jsonb, context jsonb)
RETURNS void LANGUAGE plpgsql VOLATILE AS $$
DECLARE parent jsonb; expected jsonb; created timestamptz; updated timestamptz;
    queued timestamptz; started timestamptz; finished timestamptz; due timestamptz;
BEGIN
    IF jsonb_typeof(r) IS DISTINCT FROM 'object' OR jsonb_typeof(context) IS DISTINCT FROM 'object'
    THEN RAISE EXCEPTION 'confirmation source identity invalid'; END IF;
    IF ARRAY(SELECT jsonb_object_keys(context) ORDER BY 1) IS DISTINCT FROM ARRAY[
        'account_id','account_role','binding_hash','currency','data_mode','due_at','instrument_id',
        'order_id','pair_id','submit_fact_id','visible_account_id'] THEN
        RAISE EXCEPTION 'confirmation source identity invalid';
    END IF;
    PERFORM platform_task_source_identifier(context->'account_id','uuid',false);
    PERFORM platform_task_source_identifier(context->'visible_account_id','uuid',false);
    PERFORM platform_task_source_identifier(context->'binding_hash','hash',false);
    PERFORM platform_task_source_identifier(context->'pair_id','hash',true);
    PERFORM platform_task_source_identifier(context->'instrument_id','instrument',false);
    PERFORM platform_task_source_identifier(context->'submit_fact_id','hash',false);
    PERFORM platform_task_source_identifier(context->'order_id','hash',false);
    due := platform_confirmation_source_time(context->'due_at',false);
    IF jsonb_typeof(r->'status') IS DISTINCT FROM 'string' OR
        (r->'reason_code' IS DISTINCT FROM 'null'::jsonb AND
            (jsonb_typeof(r->'reason_code') IS DISTINCT FROM 'string' OR
             platform_confirmation_source_reason(r->>'reason_code')
                IS DISTINCT FROM r->>'reason_code')) THEN
        RAISE EXCEPTION 'confirmation source vocabulary invalid';
    END IF;
    IF relation = 'confirmation_runs' THEN
        IF ARRAY(SELECT jsonb_object_keys(r) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'attempt','created_at','id','last_evidence_id','lease_until','next_attempt_at',
            'reason_code','status','updated_at'] THEN
            RAISE EXCEPTION 'confirmation source identity invalid';
        END IF;
        PERFORM platform_task_source_identifier(r->'id','uuid',false);
        PERFORM platform_task_source_counter(r->'attempt',0);
        PERFORM platform_task_source_identifier(r->'last_evidence_id','hash',true);
        IF r->>'status' NOT IN ('waiting','queued','running','retry_wait','waiting_evidence',
            'succeeded','failed','unknown') THEN
            RAISE EXCEPTION 'confirmation source vocabulary invalid';
        END IF;
        created := platform_confirmation_source_time(r->'created_at',false);
        updated := platform_confirmation_source_time(r->'updated_at',false);
        PERFORM platform_confirmation_source_time(r->'next_attempt_at',true);
        PERFORM platform_confirmation_source_time(r->'lease_until',true);
        IF created > updated OR created > due THEN
            RAISE EXCEPTION 'confirmation source clock invalid';
        END IF;
        SELECT to_jsonb(p) INTO parent FROM confirmation_runs p WHERE p.id = r->>'id';
    ELSIF relation = 'confirmation_attempts' THEN
        IF ARRAY(SELECT jsonb_object_keys(r) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'evidence_id','finished_at','number','queued_at','reason_code','run_id','started_at','status']
        THEN RAISE EXCEPTION 'confirmation source identity invalid'; END IF;
        PERFORM platform_task_source_identifier(r->'run_id','uuid',false);
        PERFORM platform_task_source_counter(r->'number',1);
        PERFORM platform_task_source_identifier(r->'evidence_id','hash',true);
        IF r->>'status' NOT IN ('queued','running','waiting_evidence','succeeded','failed',
            'expired','unknown') THEN
            RAISE EXCEPTION 'confirmation source vocabulary invalid'; END IF;
        queued := platform_confirmation_source_time(r->'queued_at',false);
        started := platform_confirmation_source_time(r->'started_at',true);
        finished := platform_confirmation_source_time(r->'finished_at',true);
        IF queued < due OR started < queued OR finished < coalesce(started,queued) THEN
            RAISE EXCEPTION 'confirmation source clock invalid';
        END IF;
        SELECT to_jsonb(p) INTO parent FROM confirmation_runs p WHERE p.id = r->>'run_id';
    ELSE RAISE EXCEPTION 'confirmation source relation invalid'; END IF;
    IF parent IS NULL THEN RAISE EXCEPTION 'confirmation source parent missing'; END IF;
    expected := platform_confirmation_source_context('confirmation_runs',parent);
    IF context IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'confirmation source original context invalid';
    END IF;
END $$;

CREATE FUNCTION capture_platform_confirmation_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_projection jsonb; new_projection jsonb; observed_context jsonb; source_run_id text;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF TG_TABLE_NAME = 'confirmation_runs' THEN
            IF OLD.id IS DISTINCT FROM NEW.id OR OLD.account_id IS DISTINCT FROM NEW.account_id OR
                OLD.order_id IS DISTINCT FROM NEW.order_id OR
                OLD.submit_fact_id IS DISTINCT FROM NEW.submit_fact_id OR
                OLD.due_at IS DISTINCT FROM NEW.due_at OR
                OLD.created_at IS DISTINCT FROM NEW.created_at
            THEN RAISE EXCEPTION 'confirmation source intent cannot change'; END IF;
        ELSIF OLD.run_id IS DISTINCT FROM NEW.run_id OR OLD.number IS DISTINCT FROM NEW.number OR
            OLD.queued_at IS DISTINCT FROM NEW.queued_at THEN
            RAISE EXCEPTION 'confirmation source attempt identity cannot change';
        END IF;
        old_projection := platform_confirmation_source_project(TG_TABLE_NAME,to_jsonb(OLD));
    END IF;
    new_projection := platform_confirmation_source_project(TG_TABLE_NAME,to_jsonb(NEW));
    observed_context := platform_confirmation_source_context(TG_TABLE_NAME,to_jsonb(NEW));
    PERFORM platform_confirmation_source_validate_identity(
        TG_TABLE_NAME,new_projection,observed_context);
    IF old_projection IS NOT NULL THEN
        PERFORM platform_confirmation_source_validate_identity(
            TG_TABLE_NAME,old_projection,observed_context);
    END IF;
    IF TG_OP = 'UPDATE' AND old_projection IS NOT DISTINCT FROM new_projection THEN
        RETURN NEW; END IF;
    source_run_id := CASE WHEN TG_TABLE_NAME='confirmation_runs'
        THEN new_projection->>'id' ELSE new_projection->>'run_id' END;
    INSERT INTO platform_task_source_events(
        contract,source_relation,run_id,operation,context,"before","after")
        VALUES('platform-confirmation-source/v1',TG_TABLE_NAME,source_run_id,lower(TG_OP),
            observed_context,old_projection,new_projection);
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION guard_platform_task_source_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'task source insert requires source trigger'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false);
    IF NEW.contract = 'platform-task-source/v1' THEN
        PERFORM platform_task_source_validate_identity(NEW.source_relation,NEW."after",NEW.context);
        IF NEW."before" IS NOT NULL THEN
            PERFORM platform_task_source_validate_identity(
                NEW.source_relation,NEW."before",NEW.context);
        END IF;
    ELSIF NEW.contract = 'platform-confirmation-source/v1' THEN
        PERFORM platform_confirmation_source_validate_identity(
            NEW.source_relation,NEW."after",NEW.context);
        IF NEW.run_id IS DISTINCT FROM coalesce(NEW."after"->>'id',NEW."after"->>'run_id')
        THEN RAISE EXCEPTION 'confirmation source identity invalid'; END IF;
        IF NEW."before" IS NOT NULL THEN
            PERFORM platform_confirmation_source_validate_identity(
                NEW.source_relation,NEW."before",NEW.context);
            IF NEW."before" IS NOT DISTINCT FROM NEW."after" THEN
                RAISE EXCEPTION 'confirmation source edge invalid';
            END IF;
        END IF;
    ELSE RAISE EXCEPTION 'task source contract invalid'; END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION validate_platform_task_source_delivery() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE source platform_task_source_events%ROWTYPE; event platform_incident_events%ROWTYPE;
BEGIN
    PERFORM require_platform_incident_lock();
    SELECT * INTO source FROM platform_task_source_events WHERE id=NEW.source_event_id;
    IF NOT FOUND OR NEW.recorded_at < source.captured_at OR NOT (
        (NEW.contract='platform-task-delivery/v1' AND source.contract='platform-task-source/v1') OR
        (NEW.contract='platform-task-delivery/v2' AND
            source.contract='platform-confirmation-source/v1'))
    THEN RAISE EXCEPTION 'task source delivery reference invalid'; END IF;
    IF NEW.outcome = 'observed' THEN
        SELECT * INTO event FROM platform_incident_events WHERE id=NEW.event_id;
        IF NOT FOUND OR event.incident_id IS DISTINCT FROM NEW.incident_id OR
            event.event_type != 'observed' OR NEW.recorded_at < event.recorded_at THEN
            RAISE EXCEPTION 'task source delivery reference invalid';
        END IF;
        IF NEW.contract='platform-task-delivery/v1' THEN
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-task-transition/v1' OR
                event.snapshot->'task_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'task_transition'->'source'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;
        ELSE
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-confirmation-transition/v1' OR
                event.snapshot->'confirmation_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'confirmation_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_confirmation_source_capture
    FOR EACH ROW EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_confirmation_source_capture
    FOR EACH STATEMENT EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER confirmation_source_capture AFTER INSERT OR UPDATE ON confirmation_runs
    FOR EACH ROW EXECUTE FUNCTION capture_platform_confirmation_source();
CREATE TRIGGER confirmation_source_capture AFTER INSERT OR UPDATE ON confirmation_attempts
    FOR EACH ROW EXECUTE FUNCTION capture_platform_confirmation_source();
-- Independent installation boundary only: never replay pre-existing confirmation rows.
INSERT INTO platform_confirmation_source_capture(singleton) VALUES(true);
""".replace("REASON_CASES_PLACEHOLDER", _REASON_CASES)

DOWNGRADE_SQL = (
    """
SELECT pg_advisory_xact_lock(91817,20261016);
LOCK TABLE confirmation_runs,confirmation_attempts IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_task_source_events
        WHERE contract='platform-confirmation-source/v1') OR
        EXISTS(SELECT 1 FROM platform_task_source_deliveries
            WHERE contract='platform-task-delivery/v2') THEN
        RAISE EXCEPTION 'cannot discard immutable confirmation source history';
    END IF;
END $$;
DROP TRIGGER confirmation_source_capture ON confirmation_runs;
DROP TRIGGER confirmation_source_capture ON confirmation_attempts;
DROP TABLE platform_confirmation_source_capture;
"""
    + LEGACY_SOURCE_GUARD
    + LEGACY_DELIVERY_GUARD
    + """
DROP FUNCTION capture_platform_confirmation_source();
DROP FUNCTION platform_confirmation_source_validate_identity(text,jsonb,jsonb);
DROP FUNCTION platform_confirmation_source_context(text,jsonb);
DROP FUNCTION platform_confirmation_source_project(text,jsonb);
DROP FUNCTION platform_confirmation_source_reason(text);
DROP FUNCTION platform_confirmation_source_time(jsonb,boolean);
ALTER TABLE platform_task_source_deliveries DROP CONSTRAINT delivery_contract,
    ADD CONSTRAINT platform_task_source_deliveries_contract_check
        CHECK(contract='platform-task-delivery/v1');
ALTER TABLE platform_task_source_events DROP CONSTRAINT task_source_contract,
    DROP CONSTRAINT task_source_relation, DROP CONSTRAINT task_source_context,
    ADD CONSTRAINT platform_task_source_events_contract_check
        CHECK(contract='platform-task-source/v1'),
    ADD CONSTRAINT platform_task_source_events_source_relation_check CHECK(source_relation IN
        ('research_runs','research_attempts','backtest_runs','backtest_attempts')),
    ADD CONSTRAINT platform_task_source_events_check1 CHECK(
        (source_relation IN ('research_runs','backtest_runs') AND context IS NULL) OR
        (source_relation IN ('research_attempts','backtest_attempts') AND
            context IS NOT NULL AND jsonb_typeof(context)='object'));
"""
)


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
