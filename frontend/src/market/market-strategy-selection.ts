import { useCallback, useEffect, useMemo, useSyncExternalStore } from 'react';
import { pushHistoryEntry } from '../navigation-history';
import { validStrategyInstrument } from '../strategies/strategy-links';

export const MARKET_STRATEGY_SELECTION_EVENT = 'laicai:market-strategy-selection';
export const MARKET_STRATEGY_STORAGE_KEY = 'laicai.market-strategy-choice.v1';
const prefix = 'market_observation_';
const fields = ['scope', 'instrument', 'kind', 'release', 'archived'];
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
type Scope = 'real' | 'fixture';
export type MarketStrategySelection =
  | { kind: 'fixed' }
  | { kind: 'release'; releaseId: string; includeArchived: boolean };
type SavedSelection = {
  scope: Scope;
  instrumentId: string;
  selection: MarketStrategySelection;
};
export type MarketStrategyLocation =
  | { kind: 'none' | 'invalid' }
  | ({ kind: 'selection' } & SavedSelection);

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function identity(scope: unknown, instrumentId: unknown): scope is Scope {
  return (
    (scope === 'real' || scope === 'fixture') &&
    typeof instrumentId === 'string' &&
    validStrategyInstrument(instrumentId) &&
    instrumentId.startsWith('TEST:') === (scope === 'fixture')
  );
}
function validSelection(value: unknown): value is MarketStrategySelection {
  if (!object(value)) return false;
  if (value.kind === 'fixed') return Object.keys(value).length === 1;
  return (
    Object.keys(value).length === 3 &&
    value.kind === 'release' &&
    typeof value.releaseId === 'string' &&
    uuid.test(value.releaseId) &&
    typeof value.includeArchived === 'boolean'
  );
}
export function parseMarketStrategyLocation(search: string): MarketStrategyLocation {
  const params = new URLSearchParams(search);
  const requested = [...params.keys()].filter((key) => key.startsWith(prefix));
  if (!requested.length) return { kind: 'none' };
  const invalid: MarketStrategyLocation = { kind: 'invalid' };
  if (
    requested.some((key) => !fields.includes(key.slice(prefix.length))) ||
    requested.some((key) => params.getAll(key).length !== 1)
  )
    return invalid;
  const scope = params.get(`${prefix}scope`);
  const instrumentId = params.get(`${prefix}instrument`);
  if (!identity(scope, instrumentId)) return invalid;
  const kind = params.get(`${prefix}kind`);
  if (kind === 'fixed' && requested.length === 3)
    return { kind: 'selection', scope, instrumentId: instrumentId!, selection: { kind } };
  const releaseId = params.get(`${prefix}release`);
  const archived = params.get(`${prefix}archived`);
  if (kind !== 'release' || requested.length !== 5 || !releaseId || !uuid.test(releaseId))
    return invalid;
  if (archived !== 'true' && archived !== 'false') return invalid;
  return {
    kind: 'selection',
    scope,
    instrumentId: instrumentId!,
    selection: { kind, releaseId, includeArchived: archived === 'true' },
  };
}
function readSaved(): Record<string, SavedSelection> {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(MARKET_STRATEGY_STORAGE_KEY) ?? 'null');
    if (!object(saved) || saved.version !== 1 || !object(saved.items)) return {};
    const result: Record<string, SavedSelection> = {};
    for (const [key, value] of Object.entries(saved.items).slice(-100)) {
      if (
        object(value) &&
        Object.keys(value).length === 3 &&
        identity(value.scope, value.instrumentId) &&
        validSelection(value.selection) &&
        key === `${value.scope}:${value.instrumentId}`
      )
        result[key] = value as SavedSelection;
    }
    return result;
  } catch {
    return {};
  }
}
function save(value: SavedSelection) {
  const items = { ...readSaved(), [`${value.scope}:${value.instrumentId}`]: value };
  try {
    localStorage.setItem(
      MARKET_STRATEGY_STORAGE_KEY,
      JSON.stringify({ version: 1, items: Object.fromEntries(Object.entries(items).slice(-100)) }),
    );
  } catch {
    // The URL remains sufficient when optional browser storage is unavailable.
  }
}
function writeLocation(value: SavedSelection, replace = false, clearFragment = false) {
  const url = new URL(window.location.href);
  if (clearFragment) url.hash = '';
  for (const key of [...url.searchParams.keys()])
    if (key.startsWith(prefix)) url.searchParams.delete(key);
  url.searchParams.set(`${prefix}scope`, value.scope);
  url.searchParams.set(`${prefix}instrument`, value.instrumentId);
  url.searchParams.set(`${prefix}kind`, value.selection.kind);
  if (value.selection.kind === 'release') {
    url.searchParams.set(`${prefix}release`, value.selection.releaseId);
    url.searchParams.set(`${prefix}archived`, String(value.selection.includeArchived));
  }
  const previous = new URLSearchParams(window.location.search);
  const next = new URLSearchParams(url.search);
  previous.sort();
  next.sort();
  // Preserve the existing address when only the query parameter order differs.
  if (next.toString() !== previous.toString() || url.hash !== window.location.hash) {
    if (replace) window.history.replaceState(window.history.state, '', url);
    else pushHistoryEntry(url);
  }
  window.dispatchEvent(new Event(MARKET_STRATEGY_SELECTION_EVENT));
}
export function activateMarketStrategyInstrument(
  scope: Scope,
  instrumentId: string,
  { replace = false, clearFragment = false }: { replace?: boolean; clearFragment?: boolean } = {},
) {
  if (!identity(scope, instrumentId)) return;
  writeLocation(
    readSaved()[`${scope}:${instrumentId}`] ?? {
      scope,
      instrumentId,
      selection: { kind: 'fixed' },
    },
    replace,
    clearFragment,
  );
}
export function clearMarketStrategyLocation({
  replace = false,
  clearFragment = false,
}: { replace?: boolean; clearFragment?: boolean } = {}) {
  const url = new URL(window.location.href);
  if (clearFragment) url.hash = '';
  for (const key of [...url.searchParams.keys()])
    if (key.startsWith(prefix)) url.searchParams.delete(key);
  if (url.href === window.location.href) return;
  if (replace) window.history.replaceState(window.history.state, '', url);
  else pushHistoryEntry(url);
  window.dispatchEvent(new Event(MARKET_STRATEGY_SELECTION_EVENT));
}
function subscribe(listener: () => void) {
  window.addEventListener('popstate', listener);
  window.addEventListener('storage', listener);
  window.addEventListener(MARKET_STRATEGY_SELECTION_EVENT, listener);
  return () => {
    window.removeEventListener('popstate', listener);
    window.removeEventListener('storage', listener);
    window.removeEventListener(MARKET_STRATEGY_SELECTION_EVENT, listener);
  };
}
function snapshot() {
  let saved = '';
  try {
    saved = localStorage.getItem(MARKET_STRATEGY_STORAGE_KEY) ?? '';
  } catch {
    // No browser storage permission is required to retain an exact URL reference.
  }
  return JSON.stringify([window.location.search, saved]);
}
export function useMarketStrategyLocation() {
  const value = useSyncExternalStore(subscribe, snapshot);
  return useMemo(
    () => parseMarketStrategyLocation((JSON.parse(value) as [string, string])[0]),
    [value],
  );
}
export function useMarketStrategySelection(scope: Scope, instrumentId: string) {
  const location = useMarketStrategyLocation();
  const selection =
    !identity(scope, instrumentId) || location.kind === 'invalid'
      ? null
      : location.kind === 'selection'
        ? location.scope === scope && location.instrumentId === instrumentId
          ? location.selection
          : null
        : (readSaved()[`${scope}:${instrumentId}`]?.selection ?? { kind: 'fixed' as const });
  const serialized = selection === null ? null : JSON.stringify(selection);
  const page = new URLSearchParams(window.location.search).get('page');
  const isMarket = page === null || page === 'market';
  useEffect(() => {
    if (!serialized || !identity(scope, instrumentId)) return;
    const value = {
      scope,
      instrumentId,
      selection: JSON.parse(serialized) as MarketStrategySelection,
    };
    save(value);
    // Preserve the initial fixed choice in this history entry, so Back cannot
    // import a later saved release. Hidden market components do not rewrite URLs.
    if (location.kind === 'none' && isMarket) writeLocation(value, true);
  }, [scope, instrumentId, serialized, location.kind, isMarket]);
  const setSelection = useCallback(
    (value: MarketStrategySelection) => {
      if (!identity(scope, instrumentId) || !validSelection(value)) return;
      const target = { scope, instrumentId, selection: value };
      save(target);
      writeLocation(target);
    },
    [scope, instrumentId],
  );
  return {
    selection,
    selectionInvalid: selection === null,
    setSelection,
  };
}
