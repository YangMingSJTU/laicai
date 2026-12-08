import { useCallback, useEffect, useRef, useState, type SetStateAction } from 'react';

export const MARKET_BROWSER_KEY = 'laicai.market-browser.v1';
const MARKET_VIEW_KEY = 'laicai.market-view.v1';
export const STOCK_DAILY_VIEW_KEY = 'laicai.stock-daily-view.real.v1';
export type CategoryPreferences = {
  instrumentId: string | null;
  query: string;
  scope: 'all' | 'watchlist';
  watchlistCategory: string;
};
export type MarketBrowserPreferences = {
  version: 1;
  categoryId: string | null;
  categories: Record<string, CategoryPreferences>;
};
export const categoryDefaults = (): CategoryPreferences => ({
  instrumentId: null,
  query: '',
  scope: 'all',
  watchlistCategory: 'current',
});
const categoryId = (value: unknown): value is string =>
  typeof value === 'string' && value.length <= 64 && /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/.test(value);
const instrumentId = (value: unknown): value is string =>
  typeof value === 'string' && /^[A-Z0-9]+:[A-Z0-9._-]+$/.test(value);
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function read(key: string): unknown {
  try {
    return JSON.parse(localStorage.getItem(key) ?? 'null');
  } catch {
    return null;
  }
}
function write(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* Storage is optional. */
  }
}
export function readMarketBrowserPreferences(): MarketBrowserPreferences {
  const fallback: MarketBrowserPreferences = { version: 1, categoryId: null, categories: {} };
  const saved = read(MARKET_BROWSER_KEY);
  if (
    !object(saved) ||
    saved.version !== 1 ||
    !object(saved.categories) ||
    !(saved.categoryId === null || categoryId(saved.categoryId))
  )
    return fallback;
  const categories: Record<string, CategoryPreferences> = {};
  for (const [id, item] of Object.entries(saved.categories).slice(0, 100)) {
    if (
      !categoryId(id) ||
      !object(item) ||
      !(item.instrumentId === null || instrumentId(item.instrumentId)) ||
      typeof item.query !== 'string' ||
      item.query.length > 80 ||
      !(item.scope === 'all' || item.scope === 'watchlist') ||
      !categoryId(item.watchlistCategory)
    )
      continue;
    categories[id] = item as CategoryPreferences;
  }
  return { version: 1, categoryId: saved.categoryId, categories };
}
export function useMarketBrowserPreferences() {
  const [preferences, setPreferences] = useState(readMarketBrowserPreferences);
  useEffect(() => write(MARKET_BROWSER_KEY, preferences), [preferences]);
  return [preferences, setPreferences] as const;
}

type InstrumentPreferences = {
  range: '1m' | '3m' | '6m' | '1y' | 'all';
  showMa: boolean;
  showSource: boolean;
};
const viewDefaults: InstrumentPreferences = { range: '3m', showMa: true, showSource: false };
function readInstrumentPreferences(id: string): InstrumentPreferences {
  const saved = read(MARKET_VIEW_KEY);
  const item = object(saved) && saved.version === 1 && object(saved.items) ? saved.items[id] : null;
  if (
    !object(item) ||
    typeof item.range !== 'string' ||
    !['1m', '3m', '6m', '1y', 'all'].includes(item.range) ||
    typeof item.showMa !== 'boolean' ||
    typeof item.showSource !== 'boolean'
  )
    return viewDefaults;
  return item as InstrumentPreferences;
}
export function useInstrumentPreferences(id: string) {
  const [preferences, setPreferences] = useState(() => readInstrumentPreferences(id));
  useEffect(() => {
    const saved = read(MARKET_VIEW_KEY);
    const items = object(saved) && saved.version === 1 && object(saved.items) ? saved.items : {};
    write(MARKET_VIEW_KEY, { version: 1, items: { ...items, [id]: preferences } });
  }, [id, preferences]);
  return [preferences, setPreferences] as const;
}

type StockDailyPreferences = {
  range: '1m' | '3m' | '6m' | '1y' | 'all';
  showRows: boolean;
};
const stockDailyDefaults: StockDailyPreferences = { range: '3m', showRows: false };
function stockDailyPreferences(value: unknown): StockDailyPreferences | null {
  if (
    !object(value) ||
    typeof value.range !== 'string' ||
    !['1m', '3m', '6m', '1y', 'all'].includes(value.range) ||
    typeof value.showRows !== 'boolean'
  )
    return null;
  return { range: value.range as StockDailyPreferences['range'], showRows: value.showRows };
}
function stockDailyItems(): Record<string, unknown> {
  const saved = read(STOCK_DAILY_VIEW_KEY);
  return object(saved) && saved.version === 1 && object(saved.items) ? saved.items : {};
}
function readStockDailyPreferences(id: string): StockDailyPreferences {
  if (id.length > 80 || !instrumentId(id)) return stockDailyDefaults;
  return stockDailyPreferences(stockDailyItems()[id]) ?? stockDailyDefaults;
}
function saveStockDailyPreferences(id: string, value: StockDailyPreferences) {
  if (id.length > 80 || !instrumentId(id)) return;
  const items: Record<string, StockDailyPreferences> = {};
  for (const [key, item] of Object.entries(stockDailyItems()).slice(0, 100)) {
    const accepted = stockDailyPreferences(item);
    if (key !== id && key.length <= 80 && instrumentId(key) && accepted) items[key] = accepted;
    if (Object.keys(items).length === 99) break;
  }
  write(STOCK_DAILY_VIEW_KEY, { version: 1, items: { ...items, [id]: value } });
}
export function useStockDailyPreferences(id: string) {
  const [state, setState] = useState(() => ({ id, value: readStockDailyPreferences(id) }));
  // Only event handlers touch the cursor. Consecutive functional updates use the
  // last accepted preference, even before React commits their batched render.
  const cursor = useRef(state);
  const update = useCallback(
    (action: SetStateAction<StockDailyPreferences>) => {
      const previous =
        cursor.current.id === id ? cursor.current.value : readStockDailyPreferences(id);
      const next = stockDailyPreferences(typeof action === 'function' ? action(previous) : action);
      if (!next) return;
      const accepted = { id, value: next };
      cursor.current = accepted;
      // Persist before a navigation/Activity cleanup can unmount this view.
      // Storage is optional; the local React state remains usable on failure.
      saveStockDailyPreferences(id, next);
      setState(accepted);
    },
    [id],
  );
  return [state.id === id ? state.value : readStockDailyPreferences(id), update] as const;
}
