"""Capture decision-window edges without changing frozen financial writer ordering."""

from alembic import op

revision = "0039_decision_source_events"
down_revision = "0038_comparison_source_events"
branch_labels = None
depends_on = None

CONTRACT = "platform-decision-source/v1"
DELIVERY_CONTRACT = "platform-task-delivery/v6"
# Closed, source-defined vocabulary. Unknown text is never retained in the journal.
REASONS = (
    "ACCOUNT_ARCHIVED",
    "ACCOUNT_HISTORY_INVALID",
    "ACCOUNT_NOT_FOUND",
    "ACCOUNT_ROLE_INVALID",
    "ACTION_ACCRUAL_MISSING",
    "ACTION_BEFORE_ACCOUNT",
    "ACTION_CANDIDATE_CHANGED",
    "ACTION_CAPABILITIES_UNPROVEN",
    "ACTION_CLOCK_REGRESSED",
    "ACTION_CURRENCY_MISMATCH",
    "ACTION_DUPLICATE_KEY",
    "ACTION_EXECUTION_UNRESOLVED",
    "ACTION_FINALIZATIONS_INCOMPLETE",
    "ACTION_FINALIZATION_APPROVAL_EXPIRED",
    "ACTION_FINALIZATION_INVALID",
    "ACTION_FINALIZATION_NOT_APPROVED",
    "ACTION_FINALIZATION_TERMS_MISMATCH",
    "ACTION_FRACTIONAL_UNSUPPORTED",
    "ACTION_HISTORY_INVALID",
    "ACTION_HISTORY_OMITTED",
    "ACTION_IDENTITY_MISMATCH",
    "ACTION_INPUT_INVALID",
    "ACTION_KEY_MISMATCH",
    "ACTION_NOT_DUE",
    "ACTION_NOT_YET_AVAILABLE",
    "ACTION_ORDER_AMBIGUOUS",
    "ACTION_ORDER_UNSETTLED",
    "ACTION_PAYMENT_CONFIRMATION_INVALID",
    "ACTION_PAYMENT_UNCONFIRMED",
    "ACTION_PHASE_INVALID",
    "ACTION_PRICE_TIME_MISMATCH",
    "ACTION_PRICE_UNIT_MISMATCH",
    "ACTION_RECEIPT_FROM_FUTURE",
    "ACTION_RECEIPT_INVALID",
    "ACTION_RECEIPT_MISMATCH",
    "ACTION_RECEIPT_MISSING",
    "ACTION_RECORD_MISSING",
    "ACTION_SPLIT_MISSING",
    "ACTION_SPLIT_ORDERING_CONFLICT",
    "ACTION_TERMS_CONFLICT",
    "ACTION_TERMS_HASH_MISMATCH",
    "ACTION_TERMS_NOT_FINAL",
    "ACTION_UNSUPPORTED",
    "ACTIVE_ORDER_REQUIRES_CONFIRMATION",
    "ALGORITHM_NOT_REGISTERED",
    "AMBIGUOUS_APPROVAL",
    "APPROVAL_NOT_YET_AVAILABLE",
    "APPROVAL_SCOPE_MISMATCH",
    "APPROVAL_WINDOW_INCOMPLETE",
    "APPROVED_PAYLOAD_MISMATCH",
    "BELOW_LOT_SIZE",
    "BENCHMARK_ACCOUNT_READ_ONLY",
    "BENCHMARK_CONTROL_FORBIDDEN",
    "CASH_BUFFER_EXCEEDS_CAPITAL",
    "CASH_RESERVE_LIMIT",
    "CONFIRMATION_NOT_DUE",
    "CORPORATE_APPROVAL_EXPIRED",
    "CORPORATE_CLOCK_REGRESSED",
    "CORPORATE_EVIDENCE_MISSING",
    "CORPORATE_INPUT_INVALID",
    "CORPORATE_PROVIDER_UNAVAILABLE",
    "CORPORATE_TIME_INVALID",
    "COVERAGE_INCOMPLETE",
    "COVERAGE_UNPROVEN",
    "CURRENCY_MISMATCH",
    "DECISION_BINDING_INVALID",
    "DECISION_CALENDAR_MISMATCH",
    "DECISION_CLOCK_INVALID",
    "DECISION_CONSUMPTION_WINDOW_MISMATCH",
    "DECISION_DATABASE_MISMATCH",
    "DECISION_FAILED",
    "DECISION_ORDER_ID_REQUIRED",
    "DECISION_ORDER_ID_UNEXPECTED",
    "DECISION_ORIGINAL_OPPORTUNITY_MISMATCH",
    "DECISION_OUTPUT_INVALID",
    "DECISION_PROOF_INVALID",
    "DECISION_REASON_UNRECOGNIZED",
    "DECISION_RESUME_EPOCH_INVALID",
    "DECISION_WINDOW_BINDING_INVALID",
    "DECISION_WINDOW_CONFLICT",
    "DECISION_WINDOW_EMPTY",
    "DECISION_WINDOW_EXPIRED",
    "DECISION_WINDOW_INVALID",
    "DECISION_WINDOW_MISMATCH",
    "DECISION_WINDOW_NOT_FOUND",
    "DECISION_WINDOW_OR_READINESS_EXPIRED",
    "DECISION_WINDOW_TERMINAL",
    "DUPLICATE_ACTION_ID",
    "DUPLICATE_KNOWN_CASE",
    "EVIDENCE_STALE",
    "EVIDENCE_TIME_ORDER_INVALID",
    "FACT_COMMAND_MISMATCH",
    "FIXTURE_IDENTITY_REQUIRED",
    "FIXTURE_TEST_DATABASE_REQUIRED",
    "FREE_AUTOMATIC_SOURCE_REQUIRED",
    "FROZEN_BINDING_MISMATCH",
    "FROZEN_CONFIG_MISMATCH",
    "FROZEN_RELEASE_MISMATCH",
    "FROZEN_STRATEGY_UNAVAILABLE",
    "FUTURE_INPUT",
    "FUTURE_OR_INCOMPLETE_INPUT",
    "HISTORICAL_AVAILABILITY_UNKNOWN",
    "IDEMPOTENCY_CONFLICT",
    "IDENTITY_CURRENCY_OR_MODE_MISMATCH",
    "INSTRUMENT_OR_SNAPSHOT_MISMATCH",
    "INSUFFICIENT_SAMPLES",
    "INVALID_ARCHIVE_STATE",
    "INVALID_AVAILABILITY_TIME",
    "INVALID_COMMAND_KEY",
    "INVALID_CONFIG",
    "INVALID_DATE_ORDER",
    "INVALID_PRICE",
    "INVALID_RESUME_CHECK",
    "INVALID_REVISION",
    "INVALID_STATE",
    "INVALID_VALIDITY_WINDOW",
    "KNOWN_CASE_ADAPTER_MISMATCH",
    "KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE",
    "KNOWN_CASE_MARKET_MISMATCH",
    "KNOWN_CASE_NORMALIZATION_MISMATCH",
    "KNOWN_CASE_NOT_APPROVED",
    "KNOWN_CASE_NOT_YET_AVAILABLE",
    "KNOWN_CASE_OUTSIDE_EVIDENCE",
    "KNOWN_EVENT_ADAPTATION_UNPROVEN",
    "LOADED_ARTIFACT_MISMATCH",
    "LOOKBACK_INVALID",
    "NAIVE_TIME",
    "NEXT_COVERAGE_MISSING",
    "OPENING_COMMAND_MISMATCH",
    "OPEN_EVIDENCE_CONTEXT_MISMATCH",
    "OPEN_EVIDENCE_NOT_FOUND",
    "ORDER_NOT_FOUND",
    "ORDER_OR_STATE_REJECTED",
    "OUTPUT_WEIGHT_INVALID",
    "PARAMETERS_INVALID",
    "PAUSE_OR_STOP_BEFORE_ARCHIVE",
    "PERIODS_INVALID",
    "PROJECTION_MISMATCH",
    "REGISTERED_ACCOUNT_BINDING_MISMATCH",
    "REGISTERED_FORMAL_OBSERVATION_REQUIRED",
    "REGISTERED_SNAPSHOT_NOT_FOUND",
    "REGISTERED_VALIDITY_EXPIRED",
    "RELEASE_NOT_FOUND",
    "RESUME_ACCOUNT_BINDING_INVALID",
    "RESUME_ACCOUNT_STATE_INVALID",
    "RESUME_ACCOUNT_UNSETTLED",
    "RESUME_BINDING_MISMATCH",
    "RESUME_CHECK_CHANGED",
    "RESUME_CHECK_EXPIRED",
    "RESUME_CORPORATE_ACTION_UNACCOUNTED",
    "RESUME_DECISION_MISSING",
    "RESUME_EPOCH_INACTIVE",
    "RESUME_EVIDENCE_EXPIRED",
    "RESUME_EVIDENCE_MISSING",
    "RESUME_EXECUTION_COVERAGE_INCOMPLETE",
    "RESUME_EXECUTION_SESSION_MISSING",
    "RESUME_FUTURE_DECISION_MISSING",
    "RESUME_HISTORY_INSUFFICIENT",
    "RESUME_PROVIDER_IDENTITY_MISMATCH",
    "RESUME_PROVIDER_INPUT_INVALID",
    "RESUME_PROVIDER_STORAGE_UNAVAILABLE",
    "RESUME_PROVIDER_UNAVAILABLE",
    "RESUME_READINESS_BLOCKED",
    "RESUME_REQUIRES_READINESS",
    "RESUME_RULES_CHANGED",
    "RESUME_SNAPSHOT_MARKET_MISMATCH",
    "RESUME_SNAPSHOT_REQUIRED",
    "RESUME_SNAPSHOT_WINDOW_MISMATCH",
    "RESUME_SUBMISSION_WINDOW_CHANGED",
    "RESUME_SUBMISSION_WINDOW_EMPTY",
    "RESUME_SUBMISSION_WINDOW_EXPIRED",
    "RESUME_SUBMISSION_WINDOW_INVALID",
    "RESUME_TIME_INVALID",
    "REVISION_CONFLICT",
    "RISK_LIMITS_INVALID",
    "SCHEDULED_DISPATCH_REQUIRED",
    "SERVER_CLOCK_REGRESSED",
    "SIGNAL_ACCOUNT_FROM_FUTURE",
    "SIGNAL_ACCOUNT_INSTRUMENT_MISMATCH",
    "SIGNAL_ACCOUNT_NOT_RUNNING",
    "SIGNAL_ACCOUNT_VALUATION_UNSUPPORTED",
    "SIGNAL_ACTIVE_ORDER",
    "SIGNAL_BAR_EVIDENCE_INVALID",
    "SIGNAL_BEFORE_RESUME_BOUNDARY",
    "SIGNAL_CALENDAR_INVALID",
    "SIGNAL_CALENDAR_MISMATCH",
    "SIGNAL_CALENDAR_NOT_FOUND",
    "SIGNAL_CONFIG_HASH_MISMATCH",
    "SIGNAL_CONFIG_INVALID",
    "SIGNAL_FIXTURE_IDENTITY_REQUIRED",
    "SIGNAL_FORMAL_OBSERVATION_REQUIRED",
    "SIGNAL_LATER_SESSION_COMPLETED",
    "SIGNAL_NEXT_OPEN_UNAVAILABLE",
    "SIGNAL_NO_ORDER",
    "SIGNAL_ORDER_REJECTED",
    "SIGNAL_OUTPUT_UNAVAILABLE",
    "SIGNAL_OUTSIDE_FORMAL_WINDOW",
    "SIGNAL_PLANNING_INVALID",
    "SIGNAL_PROSPECTIVE_TIME_REQUIRED",
    "SIGNAL_SNAPSHOT_EMPTY",
    "SIGNAL_SNAPSHOT_NOT_FOUND",
    "SIGNAL_SNAPSHOT_NOT_VALID",
    "SIGNAL_STRATEGY_VERSION_UNAVAILABLE",
    "SIGNAL_SUBMISSION_CUTOFF_PASSED",
    "SIGNAL_TIME_INVALID",
    "SOURCE_NOT_APPROVED",
    "TARGET_ALREADY_MET",
    "THRESHOLD_INVALID",
    "TRADING_DAY_GAP",
    "WINDOW_EXPIRED",
)
_REASONS_SQL = ",".join(f"'{reason}'" for reason in REASONS)

PREVIOUS_SOURCE_GUARD = """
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
SOURCE_GUARD = """
CREATE OR REPLACE FUNCTION guard_platform_task_source_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'task source insert requires source trigger'; END IF;
    IF NEW.contract IN ('platform-comparison-source/v1','platform-decision-source/v1') THEN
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
    ELSIF NEW.contract = 'platform-decision-source/v1' THEN
        IF NEW.source_relation != 'decision_windows' OR
            NEW.run_id IS DISTINCT FROM NEW."after"->>'id' THEN
            RAISE EXCEPTION 'decision source identity invalid'; END IF;
        PERFORM platform_decision_source_validate_identity(NEW."after",NEW.context,true);
        IF NEW."before" IS NOT NULL THEN
            PERFORM platform_decision_source_validate_identity(NEW."before",NEW.context,false);
            PERFORM platform_decision_source_validate_edge(NEW."before",NEW."after");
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
            source.contract='platform-comparison-source/v1') OR
        (NEW.contract='platform-task-delivery/v6' AND
            source.contract='platform-decision-source/v1'))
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
        ELSIF NEW.contract='platform-task-delivery/v5' THEN
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-comparison-transition/v1' OR
                event.snapshot->'comparison_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'comparison_transition'->'source_projection'->>'id'
                    IS DISTINCT FROM NEW.source_event_id::text THEN
                RAISE EXCEPTION 'task source delivery reference invalid';
            END IF;
        ELSE
            IF event.snapshot->>'contract' IS DISTINCT FROM 'platform-decision-transition/v1' OR
                event.snapshot->'decision_transition'->>'source_fingerprint'
                    IS DISTINCT FROM NEW.source_fingerprint OR
                event.snapshot->'decision_transition'->'source_projection'->>'id'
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
LOCK TABLE decision_windows IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
CREATE TABLE platform_decision_source_capture (
    singleton boolean PRIMARY KEY DEFAULT true
        CONSTRAINT decision_capture_singleton CHECK(singleton IS TRUE),
    contract varchar(32) NOT NULL DEFAULT 'platform-decision-source/v1'
        CONSTRAINT decision_capture_contract CHECK(contract='platform-decision-source/v1'),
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
        (contract='platform-corporate-source/v1' AND source_relation='action_jobs') OR
        (contract='platform-comparison-source/v1' AND source_relation='comparison_jobs') OR
        (contract='platform-decision-source/v1' AND source_relation='decision_windows')),
    ADD CONSTRAINT task_source_relation CHECK(source_relation IN
        ('research_runs','research_attempts','backtest_runs','backtest_attempts',
         'confirmation_runs','confirmation_attempts','valuation_jobs','action_jobs','comparison_jobs','decision_windows')),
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
            context IS NOT NULL AND jsonb_typeof(context)='object') OR
        (contract='platform-decision-source/v1' AND source_relation='decision_windows' AND
            context IS NOT NULL AND jsonb_typeof(context)='object'));
ALTER TABLE platform_task_source_deliveries DROP CONSTRAINT delivery_contract,
    ADD CONSTRAINT delivery_contract CHECK(contract IN
        ('platform-task-delivery/v1','platform-task-delivery/v2',
         'platform-task-delivery/v3','platform-task-delivery/v4','platform-task-delivery/v5',
         'platform-task-delivery/v6'));

CREATE FUNCTION platform_decision_source_reason(value text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN value IS NULL THEN NULL WHEN value=ANY(ARRAY[REASONS_PLACEHOLDER])
        THEN value ELSE 'DECISION_REASON_UNRECOGNIZED' END
$$;
CREATE FUNCTION platform_decision_source_project(r jsonb) RETURNS jsonb
LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'id',r->'id','status',platform_task_source_enum(r->>'status',ARRAY[
            'waiting','waiting_input','blocked','submitted','no_trade','missed','superseded']),
        'reason_code',platform_decision_source_reason(r->>'reason_code'),
        'successor_reason_code',CASE WHEN r->>'successor_reason_code'='NEXT_COVERAGE_MISSING'
            THEN 'NEXT_COVERAGE_MISSING' END,
        'last_checked_at',platform_task_source_utc(r->>'last_checked_at'),
        'next_check_at',platform_task_source_utc(r->>'next_check_at'),'order_id',r->'order_id')
$$;
CREATE FUNCTION platform_decision_source_context(r jsonb) RETURNS jsonb
LANGUAGE plpgsql VOLATILE AS $$
DECLARE decision decision_windows%ROWTYPE; account simulation_accounts%ROWTYPE;
    resume simulation_facts%ROWTYPE; prefix simulation_facts%ROWTYPE;
    identity instruments%ROWTYPE; receipt decision_receipts%ROWTYPE; anchor jsonb;
BEGIN
    PERFORM platform_task_source_identifier(r->'id','hash',false);
    SELECT * INTO decision FROM decision_windows WHERE id=r->>'id';
    IF NOT FOUND THEN RAISE EXCEPTION 'decision source decision missing'; END IF;
    SELECT * INTO account FROM simulation_accounts WHERE id=decision.account_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'decision source account missing'; END IF;
    PERFORM platform_task_source_identifier(to_jsonb(account.instrument_id),'instrument',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.release_id),'uuid',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.binding_hash),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(account.state_hash),'hash',false);
    PERFORM platform_task_source_counter(to_jsonb(account.revision),0);
    PERFORM platform_task_source_identifier(to_jsonb(decision.resume_fact_id),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(decision.calendar_hash),'hash',false);
    IF current_database() !~ '(^|_)test(_|$)' OR
        account.role IS DISTINCT FROM 'strategy' OR
        account.data_mode IS DISTINCT FROM 'fixture' OR account.instrument_id NOT LIKE 'TEST:%' OR
        account.currency !~ '^[A-Z]{3,8}$' OR
        account.release_id IS DISTINCT FROM decision.release_id OR
        account.binding->>'role' IS DISTINCT FROM 'strategy' OR
        account.binding->>'release_id' IS DISTINCT FROM account.release_id OR
        account.binding->>'instrument_id' IS DISTINCT FROM account.instrument_id OR
        account.binding->>'currency' IS DISTINCT FROM account.currency THEN
        RAISE EXCEPTION 'decision source account identity invalid'; END IF;
    SELECT * INTO identity FROM instruments WHERE id=account.instrument_id;
    IF NOT FOUND OR identity.currency IS DISTINCT FROM account.currency OR
        identity.verification_status IS DISTINCT FROM 'fixture' OR
        identity.venue IS DISTINCT FROM 'TEST' OR identity.timezone IS NULL OR
        length(identity.timezone) NOT BETWEEN 1 AND 64 OR
        NOT EXISTS(SELECT 1 FROM pg_timezone_names z WHERE z.name=identity.timezone) THEN
        RAISE EXCEPTION 'decision source instrument identity invalid'; END IF;
    SELECT * INTO resume FROM simulation_facts WHERE id=decision.resume_fact_id;
    IF NOT FOUND OR resume.account_id IS DISTINCT FROM account.id OR
        resume.operation IS DISTINCT FROM 'resume' OR resume.sequence<1 OR
        resume.processed_at>decision.created_at OR
        resume.payload->'proof'->'calendar' IS DISTINCT FROM decision.calendar THEN
        RAISE EXCEPTION 'decision source original resume invalid'; END IF;
    PERFORM platform_task_source_counter(to_jsonb(resume.sequence),1);
    SELECT * INTO prefix FROM simulation_facts
        WHERE account_id=account.id ORDER BY sequence DESC LIMIT 1;
    IF NOT FOUND OR prefix.sequence<resume.sequence THEN
        RAISE EXCEPTION 'decision source registered prefix missing'; END IF;
    PERFORM platform_task_source_counter(to_jsonb(prefix.sequence),1);
    PERFORM platform_task_source_identifier(to_jsonb(prefix.id),'hash',false);
    PERFORM platform_task_source_identifier(to_jsonb(prefix.result_hash),'hash',false);
    IF NOT (
        (prefix.sequence=account.revision AND prefix.result_hash=account.state_hash) OR
        (prefix.sequence=account.revision+1 AND prefix.id=resume.id AND
         prefix.operation='resume' AND prefix.previous_hash=account.state_hash)
    ) THEN RAISE EXCEPTION 'decision source registered prefix invalid'; END IF;
    -- _append registers a resume decision after inserting its fact but before advancing
    -- the replaceable account head. The exact one-fact case above is not generic lag.
    -- Its command is inserted only after the complete action; prove it post-commit.
    IF decision.status='no_trade' THEN
        SELECT * INTO receipt FROM decision_receipts WHERE window_id=decision.id;
        IF NOT FOUND OR receipt.account_id IS DISTINCT FROM account.id OR
            receipt.resume_fact_id IS DISTINCT FROM resume.id OR
            receipt.release_id IS DISTINCT FROM decision.release_id OR
            receipt.decision_close IS DISTINCT FROM decision.decision_close OR
            receipt.account_revision<resume.sequence OR receipt.account_revision>prefix.sequence OR
            receipt.consumed_at<decision.window_start OR receipt.consumed_at>=decision.window_end OR
            receipt.consumed_at>decision.last_checked_at OR
            NOT EXISTS(SELECT 1 FROM simulation_facts f WHERE
                f.account_id=account.id AND f.id=receipt.head_fact_id AND
                f.sequence=receipt.account_revision AND f.result_hash=receipt.state_hash) THEN
            RAISE EXCEPTION 'decision source no-trade anchor invalid'; END IF;
        PERFORM platform_task_source_identifier(to_jsonb(receipt.id),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(receipt.head_fact_id),'hash',false);
        PERFORM platform_task_source_identifier(to_jsonb(receipt.state_hash),'hash',false);
        PERFORM platform_task_source_counter(to_jsonb(receipt.sequence),1);
        PERFORM platform_task_source_counter(to_jsonb(receipt.account_revision),1);
        anchor := jsonb_build_object(
            'receipt_id',receipt.id,'sequence',receipt.sequence,
            'account_revision',receipt.account_revision,'head_fact_id',receipt.head_fact_id,
            'state_hash',receipt.state_hash,
            'consumed_at',platform_task_source_utc(receipt.consumed_at::text));
    END IF;
    RETURN jsonb_build_object(
        'window_id',decision.id,'account_id',account.id,'release_id',decision.release_id,
        'resume_fact_id',resume.id,'binding_hash',account.binding_hash,
        'instrument_id',account.instrument_id,'currency',account.currency,'data_mode','fixture',
        'calendar_hash',decision.calendar_hash,
        'decision_close',platform_task_source_utc(decision.decision_close::text),
        'window_start',platform_task_source_utc(decision.window_start::text),
        'window_end',platform_task_source_utc(decision.window_end::text),
        'opens_at',platform_task_source_utc(decision.opens_at::text),
        'execution_closes_at',platform_task_source_utc(decision.execution_closes_at::text),
        'created_at',platform_task_source_utc(decision.created_at::text),
        'venue',identity.venue,'timezone',identity.timezone,
        'resume_revision',resume.sequence,
        'resume_processed_at',platform_task_source_utc(resume.processed_at::text),
        'prefix_revision',prefix.sequence,'prefix_state_hash',prefix.result_hash,
        'prefix_fact_id',prefix.id,'no_trade',anchor);
END $$;
CREATE FUNCTION platform_decision_source_validate_identity(
    r jsonb, context jsonb, after_row boolean) RETURNS void LANGUAGE plpgsql VOLATILE AS $$
DECLARE expected jsonb; checked timestamptz; planned timestamptz;
    created timestamptz; start_at timestamptz; end_at timestamptz; status text;
BEGIN
    IF jsonb_typeof(r) IS DISTINCT FROM 'object' OR
        jsonb_typeof(context) IS DISTINCT FROM 'object' OR
        ARRAY(SELECT jsonb_object_keys(r) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'id','last_checked_at','next_check_at','order_id','reason_code','status',
            'successor_reason_code'] OR
        ARRAY(SELECT jsonb_object_keys(context) ORDER BY 1) IS DISTINCT FROM ARRAY[
            'account_id','binding_hash','calendar_hash','created_at','currency','data_mode',
            'decision_close','execution_closes_at','instrument_id','no_trade','opens_at',
            'prefix_fact_id','prefix_revision','prefix_state_hash','release_id',
            'resume_fact_id','resume_processed_at','resume_revision','timezone','venue',
            'window_end','window_id','window_start'] THEN
        RAISE EXCEPTION 'decision source shape invalid'; END IF;
    PERFORM platform_task_source_identifier(r->'id','hash',false);
    PERFORM platform_task_source_identifier(r->'order_id','hash',true);
    expected := platform_decision_source_context(r);
    IF context IS DISTINCT FROM expected OR r->>'id' IS DISTINCT FROM context->>'window_id' THEN
        RAISE EXCEPTION 'decision source identity invalid'; END IF;
    checked := platform_confirmation_source_time(r->'last_checked_at',true);
    planned := platform_confirmation_source_time(r->'next_check_at',true);
    created := (context->>'created_at')::timestamptz;
    start_at := (context->>'window_start')::timestamptz;
    end_at := (context->>'window_end')::timestamptz;
    status := r->>'status';
    IF jsonb_typeof(r->'status') IS DISTINCT FROM 'string' OR status NOT IN
        ('waiting','waiting_input','blocked','submitted','no_trade','missed','superseded','unknown')
        OR (r->'reason_code' IS DISTINCT FROM 'null'::jsonb AND
            (jsonb_typeof(r->'reason_code') IS DISTINCT FROM 'string' OR
             platform_decision_source_reason(r->>'reason_code') IS DISTINCT FROM r->>'reason_code'))
        OR r->'successor_reason_code' NOT IN ('null'::jsonb,'"NEXT_COVERAGE_MISSING"'::jsonb) THEN
        RAISE EXCEPTION 'decision source vocabulary invalid'; END IF;
    IF checked<created OR
        (status IN ('submitted','no_trade','missed','superseded') AND
         (checked IS NULL OR planned IS NOT NULL)) OR
        (status IN ('waiting','waiting_input','blocked') AND
         (planned IS NULL OR planned<start_at OR planned>end_at OR
          (checked IS NOT NULL AND (checked>=planned OR checked>=end_at)) OR
          (checked IS NULL AND (status!='waiting' OR
            r->'reason_code' IS DISTINCT FROM 'null'::jsonb OR planned!=start_at)))) THEN
        RAISE EXCEPTION 'decision source clock invalid'; END IF;
    IF (status='submitted') IS DISTINCT FROM (r->'order_id' IS DISTINCT FROM 'null'::jsonb) OR
        (status='submitted' AND r->'reason_code' IS DISTINCT FROM 'null'::jsonb) OR
        (status='no_trade' AND (r->'reason_code'='null'::jsonb OR
         r->>'reason_code' NOT IN ('TARGET_ALREADY_MET','CASH_RESERVE_LIMIT','BELOW_LOT_SIZE'))) OR
        (r->'successor_reason_code' IS DISTINCT FROM 'null'::jsonb AND
            status NOT IN ('submitted','no_trade','missed')) OR
        (status IN ('submitted','no_trade') AND checked<start_at) OR
        (status='missed' AND checked<start_at) OR
        (status='missed' AND r->>'reason_code' IN
            ('WINDOW_EXPIRED','DECISION_WINDOW_EXPIRED') AND checked<end_at) THEN
        RAISE EXCEPTION 'decision source outcome invalid'; END IF;
    -- Later deduplication repairs may check after end; their immutable consumption
    -- remains before end. REGISTERED_VALIDITY_EXPIRED may be before the window end.
    IF after_row AND ((status='no_trade') IS DISTINCT FROM
        (context->'no_trade' IS DISTINCT FROM 'null'::jsonb)) THEN
        RAISE EXCEPTION 'decision source no-trade reference invalid'; END IF;
    -- No current wall-clock check: retain legitimate synthetic business clocks.
    -- Detached DTOs/consumers reject future occurrences independently.
END $$;
CREATE FUNCTION platform_decision_source_validate_edge(old_row jsonb, new_row jsonb)
RETURNS void LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF old_row->>'id' IS DISTINCT FROM new_row->>'id' OR old_row IS NOT DISTINCT FROM new_row OR
        (old_row->'last_checked_at' IS DISTINCT FROM 'null'::jsonb AND
         (new_row->'last_checked_at'='null'::jsonb OR
          (new_row->>'last_checked_at')::timestamptz<
            (old_row->>'last_checked_at')::timestamptz)) OR
        (old_row->>'status' IN ('submitted','no_trade','missed','superseded') AND (
            new_row->'status' IS DISTINCT FROM old_row->'status' OR
            new_row->'reason_code' IS DISTINCT FROM old_row->'reason_code' OR
            new_row->'order_id' IS DISTINCT FROM old_row->'order_id' OR
            new_row->'last_checked_at' IS DISTINCT FROM old_row->'last_checked_at' OR
            (old_row->'successor_reason_code' IS DISTINCT FROM 'null'::jsonb AND
             new_row->'successor_reason_code' IS DISTINCT FROM old_row->'successor_reason_code')
        )) THEN RAISE EXCEPTION 'decision source edge invalid'; END IF;
END $$;
CREATE FUNCTION capture_platform_decision_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_projection jsonb; new_projection jsonb; observed_context jsonb;
BEGIN
    IF TG_OP='UPDATE' THEN
        old_projection := platform_decision_source_project(to_jsonb(OLD));
        IF (to_jsonb(OLD)-ARRAY['status','reason_code','successor_reason_code',
            'last_checked_at','next_check_at','order_id']) IS DISTINCT FROM
           (to_jsonb(NEW)-ARRAY['status','reason_code','successor_reason_code',
            'last_checked_at','next_check_at','order_id']) THEN
            RAISE EXCEPTION 'decision source binding cannot change'; END IF;
    END IF;
    new_projection := platform_decision_source_project(to_jsonb(NEW));
    observed_context := platform_decision_source_context(to_jsonb(NEW));
    PERFORM platform_decision_source_validate_identity(new_projection,observed_context,true);
    IF old_projection IS NOT NULL THEN
        PERFORM platform_decision_source_validate_identity(old_projection,observed_context,false);
        IF old_projection IS NOT DISTINCT FROM new_projection THEN RETURN NEW; END IF;
        PERFORM platform_decision_source_validate_edge(old_projection,new_projection);
    END IF;
    INSERT INTO platform_task_source_events(
        contract,source_relation,run_id,operation,context,"before","after")
        VALUES('platform-decision-source/v1','decision_windows',NEW.id,lower(TG_OP),
            observed_context,old_projection,new_projection);
    RETURN NEW;
END $$;
""".replace("REASONS_PLACEHOLDER", _REASONS_SQL)
    + SOURCE_GUARD
    + DELIVERY_GUARD
    + """
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON platform_decision_source_capture
    FOR EACH ROW EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON platform_decision_source_capture
    FOR EACH STATEMENT EXECUTE FUNCTION reject_platform_task_source_rewrite();
CREATE TRIGGER decision_source_capture AFTER INSERT OR UPDATE ON decision_windows
    FOR EACH ROW EXECUTE FUNCTION capture_platform_decision_source();
-- Installation boundary only: no mutable history replay, source IO or financial write.
INSERT INTO platform_decision_source_capture(singleton) VALUES(true);
"""
)
DOWNGRADE_SQL = (
    """SELECT pg_advisory_xact_lock(91817,20261016);
LOCK TABLE decision_windows IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE platform_task_source_events,platform_task_source_deliveries IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM platform_task_source_events
            WHERE contract='platform-decision-source/v1')
        OR EXISTS(SELECT 1 FROM platform_task_source_deliveries
            WHERE contract='platform-task-delivery/v6') THEN
        RAISE EXCEPTION 'cannot discard immutable decision source history'; END IF;
END $$;
DROP TRIGGER decision_source_capture ON decision_windows;
DROP TABLE platform_decision_source_capture;
"""
    + PREVIOUS_SOURCE_GUARD
    + PREVIOUS_DELIVERY_GUARD
    + """DROP FUNCTION capture_platform_decision_source();
DROP FUNCTION platform_decision_source_validate_edge(jsonb,jsonb);
DROP FUNCTION platform_decision_source_validate_identity(jsonb,jsonb,boolean);
DROP FUNCTION platform_decision_source_context(jsonb);
DROP FUNCTION platform_decision_source_project(jsonb);
DROP FUNCTION platform_decision_source_reason(text);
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
"""
)


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
