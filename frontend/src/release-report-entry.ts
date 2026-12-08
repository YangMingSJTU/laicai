import { historyEntryKey } from './navigation-history';
import {
  parseStrategyTarget,
  type ReleaseReportTarget,
  type StrategyTarget,
} from './strategies/strategy-links';

export type ReleaseReportEntry = Readonly<{
  releaseId: string;
  scope: 'real' | 'fixture';
  instrumentId: string;
  report: ReleaseReportTarget | null;
}>;

export function releaseReportEntry(
  target: Extract<StrategyTarget, { kind: 'release' }>,
): ReleaseReportEntry {
  return {
    releaseId: target.releaseId,
    scope: target.scope,
    instrumentId: target.instrumentId,
    report: target.report ?? null,
  };
}

export function boundedReleaseReportScroll(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 10_000_000
    ? value
    : undefined;
}

/** Cold fragments stay native; an owned saved reading may retain its fragment. */
export function initialReleaseReportEntry(
  href: string,
  trustedTop?: number,
): ReleaseReportEntry | null {
  let url: URL;
  try {
    url = new URL(href);
  } catch {
    return null;
  }
  if (href.includes('#') && boundedReleaseReportScroll(trustedTop) === undefined) return null;
  const target = parseStrategyTarget(url.search);
  return target.kind === 'release' && target.report ? releaseReportEntry(target) : null;
}

export function sameReleaseReportEntry(
  intent: ReleaseReportEntry,
  href: string,
  trustedTop?: number,
): boolean {
  let url: URL;
  try {
    url = new URL(href);
  } catch {
    return false;
  }
  if (href.includes('#') && boundedReleaseReportScroll(trustedTop) === undefined) return false;
  const target = parseStrategyTarget(url.search);
  return (
    target.kind === 'release' &&
    target.releaseId === intent.releaseId &&
    target.scope === intent.scope &&
    target.instrumentId === intent.instrumentId &&
    (target.report?.runId ?? null) === (intent.report?.runId ?? null) &&
    (target.report?.reportId ?? null) === (intent.report?.reportId ?? null)
  );
}

export function releaseReportIdentityMatches(
  intent: ReleaseReportEntry,
  identity: { releaseId: string | null; scope: string | null; instrumentId: string | null },
): boolean {
  return (
    identity.releaseId === intent.releaseId &&
    identity.scope === intent.scope &&
    identity.instrumentId === intent.instrumentId
  );
}

/** Inherited coordinates in a newly opened document are not a saved reading. */
export function reloadedReleaseReportScroll(
  state: unknown,
  navigationType: string | undefined,
): number | undefined {
  if (navigationType !== 'reload' && navigationType !== 'back_forward') return undefined;
  const key = historyEntryKey(state);
  if (
    key === null ||
    typeof state !== 'object' ||
    state === null ||
    !('laicaiEntryScrollKey' in state) ||
    state.laicaiEntryScrollKey !== key ||
    !('laicaiEntryScroll' in state)
  )
    return undefined;
  return boundedReleaseReportScroll(state.laicaiEntryScroll);
}

export function releaseReportPosition(input: {
  savedTop?: number;
  elementTop: number;
  elementWidth: number;
  scrollY: number;
  headerBottom: number;
  scrollMargin: number;
  maximum: number;
}): number | null {
  if (
    ![
      input.elementTop,
      input.elementWidth,
      input.scrollY,
      input.headerBottom,
      input.scrollMargin,
      input.maximum,
    ].every(Number.isFinite) ||
    input.elementWidth <= 0 ||
    input.scrollY < 0 ||
    input.maximum < 0 ||
    (input.savedTop !== undefined &&
      (!Number.isFinite(input.savedTop) || input.savedTop < 0 || input.savedTop > 10_000_000))
  )
    return null;
  const requested =
    input.savedTop ??
    Math.max(
      0,
      input.elementTop + input.scrollY - Math.max(0, input.headerBottom, input.scrollMargin),
    );
  // Do not turn an unsettled short document into a successful restore at its
  // temporary bottom. The original bounded App intent decides when to stop.
  return requested <= input.maximum ? requested : null;
}
