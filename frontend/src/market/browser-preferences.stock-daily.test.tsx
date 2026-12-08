import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  STOCK_DAILY_VIEW_KEY,
  useInstrumentPreferences,
  useStockDailyPreferences,
} from './browser-preferences';

const STOCK = 'XSHG:600519';
const OTHER_STOCK = 'XSHG:601318';
const ETF_VIEW_KEY = 'laicai.market-view.v1';
const defaults = { range: '3m', showRows: false };
const readSaved = () => JSON.parse(localStorage.getItem(STOCK_DAILY_VIEW_KEY)!);

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe('independent real stock daily view preferences', () => {
  it('uses a dedicated real-stock key and never migrates ETF preferences into the stock chart', () => {
    expect(STOCK_DAILY_VIEW_KEY).toBe('laicai.stock-daily-view.real.v1');
    const etf = {
      version: 1,
      items: { [STOCK]: { range: '1y', showMa: false, showSource: true } },
    };
    localStorage.setItem(ETF_VIEW_KEY, JSON.stringify(etf));
    const { result } = renderHook(() => useStockDailyPreferences(STOCK));
    expect(result.current[0]).toEqual(defaults);
    act(() => result.current[1]({ range: '6m', showRows: true }));
    expect(readSaved()).toEqual({
      version: 1,
      items: { [STOCK]: { range: '6m', showRows: true } },
    });
    expect(JSON.parse(localStorage.getItem(ETF_VIEW_KEY)!)).toEqual(etf);
  });

  it.each([
    '{broken',
    JSON.stringify({ version: 2, items: { [STOCK]: { range: '1y', showRows: true } } }),
    JSON.stringify({ version: 1, items: [] }),
    JSON.stringify({ version: 1, items: { [STOCK]: { range: 'unknown', showRows: true } } }),
    JSON.stringify({ version: 1, items: { [STOCK]: { range: '1m', showRows: 'true' } } }),
    JSON.stringify({ version: 1, items: { [STOCK]: { range: '1m' } } }),
    JSON.stringify({ version: 1, items: { [STOCK]: { range: ['1m'], showRows: true } } }),
    JSON.stringify({
      version: 1,
      items: { [STOCK]: { range: { toString: null, valueOf: null }, showRows: true } },
    }),
  ])('falls back to 3m/closed for malformed or unsupported stored preferences %s', (raw) => {
    localStorage.setItem(STOCK_DAILY_VIEW_KEY, raw);
    const { result } = renderHook(() => useStockDailyPreferences(STOCK));
    expect(result.current[0]).toEqual(defaults);
    // A read or a prop switch is not a command to rewrite browser storage.
    expect(localStorage.getItem(STOCK_DAILY_VIEW_KEY)).toBe(raw);
  });

  it('projects only range/showRows, never retaining saved market facts or permission claims', () => {
    localStorage.setItem(
      STOCK_DAILY_VIEW_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [STOCK]: {
            range: '1y',
            showRows: true,
            snapshot: { price: '8888' },
            capabilities: { daily_bars: 'available' },
            showMa: true,
          },
          [OTHER_STOCK]: { range: { toString: null, valueOf: null }, showRows: true },
        },
      }),
    );
    const { result } = renderHook(() => useStockDailyPreferences(STOCK));
    expect(result.current[0]).toEqual({ range: '1y', showRows: true });
    act(() => result.current[1]({ range: '6m', showRows: false }));
    expect(readSaved()).toEqual({
      version: 1,
      items: { [STOCK]: { range: '6m', showRows: false } },
    });
  });

  it('persists the last click synchronously before an immediate unmount', () => {
    const first = renderHook(() => useStockDailyPreferences(STOCK));
    act(() => {
      first.result.current[1]({ range: '1m', showRows: true });
      // This assertion is deliberately inside the event, before effects render.
      expect(readSaved()).toEqual({
        version: 1,
        items: { [STOCK]: { range: '1m', showRows: true } },
      });
    });
    first.unmount();
    const second = renderHook(() => useStockDailyPreferences(STOCK));
    expect(second.result.current[0]).toEqual({ range: '1m', showRows: true });
  });

  it('applies consecutive functional updates to the latest state rather than losing a change', () => {
    const { result } = renderHook(() => useStockDailyPreferences(STOCK));
    act(() => {
      result.current[1]((previous) => ({ ...previous, range: '6m' }));
      result.current[1]((previous) => ({ ...previous, showRows: !previous.showRows }));
    });
    expect(result.current[0]).toEqual({ range: '6m', showRows: true });
    expect(readSaved().items[STOCK]).toEqual({ range: '6m', showRows: true });
  });

  it('switches identity without persisting the prior stock state under the next stock', () => {
    const original = {
      version: 1,
      items: {
        [STOCK]: { range: '1m', showRows: true },
        [OTHER_STOCK]: { range: '1y', showRows: false },
      },
    };
    localStorage.setItem(STOCK_DAILY_VIEW_KEY, JSON.stringify(original));
    const writer = vi.spyOn(Storage.prototype, 'setItem');
    const view = renderHook(({ id }) => useStockDailyPreferences(id), {
      initialProps: { id: STOCK },
    });
    expect(view.result.current[0]).toEqual(original.items[STOCK]);
    view.rerender({ id: OTHER_STOCK });
    expect(view.result.current[0]).toEqual(original.items[OTHER_STOCK]);
    expect(writer).not.toHaveBeenCalled();
    expect(readSaved()).toEqual(original);

    act(() => view.result.current[1]((previous) => ({ ...previous, showRows: true })));

    expect(readSaved().items[OTHER_STOCK]).toEqual({ range: '1y', showRows: true });
    expect(readSaved().items[STOCK]).toEqual(original.items[STOCK]);
    view.rerender({ id: STOCK });
    expect(view.result.current[0]).toEqual(original.items[STOCK]);
  });

  it('keeps independently loaded ETF options unchanged when real stock options change', () => {
    const etf = { range: '1m', showMa: false, showSource: true };
    localStorage.setItem(ETF_VIEW_KEY, JSON.stringify({ version: 1, items: { [STOCK]: etf } }));
    const { result } = renderHook(() => ({
      stock: useStockDailyPreferences(STOCK),
      etf: useInstrumentPreferences(STOCK),
    }));
    expect(result.current.etf[0]).toEqual(etf);
    act(() => result.current.stock[1]({ range: '1y', showRows: true }));
    expect(result.current.etf[0]).toEqual(etf);
    expect(JSON.parse(localStorage.getItem(ETF_VIEW_KEY)!).items[STOCK]).toEqual(etf);
  });

  it('also rejects a non-coercible saved ETF range without crashing the market', () => {
    localStorage.setItem(
      ETF_VIEW_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [STOCK]: { range: { toString: null, valueOf: null }, showMa: true, showSource: false },
        },
      }),
    );
    const { result } = renderHook(() => useInstrumentPreferences(STOCK));
    expect(result.current[0]).toEqual({ range: '3m', showMa: true, showSource: false });
  });

  it('still supports consecutive controls in the current component when storage rejects reads and writes', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('SYNTHETIC_DENIED_STORAGE', 'SecurityError');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('SYNTHETIC_DENIED_STORAGE', 'SecurityError');
    });
    const { result } = renderHook(() => useStockDailyPreferences(STOCK));
    expect(result.current[0]).toEqual(defaults);
    act(() => {
      result.current[1]((previous) => ({ ...previous, range: '1m' }));
      result.current[1]((previous) => ({ ...previous, showRows: true }));
    });
    expect(result.current[0]).toEqual({ range: '1m', showRows: true });
    act(() => result.current[1]((previous) => ({ ...previous, showRows: false })));
    expect(result.current[0]).toEqual({ range: '1m', showRows: false });
  });
});
