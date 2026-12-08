"""Capture pair-comparison cursor edges without changing financial source modules."""

from alembic import op

revision = "0038_comparison_source_events"
down_revision = "0037_corporate_source_events"
branch_labels = None
depends_on = None

CONTRACT = "platform-comparison-source/v1"
DELIVERY_CONTRACT = "platform-task-delivery/v5"
# Frozen source-defined vocabulary, never arbitrary diagnostic-prefix matching.
REASONS = (
    "ACCOUNT_HISTORY_INVALID",
    "ACCOUNT_INTEGRITY_ISSUE",
    "ACCOUNT_NOT_FOUND",
    "BENCHMARK_PAIR_INVALID",
    "COMPARISON_ACTION_TERMS_CHANGED",
    "COMPARISON_AMOUNT_INVALID",
    "COMPARISON_ARTIFACT_MISMATCH",
    "COMPARISON_CALENDAR_CHANGED",
    "COMPARISON_CALENDAR_COVERAGE",
    "COMPARISON_CALENDAR_PROOF_INVALID",
    "COMPARISON_CALENDAR_TOO_LARGE",
    "COMPARISON_CALENDAR_UNAPPROVED",
    "COMPARISON_CLOCK_INVALID",
    "COMPARISON_CLOCK_REGRESSED",
    "COMPARISON_CLOSE_MISMATCH",
    "COMPARISON_DATABASE_MISMATCH",
    "COMPARISON_EVIDENCE_MISSING",
    "COMPARISON_FAILED",
    "COMPARISON_HASH_INVALID",
    "COMPARISON_HEAD_INVALID",
    "COMPARISON_HEAD_REGRESSED",
    "COMPARISON_HISTORICAL_FACTS_CHANGED",
    "COMPARISON_IDENTITY_INVALID",
    "COMPARISON_INCOMPLETE",
    "COMPARISON_INPUT_INVALID",
    "COMPARISON_JOB_NOT_FOUND",
    "COMPARISON_JOB_REFERENCE_INVALID",
    "COMPARISON_JOB_STATE_INVALID",
    "COMPARISON_NO_COMPLETED_SESSION",
    "COMPARISON_PAYLOAD_HASH_INVALID",
    "COMPARISON_POINT_CALENDAR_INVALID",
    "COMPARISON_POINT_ORDER_INVALID",
    "COMPARISON_PREFIX_CONFLICT",
    "COMPARISON_PREFIX_REGRESSED",
    "COMPARISON_PRICE_CORRUPT",
    "COMPARISON_PRICE_MISMATCH",
    "COMPARISON_PRICE_REQUIRED",
    "COMPARISON_PROGRESS_INVALID",
    "COMPARISON_PROVIDER_STORAGE_UNAVAILABLE",
    "COMPARISON_PROVIDER_UNAVAILABLE",
    "COMPARISON_RANGE_ENDPOINT_INVALID",
    "COMPARISON_REASON_UNRECOGNIZED",
    "COMPARISON_REFERENCE_FROM_FUTURE",
    "COMPARISON_REFERENCE_INVALID",
    "COMPARISON_REFERENCE_TIME_INVALID",
    "COMPARISON_REPORT_INVALID",
    "COMPARISON_REPORT_NOT_FOUND",
    "COMPARISON_RUNTIME_UNAVAILABLE",
    "COMPARISON_VALUATION_BLOCKED",
    "COMPARISON_VALUATION_BLOCK_INVALID",
    "COMPARISON_WATERMARK_EXCEEDED",
    "COMPARISON_WATERMARK_INVALID",
    "COMPARISON_WATERMARK_REGRESSED",
    "FACT_COMMAND_MISMATCH",
    "FIXTURE_IDENTITY_REQUIRED",
    "FIXTURE_TEST_DATABASE_REQUIRED",
    "PROJECTION_MISMATCH",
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
SOURCE_GUARD = """
CREATE OR REPLACE FUNCTION guard_platform_task_source_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'task source insert requires source trigger'; END IF;
    IF NEW.contract='platform-comparison-source/v1' THEN
        PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'hash',false);
    ELSE
        PERFORM platform_task_source_identifier(to_jsonb(NEW.run_id),'uuid',false);
    END IF;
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
    ELSIF NEW.contract = 'platform-comparison-source/v1' THEN
        IF NEW.source_relation != 'comparison_jobs' OR
            NEW.run_id IS DISTINCT FROM NEW."after"->>'pair_id' THEN
            RAISE EXCEPTION 'comparison source identity invalid'; END IF;
        PERFORM platform_comparison_source_validate_identity(NEW."after",NEW.context,true);
        IF NEW."before" IS NOT NULL THEN
            PERFORM platform_comparison_source_validate_identity(NEW."before",NEW.context,false);
            IF NEW.run_id IS DISTINCT FROM NEW."before"->>'pair_id' OR
                NEW."before" IS NOT DISTINCT FROM NEW."after" THEN
                RAISE EXCEPTION 'comparison source edge invalid'; END IF;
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
            source.contract='platform-corporate-source/v1') OR
        (NEW.contract='platform-task-delivery/v5' AND
            source.contract='platform-comparison-source/v1'))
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
        ELSIF NEW.contract='platform-task-delivery/v4' THEN
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-corporate-transition/v1' OR
                event.snapshot->'corporate_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'corporate_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;
        ELSE
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-comparison-transition/v1' OR
                event.snapshot->'comparison_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'comparison_transition'->'source_projection'->>'id'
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
LOCK TABLE comparison_jobs IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
CREATE TABLE platform_comparison_source_capture (
    singleton boolean PRIMARY KEY DEFAULT true
        CONSTRAINT comparison_capture_singleton CHECK(singleton IS TRUE),
    contract varchar(32) NOT NULL DEFAULT 'platform-comparison-source/v1'
        CONSTRAINT comparison_capture_contract CHECK(contract='platform-comparison-source/v1'),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Pair keys are hashes. Existing families retain their UUID branch in the insert guard.
ALTER TABLE platform_task_source_events ALTER COLUMN run_id TYPE varchar(64);
ALTER TABLE platform_task_source_events
    DROP CONSTRAINT task_source_contract, DROP CONSTRAINT task_source_relation,
    DROP CONSTRAINT task_source_context,
    ADD CONSTRAINT task_source_contract CHECK(
        (contract='platform-task-source/v1' AND source_relation IN
            ('research_runs','research_attempts','backtest_runs','backtest_attempts')) OR
        (contract='platform-confirmation-source/v1' AND source_relation IN
            ('confirmation_runs','confirmation_attempts')) OR
        (contract='platform-valuation-source/v1' AND source_relation='valuation_jobs') OR
        (contract='platform-corporate-source/v1' AND source_relation='action_jobs') OR
        (contract='platform-comparison-source/v1' AND source_relation='comparison_jobs')),
    ADD CONSTRAINT task_source_relation CHECK(source_relation IN
        ('research_runs','research_attempts','backtest_runs','backtest_attempts',
         'confirmation_runs','confirmation_attempts','valuation_jobs','action_jobs','comparison_jobs')),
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
            context IS NOT NULL AND jsonb_typeof(context)='object') OR
        (contract='platform-comparison-source/v1' AND source_relation='comparison_jobs' AND
            context IS NOT NULL AND jsonb_typeof(context)='object'));
ALTER TABLE platform_task_source_deliveries DROP CONSTRAINT delivery_contract,
    ADD CONSTRAINT delivery_contract CHECK(contract IN
        ('platform-task-delivery/v1','platform-task-delivery/v2',
         'platform-task-delivery/v3','platform-task-delivery/v4','platform-task-delivery/v5'));
CREATE FUNCTION platform_comparison_source_reason(value text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN value IS NULL THEN NULL WHEN value = ANY(ARRAY[REASONS_PLACEHOLDER]) THEN value
        ELSE 'COMPARISON_REASON_UNRECOGNIZED' END
$$;
CREATE FUNCTION platform_comparison_source_project(r jsonb) RETURNS jsonb
LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'pair_id',r->'pair_id','last_strategy_revision',r->'last_strategy_revision',
        'last_benchmark_revision',r->'last_benchmark_revision',
        'last_strategy_valuation_sequence',r->'last_strategy_valuation_sequence',
        'last_benchmark_valuation_sequence',r->'last_benchmark_valuation_sequence',
        'last_input_hash',r->'last_input_hash','last_report_id',r->'last_report_id',
        'next_check_at',platform_task_source_utc(r->>'next_check_at'),
        'last_checked_at',platform_task_source_utc(r->>'last_checked_at'),
        'status',platform_task_source_enum(r->>'status',ARRAY[
            'waiting','ready','incomplete','blocked']),
        'reason_code',platform_comparison_source_reason(r->>'reason_code'))
$$;
CREATE FUNCTION platform_comparison_source_side(account_id text) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE account simulation_accounts%ROWTYPE; head simulation_facts%ROWTYPE;
    report account_valuations%ROWTYPE; source valuation_jobs%ROWTYPE;
    maximum bigint; watermark bigint; block jsonb;
BEGIN
    SELECT * INTO account FROM simulation_accounts WHERE id=account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source account missing'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    SELECT coalesce(max(sequence),0) INTO maximum FROM simulation_facts
        WHERE simulation_facts.account_id=account.id;
    IF maximum IS DISTINCT FROM account.revision::bigint THEN
        RAISE EXCEPTION 'comparison source head invalid'; END IF;
    IF account.revision>0 THEN
        SELECT * INTO head FROM simulation_facts
            WHERE simulation_facts.account_id=account.id AND sequence=account.revision;
        IF NOT FOUND OR head.result_hash IS DISTINCT FROM account.state_hash THEN
            RAISE EXCEPTION 'comparison source head invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(head.id),'hash',false);
    END IF;
    SELECT coalesce(max(sequence),0) INTO watermark FROM account_valuations
        WHERE account_valuations.account_id=account.id;
    PERFORM platform_task_source_counter(to_jsonb(watermark),0);
    IF watermark>0 THEN
        SELECT * INTO report FROM account_valuations
            WHERE account_valuations.account_id=account.id AND sequence=watermark;
        IF NOT FOUND OR report.account_revision>account.revision OR
            report.account_revision<0 OR
            NOT report.as_of<=report.known_at OR NOT report.known_at<=report.recorded_at OR
            (report.account_revision=account.revision AND
             report.state_hash IS DISTINCT FROM account.state_hash) THEN
            RAISE EXCEPTION 'comparison source valuation anchor invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(report.id),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(report.state_hash),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(report.input_hash),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(report.manifest_hash),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(report.payload_hash),'hash',false);
    END IF;
    SELECT * INTO source FROM valuation_jobs WHERE valuation_jobs.account_id=account.id;
    IF FOUND AND source.status='blocked' THEN
        block := jsonb_build_object(
            'status','blocked','reason_code',platform_valuation_source_reason(source.reason_code),
            'last_checked_at',platform_task_source_utc(source.last_checked_at::text),
            'last_seen_revision',source.last_seen_revision,'last_report_id',source.last_report_id);
    END IF;
    RETURN jsonb_build_object(
        'head_revision',account.revision,'head_state_hash',account.state_hash,
        'head_fact_id',CASE WHEN account.revision>0 THEN head.id END,
        'valuation_sequence',watermark,
        'valuation_report_id',CASE WHEN watermark>0 THEN report.id END,
        'valuation_account_revision',CASE WHEN watermark>0 THEN report.account_revision END,
        'valuation_state_hash',CASE WHEN watermark>0 THEN report.state_hash END,
        'valuation_input_hash',CASE WHEN watermark>0 THEN report.input_hash END,
        'valuation_manifest_hash',CASE WHEN watermark>0 THEN report.manifest_hash END,
        'valuation_payload_hash',CASE WHEN watermark>0 THEN report.payload_hash END,
        'valuation_as_of',platform_task_source_utc(
            CASE WHEN watermark>0 THEN report.as_of::text END),
        'valuation_known_at',platform_task_source_utc(
            CASE WHEN watermark>0 THEN report.known_at::text END),
        'valuation_recorded_at',platform_task_source_utc(
            CASE WHEN watermark>0 THEN report.recorded_at::text END),
        'valuation_block',block);
END $$;
CREATE FUNCTION platform_comparison_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE pair simulation_benchmark_pairs%ROWTYPE; strategy simulation_accounts%ROWTYPE;
    benchmark simulation_accounts%ROWTYPE; identity instruments%ROWTYPE;
BEGIN
    PERFORM platform_task_source_identifier(r->'pair_id','hash',false);
    SELECT * INTO pair FROM simulation_benchmark_pairs WHERE id=r->>'pair_id';
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source pair missing'; END IF;
    SELECT * INTO strategy FROM simulation_accounts WHERE id=pair.strategy_account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source strategy missing'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(strategy.instrument_id),'instrument',false);
    SELECT * INTO benchmark FROM simulation_accounts WHERE id=pair.benchmark_account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'comparison source benchmark missing'; END IF;
    IF current_database() !~ '(^|_)test(_|$)' OR
        strategy.id=benchmark.id OR strategy.role IS DISTINCT FROM 'strategy' OR
        benchmark.role IS DISTINCT FROM 'benchmark' OR
        strategy.data_mode IS DISTINCT FROM 'fixture' OR
        benchmark.data_mode IS DISTINCT FROM 'fixture' OR
        strategy.instrument_id NOT LIKE 'TEST:%' OR
        strategy.instrument_id IS DISTINCT FROM benchmark.instrument_id OR
        strategy.currency IS DISTINCT FROM benchmark.currency OR
        strategy.currency !~ '^[A-Z]{3,8}$' OR
        strategy.created_at IS DISTINCT FROM pair.created_at OR
        strategy.created_at IS DISTINCT FROM benchmark.created_at OR
        strategy.release_id IS DISTINCT FROM benchmark.release_id OR
        strategy.initial_cash IS DISTINCT FROM benchmark.initial_cash OR
        strategy.binding->>'role' IS DISTINCT FROM 'strategy' OR
        benchmark.binding->>'role' IS DISTINCT FROM 'benchmark' OR
        strategy.binding->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->>'pair_id' IS DISTINCT FROM pair.id OR
        strategy.binding->'benchmark'->>'status' IS DISTINCT FROM 'configured' OR
        benchmark.binding->'benchmark'->>'status' IS DISTINCT FROM 'configured' OR
        strategy.binding->'benchmark'->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->'benchmark'->>'pair_id' IS DISTINCT FROM pair.id OR
        benchmark.binding->'benchmark'->'strategy_decision' IS DISTINCT FROM 'false'::jsonb OR
        strategy.binding->'rules' IS DISTINCT FROM benchmark.binding->'rules' OR
        pair.policy IS DISTINCT FROM jsonb_build_object(
            'contract','benchmark-pair/v1','strategy_binding_hash',strategy.binding_hash,
            'benchmark_binding_hash',benchmark.binding_hash,
            'plan',benchmark.binding->'benchmark'->'plan') THEN
        RAISE EXCEPTION 'comparison source pair identity invalid'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(strategy.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(benchmark.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(strategy.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(benchmark.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(pair.policy_hash),'hash',false);
    SELECT * INTO identity FROM instruments WHERE id=strategy.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM strategy.currency OR
        identity.verification_status IS DISTINCT FROM 'fixture' OR
        identity.venue IS DISTINCT FROM 'TEST' OR identity.timezone IS NULL OR
        length(identity.timezone) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=identity.timezone) THEN
        RAISE EXCEPTION 'comparison source instrument identity invalid'; END IF;
    RETURN jsonb_build_object(
        'pair_id',pair.id,'strategy_account_id',strategy.id,'benchmark_account_id',benchmark.id,
        'strategy_binding_hash',strategy.binding_hash,'benchmark_binding_hash',benchmark.binding_hash,
        'policy_hash',pair.policy_hash,'instrument_id',strategy.instrument_id,
        'currency',strategy.currency,'data_mode','fixture',
        'created_at',platform_task_source_utc(pair.created_at::text),
        'venue',identity.venue,'timezone',identity.timezone,
        'strategy',platform_comparison_source_side(strategy.id),
        'benchmark',platform_comparison_source_side(benchmark.id));
END $$;
CREATE FUNCTION platform_comparison_source_validate_identity(
    r jsonb, context jsonb, after_row boolean) RETURNS void LANGUAGE plpgsql VOLATILE AS $$
DECLARE expected jsonb; checked timestamptz; planned timestamptz; side text;
    revision bigint; watermark bigint;
BEGIN
    IF jsonb_typeof(r) IS DISTINCT FROM 'object' OR
        jsonb_typeof(context) IS DISTINCT FROM 'object' OR
        ARRAY(SELECT jsonb_object_keys(r) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'last_benchmark_revision','last_benchmark_valuation_sequence','last_checked_at',
            'last_input_hash','last_report_id','last_strategy_revision',
            'last_strategy_valuation_sequence','next_check_at','pair_id','reason_code','status'] OR
        ARRAY(SELECT jsonb_object_keys(context) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'benchmark','benchmark_account_id','benchmark_binding_hash','created_at','currency',
            'data_mode','instrument_id','pair_id','policy_hash','strategy','strategy_account_id',
            'strategy_binding_hash','timezone','venue'] THEN
        RAISE EXCEPTION 'comparison source shape invalid'; END IF;
    PERFORM platform_task_source_identifier(r->'pair_id','hash',false);
    PERFORM platform_task_source_identifier(r->'last_input_hash','hash',true);
    PERFORM platform_task_source_identifier(r->'last_report_id','hash',true);
    IF jsonb_typeof(r->'status') IS DISTINCT FROM 'string' OR r->>'status' NOT IN
        ('waiting','ready','incomplete','blocked','unknown') OR
        (r->'reason_code' IS DISTINCT FROM 'null'::jsonb AND
         (jsonb_typeof(r->'reason_code') IS DISTINCT FROM 'string' OR
          platform_comparison_source_reason(r->>'reason_code')
            IS DISTINCT FROM r->>'reason_code')) THEN
        RAISE EXCEPTION 'comparison source vocabulary invalid'; END IF;
    checked := platform_confirmation_source_time(r->'last_checked_at',true);
    planned := platform_confirmation_source_time(r->'next_check_at',false);
    expected := platform_comparison_source_context(r);
    IF context IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'comparison source identity invalid'; END IF;
    IF checked IS NULL THEN
        IF r->>'status'!='waiting' OR r->'reason_code' IS DISTINCT FROM 'null'::jsonb OR
            r->'last_input_hash' IS DISTINCT FROM 'null'::jsonb OR
            r->'last_report_id' IS DISTINCT FROM 'null'::jsonb THEN
            RAISE EXCEPTION 'comparison source unchecked cursor invalid'; END IF;
    ELSIF checked>=planned OR checked<(context->>'created_at')::timestamptz THEN
        RAISE EXCEPTION 'comparison source clock invalid'; END IF;
    FOREACH side IN ARRAY ARRAY['strategy','benchmark'] LOOP
        IF checked IS NULL THEN
            IF r->('last_'||side||'_revision') IS DISTINCT FROM 'null'::jsonb OR
                r->('last_'||side||'_valuation_sequence') IS DISTINCT FROM 'null'::jsonb THEN
                RAISE EXCEPTION 'comparison source unchecked progress invalid'; END IF;
        ELSE
            PERFORM platform_task_source_counter(r->('last_'||side||'_revision'),0);
            PERFORM platform_task_source_counter(r->('last_'||side||'_valuation_sequence'),0);
            revision := (r->>('last_'||side||'_revision'))::bigint;
            watermark := (r->>('last_'||side||'_valuation_sequence'))::bigint;
            IF revision>(context->side->>'head_revision')::bigint OR
                watermark>(context->side->>'valuation_sequence')::bigint OR
                (after_row AND (revision IS DISTINCT FROM
                    (context->side->>'head_revision')::bigint OR
                 watermark IS DISTINCT FROM (context->side->>'valuation_sequence')::bigint)) THEN
                RAISE EXCEPTION 'comparison source side progress invalid'; END IF;
        END IF;
    END LOOP;
    IF r->>'status' IN ('ready','incomplete') AND (
        r->'last_input_hash'='null'::jsonb OR r->'last_report_id'='null'::jsonb OR
        (r->>'status'='ready' AND r->'reason_code' IS DISTINCT FROM 'null'::jsonb)) THEN
        RAISE EXCEPTION 'comparison source report references missing'; END IF;
    IF r->'last_report_id' IS DISTINCT FROM 'null'::jsonb AND NOT EXISTS(
        SELECT 1 FROM account_comparisons report WHERE report.id=r->>'last_report_id'
            AND report.pair_id=r->>'pair_id') THEN
        RAISE EXCEPTION 'comparison source report pair invalid'; END IF;
    -- No wall-clock limit: synthetic business clocks must not abort the financial writer.
    -- Detached DTOs/consumers independently reject future occurrences.
END $$;
CREATE FUNCTION capture_platform_comparison_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_projection jsonb; new_projection jsonb; observed_context jsonb;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF OLD.pair_id IS DISTINCT FROM NEW.pair_id THEN
            RAISE EXCEPTION 'comparison source pair cannot change'; END IF;
        old_projection := platform_comparison_source_project(to_jsonb(OLD));
        IF OLD.last_checked_at IS NOT NULL AND (NEW.last_checked_at IS NULL OR
            NEW.last_checked_at<OLD.last_checked_at OR
            NEW.last_strategy_revision<OLD.last_strategy_revision OR
            NEW.last_benchmark_revision<OLD.last_benchmark_revision OR
            NEW.last_strategy_valuation_sequence<OLD.last_strategy_valuation_sequence OR
            NEW.last_benchmark_valuation_sequence<OLD.last_benchmark_valuation_sequence) THEN
            RAISE EXCEPTION 'comparison source progress cannot regress'; END IF;
    END IF;
    new_projection := platform_comparison_source_project(to_jsonb(NEW));
    observed_context := platform_comparison_source_context(to_jsonb(NEW));
    PERFORM platform_comparison_source_validate_identity(new_projection,observed_context,true);
    IF old_projection IS NOT NULL THEN
        PERFORM platform_comparison_source_validate_identity(old_projection,observed_context,false);
    END IF;
    IF TG_OP='UPDATE' AND old_projection IS NOT DISTINCT FROM new_projection THEN
        RETURN NEW; END IF;
    INSERT INTO platform_task_source_events(
        contract,source_relation,run_id,operation,context,"before","after")
        VALUES('platform-comparison-source/v1','comparison_jobs',NEW.pair_id,lower(TG_OP),
            observed_context,old_projection,new_projection);
    RETURN NEW;
END $$;
""".replace("REASONS_PLACEHOLDER", _REASONS_SQL)
    + SOURCE_GUARD
    + DELIVERY_GUARD
    + """
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_comparison_source_capture
    FOR EACH ROW EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_comparison_source_capture
    FOR EACH STATEMENT EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER comparison_source_capture AFTER INSERT OR UPDATE ON comparison_jobs
    FOR EACH ROW EXECUTE FUNCTION capture_platform_comparison_source();
-- Installation boundary only. No task replay, source IO or financial changes.
INSERT INTO platform_comparison_source_capture(singleton) VALUES(true);
"""
)
DOWNGRADE_SQL = (
    """SELECT pg_advisory_xact_lock(91817,20261016);
LOCK TABLE comparison_jobs IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_task_source_events
            WHERE contract='platform-comparison-source/v1')
        OR EXISTS(SELECT 1 FROM platform_task_source_deliveries
            WHERE contract='platform-task-delivery/v5')
        OR EXISTS(SELECT 1 FROM platform_task_source_events WHERE length(run_id)>36) THEN
        RAISE EXCEPTION 'cannot discard immutable comparison source history'; END IF;
END $$;
DROP TRIGGER comparison_source_capture ON comparison_jobs;
DROP TABLE platform_comparison_source_capture;
"""
    + PREVIOUS_SOURCE_GUARD
    + PREVIOUS_DELIVERY_GUARD
    + """DROP FUNCTION capture_platform_comparison_source();
DROP FUNCTION platform_comparison_source_validate_identity(jsonb,jsonb,boolean);
DROP FUNCTION platform_comparison_source_context(jsonb);
DROP FUNCTION platform_comparison_source_side(text);
DROP FUNCTION platform_comparison_source_project(jsonb);
DROP FUNCTION platform_comparison_source_reason(text);
ALTER TABLE platform_task_source_events ALTER COLUMN run_id TYPE varchar(36);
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
"""
)


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
