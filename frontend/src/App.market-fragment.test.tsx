import { StrictMode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { historyEntryKey, pushHistoryEntry } from './navigation-history';
import { activateMarketInstrument } from './market/market-context-selection';
import { MARKET_EXPERIMENT_STORAGE_KEY } from './market/experiment-selection';

const fixture = vi.hoisted(() => ({
  visible: false,
  sectionTop: 2200,
  header: 80,
  layoutPending: false,
}));
vi.mock('./market/CatalogWatchlist', async () => {
  const { useSyncExternalStore } = await import('react');
  const { useMarketStrategySelection } = await import('./market/market-strategy-selection');
  const { useMarketExperimentSelection } = await import('./market/experiment-selection');
  const subscribe = (notify: () => void) => {
    const events = ['fragment-fixture-ready', 'popstate', 'laicai:market-experiment-selection'];
    events.forEach((event) => window.addEventListener(event, notify));
    return () => events.forEach((event) => window.removeEventListener(event, notify));
  };
  function Article({ id }: { id: string }) {
    const scope = id.startsWith('TEST:') ? 'fixture' : 'real';
    // Use the real hooks: their child passive effects can canonicalize before
    // App's parent effects install the normal location listeners.
    useMarketStrategySelection(scope, id);
    useMarketExperimentSelection(scope, id);
    return (
      <article
        className="stock-market"
        data-market-reading-scope={scope}
        data-market-reading-instrument={id}
      >
        {fixture.layoutPending && <div data-market-layout-pending="true">正在准备图表</div>}
        <section id="stock-financials" style={{ scrollMarginTop: 158 }}>
          异步报告期财务
        </section>
      </article>
    );
  }
  return {
    CatalogWatchlist: () => {
      const snapshot = useSyncExternalStore(subscribe, () =>
        JSON.stringify([fixture.visible, fixture.layoutPending, window.location.search]),
      );
      const [, , search] = JSON.parse(snapshot) as [boolean, boolean, string];
      const params = new URLSearchParams(search);
      const id =
        params.get('market_experiment_instrument') ??
        params.get('market_observation_instrument') ??
        'XSHG:600519';
      return (
        <div className="real-market">
          <a href="#stock-financials">原生财务锚点</a>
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
const scrollDescriptor = Object.getOwnPropertyDescriptor(window, 'scrollY')!;
const heightDescriptor = Object.getOwnPropertyDescriptor(document.documentElement, 'scrollHeight');
let client: QueryClient;
let navigationType = 'navigate';
function position(top: number) {
  Object.defineProperty(window, 'scrollY', { configurable: true, value: top });
}
function initialUrl(namespaces: 'both' | 'experiment' | 'strategy' = 'both') {
  const url = new URL('/?page=market', window.location.origin);
  if (namespaces !== 'strategy') {
    url.searchParams.set('market_experiment_scope', 'real');
    url.searchParams.set('market_experiment_instrument', ID);
  }
  if (namespaces !== 'experiment') {
    url.searchParams.set('market_observation_scope', 'real');
    url.searchParams.set('market_observation_instrument', ID);
    url.searchParams.set('market_observation_kind', 'fixed');
  }
  url.hash = 'stock-financials';
  return url;
}
function mount(strict = false) {
  client ??= new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  const app = (
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  );
  return render(strict ? <StrictMode>{app}</StrictMode> : app);
}
function ready() {
  fixture.visible = true;
  fireEvent(window, new Event('fragment-fixture-ready'));
}
function tick(ms = 50) {
  act(() => vi.advanceTimersByTime(ms));
}
function pendingQuery() {
  // Model an already running source-independent read, without any HTTP request.
  const query = client.getQueryCache().build(client, { queryKey: ['profile', ID] });
  query.setState({ status: 'pending', fetchStatus: 'fetching' });
  return () => query.setState({ status: 'success', fetchStatus: 'idle', data: 'done' });
}
beforeEach(() => {
  vi.useFakeTimers();
  navigationType = 'navigate';
  Object.defineProperty(performance, 'getEntriesByType', {
    configurable: true,
    value: () => [{ type: navigationType }],
  });
  sessionStorage.clear();
  localStorage.clear();
  sessionStorage.setItem('laicai.mode', '"real"');
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  fixture.visible = false;
  fixture.layoutPending = false;
  fixture.sectionTop = 2200;
  fixture.header = 80;
  window.history.replaceState(null, '', initialUrl());
  position(0);
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    configurable: true,
    value: 10_000,
  });
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    if (this.classList.contains('site-header')) return new DOMRect(0, 0, 1000, fixture.header);
    if (this.classList.contains('stock-market'))
      return new DOMRect(0, 600 - window.scrollY, 1000, 6500);
    if (this.id === 'stock-financials')
      return new DOMRect(0, fixture.sectionTop - window.scrollY, 1000, 1200);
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
});
afterEach(() => {
  cleanup();
  client.clear();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  Object.defineProperty(window, 'scrollY', scrollDescriptor);
  if (heightDescriptor)
    Object.defineProperty(document.documentElement, 'scrollHeight', heightDescriptor);
  else Reflect.deleteProperty(document.documentElement, 'scrollHeight');
});

describe('initial market document fragment restoration', () => {
  it('waits for the actual asynchronous target and aligns once using its scroll margin, without changing location or focus', () => {
    mount();
    const href = window.location.href,
      key = historyEntryKey(window.history.state),
      length = window.history.length,
      focus = document.activeElement;
    tick(300);
    expect(window.scrollTo).not.toHaveBeenCalled();
    ready();
    tick();
    expect(window.scrollY).toBe(2042);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    tick(6000);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.location.href).toBe(href);
    expect(historyEntryKey(window.history.state)).toBe(key);
    expect(window.history.length).toBe(length);
    expect(document.activeElement).toBe(focus);
  });

  it('waits for already running reads and uses their final geometry without starting another query', () => {
    const finish = pendingQuery();
    mount();
    ready();
    tick(300);
    expect(window.scrollTo).not.toHaveBeenCalled();
    fixture.sectionTop += 300;
    finish();
    tick();
    expect(window.scrollY).toBe(2342);
    expect(client.getQueryCache().getAll()).toHaveLength(1);
  });

  it('waits for an already pending lazy chart layout even after every query is idle', () => {
    fixture.visible = true;
    fixture.layoutPending = true;
    mount();
    tick(300);
    expect(client.isFetching()).toBe(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    fixture.sectionTop += 237.25;
    fixture.layoutPending = false;
    fireEvent(window, new Event('fragment-fixture-ready'));
    tick();
    expect(window.scrollY).toBe(2279.25);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it.each(['reload', 'back_forward'])(
    'preserves a verified same-entry later reading position on %s instead of replaying its old hash',
    (type) => {
      navigationType = type;
      const key = '11111111-1111-4111-8111-111111111111';
      window.history.replaceState(
        { laicaiEntryId: key, laicaiEntryScrollKey: key, laicaiEntryScroll: 3500 },
        '',
        initialUrl('experiment'),
      );
      mount();
      tick(300);
      expect(window.scrollTo).not.toHaveBeenCalled();
      ready(); // Also performs the actual child-hook canonical replacement.
      tick();
      expect(window.scrollY).toBe(3500);
      expect(window.location.hash).toBe('#stock-financials');
      expect(historyEntryKey(window.history.state)).toBe(key);
      expect(window.scrollTo).toHaveBeenCalledTimes(1);
    },
  );

  it('keeps zero as a valid saved reload position rather than treating it as missing', () => {
    navigationType = 'reload';
    const key = '11111111-1111-4111-8111-111111111111';
    window.history.replaceState(
      { laicaiEntryId: key, laicaiEntryScrollKey: key, laicaiEntryScroll: 0 },
      '',
      initialUrl(),
    );
    fixture.visible = true;
    mount();
    tick();
    expect(window.scrollY).toBe(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it.each([
    ['new navigate', 'navigate', 3500, true],
    ['unbound copied entry scroll', 'reload', 3500, false],
    ['string scroll', 'reload', '3500', true],
    ['negative scroll', 'reload', -1, true],
    ['infinite scroll', 'reload', Infinity, true],
  ] as const)('does not let %s override an explicit initial fragment', (_, type, top, bound) => {
    navigationType = type;
    const key = '11111111-1111-4111-8111-111111111111';
    window.history.replaceState(
      {
        laicaiEntryId: key,
        laicaiEntryScrollKey: bound ? key : '22222222-2222-4222-8222-222222222222',
        laicaiEntryScroll: top,
      },
      '',
      initialUrl(),
    );
    fixture.visible = true;
    mount();
    tick();
    expect(window.scrollY).toBe(2042);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('retains the initial intent across a real child strategy-hook canonical replacement that precedes the parent listeners', () => {
    window.history.replaceState(null, '', initialUrl('experiment'));
    fixture.visible = true;
    mount();
    tick();
    expect(window.scrollY).toBe(2042);
    expect(new URLSearchParams(window.location.search).get('market_observation_kind')).toBe(
      'fixed',
    );
    expect(window.location.hash).toBe('#stock-financials');
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('also accepts a later real child experiment-hook replacement only for a previously absent namespace', () => {
    window.history.replaceState(null, '', initialUrl('strategy'));
    localStorage.setItem(
      MARKET_EXPERIMENT_STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [`real:${ID}`]: {
            scope: 'real',
            instrumentId: ID,
            accountId: '11111111-1111-4111-8111-111111111111',
            releaseId: '22222222-2222-4222-8222-222222222222',
            includeArchived: false,
          },
        },
      }),
    );
    mount();
    tick(300);
    ready();
    tick();
    expect(window.scrollY).toBe(2042);
    expect(new URLSearchParams(window.location.search).get('market_experiment_account')).toBe(
      '11111111-1111-4111-8111-111111111111',
    );
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('does not restart the five-second deadline after canonicalization changes search', () => {
    window.history.replaceState(null, '', initialUrl('experiment'));
    const finish = pendingQuery();
    mount();
    tick(3000);
    ready(); // The real child hook adds the previously absent strategy namespace.
    tick(2050);
    finish();
    tick(3000);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it.each(['wheel', 'pointerdown', 'keydown'])(
    'keeps a %s cancellation even when the delayed article later mounts and canonicalizes',
    (event) => {
      window.history.replaceState(null, '', initialUrl('experiment'));
      mount();
      tick(100);
      fireEvent(window, new Event(event));
      ready();
      tick(6000);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it('never jumps to the page top or retries after a missing or withdrawn target deadline', () => {
    position(450);
    mount();
    tick(5100);
    expect(window.scrollY).toBe(450);
    expect(window.scrollTo).not.toHaveBeenCalled();
    ready();
    tick(1000);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('does not correct a native browser position that is already aligned', () => {
    fixture.visible = true;
    position(2042);
    mount();
    tick(5100);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.scrollY).toBe(2042);
  });

  it('honors a taller live header and native end-of-document clamping', () => {
    fixture.visible = true;
    fixture.header = 190;
    Object.defineProperty(document.documentElement, 'scrollHeight', {
      configurable: true,
      value: 2600,
    });
    mount();
    tick();
    expect(window.scrollY).toBe(2600 - window.innerHeight);
  });

  it.each(['unrelated', 'changed-hash', 'changed-existing-identity'])(
    'does not treat %s same-entry edits as automatic canonical completion',
    (change) => {
      mount();
      tick(100);
      const next = new URL(window.location.href);
      if (change === 'unrelated') next.searchParams.set('unrelated', 'new');
      if (change === 'changed-hash') next.hash = 'stock%2Dfinancials';
      if (change === 'changed-existing-identity')
        next.searchParams.set('market_experiment_instrument', 'XSHG:600000');
      window.history.replaceState(window.history.state, '', next);
      fireEvent(window, new Event('laicai:market-experiment-selection'));
      ready();
      tick(6000);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it('gives an actual different history entry precedence over initial fragment intent', () => {
    mount();
    pushHistoryEntry(initialUrl(), { laicaiEntryScroll: 2345 });
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    tick();
    ready();
    tick(6000);
    expect(window.scrollY).toBe(2345);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('cancels initial intent when navigating away rather than scrolling a hidden Activity', () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: /^策略$/ }));
    const calls = vi.mocked(window.scrollTo).mock.calls.length;
    ready();
    tick(6000);
    expect(window.scrollTo).toHaveBeenCalledTimes(calls);
    expect(window.location.search).toContain('page=strategies');
  });

  it('keeps native same-fragment clicks under browser control', async () => {
    mount();
    fireEvent.click(screen.getByRole('link', { name: '原生财务锚点' }));
    ready();
    await act(async () => vi.advanceTimersByTimeAsync(6000));
    expect(window.location.hash).toBe('#stock-financials');
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('does not treat an explicit instrument change as continuation of the cold fragment', () => {
    mount();
    act(() => activateMarketInstrument('fixture', 'TEST:OTHER'));
    ready();
    tick(6000);
    expect(window.location.hash).toBe('');
    expect(window.scrollY).toBe(520); // New instrument start, never old financial section.
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('does not recreate initial intent on StrictMode effect cleanup and replay', () => {
    window.history.replaceState(null, '', initialUrl('experiment'));
    fixture.visible = true;
    mount(true);
    tick(6000);
    expect(window.scrollY).toBe(2042);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });
});
