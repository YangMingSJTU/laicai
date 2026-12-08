import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { activateMarketExperimentInstrument } from './experiment-selection';
import {
  activateMarketInstrument,
  clearMarketInstrumentLocation,
} from './market-context-selection';
import {
  activateMarketStrategyInstrument,
  clearMarketStrategyLocation,
  MARKET_STRATEGY_STORAGE_KEY,
  parseMarketStrategyLocation,
  useMarketStrategyLocation,
  useMarketStrategySelection,
  type MarketStrategySelection,
} from './market-strategy-selection';

const release: MarketStrategySelection = {
  kind: 'release',
  releaseId: '11111111-1111-4111-8111-111111111111',
  includeArchived: false,
};
const initial =
  '?page=market&market_observation_scope=fixture&market_observation_instrument=TEST%3AALPHA&market_observation_kind=fixed';
function location(search: string) {
  window.history.replaceState(window.history.state, '', `/${search}`);
  window.dispatchEvent(new PopStateEvent('popstate'));
}
function saved(selection: unknown = release) {
  localStorage.setItem(
    MARKET_STRATEGY_STORAGE_KEY,
    JSON.stringify({
      version: 1,
      items: { 'fixture:TEST:ALPHA': { scope: 'fixture', instrumentId: 'TEST:ALPHA', selection } },
    }),
  );
}
describe('market strategy reference selection', () => {
  it('still pushes one entry when only one of the two instrument namespaces changes', () => {
    activateMarketExperimentInstrument('fixture', 'TEST:BETA');
    activateMarketStrategyInstrument('fixture', 'TEST:ALPHA');
    const before = window.history.length;
    activateMarketInstrument('fixture', 'TEST:BETA');
    expect(window.history.length).toBe(before + 1);
    expect(parseMarketStrategyLocation(window.location.search)).toEqual({
      kind: 'selection',
      scope: 'fixture',
      instrumentId: 'TEST:BETA',
      selection: { kind: 'fixed' },
    });
  });
  it('clears a strategy-only instrument in its own user history entry', () => {
    activateMarketStrategyInstrument('fixture', 'TEST:ALPHA');
    const before = window.history.length;
    clearMarketInstrumentLocation();
    expect(window.history.length).toBe(before + 1);
    expect(parseMarketStrategyLocation(window.location.search)).toEqual({ kind: 'none' });
  });
  it('keeps fixed MA distinct from release UUIDs and unrelated navigation parameters', () => {
    expect(parseMarketStrategyLocation('?market_strategy=ma-5-20&release=other')).toEqual({
      kind: 'none',
    });
    expect(parseMarketStrategyLocation(initial)).toEqual({
      kind: 'selection',
      scope: 'fixture',
      instrumentId: 'TEST:ALPHA',
      selection: { kind: 'fixed' },
    });
  });
  it.each([
    '&market_observation_kind=release',
    '&market_observation_unknown=value',
    '&market_observation_release=latest',
    '&market_observation_archived=true',
    '&market_observation_instrument=TEST%3ABETA',
    '&market_observation_scope=real',
  ])('rejects duplicated or foreign fixed-reference fields: %s', (suffix) => {
    expect(parseMarketStrategyLocation(initial + suffix)).toEqual({ kind: 'invalid' });
  });
  it.each([
    ['market_observation_scope', 'real'],
    ['market_observation_scope', 'demo'],
    ['market_observation_instrument', 'TEST:../../private'],
    ['market_observation_kind', 'latest'],
    ['market_observation_kind', 'release'],
  ])('rejects malformed reference %s=%s', (key, value) => {
    const params = new URLSearchParams(initial);
    params.set(key, value);
    expect(parseMarketStrategyLocation(`?${params}`)).toEqual({ kind: 'invalid' });
  });
  it('defaults to a fixed choice and canonicalizes without pushing history', () => {
    const before = window.history.length;
    const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toEqual({ kind: 'fixed' });
    expect(result.current.selectionInvalid).toBe(false);
    expect(window.history.length).toBe(before);
    expect(parseMarketStrategyLocation(window.location.search)).toEqual({
      kind: 'selection',
      scope: 'fixture',
      instrumentId: 'TEST:ALPHA',
      selection: { kind: 'fixed' },
    });
  });
  it('restores only an exact saved reference rather than selecting a new release', () => {
    saved();
    const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toEqual(release);
    expect(new URLSearchParams(window.location.search).get('market_observation_release')).toBe(
      release.releaseId,
    );
  });
  it('explicit fixed Back position does not revive a later saved release', () => {
    const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
    const first = window.location.search;
    act(() => result.current.setSelection(release));
    expect(result.current.selection).toEqual(release);
    act(() => location(first));
    expect(result.current.selection).toEqual({ kind: 'fixed' });
    expect(window.location.search).toBe(first);
  });
  it('explicit bad and cross-instrument URLs cannot import a saved or fixed fallback', () => {
    saved();
    location(`${initial}&market_observation_bad=x`);
    const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toBeNull();
    expect(result.current.selectionInvalid).toBe(true);
    act(() => location(initial.replace('ALPHA', 'BETA')));
    expect(result.current.selection).toBeNull();
    expect(result.current.selectionInvalid).toBe(true);
    act(() => result.current.setSelection({ kind: 'fixed' }));
    expect(result.current.selection).toEqual({ kind: 'fixed' });
  });
  it('does not rewrite a hidden market page and restores only on the market entry', () => {
    saved();
    location('?page=strategies&release=other#original');
    const before = window.location.href;
    const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toEqual(release);
    expect(window.location.href).toBe(before);
    act(() => location('?page=market'));
    expect(new URLSearchParams(window.location.search).get('market_observation_release')).toBe(
      release.releaseId,
    );
  });
  it('keeps account, report, range, strategy destination and hash unchanged on strategy changes', () => {
    location(
      '?page=market&market_experiment_account=original&market_experiment_report=fixed&market_experiment_start=start&market_experiment_end=end&release=exact#basis',
    );
    const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
    act(() => result.current.setSelection(release));
    const params = new URLSearchParams(window.location.search);
    expect(params.get('market_experiment_account')).toBe('original');
    expect(params.get('market_experiment_report')).toBe('fixed');
    expect(params.get('market_experiment_start')).toBe('start');
    expect(params.get('market_experiment_end')).toBe('end');
    expect(params.get('release')).toBe('exact');
    expect(window.location.hash).toBe('#basis');
  });
  it('changes both market reference namespaces in one instrument history entry', () => {
    const { result } = renderHook(() => useMarketStrategyLocation());
    const before = window.history.length;
    act(() => {
      activateMarketExperimentInstrument('fixture', 'TEST:BETA');
      activateMarketStrategyInstrument('fixture', 'TEST:BETA', { replace: true });
    });
    expect(window.history.length).toBe(before + 1);
    expect(new URLSearchParams(window.location.search).get('market_experiment_instrument')).toBe(
      'TEST:BETA',
    );
    expect(result.current).toEqual({
      kind: 'selection',
      scope: 'fixture',
      instrumentId: 'TEST:BETA',
      selection: { kind: 'fixed' },
    });
    act(() => clearMarketStrategyLocation({ replace: true }));
    expect(result.current).toEqual({ kind: 'none' });
    expect(new URLSearchParams(window.location.search).get('market_experiment_instrument')).toBe(
      'TEST:BETA',
    );
  });
  it.each([
    { ...release, cash: '10' },
    { ...release, releaseId: ['11111111-1111-4111-8111-111111111111'] },
    { kind: 'fixed', observation: {} },
    { kind: 'latest' },
  ])('does not persist invalid or financial payloads: %j', (bad) => {
    saved(bad);
    const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
    expect(result.current.selection).toEqual({ kind: 'fixed' });
    const before = window.location.href;
    act(() => result.current.setSelection(bad as MarketStrategySelection));
    expect(window.location.href).toBe(before);
  });
  it('remains usable without browser storage permission', () => {
    const read = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('denied');
    });
    const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('denied');
    });
    try {
      const { result } = renderHook(() => useMarketStrategySelection('fixture', 'TEST:ALPHA'));
      act(() => result.current.setSelection(release));
      expect(result.current.selection).toEqual(release);
    } finally {
      read.mockRestore();
      write.mockRestore();
    }
  });
});
