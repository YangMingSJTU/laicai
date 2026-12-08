import { apiFetch } from './api-fetch';
import type { AlertScope } from './alerts-api';
import { IncidentApiError, parseIncidentRow, type IncidentRow } from './incident-api';
import {
  sameCapturedTaskIdentity,
  sameTaskSourceClock,
  taskTransitionState,
} from './task-transition-api';
import {
  confirmationTransitionState,
  sameConfirmationClock,
  sameConfirmationIdentity,
} from './confirmation-transition-api';
import {
  sameValuationClock,
  sameValuationIdentity,
  sameValuationJob,
  valuationTransitionState,
} from './valuation-transition-api';

export type TimelineEntry = {
  sequence: number;
  event_type: 'observed' | 'not_reported' | 'acknowledged';
  previous_event_id: string | null;
  record: IncidentRow;
};
export type TimelinePage = {
  scope: AlertScope;
  incident_id: string;
  head_event_id: string;
  checked_at: string;
  watermark: number;
  total_events: number;
  items: TimelineEntry[];
  next_cursor: string | null;
};
export type TimelineContinuation = {
  cursor: string;
  first: TimelinePage;
  previous: TimelineEntry;
  seenEventIds: string[];
  // Complete retained loaded prefix, not merely the last page or a caller-supplied proof.
  loadedEntries?: readonly TimelineEntry[];
};
import {
  corporateTransitionState,
  sameCorporateJob,
  sameCorporateIdentity,
  sameCorporateClock,
  corporateProofProgress,
} from './corporate-transition-api';

import {
  comparisonTransitionState,
  comparisonSourceProgress,
  comparisonProofProgress,
  sameComparisonReport,
  sameComparisonIdentity,
  sameComparisonJob,
  sameComparisonClock,
  type ComparisonResult,
} from './comparison-transition-api';
import {
  decisionTransitionState,
  decisionSourceProgress,
  decisionProofProgress,
  sameDecisionIdentity,
  sameDecisionWindow,
  sameDecisionClock,
} from './decision-transition-api';
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: string[]) =>
  Object.keys(v).length === keys.length && keys.every((key) => Object.hasOwn(v, key));
const positive = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const cursor = (v: unknown): v is string => {
  if (typeof v !== 'string' || !/^[A-Za-z0-9_-]{1,2048}$/.test(v)) return false;
  const tail = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'.indexOf(
    v.at(-1)!,
  );
  return (
    v.length % 4 !== 1 &&
    (v.length % 4 !== 2 || tail % 16 === 0) &&
    (v.length % 4 !== 3 || tail % 4 === 0)
  );
};
const utc = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(v) &&
  !v.startsWith('0000') &&
  Number.isFinite(Date.parse(v)) &&
  new Date(`${v.slice(0, 19)}Z`).toISOString().slice(0, 19) === v.slice(0, 19);
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
function canonical(value: unknown): string {
  if (object(value))
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`)
      .join(',')}}`;
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  return JSON.stringify(value);
}
const same = (a: unknown, b: unknown) => canonical(a) === canonical(b);
const invalid = () => new IncidentApiError('INVALID_RESPONSE', 502);
function observedState(row: IncidentRow) {
  if (row.snapshot.decision_transition)
    return decisionTransitionState(row.snapshot.decision_transition);
  if (row.snapshot.comparison_transition)
    return comparisonTransitionState(row.snapshot.comparison_transition);
  if (row.snapshot.corporate_transition)
    return corporateTransitionState(row.snapshot.corporate_transition);
  if (row.snapshot.valuation_transition)
    return valuationTransitionState(row.snapshot.valuation_transition);
  if (row.snapshot.confirmation_transition)
    return confirmationTransitionState(row.snapshot.confirmation_transition);
  if (row.snapshot.task_transition)
    return taskTransitionState(row.snapshot.task_transition.assessment);
  const check = row.snapshot.valuation ?? row.snapshot.corporate ?? row.snapshot.comparison;
  if (check) return check.verification === 'verified' ? 'recovered' : 'unverified';
  if (row.snapshot.task)
    return (
      { active: 'open', waiting: 'waiting', recovered: 'recovered', closed: 'closed' } as const
    )[row.snapshot.task.state];
  const item = row.snapshot.scan?.item;
  if (!item) return 'unverified';
  return ['late', 'missing', 'invalid', 'failed'].includes(item.state) ||
    item.outcome === 'dispatch_errors'
    ? 'open'
    : item.state === 'fresh' && item.outcome === 'returned'
      ? 'recovered'
      : ['pending', 'running'].includes(item.state)
        ? 'waiting'
        : 'unverified';
}
function linked(newer: TimelineEntry, older: TimelineEntry) {
  const a = newer.record,
    b = older.record;
  if (
    a.version !== b.version + 1 ||
    newer.sequence <= older.sequence ||
    newer.previous_event_id !== b.event_id ||
    micros(a.detected_at) < micros(b.detected_at) ||
    micros(a.recorded_at) < micros(b.recorded_at)
  )
    return false;
  if (newer.event_type === 'acknowledged')
    return (
      older.event_type !== 'acknowledged' &&
      a.state === b.state &&
      a.detected_at === b.detected_at &&
      a.source_occurred_at === b.source_occurred_at &&
      same(a.snapshot, b.snapshot) &&
      a.history_terminal === b.history_terminal
    );
  if (newer.event_type === 'not_reported')
    return (
      !a.snapshot.task_transition &&
      !b.snapshot.task_transition &&
      !a.snapshot.confirmation_transition &&
      !b.snapshot.confirmation_transition &&
      !a.snapshot.decision_transition &&
      !b.snapshot.decision_transition &&
      !a.snapshot.comparison_transition &&
      !b.snapshot.comparison_transition &&
      !a.snapshot.corporate_transition &&
      !b.snapshot.corporate_transition &&
      !a.snapshot.valuation_transition &&
      !b.snapshot.valuation_transition &&
      a.source_occurred_at === b.source_occurred_at &&
      same(a.snapshot, b.snapshot)
    );
  const decisionTransition = a.snapshot.decision_transition;
  if (decisionTransition) {
    const source = decisionTransition.source_projection,
      fault = decisionTransition.fault,
      missed = decisionTransition.missed,
      prior = b.snapshot.decision_transition,
      task = b.snapshot.task,
      w = task?.decision_window;
    if (
      decisionTransition.basis_event_id !== b.event_id ||
      (b.history_terminal && !a.history_terminal)
    )
      return false;
    if (prior) {
      const old = prior.source_projection;
      return (
        source.id > old.id &&
        source.operation === 'update' &&
        source.before !== null &&
        sameDecisionWindow(source.before, old.after) &&
        sameDecisionIdentity(source.identity, old.identity) &&
        source.subject_reference === old.subject_reference &&
        micros(source.captured_at) >= micros(old.captured_at) &&
        decisionSourceProgress(source, old) &&
        sameDecisionClock(decisionTransition.capture_started_at, prior.capture_started_at) &&
        (prior.missed === null || same(missed, prior.missed)) &&
        (prior.missed !== null ||
          missed === null ||
          (missed.origin === 'source' && missed.source_event_id === source.id)) &&
        (!decisionTransition.historical ||
          prior.historical ||
          missed !== null ||
          source.after.successor_reason_code !== null) &&
        (prior.fault === null ||
          fault === null ||
          micros(fault.occurred_at) >= micros(prior.fault.occurred_at)) &&
        (decisionTransition.assessment === 'fault' || same(fault, prior.fault)) &&
        (prior.legacy_notice === null ||
          same(decisionTransition.legacy_notice, prior.legacy_notice))
      );
    }
    if (
      !task ||
      task.kind !== 'decision_window' ||
      !w ||
      task.id !== source.subject_reference ||
      task.object_id !== source.identity.account_id ||
      task.instrument_id !== source.identity.instrument_id ||
      w.account_id !== source.identity.account_id ||
      w.release_id !== source.identity.release_id ||
      !['decision_close', 'window_start', 'window_end', 'opens_at', 'execution_closes_at'].every(
        (key) =>
          sameDecisionClock(w[key as 'decision_close'], source.identity[key as 'decision_close']),
      )
    )
      return false;
    const notice = decisionTransition.legacy_notice;
    if (
      !notice ||
      notice.platform_event_id !== b.event_id ||
      notice.reason_code !== task.reason_code ||
      notice.source_status !== task.source_status ||
      ((w.successor_missing || task.source_status === 'missed') &&
        !decisionTransition.historical) ||
      (decisionTransition.historical &&
        !w.successor_missing &&
        task.source_status !== 'missed' &&
        missed === null &&
        source.after.successor_reason_code === null) ||
      !sameDecisionClock(notice.occurred_at, task.occurred_at) ||
      (notice.source_checked_at === null || w.last_checked_at === null
        ? notice.source_checked_at !== w.last_checked_at
        : !sameDecisionClock(notice.source_checked_at, w.last_checked_at))
    )
      return false;
    // Legacy digest/epoch are BE-verified opaque commitments. Do not invent a
    // browser hash from private context, nor weaken the public clock/ID binding.
    const expectedFault =
      task.reason_code === 'DECISION_CHECK_BLOCKED'
        ? {
            origin: 'sample',
            source_event_id: null,
            platform_event_id: b.event_id,
            reason_code: 'DECISION_CHECK_BLOCKED',
            occurred_at: task.occurred_at,
          }
        : null;
    const expectedMissed =
      task.reason_code === 'DECISION_WINDOW_MISSED'
        ? {
            origin: 'sample',
            source_event_id: null,
            platform_event_id: b.event_id,
            reason_code: 'DECISION_WINDOW_MISSED',
            occurred_at: task.occurred_at,
          }
        : null;
    if (
      !same(fault, expectedFault) &&
      (fault === null ||
        fault.origin !== 'source' ||
        fault.source_event_id !== source.id ||
        (expectedFault !== null && micros(fault.occurred_at) < micros(expectedFault.occurred_at)))
    )
      return false;
    if (
      !same(missed, expectedMissed) &&
      (expectedMissed !== null ||
        missed === null ||
        missed.origin !== 'source' ||
        missed.source_event_id !== source.id)
    )
      return false;
    return true;
  }
  if (b.snapshot.decision_transition) return false;
  const comparisonTransition = a.snapshot.comparison_transition;
  if (comparisonTransition) {
    const source = comparisonTransition.source_projection,
      fault = comparisonTransition.fault,
      prior = b.snapshot.comparison_transition,
      legacy = b.snapshot.comparison,
      task = b.snapshot.task,
      subject = task?.comparison_job;
    if (
      comparisonTransition.basis_event_id !== b.event_id ||
      (b.history_terminal && !a.history_terminal)
    )
      return false;
    const currentFault = fault?.origin === 'source' && fault.source_event_id === source.id;
    if (prior) {
      const old = prior.source_projection;
      return (
        source.id > old.id &&
        source.operation === 'update' &&
        source.before !== null &&
        sameComparisonJob(source.before, old.after) &&
        sameComparisonIdentity(source.identity, old.identity) &&
        source.subject_reference === old.subject_reference &&
        micros(source.captured_at) >= micros(old.captured_at) &&
        comparisonSourceProgress(source, old) &&
        sameComparisonClock(comparisonTransition.capture_started_at, prior.capture_started_at) &&
        same(comparisonTransition.legacy_check, prior.legacy_check) &&
        (prior.fault === null ||
          (fault !== null && micros(fault.occurred_at) >= micros(prior.fault.occurred_at))) &&
        (same(fault, prior.fault) || currentFault)
      );
    }
    if (legacy) {
      const expected = {
        platform_event_id: b.event_id,
        verification: legacy.verification,
        reason_code: legacy.reason_code,
        reference_kind: legacy.reference_kind,
        reference_at: legacy.reference_at,
        record_fingerprint: legacy.record_fingerprint,
        source_checked_at: legacy.source_checked_at,
        next_check_at: legacy.next_check_at,
        checked_strategy_revision: legacy.checked_strategy_revision,
        checked_benchmark_revision: legacy.checked_benchmark_revision,
        checked_strategy_valuation_sequence: legacy.checked_strategy_valuation_sequence,
        checked_benchmark_valuation_sequence: legacy.checked_benchmark_valuation_sequence,
        report_id: legacy.report?.report_id ?? null,
      };
      return (
        legacy.object_id === source.identity.account_id &&
        legacy.currency === source.identity.currency &&
        same(comparisonTransition.legacy_check, expected) &&
        (fault === null ||
          (currentFault &&
            micros(fault.occurred_at) >= micros(legacy.source_checked_at ?? legacy.reference_at)))
      );
    }
    if (
      !task ||
      task.kind !== 'account_comparison' ||
      !subject ||
      task.object_id !== source.identity.account_id ||
      task.instrument_id !== source.identity.instrument_id ||
      subject.account_id !== source.identity.account_id ||
      subject.currency !== source.identity.currency ||
      comparisonTransition.legacy_check !== null
    )
      return false;
    const informationOnly =
      task.reason_code === 'COMPARISON_WAITING_INPUT' && task.severity === 'info';
    if (
      !informationOnly &&
      (task.reason_code !== 'COMPARISON_CHECK_BLOCKED' || task.severity !== 'error')
    )
      return false;
    const expected = informationOnly
      ? null
      : {
          origin: 'sample',
          source_event_id: null,
          platform_event_id: b.event_id,
          status: 'sampled_notice',
          reason_code: 'COMPARISON_CHECK_BLOCKED',
          occurred_at: task.occurred_at,
          strategy_revision: subject.strategy.current_revision,
          benchmark_revision: subject.benchmark.current_revision,
          strategy_valuation_sequence: subject.strategy.current_valuation_sequence,
          benchmark_valuation_sequence: subject.benchmark.current_valuation_sequence,
        };
    return currentFault
      ? informationOnly || micros(fault!.occurred_at) >= micros(task.occurred_at)
      : same(fault, expected);
  }
  if (b.snapshot.comparison_transition) return false;
  const corporateTransition = a.snapshot.corporate_transition;
  if (corporateTransition) {
    const source = corporateTransition.source_projection,
      fault = corporateTransition.fault,
      prior = b.snapshot.corporate_transition,
      legacy = b.snapshot.corporate,
      task = b.snapshot.task,
      subject = task?.account_job;
    if (
      corporateTransition.basis_event_id !== b.event_id ||
      (b.history_terminal && !a.history_terminal)
    )
      return false;
    const currentFault = fault?.origin === 'source' && fault.source_event_id === source.id;
    if (prior) {
      const old = prior.source_projection;
      return (
        source.id > old.id &&
        source.operation === 'update' &&
        source.before !== null &&
        sameCorporateJob(source.before, old.after) &&
        sameCorporateIdentity(source.identity, old.identity) &&
        source.subject_reference === old.subject_reference &&
        micros(source.captured_at) >= micros(old.captured_at) &&
        source.head_revision >= old.head_revision &&
        (source.head_revision !== old.head_revision ||
          source.head_fingerprint === old.head_fingerprint) &&
        sameCorporateClock(corporateTransition.capture_started_at, prior.capture_started_at) &&
        same(corporateTransition.legacy_check, prior.legacy_check) &&
        corporateProofProgress(corporateTransition, prior) &&
        (prior.fault === null ||
          (fault !== null && micros(fault.occurred_at) >= micros(prior.fault.occurred_at))) &&
        (same(fault, prior.fault) || currentFault)
      );
    }
    if (legacy) {
      const expected = {
        platform_event_id: b.event_id,
        verification: legacy.verification,
        reason_code: legacy.reason_code,
        reference_kind: legacy.reference_kind,
        reference_at: legacy.reference_at,
        record_fingerprint: legacy.record_fingerprint,
        source_checked_at: legacy.source_checked_at,
        next_check_at: legacy.next_check_at,
        checked_revision: legacy.checked_revision,
        receipt_id: legacy.receipt?.receipt_id ?? null,
      };
      return (
        legacy.object_id === source.identity.account_id &&
        legacy.account_role === source.identity.account_role &&
        legacy.currency === source.identity.currency &&
        same(corporateTransition.legacy_check, expected) &&
        (fault === null ||
          (currentFault &&
            micros(fault.occurred_at) >= micros(legacy.source_checked_at ?? legacy.reference_at)))
      );
    }
    if (
      !task ||
      task.kind !== 'corporate_action' ||
      !subject ||
      task.object_id !== source.identity.account_id ||
      task.instrument_id !== source.identity.instrument_id ||
      subject.account_id !== source.identity.account_id ||
      subject.account_role !== source.identity.account_role ||
      subject.currency !== source.identity.currency ||
      corporateTransition.legacy_check !== null
    )
      return false;
    const informationOnly =
      task.reason_code === 'ACCOUNT_JOB_WAITING_INPUT' && task.severity === 'info';
    if (
      !informationOnly &&
      (task.reason_code !== 'ACCOUNT_JOB_BLOCKED' || task.severity !== 'error')
    )
      return false;
    const expected = informationOnly
      ? null
      : {
          origin: 'sample',
          source_event_id: null,
          platform_event_id: b.event_id,
          status: 'sampled_notice',
          reason_code: 'ACCOUNT_JOB_BLOCKED',
          occurred_at: task.occurred_at,
          head_revision: subject.current_revision,
          checked_revision: subject.last_seen_revision,
        };
    return currentFault
      ? informationOnly || micros(fault!.occurred_at) >= micros(task.occurred_at)
      : same(fault, expected);
  }
  if (b.snapshot.corporate_transition) return false;
  const valuationTransition = a.snapshot.valuation_transition;
  if (valuationTransition) {
    const source = valuationTransition.source_projection,
      fault = valuationTransition.fault,
      prior = b.snapshot.valuation_transition,
      legacy = b.snapshot.valuation,
      task = b.snapshot.task,
      subject = task?.account_job;
    if (
      valuationTransition.basis_event_id !== b.event_id ||
      (b.history_terminal && !a.history_terminal)
    )
      return false;
    const currentFault = fault?.origin === 'source' && fault.source_event_id === source.id;
    if (prior) {
      const old = prior.source_projection;
      return (
        source.id > old.id &&
        source.operation === 'update' &&
        source.before !== null &&
        sameValuationJob(source.before, old.after) &&
        sameValuationIdentity(source.identity, old.identity) &&
        source.subject_reference === old.subject_reference &&
        micros(source.captured_at) >= micros(old.captured_at) &&
        source.head_revision >= old.head_revision &&
        (source.head_revision !== old.head_revision ||
          source.head_fingerprint === old.head_fingerprint) &&
        sameValuationClock(valuationTransition.capture_started_at, prior.capture_started_at) &&
        same(valuationTransition.legacy_check, prior.legacy_check) &&
        (prior.fault === null ||
          (fault !== null && micros(fault.occurred_at) >= micros(prior.fault.occurred_at))) &&
        (same(fault, prior.fault) || currentFault)
      );
    }
    if (legacy) {
      const expected = {
        platform_event_id: b.event_id,
        verification: legacy.verification,
        reason_code: legacy.reason_code,
        reference_kind: legacy.reference_kind,
        reference_at: legacy.reference_at,
        record_fingerprint: legacy.record_fingerprint,
        source_checked_at: legacy.source_checked_at,
        next_check_at: legacy.next_check_at,
        checked_revision: legacy.checked_revision,
        report_id: legacy.report?.report_id ?? null,
      };
      return (
        legacy.object_id === source.identity.account_id &&
        legacy.account_role === source.identity.account_role &&
        legacy.currency === source.identity.currency &&
        same(valuationTransition.legacy_check, expected) &&
        (fault === null ||
          (currentFault &&
            micros(fault.occurred_at) >= micros(legacy.source_checked_at ?? legacy.reference_at)))
      );
    }
    if (
      !task ||
      task.kind !== 'account_valuation' ||
      !subject ||
      task.object_id !== source.identity.account_id ||
      task.instrument_id !== source.identity.instrument_id ||
      subject.account_id !== source.identity.account_id ||
      subject.account_role !== source.identity.account_role ||
      subject.currency !== source.identity.currency ||
      valuationTransition.legacy_check !== null
    )
      return false;
    const informationOnly =
      task.reason_code === 'ACCOUNT_JOB_WAITING_INPUT' && task.severity === 'info';
    if (
      !informationOnly &&
      (task.reason_code !== 'ACCOUNT_JOB_BLOCKED' || task.severity !== 'error')
    )
      return false;
    const expected = informationOnly
      ? null
      : {
          origin: 'sample',
          source_event_id: null,
          platform_event_id: b.event_id,
          status: 'sampled_notice',
          reason_code: 'ACCOUNT_JOB_BLOCKED',
          occurred_at: task.occurred_at,
          head_revision: subject.current_revision,
          checked_revision: subject.last_seen_revision,
        };
    return currentFault
      ? informationOnly || micros(fault!.occurred_at) >= micros(task.occurred_at)
      : same(fault, expected);
  }
  if (b.snapshot.valuation_transition) return false;
  const confirmation = a.snapshot.confirmation_transition;
  if (confirmation) {
    const previous = b.snapshot.confirmation_transition,
      source = confirmation.source_projection,
      sampled = b.snapshot.task,
      visible = sampled?.confirmation,
      fault = confirmation.fault,
      currentFault = fault?.origin === 'source' && fault.source_event_id === source.id,
      informationOnly =
        sampled?.reason_code === 'CONFIRMATION_WAITING_EVIDENCE' && sampled.severity === 'info';
    return (
      confirmation.basis_event_id === b.event_id &&
      (!b.history_terminal || a.history_terminal) &&
      (previous
        ? source.id > previous.source_projection.id &&
          source.run_id === previous.source_projection.run_id &&
          sameConfirmationIdentity(source.identity, previous.source_projection.identity) &&
          sameConfirmationClock(confirmation.capture_started_at, previous.capture_started_at) &&
          (previous.fault === null || confirmation.fault !== null) &&
          (previous.fault === null ||
            (fault !== null && micros(fault.occurred_at) >= micros(previous.fault.occurred_at))) &&
          (same(confirmation.fault, previous.fault) ||
            (confirmation.fault?.origin === 'source' &&
              confirmation.fault.source_event_id === source.id))
        : sampled?.kind === 'order_confirmation' &&
          sampled.object_id === source.run_id &&
          sampled.instrument_id === source.identity.instrument_id &&
          !!visible &&
          visible.account_id === source.identity.account_id &&
          visible.account_role === source.identity.account_role &&
          visible.order_id === source.identity.order_id &&
          sameConfirmationClock(visible.due_at, source.identity.due_at) &&
          (currentFault
            ? informationOnly || micros(fault!.occurred_at) >= micros(sampled.occurred_at)
            : informationOnly
              ? fault === null
              : fault?.origin === 'sample' &&
                fault.platform_event_id === b.event_id &&
                fault.status === 'sampled_notice' &&
                fault.reason_code === sampled.reason_code &&
                fault.attempt === sampled.attempt &&
                sameConfirmationClock(fault.occurred_at, sampled.occurred_at)))
    );
  }
  if (b.snapshot.confirmation_transition) return false;
  const transition = a.snapshot.task_transition;
  if (transition) {
    const previous = b.snapshot.task_transition;
    return (
      transition.basis_event_id === b.event_id &&
      (!b.history_terminal || a.history_terminal) &&
      (previous
        ? transition.source.id > previous.source.id &&
          transition.source.run_id === previous.source.run_id &&
          (same(transition.fault, previous.fault) ||
            transition.fault.source_event_id === transition.source.id) &&
          sameCapturedTaskIdentity(transition.source, previous.source) &&
          sameTaskSourceClock(transition.capture_started_at, previous.capture_started_at)
        : b.snapshot.task?.object_id === transition.source.run_id)
    );
  }
  // Ownership has handed this task stream to source delivery; a sampled head
  // must not overwrite it or manufacture a missing-source recovery.
  if (b.snapshot.task_transition) return false;
  const valuation = a.snapshot.valuation;
  if (valuation) {
    const previous = b.snapshot.valuation,
      task = b.snapshot.task,
      subject = previous ?? task?.account_job;
    if (
      valuation.basis_event_id !== b.event_id ||
      !subject ||
      (!previous && task?.kind !== 'account_valuation') ||
      valuation.object_id !== (previous?.object_id ?? task?.object_id) ||
      valuation.account_role !== subject.account_role ||
      valuation.currency !== subject.currency
    )
      return false;
    if (valuation.verification === 'verified') {
      const referenceKind =
          !previous || previous.verification === 'verified'
            ? 'source_check'
            : previous.reference_kind,
        referenceAt = previous
          ? previous.verification === 'verified'
            ? previous.source_checked_at
            : previous.reference_at
          : task!.occurred_at,
        minimumRevision = previous?.checked_revision ?? task?.account_job?.current_revision;
      return (
        b.state !== 'recovered' &&
        valuation.reference_kind === referenceKind &&
        referenceAt !== null &&
        micros(valuation.reference_at) === micros(referenceAt) &&
        (minimumRevision === undefined ||
          minimumRevision === null ||
          valuation.checked_revision! >= minimumRevision) &&
        (!previous || valuation.record_fingerprint !== previous.record_fingerprint)
      );
    }
    if (
      previous?.verification === 'unverified' &&
      valuation.record_fingerprint === previous.record_fingerprint
    )
      return false;
  }
  const check = a.snapshot.corporate ?? a.snapshot.comparison;
  if (check) {
    const corporate = a.snapshot.corporate,
      previous = corporate ? b.snapshot.corporate : b.snapshot.comparison,
      task = b.snapshot.task,
      subject = previous ?? (corporate ? task?.account_job : task?.comparison_job);
    if (
      check.basis_event_id !== b.event_id ||
      !subject ||
      (!previous && task?.kind !== (corporate ? 'corporate_action' : 'account_comparison')) ||
      check.object_id !== (previous?.object_id ?? task?.object_id) ||
      check.currency !== subject.currency ||
      (corporate &&
        corporate.account_role !==
          (b.snapshot.corporate?.account_role ?? task?.account_job?.account_role))
    )
      return false;
    if (check.verification === 'verified') {
      const referenceKind =
          !previous || previous.verification === 'verified'
            ? 'source_check'
            : previous.reference_kind,
        referenceAt = previous
          ? previous.verification === 'verified'
            ? previous.source_checked_at
            : previous.reference_at
          : task!.occurred_at;
      if (
        b.state === 'recovered' ||
        check.reference_kind !== referenceKind ||
        referenceAt === null ||
        micros(check.reference_at) !== micros(referenceAt) ||
        (previous && check.record_fingerprint === previous.record_fingerprint)
      )
        return false;
      if (corporate) {
        const minimum =
          b.snapshot.corporate?.checked_revision ?? task?.account_job?.current_revision;
        return minimum === undefined || minimum === null || corporate.checked_revision! >= minimum;
      }
      const comparison = a.snapshot.comparison!;
      return (['strategy', 'benchmark'] as const).every((side) => {
        const minimumRevision =
            b.snapshot.comparison?.[`checked_${side}_revision`] ??
            task?.comparison_job?.[side].current_revision,
          minimumWatermark =
            b.snapshot.comparison?.[`checked_${side}_valuation_sequence`] ??
            task?.comparison_job?.[side].current_valuation_sequence;
        return (
          (minimumRevision === undefined ||
            minimumRevision === null ||
            comparison[`checked_${side}_revision`]! >= minimumRevision) &&
          (minimumWatermark === undefined ||
            minimumWatermark === null ||
            comparison[`checked_${side}_valuation_sequence`]! >= minimumWatermark)
        );
      });
    }
    if (
      previous?.verification === 'unverified' &&
      check.record_fingerprint === previous.record_fingerprint
    )
      return false;
  }
  return true;
}
function validateEntries(
  entries: readonly unknown[],
  scope: AlertScope,
  outer: IncidentRow,
  watermark: number,
  checkedAt: string,
  offset: number,
) {
  for (const [index, entry] of entries.entries()) {
    if (
      !object(entry) ||
      !exact(entry, ['sequence', 'event_type', 'previous_event_id', 'record']) ||
      !positive(entry.sequence) ||
      entry.sequence > watermark ||
      !['observed', 'not_reported', 'acknowledged'].includes(String(entry.event_type)) ||
      !(entry.previous_event_id === null || hash(entry.previous_event_id))
    )
      throw invalid();
    const row = parseIncidentRow(entry.record, scope, checkedAt);
    const check = row.snapshot.valuation ?? row.snapshot.corporate ?? row.snapshot.comparison;
    if (
      row.incident_id !== outer.incident_id ||
      !same(row.binding, outer.binding) ||
      row.first_detected_at !== outer.first_detected_at ||
      row.version !== outer.version - offset - index ||
      entry.sequence < row.version ||
      entry.previous_event_id === row.event_id ||
      (entry.previous_event_id === null) !== (row.version === 1) ||
      (row.version === 1 &&
        (entry.event_type !== 'observed' || row.detected_at !== row.first_detected_at)) ||
      (entry.event_type === 'acknowledged') !== (row.acknowledgement !== null) ||
      (row.acknowledgement !== null &&
        row.acknowledgement.acknowledged_event_id !== entry.previous_event_id) ||
      (entry.event_type === 'not_reported' && row.state !== 'unverified') ||
      (entry.event_type === 'not_reported' && !!row.snapshot.task_transition) ||
      (entry.event_type === 'not_reported' && !!row.snapshot.confirmation_transition) ||
      (entry.event_type === 'not_reported' && !!row.snapshot.decision_transition) ||
      (entry.event_type === 'not_reported' && !!row.snapshot.comparison_transition) ||
      (entry.event_type === 'not_reported' && !!row.snapshot.corporate_transition) ||
      (entry.event_type === 'not_reported' && !!row.snapshot.valuation_transition) ||
      (entry.event_type === 'observed' && row.state !== observedState(row)) ||
      (entry.event_type === 'observed' &&
        check?.verification === 'unverified' &&
        micros(check.reference_at) !== micros(row.detected_at))
    )
      throw invalid();
  }
}
function validateCorporateProofChain(entries: readonly TimelineEntry[]) {
  let newer: NonNullable<IncidentRow['snapshot']['corporate_transition']> | null = null;
  for (const entry of entries) {
    const evidence = entry.record.snapshot.corporate_transition;
    if (evidence?.result?.status !== 'verified') continue;
    if (newer && !corporateProofProgress(newer, evidence)) throw invalid();
    newer = evidence;
  }
}
function validateComparisonProofChain(entries: readonly TimelineEntry[]) {
  let newer: NonNullable<IncidentRow['snapshot']['comparison_transition']> | null = null;
  const reports = new Map<string, ComparisonResult>();
  for (const entry of entries) {
    const e = entry.record.snapshot.comparison_transition;
    if (e?.result?.status !== 'verified') continue;
    if (newer && !comparisonProofProgress(newer, e)) throw invalid();
    const r = e.result,
      existing = reports.get(r.report!.report_id);
    if (existing && !sameComparisonReport(existing, r)) throw invalid();
    reports.set(r.report!.report_id, r);
    newer = e;
  }
}
function validateDecisionProofChain(entries: readonly TimelineEntry[]) {
  let newer: NonNullable<IncidentRow['snapshot']['decision_transition']> | null = null;
  for (const entry of entries) {
    const e = entry.record.snapshot.decision_transition;
    if (e?.result?.status !== 'verified') continue;
    if (newer && !decisionProofProgress(newer, e)) throw invalid();
    newer = e;
  }
}
export function parseTimelinePage(
  value: unknown,
  scope: AlertScope,
  outer: IncidentRow,
  watermark: number,
  continuation?: TimelineContinuation,
): TimelinePage {
  if (
    !['real', 'fixture'].includes(scope) ||
    !positive(watermark) ||
    !object(value) ||
    !exact(value, [
      'scope',
      'incident_id',
      'head_event_id',
      'checked_at',
      'watermark',
      'total_events',
      'items',
      'next_cursor',
    ]) ||
    value.scope !== scope ||
    value.incident_id !== outer.incident_id ||
    value.head_event_id !== outer.event_id ||
    !utc(value.checked_at) ||
    value.watermark !== watermark ||
    !positive(value.total_events) ||
    value.total_events !== outer.version ||
    value.total_events > watermark ||
    !Array.isArray(value.items) ||
    value.items.length < 1 ||
    value.items.length > 20 ||
    !(value.next_cursor === null || cursor(value.next_cursor))
  )
    throw invalid();
  parseIncidentRow(outer, scope, value.checked_at);
  const seen = continuation?.seenEventIds.length ?? 0;
  if (value.items.length !== Math.min(20, outer.version - seen)) throw invalid();
  validateEntries(value.items, scope, outer, watermark, value.checked_at, seen);
  const page = value as TimelinePage;
  if (
    (!continuation && !same(page.items[0].record, outer)) ||
    new Set(page.items.map((entry) => entry.record.event_id)).size !== page.items.length ||
    page.items.some((entry, index) => index > 0 && !linked(page.items[index - 1], entry)) ||
    (page.next_cursor === null) !== (page.items.at(-1)!.record.version === 1)
  )
    throw invalid();
  if (
    continuation &&
    (page.checked_at !== continuation.first.checked_at ||
      page.watermark !== continuation.first.watermark ||
      page.total_events !== continuation.first.total_events ||
      page.head_event_id !== continuation.first.head_event_id ||
      page.incident_id !== continuation.first.incident_id ||
      page.scope !== continuation.first.scope ||
      page.next_cursor === continuation.cursor ||
      continuation.seenEventIds.some((id) =>
        page.items.some((entry) => entry.record.event_id === id),
      ) ||
      !linked(continuation.previous, page.items[0]))
  )
    throw invalid();
  let loaded: readonly TimelineEntry[] = [];
  if (continuation) {
    // A missing optional prefix is only compatible with the first continuation.
    // Never silently discard proof anchors from an earlier loaded page.
    parseTimelinePage(continuation.first, scope, outer, watermark);
    loaded = continuation.loadedEntries ?? continuation.first.items;
    if (
      !Array.isArray(loaded) ||
      loaded.length !== seen ||
      !loaded.length ||
      seen >= outer.version ||
      new Set(continuation.seenEventIds).size !== seen
    )
      throw invalid();
    validateEntries(loaded, scope, outer, watermark, page.checked_at, 0);
    if (
      loaded.some((entry, index) => entry.record.event_id !== continuation.seenEventIds[index]) ||
      !same(loaded.slice(0, continuation.first.items.length), continuation.first.items) ||
      !same(loaded.at(-1), continuation.previous)
    )
      throw invalid();
    if (
      !same(loaded[0].record, outer) ||
      loaded.some((entry, index) => index > 0 && !linked(loaded[index - 1], entry))
    )
      throw invalid();
  }
  // Check every verified anchor in the loaded prefix, including across fault,
  // unknown, unverified-result and ACK records, before any new page is exposed.
  validateCorporateProofChain([...loaded, ...page.items]);
  validateComparisonProofChain([...loaded, ...page.items]);
  validateDecisionProofChain([...loaded, ...page.items]);
  return page;
}
export async function getIncidentTimeline(
  scope: AlertScope,
  outer: IncidentRow,
  watermark: number,
  signal?: AbortSignal,
  continuation?: TimelineContinuation,
): Promise<TimelinePage> {
  if (
    !['real', 'fixture'].includes(scope) ||
    !positive(watermark) ||
    !hash(outer.incident_id) ||
    !hash(outer.event_id) ||
    !positive(outer.version) ||
    outer.version > watermark ||
    ![scope, 'shared'].includes(outer.binding.source_scope) ||
    (continuation &&
      (!cursor(continuation.cursor) ||
        continuation.first.scope !== scope ||
        continuation.first.incident_id !== outer.incident_id ||
        continuation.first.head_event_id !== outer.event_id ||
        continuation.first.watermark !== watermark ||
        continuation.first.total_events !== outer.version ||
        !continuation.seenEventIds.length ||
        !continuation.seenEventIds.every(hash) ||
        new Set(continuation.seenEventIds).size !== continuation.seenEventIds.length ||
        continuation.seenEventIds.at(-1) !== continuation.previous.record.event_id))
  )
    throw new IncidentApiError('INVALID_QUERY', 422);
  const params = new URLSearchParams({
    scope,
    head_event_id: outer.event_id,
    watermark: String(watermark),
    limit: '20',
  });
  if (continuation) params.set('cursor', continuation.cursor);
  const response = await apiFetch(
    `/api/v1/system/incidents/${outer.incident_id}/events?${params}`,
    {
      method: 'GET',
      cache: 'no-store',
      signal,
      headers: { Accept: 'application/json' },
    },
  );
  if (!response.ok) throw new IncidentApiError('INCIDENT_TIMELINE_UNAVAILABLE', response.status);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw invalid();
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  return parseTimelinePage(body, scope, outer, watermark, continuation);
}
export function timelineError(error: unknown) {
  if (error instanceof IncidentApiError) {
    if ([400, 409].includes(error.status))
      return '历史读取上下文已失效，请先刷新上层异常记录，再展开此历史；未自动切换事件版本。';
    if (error.status === 403 || error.status === 404)
      return '当前服务不允许读取此记录的变化历史，旧主体与依据已隐藏。';
    if (error.code === 'INVALID_RESPONSE')
      return '变化历史响应未通过核验，旧主体与依据已隐藏；未显示不可信事件。';
  }
  return '暂时无法读取变化历史；未据此判定问题恢复或知悉成功。';
}
