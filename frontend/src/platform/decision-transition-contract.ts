export const DECISION_WAIT_REASONS = [
  'REGISTERED_FORMAL_OBSERVATION_REQUIRED',
  'ACTIVE_ORDER_REQUIRES_CONFIRMATION',
  'RESUME_EVIDENCE_MISSING',
  'RESUME_EVIDENCE_EXPIRED',
  'RESUME_HISTORY_INSUFFICIENT',
  'RESUME_EXECUTION_COVERAGE_INCOMPLETE',
] as const;
export const NO_TRADE_REASONS = [
  'TARGET_ALREADY_MET',
  'CASH_RESERVE_LIMIT',
  'BELOW_LOT_SIZE',
] as const;
export const DECISION_REASONS = [
  'ACCOUNT_ARCHIVED',
  'ACCOUNT_HISTORY_INVALID',
  'ACCOUNT_NOT_FOUND',
  'ACCOUNT_ROLE_INVALID',
  'ACTION_ACCRUAL_MISSING',
  'ACTION_BEFORE_ACCOUNT',
  'ACTION_CANDIDATE_CHANGED',
  'ACTION_CAPABILITIES_UNPROVEN',
  'ACTION_CLOCK_REGRESSED',
  'ACTION_CURRENCY_MISMATCH',
  'ACTION_DUPLICATE_KEY',
  'ACTION_EXECUTION_UNRESOLVED',
  'ACTION_FINALIZATIONS_INCOMPLETE',
  'ACTION_FINALIZATION_APPROVAL_EXPIRED',
  'ACTION_FINALIZATION_INVALID',
  'ACTION_FINALIZATION_NOT_APPROVED',
  'ACTION_FINALIZATION_TERMS_MISMATCH',
  'ACTION_FRACTIONAL_UNSUPPORTED',
  'ACTION_HISTORY_INVALID',
  'ACTION_HISTORY_OMITTED',
  'ACTION_IDENTITY_MISMATCH',
  'ACTION_INPUT_INVALID',
  'ACTION_KEY_MISMATCH',
  'ACTION_NOT_DUE',
  'ACTION_NOT_YET_AVAILABLE',
  'ACTION_ORDER_AMBIGUOUS',
  'ACTION_ORDER_UNSETTLED',
  'ACTION_PAYMENT_CONFIRMATION_INVALID',
  'ACTION_PAYMENT_UNCONFIRMED',
  'ACTION_PHASE_INVALID',
  'ACTION_PRICE_TIME_MISMATCH',
  'ACTION_PRICE_UNIT_MISMATCH',
  'ACTION_RECEIPT_FROM_FUTURE',
  'ACTION_RECEIPT_INVALID',
  'ACTION_RECEIPT_MISMATCH',
  'ACTION_RECEIPT_MISSING',
  'ACTION_RECORD_MISSING',
  'ACTION_SPLIT_MISSING',
  'ACTION_SPLIT_ORDERING_CONFLICT',
  'ACTION_TERMS_CONFLICT',
  'ACTION_TERMS_HASH_MISMATCH',
  'ACTION_TERMS_NOT_FINAL',
  'ACTION_UNSUPPORTED',
  'ACTIVE_ORDER_REQUIRES_CONFIRMATION',
  'ALGORITHM_NOT_REGISTERED',
  'AMBIGUOUS_APPROVAL',
  'APPROVAL_NOT_YET_AVAILABLE',
  'APPROVAL_SCOPE_MISMATCH',
  'APPROVAL_WINDOW_INCOMPLETE',
  'APPROVED_PAYLOAD_MISMATCH',
  'BELOW_LOT_SIZE',
  'BENCHMARK_ACCOUNT_READ_ONLY',
  'BENCHMARK_CONTROL_FORBIDDEN',
  'CASH_BUFFER_EXCEEDS_CAPITAL',
  'CASH_RESERVE_LIMIT',
  'CONFIRMATION_NOT_DUE',
  'CORPORATE_APPROVAL_EXPIRED',
  'CORPORATE_CLOCK_REGRESSED',
  'CORPORATE_EVIDENCE_MISSING',
  'CORPORATE_INPUT_INVALID',
  'CORPORATE_PROVIDER_UNAVAILABLE',
  'CORPORATE_TIME_INVALID',
  'COVERAGE_INCOMPLETE',
  'COVERAGE_UNPROVEN',
  'CURRENCY_MISMATCH',
  'DECISION_BINDING_INVALID',
  'DECISION_CALENDAR_MISMATCH',
  'DECISION_CLOCK_INVALID',
  'DECISION_CONSUMPTION_WINDOW_MISMATCH',
  'DECISION_DATABASE_MISMATCH',
  'DECISION_FAILED',
  'DECISION_ORDER_ID_REQUIRED',
  'DECISION_ORDER_ID_UNEXPECTED',
  'DECISION_ORIGINAL_OPPORTUNITY_MISMATCH',
  'DECISION_OUTPUT_INVALID',
  'DECISION_PROOF_INVALID',
  'DECISION_REASON_UNRECOGNIZED',
  'DECISION_RESUME_EPOCH_INVALID',
  'DECISION_WINDOW_BINDING_INVALID',
  'DECISION_WINDOW_CONFLICT',
  'DECISION_WINDOW_EMPTY',
  'DECISION_WINDOW_EXPIRED',
  'DECISION_WINDOW_INVALID',
  'DECISION_WINDOW_MISMATCH',
  'DECISION_WINDOW_NOT_FOUND',
  'DECISION_WINDOW_OR_READINESS_EXPIRED',
  'DECISION_WINDOW_TERMINAL',
  'DUPLICATE_ACTION_ID',
  'DUPLICATE_KNOWN_CASE',
  'EVIDENCE_STALE',
  'EVIDENCE_TIME_ORDER_INVALID',
  'FACT_COMMAND_MISMATCH',
  'FIXTURE_IDENTITY_REQUIRED',
  'FIXTURE_TEST_DATABASE_REQUIRED',
  'FREE_AUTOMATIC_SOURCE_REQUIRED',
  'FROZEN_BINDING_MISMATCH',
  'FROZEN_CONFIG_MISMATCH',
  'FROZEN_RELEASE_MISMATCH',
  'FROZEN_STRATEGY_UNAVAILABLE',
  'FUTURE_INPUT',
  'FUTURE_OR_INCOMPLETE_INPUT',
  'HISTORICAL_AVAILABILITY_UNKNOWN',
  'IDEMPOTENCY_CONFLICT',
  'IDENTITY_CURRENCY_OR_MODE_MISMATCH',
  'INSTRUMENT_OR_SNAPSHOT_MISMATCH',
  'INSUFFICIENT_SAMPLES',
  'INVALID_ARCHIVE_STATE',
  'INVALID_AVAILABILITY_TIME',
  'INVALID_COMMAND_KEY',
  'INVALID_CONFIG',
  'INVALID_DATE_ORDER',
  'INVALID_PRICE',
  'INVALID_RESUME_CHECK',
  'INVALID_REVISION',
  'INVALID_STATE',
  'INVALID_VALIDITY_WINDOW',
  'KNOWN_CASE_ADAPTER_MISMATCH',
  'KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE',
  'KNOWN_CASE_MARKET_MISMATCH',
  'KNOWN_CASE_NORMALIZATION_MISMATCH',
  'KNOWN_CASE_NOT_APPROVED',
  'KNOWN_CASE_NOT_YET_AVAILABLE',
  'KNOWN_CASE_OUTSIDE_EVIDENCE',
  'KNOWN_EVENT_ADAPTATION_UNPROVEN',
  'LOADED_ARTIFACT_MISMATCH',
  'LOOKBACK_INVALID',
  'NAIVE_TIME',
  'NEXT_COVERAGE_MISSING',
  'OPENING_COMMAND_MISMATCH',
  'OPEN_EVIDENCE_CONTEXT_MISMATCH',
  'OPEN_EVIDENCE_NOT_FOUND',
  'ORDER_NOT_FOUND',
  'ORDER_OR_STATE_REJECTED',
  'OUTPUT_WEIGHT_INVALID',
  'PARAMETERS_INVALID',
  'PAUSE_OR_STOP_BEFORE_ARCHIVE',
  'PERIODS_INVALID',
  'PROJECTION_MISMATCH',
  'REGISTERED_ACCOUNT_BINDING_MISMATCH',
  'REGISTERED_FORMAL_OBSERVATION_REQUIRED',
  'REGISTERED_SNAPSHOT_NOT_FOUND',
  'REGISTERED_VALIDITY_EXPIRED',
  'RELEASE_NOT_FOUND',
  'RESUME_ACCOUNT_BINDING_INVALID',
  'RESUME_ACCOUNT_STATE_INVALID',
  'RESUME_ACCOUNT_UNSETTLED',
  'RESUME_BINDING_MISMATCH',
  'RESUME_CHECK_CHANGED',
  'RESUME_CHECK_EXPIRED',
  'RESUME_CORPORATE_ACTION_UNACCOUNTED',
  'RESUME_DECISION_MISSING',
  'RESUME_EPOCH_INACTIVE',
  'RESUME_EVIDENCE_EXPIRED',
  'RESUME_EVIDENCE_MISSING',
  'RESUME_EXECUTION_COVERAGE_INCOMPLETE',
  'RESUME_EXECUTION_SESSION_MISSING',
  'RESUME_FUTURE_DECISION_MISSING',
  'RESUME_HISTORY_INSUFFICIENT',
  'RESUME_PROVIDER_IDENTITY_MISMATCH',
  'RESUME_PROVIDER_INPUT_INVALID',
  'RESUME_PROVIDER_STORAGE_UNAVAILABLE',
  'RESUME_PROVIDER_UNAVAILABLE',
  'RESUME_READINESS_BLOCKED',
  'RESUME_REQUIRES_READINESS',
  'RESUME_RULES_CHANGED',
  'RESUME_SNAPSHOT_MARKET_MISMATCH',
  'RESUME_SNAPSHOT_REQUIRED',
  'RESUME_SNAPSHOT_WINDOW_MISMATCH',
  'RESUME_SUBMISSION_WINDOW_CHANGED',
  'RESUME_SUBMISSION_WINDOW_EMPTY',
  'RESUME_SUBMISSION_WINDOW_EXPIRED',
  'RESUME_SUBMISSION_WINDOW_INVALID',
  'RESUME_TIME_INVALID',
  'REVISION_CONFLICT',
  'RISK_LIMITS_INVALID',
  'SCHEDULED_DISPATCH_REQUIRED',
  'SERVER_CLOCK_REGRESSED',
  'SIGNAL_ACCOUNT_FROM_FUTURE',
  'SIGNAL_ACCOUNT_INSTRUMENT_MISMATCH',
  'SIGNAL_ACCOUNT_NOT_RUNNING',
  'SIGNAL_ACCOUNT_VALUATION_UNSUPPORTED',
  'SIGNAL_ACTIVE_ORDER',
  'SIGNAL_BAR_EVIDENCE_INVALID',
  'SIGNAL_BEFORE_RESUME_BOUNDARY',
  'SIGNAL_CALENDAR_INVALID',
  'SIGNAL_CALENDAR_MISMATCH',
  'SIGNAL_CALENDAR_NOT_FOUND',
  'SIGNAL_CONFIG_HASH_MISMATCH',
  'SIGNAL_CONFIG_INVALID',
  'SIGNAL_FIXTURE_IDENTITY_REQUIRED',
  'SIGNAL_FORMAL_OBSERVATION_REQUIRED',
  'SIGNAL_LATER_SESSION_COMPLETED',
  'SIGNAL_NEXT_OPEN_UNAVAILABLE',
  'SIGNAL_NO_ORDER',
  'SIGNAL_ORDER_REJECTED',
  'SIGNAL_OUTPUT_UNAVAILABLE',
  'SIGNAL_OUTSIDE_FORMAL_WINDOW',
  'SIGNAL_PLANNING_INVALID',
  'SIGNAL_PROSPECTIVE_TIME_REQUIRED',
  'SIGNAL_SNAPSHOT_EMPTY',
  'SIGNAL_SNAPSHOT_NOT_FOUND',
  'SIGNAL_SNAPSHOT_NOT_VALID',
  'SIGNAL_STRATEGY_VERSION_UNAVAILABLE',
  'SIGNAL_SUBMISSION_CUTOFF_PASSED',
  'SIGNAL_TIME_INVALID',
  'SOURCE_NOT_APPROVED',
  'TARGET_ALREADY_MET',
  'THRESHOLD_INVALID',
  'TRADING_DAY_GAP',
  'WINDOW_EXPIRED',
] as const;
export type DecisionReason = (typeof DECISION_REASONS)[number];
export const DECISION_ERROR_REASONS = DECISION_REASONS.filter(
  (v) =>
    !(DECISION_WAIT_REASONS as readonly string[]).includes(v) &&
    !(NO_TRADE_REASONS as readonly string[]).includes(v) &&
    ![
      'WINDOW_EXPIRED',
      'DECISION_WINDOW_EXPIRED',
      'REGISTERED_VALIDITY_EXPIRED',
      'RESUME_EPOCH_INACTIVE',
      'SIGNAL_BEFORE_RESUME_BOUNDARY',
      'NEXT_COVERAGE_MISSING',
      'DECISION_REASON_UNRECOGNIZED',
    ].includes(v),
);
export const DECISION_ACTIVE = ['waiting', 'waiting_input', 'blocked'] as const;
export const DECISION_TERMINAL = ['submitted', 'no_trade', 'missed', 'superseded'] as const;
export type DecisionAssessment =
  | 'waiting'
  | 'continuing'
  | 'fault'
  | 'terminal_verified'
  | 'terminal_unverified'
  | 'source_unverified';
export type DecisionNoticeCode =
  | 'DECISION_WAITING_INPUT'
  | 'DECISION_CHECK_BLOCKED'
  | 'DECISION_WINDOW_OVERDUE'
  | 'DECISION_WINDOW_MISSED'
  | 'DECISION_NEXT_COVERAGE_MISSING';
export type DecisionIdentity = {
  account_id: string;
  release_id: string;
  instrument_id: string;
  currency: string;
  data_mode: 'fixture' | 'real';
  binding_fingerprint: string;
  window_fingerprint: string;
  resume_fingerprint: string;
  resume_revision: number;
  resume_processed_at: string;
  created_at: string;
  decision_close: string;
  window_start: string;
  window_end: string;
  opens_at: string;
  execution_closes_at: string;
};
export type DecisionPrefix = { revision: number; state_fingerprint: string };
export type DecisionVerifiedPrefix = DecisionPrefix & { prefix_fingerprint: string };
export type DecisionNoTrade = {
  reference_fingerprint: string;
  sequence: number;
  account_revision: number;
  consumed_at: string;
};
export type DecisionWindow = {
  status:
    | 'waiting'
    | 'waiting_input'
    | 'blocked'
    | 'submitted'
    | 'no_trade'
    | 'missed'
    | 'superseded'
    | 'unknown';
  reason_code: DecisionReason | null;
  successor_reason_code: 'NEXT_COVERAGE_MISSING' | null;
  last_checked_at: string | null;
  next_check_at: string | null;
  order_fingerprint: string | null;
};
export type DecisionProjection = {
  contract: 'platform-decision-projection/v1';
  id: number;
  source_relation: 'decision_windows';
  subject_reference: string;
  captured_at: string;
  operation: 'insert' | 'update';
  identity: DecisionIdentity;
  prefix: DecisionPrefix;
  no_trade: DecisionNoTrade | null;
  before: DecisionWindow | null;
  after: DecisionWindow;
};
export type DecisionFault = {
  origin: 'source' | 'sample';
  source_event_id: number | null;
  platform_event_id: string | null;
  reason_code: DecisionReason | 'DECISION_CHECK_BLOCKED';
  occurred_at: string;
};
export type DecisionMissed = {
  origin: 'source' | 'sample';
  source_event_id: number | null;
  platform_event_id: string | null;
  reason_code: DecisionReason | 'DECISION_WINDOW_MISSED' | null;
  occurred_at: string;
};
export type DecisionLegacyNotice = {
  platform_event_id: string;
  reason_code: DecisionNoticeCode;
  source_status: 'waiting' | 'waiting_input' | 'blocked' | 'missed' | 'submitted' | 'no_trade';
  occurred_at: string;
  source_checked_at: string | null;
  record_fingerprint: string;
};
export type DecisionFinancialReference = {
  kind: 'submit_fact' | 'no_trade_receipt';
  reference_fingerprint: string;
  original_revision: number;
  original_processed_at: string;
  receipt_sequence: number | null;
  order_fingerprint: string | null;
};
export type DecisionResult = {
  status: 'verified' | 'unverified';
  reason:
    | 'VERIFIED'
    | 'MISSING_REFERENCE'
    | 'IDENTITY_MISMATCH'
    | 'HASH_MISMATCH'
    | 'SOURCE_UNRECOGNIZED'
    | 'PREFIX_UNAVAILABLE'
    | 'INPUT_UNVERIFIED'
    | 'RUNTIME_UNAVAILABLE'
    | 'CHECK_NOT_AFTER_REFERENCE';
  source_event_id: number | null;
  outcome: 'submitted' | 'no_trade' | 'missed' | 'superseded' | null;
  source_checked_at: string | null;
  verification:
    | 'submit_fact_and_command'
    | 'no_trade_receipt_and_command'
    | 'captured_terminal_and_binding'
    | null;
  prefix: DecisionVerifiedPrefix | null;
  reference: DecisionFinancialReference | null;
};
export type DecisionTransitionEvidence = {
  source_projection: DecisionProjection;
  capture_started_at: string;
  source_fingerprint: string;
  basis_event_id: string | null;
  assessment: DecisionAssessment;
  fault: DecisionFault | null;
  missed: DecisionMissed | null;
  legacy_notice: DecisionLegacyNotice | null;
  historical: boolean;
  result: DecisionResult | null;
};
export type DecisionTransitionSnapshot = {
  contract: 'platform-decision-transition/v1';
  decision_transition: DecisionTransitionEvidence;
  task?: never;
  scan?: never;
  monitor?: never;
  valuation?: never;
  corporate?: never;
  comparison?: never;
  task_transition?: never;
  confirmation_transition?: never;
  valuation_transition?: never;
  corporate_transition?: never;
  comparison_transition?: never;
};
