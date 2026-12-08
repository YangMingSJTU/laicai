"""Capture company-action cursor edges without changing the frozen financial runtime."""

from alembic import op

revision = "0037_corporate_source_events"
down_revision = "0036_valuation_source_events"
branch_labels = None
depends_on = None

CONTRACT = "platform-corporate-source/v1"
DELIVERY_CONTRACT = "platform-task-delivery/v4"
# Frozen reviewed vocabulary, never inferred from prefixes or diagnostic text.
REASONS = (
    "CORPORATE_EVIDENCE_MISSING",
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
    "ACTION_PAYMENT_UNCONFIRMED",
    "ACTION_EXECUTION_UNRESOLVED",
    "ACTION_HISTORY_OMITTED",
    "ACTION_TERMS_CONFLICT",
    "ACTION_ORDER_AMBIGUOUS",
    "ACTION_FRACTIONAL_UNSUPPORTED",
    "ACTION_SPLIT_ORDERING_CONFLICT",
    "ACTION_FINALIZATIONS_INCOMPLETE",
    "ACTION_FINALIZATION_INVALID",
    "ACTION_UNSUPPORTED",
    "CORPORATE_PROVIDER_UNAVAILABLE",
    "RESUME_PROVIDER_UNAVAILABLE",
    "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
    "ACTION_CLOCK_INVALID",
    "ACTION_DATABASE_MISMATCH",
    "ACTION_FAILED",
    "ACTION_HEAD_REGRESSED",
    "ACTION_JOB_NOT_FOUND",
    "ACTION_JOB_STATE_INVALID",
    "ACTION_RECHECK_NOT_FUTURE",
    "ACTION_REFERENCE_INVALID",
    "ACTION_REFRESH_RESULT_INVALID",
    "ACCOUNT_NOT_FOUND",
    "ACCOUNT_HISTORY_INVALID",
    "PROJECTION_MISMATCH",
    "FACT_COMMAND_MISMATCH",
    "CORPORATE_CLOCK_REGRESSED",
    "CORPORATE_INPUT_INVALID",
    "CORPORATE_TIME_INVALID",
    "ACTION_CANDIDATE_CHANGED",
    "ACTION_PRICE_UNIT_MISMATCH",
    "ACTION_RECEIPT_FROM_FUTURE",
    "ACTION_RECEIPT_MISMATCH",
    "ACTION_RECEIPT_MISSING",
    "ACTION_FINALIZATION_TERMS_MISMATCH",
    "ACTION_PAYMENT_CONFIRMATION_INVALID",
    "ACTION_TERMS_NOT_FINAL",
    "ACTION_ACCRUAL_MISSING",
    "ACTION_BEFORE_ACCOUNT",
    "ACTION_CLOCK_REGRESSED",
    "ACTION_CURRENCY_MISMATCH",
    "ACTION_DUPLICATE_KEY",
    "ACTION_HISTORY_INVALID",
    "ACTION_INPUT_INVALID",
    "ACTION_KEY_MISMATCH",
    "ACTION_NOT_DUE",
    "ACTION_PHASE_INVALID",
    "ACTION_RECEIPT_INVALID",
    "ACTION_RECORD_MISSING",
    "ACTION_SPLIT_MISSING",
    "ACTION_TERMS_HASH_MISMATCH",
    "AMBIGUOUS_APPROVAL",
    "APPROVAL_SCOPE_MISMATCH",
    "APPROVED_PAYLOAD_MISMATCH",
    "EVIDENCE_TIME_ORDER_INVALID",
    "FREE_AUTOMATIC_SOURCE_REQUIRED",
    "IDENTITY_CURRENCY_OR_MODE_MISMATCH",
    "ACTION_CAPABILITIES_UNPROVEN",
    "ACTION_IDENTITY_MISMATCH",
    "ACTION_NOT_YET_AVAILABLE",
    "DUPLICATE_ACTION_ID",
    "DUPLICATE_KNOWN_CASE",
    "KNOWN_CASE_ADAPTER_MISMATCH",
    "KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE",
    "KNOWN_CASE_MARKET_MISMATCH",
    "KNOWN_CASE_NORMALIZATION_MISMATCH",
    "KNOWN_CASE_NOT_APPROVED",
    "KNOWN_CASE_NOT_YET_AVAILABLE",
    "KNOWN_CASE_OUTSIDE_EVIDENCE",
    "KNOWN_EVENT_ADAPTATION_UNPROVEN",
    "FIXTURE_TEST_DATABASE_REQUIRED",
    "FIXTURE_IDENTITY_REQUIRED",
    "CORPORATE_REASON_UNRECOGNIZED",
)
_REASONS_SQL = ",".join(f"'{reason}'" for reason in REASONS)

PREVIOUS_SOURCE_GUARD = """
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

    ELSIF NEW.contract = 'platform-valuation-source/v1' THEN
        IF NEW.source_relation != 'valuation_jobs' OR
            NEW.run_id IS DISTINCT FROM NEW."after"->>'account_id' THEN
            RAISE EXCEPTION 'valuation source identity invalid'; END IF;
        PERFORM platform_valuation_source_validate_identity(NEW."after",NEW.context,true);
        IF NEW."before" IS NOT NULL THEN
            PERFORM platform_valuation_source_validate_identity(NEW."before",NEW.context,false);
            IF NEW.run_id IS DISTINCT FROM NEW."before"->>'account_id' OR
                NEW."before" IS NOT DISTINCT FROM NEW."after" THEN
                RAISE EXCEPTION 'valuation source edge invalid'; END IF;
        END IF;
    ELSE RAISE EXCEPTION 'task source contract invalid'; END IF;
    RETURN NEW;
END $$;
"""
PREVIOUS_DELIVERY_GUARD = """
CREATE OR REPLACE FUNCTION validate_platform_task_source_delivery() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE source platform_task_source_events%ROWTYPE; event platform_incident_events%ROWTYPE;
BEGIN
    PERFORM require_platform_incident_lock();
    SELECT * INTO source FROM platform_task_source_events WHERE id=NEW.source_event_id;
    IF NOT FOUND OR NEW.recorded_at < source.captured_at OR NOT (
        (NEW.contract='platform-task-delivery/v1' AND source.contract='platform-task-source/v1') OR
        (NEW.contract='platform-task-delivery/v2' AND
            source.contract='platform-confirmation-source/v1') OR
        (NEW.contract='platform-task-delivery/v3' AND
            source.contract='platform-valuation-source/v1'))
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
        ELSIF NEW.contract='platform-task-delivery/v2' THEN
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-confirmation-transition/v1' OR
                event.snapshot->'confirmation_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'confirmation_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;

        ELSE
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-valuation-transition/v1' OR
                event.snapshot->'valuation_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'valuation_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""
SOURCE_GUARD = """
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

    ELSIF NEW.contract = 'platform-valuation-source/v1' THEN
        IF NEW.source_relation != 'valuation_jobs' OR
            NEW.run_id IS DISTINCT FROM NEW."after"->>'account_id' THEN
            RAISE EXCEPTION 'valuation source identity invalid'; END IF;
        PERFORM platform_valuation_source_validate_identity(NEW."after",NEW.context,true);
        IF NEW."before" IS NOT NULL THEN
            PERFORM platform_valuation_source_validate_identity(NEW."before",NEW.context,false);
            IF NEW.run_id IS DISTINCT FROM NEW."before"->>'account_id' OR
                NEW."before" IS NOT DISTINCT FROM NEW."after" THEN
                RAISE EXCEPTION 'valuation source edge invalid'; END IF;
        END IF;

    ELSIF NEW.contract = 'platform-corporate-source/v1' THEN
        IF NEW.source_relation != 'action_jobs' OR
            NEW.run_id IS DISTINCT FROM NEW."after"->>'account_id' THEN
            RAISE EXCEPTION 'corporate source identity invalid'; END IF;
        PERFORM platform_corporate_source_validate_identity(NEW."after",NEW.context,true);
        IF NEW."before" IS NOT NULL THEN
            PERFORM platform_corporate_source_validate_identity(NEW."before",NEW.context,false);
            IF NEW.run_id IS DISTINCT FROM NEW."before"->>'account_id' OR
                NEW."before" IS NOT DISTINCT FROM NEW."after" THEN
                RAISE EXCEPTION 'corporate source edge invalid'; END IF;
        END IF;
    ELSE RAISE EXCEPTION 'task source contract invalid'; END IF;
    RETURN NEW;
END $$;
"""
DELIVERY_GUARD = """
CREATE OR REPLACE FUNCTION validate_platform_task_source_delivery() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE source platform_task_source_events%ROWTYPE; event platform_incident_events%ROWTYPE;
BEGIN
    PERFORM require_platform_incident_lock();
    SELECT * INTO source FROM platform_task_source_events WHERE id=NEW.source_event_id;
    IF NOT FOUND OR NEW.recorded_at < source.captured_at OR NOT (
        (NEW.contract='platform-task-delivery/v1' AND source.contract='platform-task-source/v1') OR
        (NEW.contract='platform-task-delivery/v2' AND
            source.contract='platform-confirmation-source/v1') OR
        (NEW.contract='platform-task-delivery/v3' AND
            source.contract='platform-valuation-source/v1') OR
        (NEW.contract='platform-task-delivery/v4' AND
            source.contract='platform-corporate-source/v1'))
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
        ELSIF NEW.contract='platform-task-delivery/v2' THEN
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-confirmation-transition/v1' OR
                event.snapshot->'confirmation_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'confirmation_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;

        ELSIF NEW.contract='platform-task-delivery/v3' THEN
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-valuation-transition/v1' OR
                event.snapshot->'valuation_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'valuation_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;
        ELSE
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-corporate-transition/v1' OR
                event.snapshot->'corporate_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'corporate_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""
UPGRADE_SQL = (
    """SELECT pg_advisory_xact_lock(91817,20261016);
LOCK TABLE action_jobs IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
CREATE TABLE platform_corporate_source_capture (
    singleton boolean PRIMARY KEY DEFAULT true
        CONSTRAINT corporate_capture_singleton CHECK(singleton IS TRUE),
    contract varchar(32) NOT NULL DEFAULT 'platform-corporate-source/v1'
        CONSTRAINT corporate_capture_contract CHECK(contract='platform-corporate-source/v1'),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE platform_task_source_events
    DROP CONSTRAINT task_source_contract, DROP CONSTRAINT task_source_relation,
    DROP CONSTRAINT task_source_context,
    ADD CONSTRAINT task_source_contract CHECK(
        (contract='platform-task-source/v1' AND source_relation IN
            ('research_runs','research_attempts','backtest_runs','backtest_attempts')) OR
        (contract='platform-confirmation-source/v1' AND source_relation IN
            ('confirmation_runs','confirmation_attempts')) OR
        (contract='platform-valuation-source/v1' AND source_relation='valuation_jobs') OR
        (contract='platform-corporate-source/v1' AND source_relation='action_jobs')),
    ADD CONSTRAINT task_source_relation CHECK(source_relation IN
        ('research_runs','research_attempts','backtest_runs','backtest_attempts',
         'confirmation_runs','confirmation_attempts','valuation_jobs','action_jobs')),
    ADD CONSTRAINT task_source_context CHECK(
        (contract='platform-task-source/v1' AND
            source_relation IN ('research_runs','backtest_runs') AND context IS NULL) OR
        (contract='platform-task-source/v1' AND
            source_relation IN ('research_attempts','backtest_attempts') AND
            context IS NOT NULL AND jsonb_typeof(context)='object') OR
        (contract='platform-confirmation-source/v1' AND
            source_relation IN ('confirmation_runs','confirmation_attempts') AND
            context IS NOT NULL AND jsonb_typeof(context)='object') OR
        (contract='platform-valuation-source/v1' AND source_relation='valuation_jobs' AND
            context IS NOT NULL AND jsonb_typeof(context)='object') OR
        (contract='platform-corporate-source/v1' AND source_relation='action_jobs' AND
            context IS NOT NULL AND jsonb_typeof(context)='object'));
ALTER TABLE platform_task_source_deliveries DROP CONSTRAINT delivery_contract,
    ADD CONSTRAINT delivery_contract CHECK(contract IN
        ('platform-task-delivery/v1','platform-task-delivery/v2',
         'platform-task-delivery/v3','platform-task-delivery/v4'));
CREATE FUNCTION platform_corporate_source_reason(value text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN value IS NULL THEN NULL WHEN value = ANY(ARRAY[REASONS_PLACEHOLDER]) THEN value
        ELSE 'CORPORATE_REASON_UNRECOGNIZED' END
$$;
CREATE FUNCTION platform_corporate_source_project(r jsonb) RETURNS jsonb
LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'account_id',r->'account_id',
        'status',platform_task_source_enum(r->>'status',ARRAY[
            'waiting','ready','blocked']),
        'reason_code',platform_corporate_source_reason(r->>'reason_code'),
        'last_seen_revision',r->'last_seen_revision','last_input_hash',r->'last_input_hash',
        'last_checked_at',platform_task_source_utc(r->>'last_checked_at'),
        'next_check_at',platform_task_source_utc(r->>'next_check_at'))
$$;
CREATE FUNCTION platform_corporate_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE account simulation_accounts%ROWTYPE; visible simulation_accounts%ROWTYPE;
    pair simulation_benchmark_pairs%ROWTYPE; head simulation_facts%ROWTYPE; maximum bigint;
    identity instruments%ROWTYPE;
BEGIN
    PERFORM platform_task_source_identifier(r->'account_id','uuid',false);
    SELECT * INTO account FROM simulation_accounts WHERE id=r->>'account_id';
    IF NOT FOUND OR account.data_mode IS DISTINCT FROM 'fixture' OR
        account.instrument_id NOT LIKE 'TEST:%' OR account.role NOT IN ('strategy','benchmark') OR
        current_database() !~ '(^|_)test(_|$)' OR account.currency !~ '^[A-Z]{3,8}$' THEN
        RAISE EXCEPTION 'corporate source account scope invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    SELECT * INTO identity FROM instruments WHERE id=account.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM account.currency OR
        identity.verification_status IS DISTINCT FROM 'fixture' OR
        identity.venue IS DISTINCT FROM 'TEST' OR identity.timezone IS NULL OR
        length(identity.timezone) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=identity.timezone) THEN
        RAISE EXCEPTION 'corporate source instrument scope invalid'; END IF;
    SELECT coalesce(max(sequence),0) INTO maximum FROM simulation_facts WHERE account_id=account.id;
    IF maximum IS DISTINCT FROM account.revision::bigint THEN
        RAISE EXCEPTION 'corporate source head invalid'; END IF;
    IF account.revision > 0 THEN
        SELECT * INTO head FROM simulation_facts
            WHERE account_id=account.id AND sequence=account.revision;
        IF NOT FOUND OR head.result_hash IS DISTINCT FROM account.state_hash THEN
            RAISE EXCEPTION 'corporate source head invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(head.id),'hash',false);
    END IF;
    IF account.role='benchmark' THEN
        SELECT * INTO pair FROM simulation_benchmark_pairs WHERE benchmark_account_id=account.id;
        IF NOT FOUND OR account.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'benchmark_binding_hash' IS DISTINCT FROM account.binding_hash THEN
            RAISE EXCEPTION 'corporate source benchmark ownership invalid'; END IF;
        SELECT * INTO visible FROM simulation_accounts WHERE id=pair.strategy_account_id;
        IF NOT FOUND OR visible.role!='strategy' OR visible.id=account.id OR
            visible.instrument_id IS DISTINCT FROM account.instrument_id OR
            visible.currency IS DISTINCT FROM account.currency OR
            visible.data_mode IS DISTINCT FROM 'fixture' OR
            visible.release_id IS DISTINCT FROM account.release_id OR
            visible.binding->>'pair_id' IS DISTINCT FROM pair.id OR
            pair.policy->>'strategy_binding_hash' IS DISTINCT FROM visible.binding_hash THEN
            RAISE EXCEPTION 'corporate source benchmark ownership invalid'; END IF;
    ELSE visible := account; END IF;
    RETURN jsonb_build_object(
        'account_id',account.id,'visible_account_id',visible.id,'account_role',account.role,
        'binding_hash',account.binding_hash,
        'pair_id',CASE WHEN account.role='benchmark' THEN pair.id END,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode','fixture',
        'venue',identity.venue,'timezone',identity.timezone,
        'head_revision',account.revision,'head_state_hash',account.state_hash,
        'head_fact_id',CASE WHEN account.revision>0 THEN head.id END);
END $$;
CREATE FUNCTION platform_corporate_source_validate_identity(
    r jsonb, context jsonb, after_row boolean) RETURNS void LANGUAGE plpgsql VOLATILE AS $$
DECLARE expected jsonb; checked timestamptz; planned timestamptz;
BEGIN
    IF jsonb_typeof(r) IS DISTINCT FROM 'object' OR
        jsonb_typeof(context) IS DISTINCT FROM 'object' OR
        ARRAY(SELECT jsonb_object_keys(r) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'account_id','last_checked_at','last_input_hash','last_seen_revision',
            'next_check_at','reason_code','status'] OR
        ARRAY(SELECT jsonb_object_keys(context) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'account_id','account_role','binding_hash','currency','data_mode','head_fact_id',
            'head_revision','head_state_hash',
            'instrument_id','pair_id','timezone','venue','visible_account_id'] THEN
        RAISE EXCEPTION 'corporate source identity invalid'; END IF;
    PERFORM platform_task_source_identifier(r->'account_id','uuid',false);
    PERFORM platform_task_source_identifier(r->'last_input_hash','hash',true);
    IF r->'last_seen_revision' IS DISTINCT FROM 'null'::jsonb THEN
        PERFORM platform_task_source_counter(r->'last_seen_revision',0);
    END IF;
    IF jsonb_typeof(r->'status') IS DISTINCT FROM 'string' OR r->>'status' NOT IN
        ('waiting','ready','blocked','unknown') OR
        (r->'reason_code' IS DISTINCT FROM 'null'::jsonb AND
            (jsonb_typeof(r->'reason_code') IS DISTINCT FROM 'string' OR
             platform_corporate_source_reason(r->>'reason_code')
                IS DISTINCT FROM r->>'reason_code'))
    THEN RAISE EXCEPTION 'corporate source vocabulary invalid'; END IF;
    checked := platform_confirmation_source_time(r->'last_checked_at',true);
    planned := platform_confirmation_source_time(r->'next_check_at',false);
    IF checked IS NULL THEN
        IF r->>'status'!='waiting' OR r->'reason_code' IS DISTINCT FROM 'null'::jsonb OR
            r->'last_seen_revision' IS DISTINCT FROM 'null'::jsonb OR
            r->'last_input_hash' IS DISTINCT FROM 'null'::jsonb THEN
            RAISE EXCEPTION 'corporate source unchecked cursor invalid'; END IF;
    ELSIF r->'last_seen_revision'='null'::jsonb OR checked>=planned THEN
        RAISE EXCEPTION 'corporate source clock invalid';
    END IF;
    expected := platform_corporate_source_context(r);
    IF context IS DISTINCT FROM expected OR
        (r->>'last_seen_revision')::bigint > (context->>'head_revision')::bigint OR
        (after_row AND checked IS NOT NULL AND
            r->'last_seen_revision' IS DISTINCT FROM context->'head_revision') THEN
        RAISE EXCEPTION 'corporate source head invalid'; END IF;
END $$;
CREATE FUNCTION capture_platform_corporate_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_projection jsonb; new_projection jsonb; observed_context jsonb;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF OLD.account_id IS DISTINCT FROM NEW.account_id THEN
            RAISE EXCEPTION 'corporate source account cannot change'; END IF;
        old_projection := platform_corporate_source_project(to_jsonb(OLD));
        IF OLD.last_checked_at IS NOT NULL AND (NEW.last_checked_at IS NULL OR
            NEW.last_checked_at<OLD.last_checked_at OR
            NEW.last_seen_revision<OLD.last_seen_revision) THEN
            RAISE EXCEPTION 'corporate source progress cannot regress'; END IF;
    END IF;
    new_projection := platform_corporate_source_project(to_jsonb(NEW));
    observed_context := platform_corporate_source_context(to_jsonb(NEW));
    PERFORM platform_corporate_source_validate_identity(new_projection,observed_context,true);
    IF old_projection IS NOT NULL THEN
        PERFORM platform_corporate_source_validate_identity(old_projection,observed_context,false);
    END IF;
    IF TG_OP='UPDATE' AND old_projection IS NOT DISTINCT FROM new_projection THEN
        RETURN NEW; END IF;
    INSERT INTO platform_task_source_events(
        contract,source_relation,run_id,operation,context,"before","after")
        VALUES('platform-corporate-source/v1','action_jobs',NEW.account_id,lower(TG_OP),
            observed_context,old_projection,new_projection);
    RETURN NEW;
END $$;
""".replace("REASONS_PLACEHOLDER", _REASONS_SQL)
    + SOURCE_GUARD
    + DELIVERY_GUARD
    + """
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_corporate_source_capture
    FOR EACH ROW EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_corporate_source_capture
    FOR EACH STATEMENT EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER corporate_source_capture AFTER INSERT OR UPDATE ON action_jobs
    FOR EACH ROW EXECUTE FUNCTION capture_platform_corporate_source();
-- Installation boundary only; do not replay pre-existing jobs, receipts or facts.
INSERT INTO platform_corporate_source_capture(singleton) VALUES(true);
"""
)
DOWNGRADE_SQL = (
    """SELECT pg_advisory_xact_lock(91817,20261016);
LOCK TABLE action_jobs IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_task_source_events
        WHERE contract='platform-corporate-source/v1')
        OR EXISTS(SELECT 1 FROM platform_task_source_deliveries
            WHERE contract='platform-task-delivery/v4') THEN
        RAISE EXCEPTION 'cannot discard immutable corporate source history'; END IF;
END $$;
DROP TRIGGER corporate_source_capture ON action_jobs;
DROP TABLE platform_corporate_source_capture;
"""
    + PREVIOUS_SOURCE_GUARD
    + PREVIOUS_DELIVERY_GUARD
    + """DROP FUNCTION capture_platform_corporate_source();
DROP FUNCTION platform_corporate_source_validate_identity(jsonb,jsonb,boolean);
DROP FUNCTION platform_corporate_source_context(jsonb);
DROP FUNCTION platform_corporate_source_project(jsonb);
DROP FUNCTION platform_corporate_source_reason(text);
ALTER TABLE platform_task_source_events
    DROP CONSTRAINT task_source_contract, DROP CONSTRAINT task_source_relation,
    DROP CONSTRAINT task_source_context,
    ADD CONSTRAINT task_source_contract CHECK(
        (contract='platform-task-source/v1' AND source_relation IN
            ('research_runs','research_attempts','backtest_runs','backtest_attempts')) OR
        (contract='platform-confirmation-source/v1' AND source_relation IN
            ('confirmation_runs','confirmation_attempts')) OR
        (contract='platform-valuation-source/v1' AND source_relation='valuation_jobs')),
    ADD CONSTRAINT task_source_relation CHECK(source_relation IN
        ('research_runs','research_attempts','backtest_runs','backtest_attempts',
         'confirmation_runs','confirmation_attempts','valuation_jobs')),
    ADD CONSTRAINT task_source_context CHECK(
        (contract='platform-task-source/v1' AND
            source_relation IN ('research_runs','backtest_runs') AND context IS NULL) OR
        (contract='platform-task-source/v1' AND
            source_relation IN ('research_attempts','backtest_attempts') AND
            context IS NOT NULL AND jsonb_typeof(context)='object') OR
        (contract='platform-confirmation-source/v1' AND
            source_relation IN ('confirmation_runs','confirmation_attempts') AND
            context IS NOT NULL AND jsonb_typeof(context)='object') OR
        (contract='platform-valuation-source/v1' AND source_relation='valuation_jobs' AND
            context IS NOT NULL AND jsonb_typeof(context)='object'));
ALTER TABLE platform_task_source_deliveries DROP CONSTRAINT delivery_contract,
    ADD CONSTRAINT delivery_contract CHECK(contract IN
        ('platform-task-delivery/v1','platform-task-delivery/v2','platform-task-delivery/v3'));

"""
)


def upgrade():
    op.execute(UPGRADE_SQL)


def downgrade():
    op.execute(DOWNGRADE_SQL)
