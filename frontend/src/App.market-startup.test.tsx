import { StrictMode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { historyEntryKey, pushHistoryEntry } from './navigation-history';
import { activateMarketInstrument } from './market/market-context-selection';
import {
  MARKET_READING_POSITION_KEY,
  type MarketReadingPosition,
} from './market/market-reading-position';

const fixture = vi.hoisted(() => ({
  visible: false,
  hasSection: true,
  sectionTop: 2200,
  header: 80,
  layoutPending: false,
  queryHistory: false,
  collectionHistory: false,
  collectionPending: false,
  experimentHistory: false,
  experimentPending: false,
}));
vi.mock('./market/CatalogWatchlist', async () => {
  const { useSyncExternalStore } = await import('react');
  const { useMarketStrategySelection } = await import('./market/market-strategy-selection');
  const { useMarketExperimentSelection } = await import('./market/experiment-selection');
  const subscribe = (notify: () => void) => {
    const events = ['startup-fixture-ready', 'popstate', 'laicai:market-experiment-selection'];
    events.forEach((name) => window.addEventListener(name, notify));
    return () => events.forEach((name) => window.removeEventListener(name, notify));
  };
  function Article({ id }: { id: string }) {
    const scope = id.startsWith('TEST:') ? 'fixture' : 'real';
    // Actual hooks exercise initial same-entry canonical replacement, including
    // child passive effects that can run before App installs its listeners.
    useMarketStrategySelection(scope, id);
    useMarketExperimentSelection(scope, id);
    return (
      <article
        className={scope === 'real' ? 'stock-market' : 'published-market'}
        data-market-reading-scope={scope}
        data-market-reading-instrument={id}
      >
        {fixture.layoutPending && <div data-market-layout-pending="true">正在准备图表</div>}
        <section id="stock-company">公司资料</section>
        {fixture.hasSection && <section id="stock-financials">异步报告期财务</section>}
        {fixture.queryHistory && (
          <section id="stock-distributions">
            <details open>
              <summary data-market-query-reading-start="">展开查询所得历史</summary>
              <p>新首批仅五条，不恢复旧游标</p>
            </details>
          </section>
        )}
        <section id="stock-sources">原始来源</section>
        {fixture.experimentHistory && (
          <>
            <section
              id="market-experiment"
              className="me-section"
              data-market-experiment-reading-active="true"
            >
              <h2 data-market-experiment-reading-start="">所选实验</h2>
              {fixture.experimentPending && (
                <p data-market-layout-pending="true">正在核对当前实验及报告</p>
              )}
            </section>
            {!fixture.collectionHistory && <section id="real-sources">基金原始来源</section>}
          </>
        )}
        {fixture.collectionHistory && (
          <>
            <section id="real-sources">基金原始来源</section>
            <section id="real-collection">
              <button aria-expanded="true" data-market-collection-reading-start="">
                收起运行信息
              </button>
              {fixture.collectionPending && (
                <p data-market-layout-pending="true">正在核对全局运行状态</p>
              )}
            </section>
          </>
        )}
      </article>
    );
  }
  return {
    CatalogWatchlist: () => {
      const snapshot = useSyncExternalStore(subscribe, () =>
        JSON.stringify([
          fixture.visible,
          fixture.hasSection,
          fixture.layoutPending,
          window.location.search,
          fixture.queryHistory,
          fixture.collectionHistory,
          fixture.collectionPending,
          fixture.experimentHistory,
          fixture.experimentPending,
        ]),
      );
      const [, , , search] = JSON.parse(snapshot) as [boolean, boolean, boolean, string];
      const params = new URLSearchParams(search);
      const id =
        params.get('market_experiment_instrument') ??
        params.get('market_observation_instrument') ??
        'XSHG:600519';
      return (
        <div className="real-market">
          <button>保留初始焦点</button>
          <a href="#stock-sources">原生来源锚点</a>
          {fixture.visible && <Article id={id} />}
        </div>
      );
    },
  };
});
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));
vi.mock('./platform/ApiRuntimeStatus', () => ({ ApiRuntimeStatus: () => null }));
vi.mock('./strategies/StrategyWorkspace', () => ({ StrategyWorkspace: () => null }));
vi.mock('./market/PriceChart', () => ({ default: () => null }));

const ID = 'XSHG:600519';
const KEY = '11111111-1111-4111-8111-111111111111';
const OTHER_KEY = '22222222-2222-4222-8222-222222222222';
const scrollDescriptor = Object.getOwnPropertyDescriptor(window, 'scrollY')!;
const heightDescriptor = Object.getOwnPropertyDescriptor(document.documentElement, 'scrollHeight');
const clientHeightDescriptor = Object.getOwnPropertyDescriptor(
  document.documentElement,
  'clientHeight',
);
const navigationDescriptor = Object.getOwnPropertyDescriptor(performance, 'getEntriesByType');
const originalFetch = globalThis.fetch;
let client: QueryClient;
let navigationType: 'navigate' | 'reload' | 'back_forward' | null;
let fetch: ReturnType<typeof vi.fn>;

function position(top: number, emit = false) {
  Object.defineProperty(window, 'scrollY', { configurable: true, value: top });
  if (emit) fireEvent.scroll(window);
}
function startupUrl(namespace: 'both' | 'experiment' | 'strategy' = 'both') {
  const url = new URL('/?page=market', window.location.origin);
  if (namespace !== 'strategy') {
    url.searchParams.set('market_experiment_scope', 'real');
    url.searchParams.set('market_experiment_instrument', ID);
  }
  if (namespace !== 'experiment') {
    url.searchParams.set('market_observation_scope', 'real');
    url.searchParams.set('market_observation_instrument', ID);
    url.searchParams.set('market_observation_kind', 'fixed');
  }
  return url;
}
function saved(
  value: MarketReadingPosition = { sectionId: 'stock-financials', offset: 40 },
  identity = `real:${ID}`,
) {
  sessionStorage.setItem(
    MARKET_READING_POSITION_KEY,
    JSON.stringify({ version: 1, items: { [identity]: value } }),
  );
}
function boundHistory(top: unknown, key = KEY, scrollKey = key) {
  window.history.replaceState(
    { laicaiEntryId: key, laicaiEntryScrollKey: scrollKey, laicaiEntryScroll: top },
    '',
    startupUrl(),
  );
}
function mount(strict = false) {
  const tree = (
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  );
  return render(strict ? <StrictMode>{tree}</StrictMode> : tree);
}
function ready(patch: Partial<typeof fixture> = {}) {
  Object.assign(fixture, { visible: true }, patch);
  fireEvent(window, new Event('startup-fixture-ready'));
}
function tick(ms = 50) {
  act(() => vi.advanceTimersByTime(ms));
}
function pendingQuery() {
  const query = client.getQueryCache().build(client, { queryKey: ['stock-profile', ID] });
  query.setState({ status: 'pending', fetchStatus: 'fetching' });
  return () => query.setState({ status: 'success', fetchStatus: 'idle', data: 'complete' });
}

beforeEach(() => {
  vi.useFakeTimers();
  navigationType = 'navigate';
  Object.defineProperty(performance, 'getEntriesByType', {
    configurable: true,
    value: () => (navigationType ? [{ type: navigationType }] : []),
  });
  sessionStorage.clear();
  localStorage.clear();
  sessionStorage.setItem('laicai.mode', '"real"');
  saved();
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  Object.assign(fixture, {
    visible: false,
    hasSection: true,
    sectionTop: 2200,
    header: 80,
    layoutPending: false,
    queryHistory: false,
    collectionHistory: false,
    collectionPending: false,
    experimentHistory: false,
    experimentPending: false,
  });
  window.history.replaceState(null, '', startupUrl());
  position(0);
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    configurable: true,
    value: 12_000,
  });
  Object.defineProperty(document.documentElement, 'clientHeight', {
    configurable: true,
    value: window.innerHeight,
  });
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    if (this.hidden || getComputedStyle(this).display === 'none') return new DOMRect();
    for (let current = this.parentElement; current; current = current.parentElement)
      if (current.hidden || getComputedStyle(current).display === 'none') return new DOMRect();
    if (this.classList.contains('site-header')) return new DOMRect(0, 0, 1000, fixture.header);
    if (this.matches('.stock-market,.published-market'))
      return new DOMRect(0, 600 - window.scrollY, 1000, 6500);
    if (this.id === 'stock-company') return new DOMRect(0, 1200 - window.scrollY, 1000, 900);
    if (this.id === 'stock-financials')
      return new DOMRect(0, fixture.sectionTop - window.scrollY, 1000, 1200);
    if (this.id === 'stock-distributions') return new DOMRect(0, 2800 - window.scrollY, 1000, 800);
    if (this.hasAttribute('data-market-query-reading-start'))
      return new DOMRect(0, 3200 - window.scrollY, 1000, 44);
    if (this.id === 'stock-sources') return new DOMRect(0, 4200 - window.scrollY, 1000, 1200);
    if (this.id === 'market-experiment') return new DOMRect(0, 2800 - window.scrollY, 1000, 900);
    if (this.hasAttribute('data-market-experiment-reading-start'))
      return new DOMRect(0, 2840 - window.scrollY, 1000, 44);
    if (this.id === 'real-sources') return new DOMRect(0, 4200 - window.scrollY, 1000, 600);
    if (this.id === 'real-collection') return new DOMRect(0, 5000 - window.scrollY, 1000, 600);
    if (this.hasAttribute('data-market-collection-reading-start'))
      return new DOMRect(0, 5050 - window.scrollY, 1000, 44);
    if (this.hasAttribute('data-market-layout-pending'))
      return new DOMRect(0, 700 - window.scrollY, 1000, 80);
    return new DOMRect();
  });
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
    callback(0);
    return 1;
  });
  vi.spyOn(window, 'scrollTo').mockImplementation((options: ScrollToOptions | number) => {
    if (typeof options === 'object') position(options.top ?? 0);
  });
  fetch = vi.fn(() => Promise.reject(new Error('Unexpected startup source IO')));
  vi.stubGlobal('fetch', fetch);
});

describe('whole-experiment query reading uses App without guessing a directory or report row', () => {
  const ETF = 'TEST:EXPERIMENT_READING';
  function experimentLocation(hash = '') {
    fixture.experimentHistory = true;
    saved({ sectionId: 'market-experiment', offset: 1800 }, `fixture:${ETF}`);
    const url = new URL('/?page=market', window.location.origin);
    url.searchParams.set('market_experiment_scope', 'fixture');
    url.searchParams.set('market_experiment_instrument', ETF);
    url.searchParams.set('market_observation_scope', 'fixture');
    url.searchParams.set('market_observation_instrument', ETF);
    url.searchParams.set('market_observation_kind', 'fixed');
    url.hash = hash;
    window.history.replaceState(null, '', url);
  }
  it('restores only a proven outgrown whole-section locator to the neutral title', () => {
    experimentLocation();
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(2760);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });
  it.each(['', 'market-experiment'])(
    'bounds a trusted reload at %s without inventing a new history entry',
    (hash) => {
      experimentLocation(hash);
      navigationType = 'reload';
      window.history.replaceState(
        { laicaiEntryId: KEY, laicaiEntryScrollKey: KEY, laicaiEntryScroll: 4500 },
        '',
        location.href,
      );
      mount();
      ready();
      tick();
      expect(window.scrollY).toBe(2760);
      expect(historyEntryKey(history.state)).toBe(KEY);
      expect(window.scrollTo).toHaveBeenCalledTimes(1);
    },
  );
  it.each(['real-sources', 'market-experiment'])(
    'gives the new explicit %s fragment priority over an older deep locator',
    (hash) => {
      experimentLocation(hash);
      mount();
      ready();
      tick();
      expect(window.scrollY).toBe(hash === 'real-sources' ? 4120 : 2720);
      expect(location.hash).toBe(`#${hash}`);
    },
  );
  it('waits for current summary and lazy-report layout without creating an extra request', () => {
    experimentLocation();
    fixture.experimentPending = true;
    mount();
    ready();
    tick(3000);
    expect(client.isFetching()).toBe(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    ready({ experimentPending: false });
    tick();
    expect(window.scrollY).toBe(2760);
  });
  it.each(['wheel', 'pointerdown', 'keydown'])(
    'keeps a user %s cancellation even when readiness arrives within five seconds',
    (event) => {
      experimentLocation();
      fixture.experimentPending = true;
      mount();
      ready();
      tick(100);
      position(700);
      fireEvent(window, new Event(event));
      ready({ experimentPending: false });
      tick(6000);
      expect(window.scrollY).toBe(700);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );
  it('never renews the original deadline or replaces a missing report with a top jump', () => {
    experimentLocation();
    fixture.experimentPending = true;
    position(450);
    mount();
    ready();
    tick(5100);
    ready({ experimentPending: false });
    tick(1000);
    expect(window.scrollY).toBe(450);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
});

describe('fresh query pages constrain only a proven outgrown reading locator', () => {
  function deepQuery() {
    saved({ sectionId: 'stock-distributions', offset: 1600 });
    fixture.queryHistory = true;
  }

  it('keeps a new document within the same query instead of landing in sources', () => {
    deepQuery();
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(3120);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe('');
  });

  it.each(['', '#stock-distributions'])(
    'bounds an exact reload entry %s only when the frozen query locator no longer fits',
    (hash) => {
      deepQuery();
      navigationType = 'reload';
      boundHistory(4400);
      window.history.replaceState(window.history.state, '', startupUrl().toString() + hash);
      mount();
      // A later mutable session write cannot replace the initial reading intent.
      saved({ sectionId: 'stock-sources', offset: 0 });
      ready();
      tick();
      expect(window.scrollY).toBe(3120);
      expect(window.scrollTo).toHaveBeenCalledTimes(1);
      expect(window.location.hash).toBe(hash);
      expect(historyEntryKey(window.history.state)).toBe(KEY);
    },
  );

  it('preserves a trusted zero even when a stale query locator was deeper', () => {
    deepQuery();
    navigationType = 'reload';
    boundHistory(0);
    position(450);
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(0);
  });

  it('does not constrain a trusted entry from a still-valid query locator', () => {
    fixture.queryHistory = true;
    saved({ sectionId: 'stock-distributions', offset: 40 });
    navigationType = 'reload';
    boundHistory(4400);
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(4400);
  });

  it('never replaces an explicit cold source fragment with an older deep query locator', () => {
    deepQuery();
    window.history.replaceState(null, '', startupUrl().toString() + '#stock-sources');
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(4120);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe('#stock-sources');
  });

  it.each(['', '#stock-distributions'])(
    'resolves a shrunken query before document-bottom clamping on reload %s',
    (hash) => {
      deepQuery();
      navigationType = 'reload';
      boundHistory(4400);
      window.history.replaceState(window.history.state, '', startupUrl().toString() + hash);
      Object.defineProperty(document.documentElement, 'scrollHeight', {
        configurable: true,
        value: 4000,
      });
      mount();
      ready();
      tick();
      expect(window.scrollY).toBe(3120);
      expect(window.scrollTo).toHaveBeenCalledTimes(1);
      expect(window.location.hash).toBe(hash);
    },
  );

  it.each(['wheel', 'pointerdown', 'keydown'])(
    'does not revive a query boundary after %s cancels startup reading',
    (event) => {
      deepQuery();
      mount();
      fireEvent(window, new Event(event));
      position(700);
      ready();
      tick(6000);
      expect(window.scrollY).toBe(700);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );
});
afterEach(() => {
  cleanup();
  client.clear();
  expect(fetch).not.toHaveBeenCalled();
  vi.stubGlobal('fetch', originalFetch);
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  Object.defineProperty(window, 'scrollY', scrollDescriptor);
  if (heightDescriptor)
    Object.defineProperty(document.documentElement, 'scrollHeight', heightDescriptor);
  else Reflect.deleteProperty(document.documentElement, 'scrollHeight');
  if (clientHeightDescriptor)
    Object.defineProperty(document.documentElement, 'clientHeight', clientHeightDescriptor);
  else Reflect.deleteProperty(document.documentElement, 'clientHeight');
  if (navigationDescriptor)
    Object.defineProperty(performance, 'getEntriesByType', navigationDescriptor);
  else Reflect.deleteProperty(performance, 'getEntriesByType');
});

describe('fragment-free initial market reading restoration', () => {
  it('restores the same-identity section once after asynchronous mount, without URL, focus or IO changes, including StrictMode replay', () => {
    mount(true);
    const href = window.location.href,
      key = historyEntryKey(window.history.state),
      length = window.history.length,
      storage = sessionStorage.getItem(MARKET_READING_POSITION_KEY);
    screen.getByRole('button', { name: '保留初始焦点' }).focus();
    const focus = document.activeElement;
    tick(300);
    expect(window.scrollTo).not.toHaveBeenCalled();
    ready();
    tick();
    expect(window.scrollY).toBe(2160);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    tick(6000);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.location.href).toBe(href);
    expect(window.location.hash).toBe('');
    expect(historyEntryKey(window.history.state)).toBe(key);
    expect(window.history.length).toBe(length);
    expect(document.activeElement).toBe(focus);
    expect(sessionStorage.getItem(MARKET_READING_POSITION_KEY)).toBe(storage);
    expect(client.getQueryCache().getAll()).toHaveLength(0);
  });

  it.each(['reload', 'back_forward'] as const)(
    'gives a verified same-entry top priority over the session section on %s',
    (type) => {
      navigationType = type;
      boundHistory(3500);
      mount();
      tick(300);
      expect(window.scrollTo).not.toHaveBeenCalled();
      ready();
      tick();
      expect(window.scrollY).toBe(3500);
      expect(window.scrollTo).toHaveBeenCalledTimes(1);
      expect(historyEntryKey(window.history.state)).toBe(KEY);
    },
  );

  it('retains an exact bound zero instead of falling through to the nonzero session locator', () => {
    navigationType = 'reload';
    boundHistory(0);
    position(450);
    fixture.visible = true;
    mount();
    tick();
    expect(window.scrollY).toBe(0);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('restores a trusted reload entry without a session locator after the root and lazy layout arrive', () => {
    navigationType = 'reload';
    boundHistory(3500);
    sessionStorage.removeItem(MARKET_READING_POSITION_KEY);
    fixture.layoutPending = true;
    mount();
    tick(300);
    expect(window.scrollTo).not.toHaveBeenCalled();
    ready();
    tick(300);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(MARKET_READING_POSITION_KEY)).toBeNull();
    ready({ layoutPending: false });
    tick();
    expect(window.scrollY).toBe(3500);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(historyEntryKey(window.history.state)).toBe(KEY);
  });

  it.each([
    ['new navigation', 'navigate', 3500, KEY],
    ['missing navigation timing', null, 3500, KEY],
    ['copied entry scroll key', 'reload', 3500, OTHER_KEY],
    ['string top', 'reload', '3500', KEY],
    ['negative top', 'reload', -1, KEY],
    ['infinite top', 'reload', Infinity, KEY],
    ['out-of-bound top', 'reload', 10_000_001, KEY],
  ] as const)('uses only the session locator for %s', (_, type, top, scrollKey) => {
    navigationType = type;
    boundHistory(top, KEY, scrollKey);
    fixture.visible = true;
    mount();
    tick();
    expect(window.scrollY).toBe(2160);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('does not arm a top fallback when neither trusted entry nor session locator exists', () => {
    sessionStorage.removeItem(MARKET_READING_POSITION_KEY);
    boundHistory(3500);
    position(450);
    fixture.visible = true;
    mount();
    tick(6000);
    expect(window.scrollY).toBe(450);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it.each(['malformed', 'foreign-scope'] as const)(
    'ignores %s session data instead of restoring another reading identity',
    (kind) => {
      if (kind === 'malformed') sessionStorage.setItem(MARKET_READING_POSITION_KEY, '{broken');
      else saved({ sectionId: 'stock-financials', offset: 40 }, `fixture:${ID}`);
      position(450);
      fixture.visible = true;
      mount();
      tick(6000);
      expect(window.scrollY).toBe(450);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it('does not let a later default-identity canonicalization arm an implicit initial selection', () => {
    window.history.replaceState(null, '', '/?page=market');
    mount();
    ready();
    tick(6000);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('rejects conflicting paired selection identities despite a valid saved stock reading', () => {
    const url = startupUrl();
    url.searchParams.set('market_observation_instrument', 'XSHG:600000');
    window.history.replaceState(null, '', url);
    fixture.visible = true;
    mount();
    tick(6000);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it.each(['#', '#unknown-section', '#%ZZ'])(
    'never treats explicit %s as a fragment-free document',
    (hash) => {
      window.history.replaceState(null, '', startupUrl().toString() + hash);
      fixture.visible = true;
      mount();
      const href = window.location.href;
      tick(6000);
      expect(window.scrollTo).not.toHaveBeenCalled();
      expect(window.location.href).toBe(href);
    },
  );

  it('does not arm real-market startup restoration in demo mode', () => {
    sessionStorage.setItem('laicai.mode', '"demo"');
    mount();
    ready();
    tick(6000);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('waits for an existing query, preserves the old locator through temporary scroll, and uses final header geometry', () => {
    const finish = pendingQuery(),
      original = sessionStorage.getItem(MARKET_READING_POSITION_KEY);
    const startRead = vi.spyOn(client, 'fetchQuery');
    mount();
    ready();
    position(1000, true);
    tick(300);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(MARKET_READING_POSITION_KEY)).toBe(original);
    fixture.sectionTop = 2500;
    fixture.header = 120;
    finish();
    tick();
    expect(window.scrollY).toBe(2420);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(startRead).not.toHaveBeenCalled();
    expect(client.getQueryCache().getAll()).toHaveLength(1);
  });

  it('waits for the visible lazy layout marker even when all queries are idle', () => {
    fixture.visible = true;
    fixture.layoutPending = true;
    mount();
    tick(300);
    expect(client.isFetching()).toBe(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    fixture.sectionTop += 237.25;
    ready({ layoutPending: false });
    tick();
    expect(window.scrollY).toBe(2397.25);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it.each(['missing', 'withdrawn'] as const)(
    'never forces top or revives a %s target after the fixed deadline',
    (kind) => {
      position(450);
      mount();
      if (kind === 'withdrawn') ready();
      ready({ hasSection: false });
      tick(5100);
      expect(window.scrollY).toBe(450);
      expect(window.scrollTo).not.toHaveBeenCalled();
      ready({ hasSection: true });
      tick(1000);
      expect(window.scrollY).toBe(450);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it('accepts a real child-hook addition of the previously absent namespace without changing existing fields', () => {
    const url = startupUrl('experiment');
    url.searchParams.set('existing', 'kept');
    window.history.replaceState(null, '', url);
    fixture.visible = true;
    mount();
    const key = historyEntryKey(window.history.state),
      length = window.history.length;
    tick();
    expect(window.scrollY).toBe(2160);
    const params = new URLSearchParams(window.location.search);
    expect(params.get('existing')).toBe('kept');
    expect(params.get('market_observation_instrument')).toBe(ID);
    expect(params.get('market_observation_kind')).toBe('fixed');
    expect(window.location.hash).toBe('');
    expect(historyEntryKey(window.history.state)).toBe(key);
    expect(window.history.length).toBe(length);
  });

  it('does not renew its five-second deadline after a delayed canonical namespace addition', () => {
    window.history.replaceState(null, '', startupUrl('experiment'));
    const finish = pendingQuery();
    position(450);
    mount();
    tick(3000);
    ready();
    tick(2050);
    finish();
    tick(3000);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.scrollY).toBe(450);
  });

  it('does not treat a changed original query parameter as canonical completion', () => {
    const url = startupUrl();
    url.searchParams.set('existing', 'original');
    window.history.replaceState(null, '', url);
    mount();
    const changed = new URL(window.location.href);
    changed.searchParams.set('existing', 'changed');
    window.history.replaceState(window.history.state, '', changed);
    fireEvent(window, new Event('laicai:market-experiment-selection'));
    ready();
    tick(6000);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it.each(['wheel', 'pointerdown', 'keydown'])(
    'keeps %s cancellation when the delayed real hooks subsequently canonicalize',
    (event) => {
      window.history.replaceState(null, '', startupUrl('experiment'));
      mount();
      tick(100);
      fireEvent(window, new Event(event));
      ready();
      tick(6000);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it.each(['page', 'mode'] as const)(
    'cancels before a %s change rather than restoring hidden market content',
    (change) => {
      mount();
      if (change === 'page') fireEvent.click(screen.getByRole('button', { name: /^策略$/ }));
      else {
        fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
        fireEvent.change(screen.getByRole('combobox', { name: '数据模式' }), {
          target: { value: 'demo' },
        });
      }
      const calls = vi.mocked(window.scrollTo).mock.calls.length;
      ready();
      tick(6000);
      expect(window.scrollTo).toHaveBeenCalledTimes(calls);
    },
  );

  it('gives a real different history entry priority over the original startup locator', () => {
    mount();
    pushHistoryEntry(startupUrl(), { laicaiEntryScroll: 2345 });
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    tick();
    ready();
    tick(6000);
    expect(window.scrollY).toBe(2345);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('leaves an explicit native anchor activation under browser control', async () => {
    mount();
    fireEvent.click(screen.getByRole('link', { name: '原生来源锚点' }));
    ready();
    await act(async () => vi.advanceTimersByTimeAsync(6000));
    expect(window.location.hash).toBe('#stock-sources');
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('does not reuse the original stock startup locator after a different instrument was explicitly selected', () => {
    mount();
    act(() => activateMarketInstrument('fixture', 'TEST:OTHER'));
    ready();
    tick(6000);
    expect(window.scrollY).toBe(520);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.location.search).toContain('TEST%3AOTHER');
  });
});

describe('expanded latest-task reading participates in the existing App owner', () => {
  const ETF = 'TEST:RUN_READING';
  function collectionLocation(hash = '') {
    fixture.collectionHistory = true;
    saved({ sectionId: 'real-collection', offset: 1600 }, `fixture:${ETF}`);
    const url = new URL('/?page=market', window.location.origin);
    url.searchParams.set('market_experiment_scope', 'fixture');
    url.searchParams.set('market_experiment_instrument', ETF);
    url.searchParams.set('market_observation_scope', 'fixture');
    url.searchParams.set('market_observation_instrument', ETF);
    url.searchParams.set('market_observation_kind', 'fixed');
    url.hash = hash;
    window.history.replaceState(null, '', url);
  }

  it('restores a newly shorter task list to its expanded toggle, not the old deep row', () => {
    collectionLocation();
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(4970);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe('');
  });

  it('waits for global status layout even with no instrument-specific request in flight', () => {
    collectionLocation();
    fixture.collectionPending = true;
    mount();
    ready();
    tick(3000);
    expect(client.isFetching()).toBe(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    ready({ collectionPending: false });
    tick();
    expect(window.scrollY).toBe(4970);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('bounds a trusted reloaded task position using the frozen collection locator', () => {
    collectionLocation();
    navigationType = 'reload';
    window.history.replaceState(
      { laicaiEntryId: KEY, laicaiEntryScrollKey: KEY, laicaiEntryScroll: 6400 },
      '',
      window.location.href,
    );
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(4970);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('does not let an old task locator replace a new explicit source fragment', () => {
    collectionLocation('real-sources');
    mount();
    ready();
    tick();
    expect(window.scrollY).toBe(4120);
    expect(window.location.hash).toBe('#real-sources');
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('accepts a direct collection fragment independently of primary navigation and waits for its layout', () => {
    collectionLocation('real-collection');
    fixture.collectionPending = true;
    mount();
    ready();
    tick(1000);
    expect(client.isFetching()).toBe(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    ready({ collectionPending: false });
    tick();
    expect(window.scrollY).toBe(4920);
    expect(window.location.hash).toBe('#real-collection');
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it.each(['wheel', 'pointerdown', 'keydown'])(
    'cancels pending global task layout recovery on actual %s input',
    (event) => {
      collectionLocation();
      fixture.collectionPending = true;
      mount();
      ready();
      tick(100);
      position(600);
      fireEvent(window, new Event(event));
      ready({ collectionPending: false });
      tick(6000);
      expect(window.scrollY).toBe(600);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it('keeps the original five-second deadline and never turns late task readiness into a top jump', () => {
    collectionLocation();
    fixture.collectionPending = true;
    position(450);
    mount();
    ready();
    tick(5100);
    ready({ collectionPending: false });
    tick(1000);
    expect(window.scrollY).toBe(450);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
});
