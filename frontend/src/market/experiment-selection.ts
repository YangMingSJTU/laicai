import { useCallback, useEffect, useMemo, useSyncExternalStore } from 'react';
import { pushHistoryEntry } from '../navigation-history';
import type { AccountScope } from '../execution/accounts-api';
import type { ComparisonRange } from '../execution/comparison-api';
import { validStrategyInstrument } from '../strategies/strategy-links';

export const MARKET_EXPERIMENT_SELECTION_EVENT = 'laicai:market-experiment-selection';
export const MARKET_EXPERIMENT_STORAGE_KEY = 'laicai.market-experiments.v1';
const prefix = 'market_experiment_';
const keys = ['scope', 'instrument', 'account', 'release', 'archived', 'report', 'start', 'end'];
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const hash = /^[0-9a-f]{64}$/;

export type MarketExperimentSelection = {
  scope: AccountScope;
  instrumentId: string;
  accountId: string;
  releaseId: string;
  includeArchived: boolean;
  reportId?: string;
  range?: ComparisonRange;
};
export type MarketExperimentLocation =
  | { kind: 'none' | 'invalid' }
  | { kind: 'instrument'; scope: AccountScope; instrumentId: string }
  | { kind: 'selection'; selection: MarketExperimentSelection };

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function identity(scope: unknown, instrumentId: unknown): scope is AccountScope {
  return (
    (scope === 'real' || scope === 'fixture') &&
    typeof instrumentId === 'string' &&
    validStrategyInstrument(instrumentId) &&
    (scope === 'fixture') === instrumentId.startsWith('TEST:')
  );
}
function instant(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(Date.parse(value)).toISOString().slice(0, 19) === value.slice(0, 19)
  );
}
function micros(value: string) {
  return (
    BigInt(Date.parse(`${value.slice(0, 19)}Z`)) * 1000n +
    BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0'))
  );
}
function validSelection(value: unknown): value is MarketExperimentSelection {
  if (
    !object(value) ||
    Object.keys(value).some(
      (key) =>
        ![
          'scope',
          'instrumentId',
          'accountId',
          'releaseId',
          'includeArchived',
          'reportId',
          'range',
        ].includes(key),
    ) ||
    !identity(value.scope, value.instrumentId) ||
    typeof value.accountId !== 'string' ||
    !uuid.test(value.accountId) ||
    typeof value.releaseId !== 'string' ||
    !uuid.test(value.releaseId) ||
    typeof value.includeArchived !== 'boolean' ||
    (value.reportId !== undefined &&
      (typeof value.reportId !== 'string' || !hash.test(value.reportId)))
  )
    return false;
  if (value.range === undefined) return true;
  return (
    value.reportId !== undefined &&
    object(value.range) &&
    Object.keys(value.range).length === 2 &&
    instant(value.range.start_at) &&
    instant(value.range.end_at) &&
    micros(value.range.start_at) <= micros(value.range.end_at)
  );
}
export function parseMarketExperimentLocation(search: string): MarketExperimentLocation {
  const params = new URLSearchParams(search);
  const requested = [...params.keys()].filter((key) => key.startsWith(prefix));
  if (!requested.length) return { kind: 'none' };
  const invalid: MarketExperimentLocation = { kind: 'invalid' };
  if (
    requested.some((key) => !keys.includes(key.slice(prefix.length))) ||
    requested.some((key) => params.getAll(key).length !== 1)
  )
    return invalid;
  const scope = params.get(`${prefix}scope`);
  const instrumentId = params.get(`${prefix}instrument`);
  if (!identity(scope, instrumentId)) return invalid;
  if (requested.length === 2) return { kind: 'instrument', scope, instrumentId: instrumentId! };
  const accountId = params.get(`${prefix}account`);
  const releaseId = params.get(`${prefix}release`);
  const archived = params.get(`${prefix}archived`);
  if (archived !== 'true' && archived !== 'false') return invalid;
  const reportId = params.get(`${prefix}report`);
  const start = params.get(`${prefix}start`);
  const end = params.get(`${prefix}end`);
  if ((start === null) !== (end === null)) return invalid;
  const selection = {
    scope,
    instrumentId,
    accountId,
    releaseId,
    includeArchived: archived === 'true',
    ...(reportId === null ? {} : { reportId }),
    ...(start === null ? {} : { range: { start_at: start, end_at: end } }),
  };
  return validSelection(selection) ? { kind: 'selection', selection } : invalid;
}
function readSaved(): Record<string, MarketExperimentSelection> {
  try {
    const saved: unknown = JSON.parse(
      localStorage.getItem(MARKET_EXPERIMENT_STORAGE_KEY) ?? 'null',
    );
    if (!object(saved) || saved.version !== 1 || !object(saved.items)) return {};
    const result: Record<string, MarketExperimentSelection> = {};
    for (const [key, value] of Object.entries(saved.items).slice(-100)) {
      if (validSelection(value) && key === `${value.scope}:${value.instrumentId}`)
        result[key] = value;
    }
    return result;
  } catch {
    return {};
  }
}
function save(scope: AccountScope, instrumentId: string, value: MarketExperimentSelection | null) {
  const items = readSaved();
  const key = `${scope}:${instrumentId}`;
  if (value) items[key] = value;
  else delete items[key];
  try {
    localStorage.setItem(MARKET_EXPERIMENT_STORAGE_KEY, JSON.stringify({ version: 1, items }));
  } catch {
    // References still work in the URL when browser storage is unavailable.
  }
}
function writeLocation(
  target: { scope: AccountScope; instrumentId: string; selection?: MarketExperimentSelection },
  replace = false,
  clearFragment = false,
) {
  const url = new URL(window.location.href);
  if (clearFragment) url.hash = '';
  for (const key of [...url.searchParams.keys()])
    if (key.startsWith(prefix)) url.searchParams.delete(key);
  url.searchParams.set(`${prefix}scope`, target.scope);
  url.searchParams.set(`${prefix}instrument`, target.instrumentId);
  const value = target.selection;
  if (value) {
    url.searchParams.set(`${prefix}account`, value.accountId);
    url.searchParams.set(`${prefix}release`, value.releaseId);
    url.searchParams.set(`${prefix}archived`, String(value.includeArchived));
    if (value.reportId) url.searchParams.set(`${prefix}report`, value.reportId);
    if (value.range) {
      url.searchParams.set(`${prefix}start`, value.range.start_at);
      url.searchParams.set(`${prefix}end`, value.range.end_at);
    }
  }
  const previous = new URLSearchParams(window.location.search);
  const next = new URLSearchParams(url.search);
  previous.sort();
  next.sort();
  // Parameter order alone is not another user selection or history entry.
  if (next.toString() !== previous.toString() || url.hash !== window.location.hash) {
    if (replace) window.history.replaceState(window.history.state, '', url);
    else pushHistoryEntry(url);
  }
  window.dispatchEvent(new Event(MARKET_EXPERIMENT_SELECTION_EVENT));
}
export function activateMarketExperimentInstrument(
  scope: AccountScope,
  instrumentId: string,
  { clearFragment = false }: { clearFragment?: boolean } = {},
) {
  if (!identity(scope, instrumentId)) return;
  const selection = readSaved()[`${scope}:${instrumentId}`];
  writeLocation({ scope, instrumentId, ...(selection ? { selection } : {}) }, false, clearFragment);
}
export function clearMarketExperimentLocation({
  clearFragment = false,
}: { clearFragment?: boolean } = {}) {
  const url = new URL(window.location.href);
  if (clearFragment) url.hash = '';
  for (const key of [...url.searchParams.keys()])
    if (key.startsWith(prefix)) url.searchParams.delete(key);
  if (url.href === window.location.href) return;
  pushHistoryEntry(url);
  window.dispatchEvent(new Event(MARKET_EXPERIMENT_SELECTION_EVENT));
}
function subscribe(listener: () => void) {
  window.addEventListener('popstate', listener);
  window.addEventListener('storage', listener);
  window.addEventListener(MARKET_EXPERIMENT_SELECTION_EVENT, listener);
  return () => {
    window.removeEventListener('popstate', listener);
    window.removeEventListener('storage', listener);
    window.removeEventListener(MARKET_EXPERIMENT_SELECTION_EVENT, listener);
  };
}
function snapshot() {
  let saved = '';
  try {
    saved = localStorage.getItem(MARKET_EXPERIMENT_STORAGE_KEY) ?? '';
  } catch {
    // URL remains authoritative when storage is denied.
  }
  return JSON.stringify([window.location.search, saved]);
}
export function useMarketExperimentLocation() {
  const value = useSyncExternalStore(subscribe, snapshot);
  return useMemo(() => {
    const [search] = JSON.parse(value) as [string, string];
    return parseMarketExperimentLocation(search);
  }, [value]);
}
export function useMarketExperimentSelection(scope: AccountScope, instrumentId: string) {
  const location = useMarketExperimentLocation();
  const saved = readSaved()[`${scope}:${instrumentId}`] ?? null;
  const selection =
    location.kind === 'selection'
      ? location.selection.scope === scope && location.selection.instrumentId === instrumentId
        ? location.selection
        : null
      : location.kind === 'none'
        ? saved
        : null;
  const selectionKey = selection ? JSON.stringify(selection) : null;
  const page = new URLSearchParams(window.location.search).get('page');
  const isMarket = page === null || page === 'market';
  useEffect(() => {
    if (!identity(scope, instrumentId)) return;
    const selected = selectionKey
      ? (JSON.parse(selectionKey) as MarketExperimentSelection)
      : undefined;
    if (selected) save(scope, instrumentId, selected);
    // Canonicalize the initial unselected history entry too. Otherwise Back
    // could hydrate a future localStorage choice into the original empty URL.
    if (location.kind === 'none' && isMarket)
      writeLocation({ scope, instrumentId, ...(selected ? { selection: selected } : {}) }, true);
  }, [scope, instrumentId, selectionKey, location.kind, isMarket]);
  const setSelection = useCallback(
    (value: MarketExperimentSelection | null) => {
      if (
        value !== null &&
        (!validSelection(value) || value.scope !== scope || value.instrumentId !== instrumentId)
      )
        return;
      save(scope, instrumentId, value);
      writeLocation({ scope, instrumentId, ...(value ? { selection: value } : {}) });
    },
    [scope, instrumentId],
  );
  return { selection, selectionInvalid: location.kind === 'invalid', setSelection };
}
