import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  activateMarketExperimentInstrument,
  clearMarketExperimentLocation,
  MARKET_EXPERIMENT_SELECTION_EVENT,
  MARKET_EXPERIMENT_STORAGE_KEY,
  parseMarketExperimentLocation,
  useMarketExperimentLocation,
  useMarketExperimentSelection,
  type MarketExperimentSelection,
} from './experiment-selection';

const selected: MarketExperimentSelection = {
  scope: 'fixture',
  instrumentId: 'TEST:ALPHA',
  accountId: '11111111-1111-4111-8111-111111111111',
  releaseId: '22222222-2222-4222-8222-222222222222',
  includeArchived: false,
};
const reportId = 'a'.repeat(64);
function selectionSearch(value = selected) {
  const params = new URLSearchParams({
    page: 'market',
    market_experiment_scope: value.scope,
    market_experiment_instrument: value.instrumentId,
    market_experiment_account: value.accountId,
    market_experiment_release: value.releaseId,
    market_experiment_archived: String(value.includeArchived),
  });
  if (value.reportId) params.set('market_experiment_report', value.reportId);
  if (value.range) {
    params.set('market_experiment_start', value.range.start_at);
    params.set('market_experiment_end', value.range.end_at);
  }
  return `?${params}`;
}
function location(search: string) {
  window.history.replaceState(window.history.state, '', `/${search}`);
  window.dispatchEvent(new PopStateEvent('popstate'));
}
function saved(value: unknown) {
  localStorage.setItem(
    MARKET_EXPERIMENT_STORAGE_KEY,
    JSON.stringify({ version: 1, items: { 'fixture:TEST:ALPHA': value } }),
  );
}

describe('market experiment reference location', () => {
  it('does not interpret existing simulation/account or strategy parameters as a selection', () => {
    expect(parseMarketExperimentLocation('?account=x&simulation_scope=fixture&release=y')).toEqual({
      kind: 'none',
    });
  });
  it('accepts an instrument-only location without implicitly selecting an account', () => {
    expect(
      parseMarketExperimentLocation(
        '?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A510300',
      ),
    ).toEqual({ kind: 'instrument', scope: 'real', instrumentId: 'XSHG:510300' });
  });
  it.each([
    selected,
    { ...selected, includeArchived: true },
    {
      ...selected,
      reportId,
      range: {
        start_at: '2026-10-01T00:00:00.000001Z',
        end_at: '2026-10-01T00:00:00.000002Z',
      },
    },
    {
      ...selected,
      reportId,
      range: {
        start_at: '2026-10-01T00:00:00.000001+00:00',
        end_at: '2026-10-01T00:00:00.000001+00:00',
      },
    },
  ])('roundtrips explicit references and exact endpoints: %j', (value) => {
    expect(parseMarketExperimentLocation(selectionSearch(value))).toEqual({
      kind: 'selection',
      selection: value,
    });
  });
  it.each([
    ['market_experiment_scope', 'real'],
    ['market_experiment_scope', 'demo'],
    ['market_experiment_instrument', 'XSHG:510300'],
    ['market_experiment_instrument', 'TEST:../../secret'],
    ['market_experiment_account', 'not-an-account'],
    ['market_experiment_release', 'latest'],
    ['market_experiment_archived', '1'],
    ['market_experiment_report', 'latest'],
    ['market_experiment_surprise', 'true'],
    ['market_experiment_start', '2026-10-01T00:00:00Z'],
    ['market_experiment_end', '2026-10-01T00:00:00Z'],
  ])('rejects wrong, partial or extra reference field %s=%s', (key, value) => {
    const params = new URLSearchParams(selectionSearch());
    params.set(key, value);
    expect(parseMarketExperimentLocation(params.toString())).toEqual({ kind: 'invalid' });
  });
  it.each(['scope', 'instrument', 'account', 'release', 'archived', 'report', 'start', 'end'])(
    'rejects duplicate %s even when values are equal',
    (key) => {
      const params = new URLSearchParams(
        selectionSearch({
          ...selected,
          reportId,
          range: { start_at: '2026-10-01T00:00:00Z', end_at: '2026-10-02T00:00:00Z' },
        }),
      );
      const field = `market_experiment_${key}`;
      params.append(field, params.get(field)!);
      expect(parseMarketExperimentLocation(params.toString())).toEqual({ kind: 'invalid' });
    },
  );
  it.each([
    { start_at: '2026-10-01T00:00:00.000002Z', end_at: '2026-10-01T00:00:00.000001Z' },
    { start_at: '2026-02-30T00:00:00Z', end_at: '2026-10-02T00:00:00Z' },
    { start_at: '2026-10-01T08:00:00+08:00', end_at: '2026-10-02T00:00:00Z' },
  ])('rejects noncanonical or reversed microsecond range %j', (range) => {
    expect(
      parseMarketExperimentLocation(selectionSearch({ ...selected, reportId, range })),
    ).toEqual({
      kind: 'invalid',
    });
  });
});

describe('market experiment selection store', () => {
  it('starts unselected and persists only explicitly chosen references', () => {
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toBeNull();
    act(() => result.current.setSelection(selected));
    expect(result.current.selection).toEqual(selected);
    expect(parseMarketExperimentLocation(window.location.search)).toEqual({
      kind: 'selection',
      selection: selected,
    });
    const stored = JSON.parse(localStorage.getItem(MARKET_EXPERIMENT_STORAGE_KEY)!);
    expect(stored).toEqual({ version: 1, items: { 'fixture:TEST:ALPHA': selected } });
  });
  it('restores saved references on reload and writes an exact URL without an extra history step', () => {
    saved(selected);
    const before = window.history.length;
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toEqual(selected);
    expect(window.history.length).toBe(before);
    expect(parseMarketExperimentLocation(window.location.search)).toEqual({
      kind: 'selection',
      selection: selected,
    });
  });
  it('lets an explicit URL override saved references, while a bad tuple suppresses saved fallback', () => {
    saved(selected);
    const newer = { ...selected, accountId: '33333333-3333-4333-8333-333333333333' };
    location(selectionSearch(newer));
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toEqual(newer);
    act(() => location(`${selectionSearch(newer)}&market_experiment_report=bad`));
    expect(result.current.selection).toBeNull();
    expect(result.current.selectionInvalid).toBe(true);
  });
  it('does not carry references across scopes or instruments, including a valid foreign URL', () => {
    saved(selected);
    location(selectionSearch());
    const { result, rerender } = renderHook(
      ({ scope, instrumentId }: { scope: 'real' | 'fixture'; instrumentId: string }) =>
        useMarketExperimentSelection(scope, instrumentId),
      { initialProps: { scope: 'fixture', instrumentId: 'TEST:ALPHA' } },
    );
    expect(result.current.selection).toEqual(selected);
    rerender({ scope: 'fixture', instrumentId: 'TEST:BETA' });
    expect(result.current.selection).toBeNull();
    rerender({ scope: 'real', instrumentId: 'XSHG:510300' });
    expect(result.current.selection).toBeNull();
  });
  it('clears the selected account without falling back to persisted state', () => {
    saved(selected);
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    act(() => result.current.setSelection(null));
    expect(result.current.selection).toBeNull();
    expect(parseMarketExperimentLocation(window.location.search)).toEqual({
      kind: 'instrument',
      scope: 'fixture',
      instrumentId: 'TEST:ALPHA',
    });
    expect(JSON.parse(localStorage.getItem(MARKET_EXPERIMENT_STORAGE_KEY)!).items).toEqual({});
  });
  it('ignores mismatched setter input and refuses to persist financial payloads', () => {
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    act(() => result.current.setSelection({ ...selected, instrumentId: 'TEST:BETA' }));
    act(() =>
      result.current.setSelection({ ...selected, nav: '1.5' } as MarketExperimentSelection),
    );
    expect(result.current.selection).toBeNull();
    expect(localStorage.getItem(MARKET_EXPERIMENT_STORAGE_KEY)).toBeNull();
  });
  it('ignores corrupt/foreign/financial local records instead of reviving them', () => {
    saved({ ...selected, report: { nav: '1.5' } });
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toBeNull();
  });
  it('notifies location readers and preserves unrelated strategy/account parameters and hash', () => {
    location('?page=market&account=latent&simulation_scope=fixture#keep');
    const listener = vi.fn();
    window.addEventListener(MARKET_EXPERIMENT_SELECTION_EVENT, listener);
    const { result } = renderHook(() => useMarketExperimentLocation());
    act(() => activateMarketExperimentInstrument('fixture', 'TEST:ALPHA'));
    expect(result.current).toEqual({
      kind: 'instrument',
      scope: 'fixture',
      instrumentId: 'TEST:ALPHA',
    });
    expect(new URLSearchParams(window.location.search).get('account')).toBe('latent');
    expect(window.location.hash).toBe('#keep');
    expect(listener).toHaveBeenCalledOnce();
    act(clearMarketExperimentLocation);
    expect(result.current).toEqual({ kind: 'none' });
    expect(new URLSearchParams(window.location.search).get('simulation_scope')).toBe('fixture');
    window.removeEventListener(MARKET_EXPERIMENT_SELECTION_EVENT, listener);
  });
  it('observes browser Back snapshots rather than treating the latest local choice as authoritative', () => {
    const second = { ...selected, accountId: '33333333-3333-4333-8333-333333333333' };
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    act(() => result.current.setSelection(selected));
    const firstSearch = window.location.search;
    act(() => result.current.setSelection(second));
    expect(result.current.selection).toEqual(second);
    act(() => location(firstSearch));
    expect(result.current.selection).toEqual(selected);
  });
  it('returns to the original unselected entry without hydrating a future local choice', () => {
    const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    const initialSearch = window.location.search;
    expect(parseMarketExperimentLocation(initialSearch)).toEqual({
      kind: 'instrument',
      scope: 'fixture',
      instrumentId: 'TEST:ALPHA',
    });
    act(() => result.current.setSelection(selected));
    expect(result.current.selection).toEqual(selected);
    act(() => location(initialSearch));
    expect(result.current.selection).toBeNull();
    expect(window.location.search).toBe(initialSearch);
  });
  it('does not rewrite another page URL while the market component remains hidden', () => {
    location('?page=strategies&release=original');
    const initialSearch = window.location.search;
    renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
    expect(window.location.search).toBe(initialSearch);
    act(() => location('?page=market'));
    expect(parseMarketExperimentLocation(window.location.search)).toEqual({
      kind: 'instrument',
      scope: 'fixture',
      instrumentId: 'TEST:ALPHA',
    });
  });
  it('remains usable when browser storage is denied', () => {
    const read = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('denied');
    });
    const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('denied');
    });
    try {
      const { result } = renderHook(() => useMarketExperimentSelection('fixture', 'TEST:ALPHA'));
      act(() => result.current.setSelection(selected));
      expect(result.current.selection).toEqual(selected);
    } finally {
      read.mockRestore();
      write.mockRestore();
    }
  });
});
