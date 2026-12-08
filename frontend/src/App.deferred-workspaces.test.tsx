import * as React from 'react';
import * as ReactQuery from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

type Kind = 'strategy' | 'simulation' | 'release' | 'prediction' | 'rule';
type Props = Record<string, unknown>;
type Payload = Record<string, React.ComponentType<Props>>;
const paths = {
  strategy: './strategies/StrategyWorkspace',
  simulation: './execution/SimulationWorkspace',
  release: './strategies/ReleaseFocus',
  prediction: './strategies/PredictionFocus',
  rule: './strategies/MarketRuleFocus',
} as const;
const exports = {
  strategy: 'StrategyWorkspace',
  simulation: 'SimulationWorkspace',
  release: 'ReleaseFocus',
  prediction: 'PredictionFocus',
  rule: 'MarketRuleFocus',
} as const;
const kinds = Object.keys(paths) as Kind[];
const releaseId = '11111111-1111-4111-8111-111111111111';
const context = `v1:${'a'.repeat(64)}:none:1`;
const privateError = 'PRIVATE_DEFERRED_MODULE_URL_AND_DIAGNOSTIC';
const originalFetch = globalThis.fetch;
const scrollDescriptor = Object.getOwnPropertyDescriptor(window, 'scrollY');
const heightDescriptor = Object.getOwnPropertyDescriptor(document.documentElement, 'scrollHeight');
const clients: ReactQuery.QueryClient[] = [];
let scrollY = 0;

beforeEach(() => {
  vi.resetModules();
  // Isolate App's module-level lazy values, never duplicate React dispatchers or
  // the QueryClient context used by the real Testing Library renderer.
  vi.doMock('react', () => React);
  vi.doMock('@tanstack/react-query', () => ReactQuery);
  vi.doMock('./market/CatalogWatchlist', () => ({
    CatalogWatchlist: () => <div data-testid="resident-market">resident market</div>,
  }));
  vi.doMock('./platform/SystemAlerts', () => ({
    SystemAlerts: () => <span data-testid="resident-alerts">current alerts</span>,
  }));
  vi.doMock('./platform/ApiRuntimeStatus', () => ({ ApiRuntimeStatus: () => null }));
  vi.doMock('./market/PriceChart', () => ({ default: () => null }));
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('UNEXPECTED_DEFERRED_TEST_NETWORK'))),
  );
  sessionStorage.setItem('laicai.mode', '"real"');
  window.history.replaceState(null, '', '/?page=market');
  scrollY = 0;
  Object.defineProperty(window, 'scrollY', { configurable: true, get: () => scrollY });
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    configurable: true,
    get: () => (document.querySelector('[data-testid^="workspace-"]') ? 6000 : 300),
  });
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) =>
    window.setTimeout(() => callback(performance.now()), 0),
  );
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation((handle) => clearTimeout(handle));
  vi.spyOn(window, 'scrollTo').mockImplementation((value: ScrollToOptions | number) => {
    const requested = typeof value === 'number' ? value : (value.top ?? 0);
    scrollY = Math.max(
      0,
      Math.min(requested, document.documentElement.scrollHeight - window.innerHeight),
    );
  });
});

afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  for (const path of [
    ...Object.values(paths),
    './market/CatalogWatchlist',
    './platform/SystemAlerts',
    './platform/ApiRuntimeStatus',
    './market/PriceChart',
    'react',
    '@tanstack/react-query',
  ])
    vi.doUnmock(path);
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
  vi.useRealTimers();
  if (scrollDescriptor) Object.defineProperty(window, 'scrollY', scrollDescriptor);
  if (heightDescriptor)
    Object.defineProperty(document.documentElement, 'scrollHeight', heightDescriptor);
  else Reflect.deleteProperty(document.documentElement, 'scrollHeight');
});

async function fixture() {
  const slots = Object.fromEntries(
    kinds.map((kind) => {
      let resolve!: (value: Payload) => void;
      let reject!: (error: unknown) => void;
      const promise = new Promise<Payload>((accept, refuse) => {
        resolve = accept;
        reject = refuse;
      });
      // Old eager App imports are deliberately allowed to finish preparation.
      // The gate is armed only afterward; no import/setup timeout counts as red.
      void promise.catch(() => undefined);
      const listeners = new Set<() => void>();
      const slot = {
        held: false,
        promise,
        resolve,
        reject,
        mounted: vi.fn(),
        received: [] as Props[],
        listeners,
        module: {} as Payload,
        imported: vi.fn<() => Payload | Promise<Payload>>(),
      };
      function Business(props: Props) {
        const pending = React.useSyncExternalStore(
          React.useCallback((notify: () => void) => {
            listeners.add(notify);
            return () => listeners.delete(notify);
          }, []),
          () => slot.held,
        );
        const [draft, setDraft] = React.useState('unchanged draft');
        const [instance] = React.useState(() => crypto.randomUUID());
        const initialProps = React.useRef(props);
        React.useEffect(() => {
          if (!pending) slot.mounted(initialProps.current);
        }, [pending]);
        if (pending)
          return <div data-testid="old-eager-short-layout">module layout not available</div>;
        slot.received.push(props);
        return (
          <section data-testid={`workspace-${kind}`} data-instance={instance}>
            <h1>{kind} business</h1>
            <label>
              local draft
              <input value={draft} onChange={(event) => setDraft(event.target.value)} />
            </label>
          </section>
        );
      }
      slot.module = { [exports[kind]]: Business };
      slot.imported.mockImplementation(() => (slot.held ? promise : slot.module));
      vi.doMock(paths[kind], slot.imported);
      return [kind, slot];
    }),
  ) as Record<
    Kind,
    {
      held: boolean;
      promise: Promise<Payload>;
      resolve: (value: Payload) => void;
      reject: (error: unknown) => void;
      mounted: ReturnType<typeof vi.fn>;
      received: Props[];
      listeners: Set<() => void>;
      module: Payload;
      imported: ReturnType<typeof vi.fn<() => Payload | Promise<Payload>>>;
    }
  >;
  const { App } = await import('./App');
  const client = new ReactQuery.QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const mount = () =>
    render(
      <ReactQuery.QueryClientProvider client={client}>
        <App />
      </ReactQuery.QueryClientProvider>,
    );
  return {
    slots,
    client,
    mount,
    hold(kind: Kind) {
      slots[kind].held = true;
    },
    async resolve(kind: Kind) {
      await act(async () => {
        const slot = slots[kind];
        slot.held = false;
        slot.listeners.forEach((notify) => notify());
        slot.resolve(slot.module);
        await slot.promise;
      });
    },
    async reject(kind: Kind) {
      await act(async () => {
        slots[kind].reject(new Error(privateError));
        await slots[kind].promise.catch(() => undefined);
      });
    },
  };
}

function location(search: string, mode: 'real' | 'demo' = 'real') {
  sessionStorage.setItem('laicai.mode', JSON.stringify(mode));
  window.history.replaceState(null, '', search);
}
function navigate(name: '市场' | '策略' | '模拟盘') {
  fireEvent.click(
    within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', { name }),
  );
}
function tick(ms = 50) {
  act(() => vi.advanceTimersByTime(ms));
}
function onlyImported(view: Awaited<ReturnType<typeof fixture>>, target: Kind) {
  for (const kind of kinds)
    expect(view.slots[kind].imported, kind).toHaveBeenCalledTimes(kind === target ? 1 : 0);
}
const legal: { kind: Kind; url: string; props: Props }[] = [
  {
    kind: 'strategy',
    url: '/?page=strategies&strategy_scope=fixture',
    props: {
      overviewScope: 'fixture',
      onBack: expect.any(Function),
      onLeaveGuard: expect.any(Function),
    },
  },
  {
    kind: 'simulation',
    url: '/?page=simulation',
    props: { onBack: expect.any(Function) },
  },
  {
    kind: 'release',
    url: `/?page=strategies&release=${releaseId}&release_scope=fixture&release_instrument=TEST:DEFERRED`,
    props: {
      releaseId,
      scope: 'fixture',
      instrumentId: 'TEST:DEFERRED',
      onBack: expect.any(Function),
    },
  },
  {
    kind: 'prediction',
    url: `/?page=strategies&prediction_release=${releaseId}&prediction_scope=backfill&prediction_mode=fixture`,
    props: { releaseId, scope: 'backfill', mode: 'fixture' },
  },
  {
    kind: 'rule',
    url: `/?page=strategies&market_strategy=ma-5-20&market_instrument=XSHG:510300&market_mode=real&market_context=${context}`,
    props: { instrumentId: 'XSHG:510300', scope: 'real', context, onBack: expect.any(Function) },
  },
];

describe('App deferred workspaces preserve branch guards and the one scroll owner', () => {
  it('imports no business module on market, invalid scope, invalid focus or a mode mismatch', async () => {
    const view = await fixture();
    const cases: [string, 'real' | 'demo'][] = [
      ['/?page=market', 'real'],
      ['/?page=strategies&strategy_scope=unknown', 'real'],
      ['/?page=strategies&strategy_scope=real&strategy_scope=fixture', 'real'],
      [
        `/?page=strategies&release=${releaseId}&release_scope=real&release_instrument=TEST:BAD`,
        'real',
      ],
      [
        `/?page=strategies&release=${releaseId}&release_scope=real&release_instrument=XSHG:510300`,
        'demo',
      ],
      [
        `/?page=strategies&prediction_release=${releaseId}&prediction_scope=formal&prediction_mode=real`,
        'demo',
      ],
    ];
    for (const [url, mode] of cases) {
      location(url, mode);
      const mounted = view.mount();
      await act(async () => {});
      for (const kind of kinds)
        expect(view.slots[kind].imported, `${url}: ${kind}`).not.toHaveBeenCalled();
      expect(globalThis.fetch).not.toHaveBeenCalled();
      mounted.unmount();
    }
  });

  it.each(legal)(
    'imports only the valid $kind branch and preserves its exact props',
    async ({ kind, url, props }) => {
      const view = await fixture();
      location(url);
      view.mount();
      await screen.findByTestId(`workspace-${kind}`);
      onlyImported(view, kind);
      expect(view.slots[kind].received.at(-1)).toEqual(
        kind === 'release'
          ? { ...props, report: undefined, onReportChange: expect.any(Function) }
          : kind === 'simulation'
            ? { ...props, onLeaveGuard: expect.any(Function) }
            : props,
      );
      expect(view.slots[kind].mounted).toHaveBeenCalledTimes(1);
      expect(globalThis.fetch).not.toHaveBeenCalled();
    },
  );

  it('does not mount business effects when a pending module resolves after return to market', async () => {
    const view = await fixture();
    view.hold('strategy');
    view.mount();
    navigate('策略');
    await act(async () => {});
    expect(screen.queryByTestId('workspace-strategy')).not.toBeInTheDocument();
    expect(view.slots.strategy.mounted).not.toHaveBeenCalled();
    navigate('市场');
    await view.resolve('strategy');
    expect(screen.getByTestId('resident-market')).toBeVisible();
    expect(screen.queryByTestId('workspace-strategy')).not.toBeInTheDocument();
    expect(view.slots.strategy.mounted).not.toHaveBeenCalled();
    onlyImported(view, 'strategy');
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('keeps module rejection static, local and independent of existing market caches', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await fixture();
    const key = ['service', 'independent-market', 'XSHG:510300'];
    const sentinel = { original: 'current market evidence' };
    view.client.setQueryData(key, sentinel);
    view.hold('strategy');
    view.mount();
    navigate('策略');
    await act(async () => {});
    await view.reject('strategy');
    const notice = await screen.findByRole('alert');
    expect(notice).not.toHaveTextContent(privateError);
    expect(document.body).not.toHaveTextContent(privateError);
    expect(notice).toHaveTextContent(/保存.*编辑|编辑.*保存/);
    expect(screen.getByTestId('resident-alerts')).toBeVisible();
    expect(view.client.getQueryData(key)).toBe(sentinel);
    expect(view.slots.strategy.mounted).not.toHaveBeenCalled();
    onlyImported(view, 'strategy');
  });

  it('updates overview scope without remounting the dirty StrategyWorkspace instance', async () => {
    const view = await fixture();
    location('/?page=strategies&strategy_scope=real');
    view.mount();
    const workspace = await screen.findByTestId('workspace-strategy');
    const instance = workspace.getAttribute('data-instance');
    const input = screen.getByRole('textbox', { name: 'local draft' });
    fireEvent.change(input, { target: { value: 'unsaved local draft' } });
    window.history.replaceState(
      window.history.state,
      '',
      '/?page=strategies&strategy_scope=fixture',
    );
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    await act(async () => {});
    expect(screen.getByTestId('workspace-strategy')).toBe(workspace);
    expect(workspace).toHaveAttribute('data-instance', instance);
    expect(screen.getByRole('textbox', { name: 'local draft' })).toBe(input);
    expect(input).toHaveValue('unsaved local draft');
    expect(view.slots.strategy.received.at(-1)?.overviewScope).toBe('fixture');
    expect(view.slots.strategy.mounted).toHaveBeenCalledTimes(1);
    onlyImported(view, 'strategy');
  });

  async function pendingScroll() {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
    const view = await fixture();
    location('/?page=market');
    window.history.replaceState(
      { laicaiPageScroll: { market: 0, strategies: 2200, simulation: 0 } },
      '',
      window.location.href,
    );
    // A hidden market observer is not readiness for the secondary module.
    const hidden = view.client
      .getQueryCache()
      .build(view.client, { queryKey: ['service', 'hidden-market'] });
    hidden.setState({ status: 'pending', fetchStatus: 'fetching' });
    view.hold('strategy');
    view.mount();
    navigate('策略');
    await act(async () => {});
    tick(100);
    return view;
  }

  it('waits beyond a short pending layout then restores the saved secondary top exactly once', async () => {
    const view = await pendingScroll();
    expect(document.documentElement.scrollHeight).toBe(300);
    expect(window.scrollTo).not.toHaveBeenCalled();
    await view.resolve('strategy');
    tick(50);
    expect(screen.getByTestId('workspace-strategy')).toBeVisible();
    expect(window.scrollY).toBe(2200);
    expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 2200, behavior: 'instant' });
    tick(500);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('does not reclaim scroll after pointer input cancels the pending secondary restore', async () => {
    const view = await pendingScroll();
    fireEvent.pointerDown(document.body);
    vi.mocked(window.scrollTo).mockClear();
    scrollY = 17;
    await view.resolve('strategy');
    tick(5500);
    expect(screen.getByTestId('workspace-strategy')).toBeVisible();
    expect(window.scrollY).toBe(17);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('expires the original five-second restore before a late module can produce a jump', async () => {
    const view = await pendingScroll();
    tick(5001);
    vi.mocked(window.scrollTo).mockClear();
    scrollY = 19;
    await view.resolve('strategy');
    tick(500);
    expect(screen.getByTestId('workspace-strategy')).toBeVisible();
    expect(window.scrollY).toBe(19);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  async function heldPopState(top: number) {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
    const view = await fixture();
    location('/?page=market');
    const hidden = view.client
      .getQueryCache()
      .build(view.client, { queryKey: ['service', 'hidden-market-popstate'] });
    hidden.setState({ status: 'pending', fetchStatus: 'fetching' });
    view.hold('strategy');
    view.mount();
    const previousKey = window.history.state.laicaiEntryId;
    const restoredKey = crypto.randomUUID();
    expect(restoredKey).not.toBe(previousKey);
    scrollY = 900;
    window.history.replaceState(
      {
        ...window.history.state,
        laicaiEntryId: restoredKey,
        laicaiEntryScroll: top,
        laicaiPageScroll: { market: 900, strategies: top, simulation: 0 },
      },
      '',
      '/?page=strategies',
    );
    // Emulate a distinct traversed entry, not a same-entry fragment event that
    // intentionally cancels restoration before dispatching a page change.
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    await act(async () => {});
    tick(100);
    expect(screen.getByRole('status')).toHaveAttribute('data-secondary-module-pending', 'true');
    expect(view.slots.strategy.mounted).not.toHaveBeenCalled();
    onlyImported(view, 'strategy');
    expect(globalThis.fetch).not.toHaveBeenCalled();
    return view;
  }

  it('cancels a held secondary popstate restore on module failure without a later layout jump', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await heldPopState(2200);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.scrollY).toBe(900);
    await view.reject('strategy');
    const notice = screen.getByRole('alert');
    expect(notice).toHaveAttribute('data-secondary-module-unavailable', 'true');
    expect(document.querySelector('[data-secondary-module-pending]')).not.toBeInTheDocument();
    tick(50);
    // A later unrelated layout becoming tall must not resurrect the cancelled
    // entry owner, even before its original deadline could have elapsed.
    Object.defineProperty(document.documentElement, 'scrollHeight', {
      configurable: true,
      get: () => 6000,
    });
    scrollY = 31;
    tick(50);
    expect(window.scrollY).toBe(31);
    expect(window.scrollTo).not.toHaveBeenCalled();
    tick(5500);
    expect(window.scrollY).toBe(31);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(view.slots.strategy.mounted).not.toHaveBeenCalled();
    expect(globalThis.fetch).not.toHaveBeenCalled();
    onlyImported(view, 'strategy');
  });

  it('restores a held secondary popstate top of zero exactly once after loading', async () => {
    const view = await heldPopState(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.scrollY).toBe(900);
    await view.resolve('strategy');
    tick(50);
    expect(screen.getByTestId('workspace-strategy')).toBeVisible();
    expect(window.scrollY).toBe(0);
    expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 0, behavior: 'instant' });
    expect(view.slots.strategy.mounted).toHaveBeenCalledTimes(1);
    expect(document.querySelector('[data-secondary-module-pending]')).not.toBeInTheDocument();
    tick(5500);
    expect(window.scrollY).toBe(0);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(globalThis.fetch).not.toHaveBeenCalled();
    onlyImported(view, 'strategy');
  });

  async function coldMarketReturn() {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
    const view = await fixture();
    location('/?page=simulation');
    window.history.replaceState(
      { laicaiPageScroll: { market: 2200, strategies: 0, simulation: 0 } },
      '',
      window.location.href,
    );
    let marketHeight = 300;
    Object.defineProperty(document.documentElement, 'scrollHeight', {
      configurable: true,
      get: () =>
        document.querySelector('[data-testid="workspace-simulation"]') ? 6000 : marketHeight,
    });
    const Simulation = view.slots.simulation.module.SimulationWorkspace;
    view.slots.simulation.module.SimulationWorkspace = (props: Props) => (
      <>
        <button onClick={props.onBack as () => void}>返回市场</button>
        <Simulation {...props} />
      </>
    );
    view.hold('simulation');
    view.mount();
    await act(async () => {});
    await view.resolve('simulation');
    tick(50);
    expect(screen.getByTestId('workspace-simulation')).toBeVisible();
    scrollY = 900;
    vi.mocked(window.scrollTo).mockClear();
    fireEvent.click(screen.getByRole('button', { name: '返回市场' }));
    await act(async () => {});
    tick(100);
    expect(new URL(window.location.href).searchParams.get('page')).toBe('market');
    expect(screen.getByTestId('resident-market')).toBeVisible();
    expect(screen.queryByTestId('workspace-simulation')).not.toBeInTheDocument();
    expect(document.documentElement.scrollHeight).toBe(300);
    onlyImported(view, 'simulation');
    return {
      view,
      finishMarketLayout() {
        marketHeight = 6000;
      },
    };
  }

  it('waits for a cold market layout before restoring the saved position from an account return', async () => {
    const value = await coldMarketReturn();
    expect(window.scrollTo).not.toHaveBeenCalled();
    value.finishMarketLayout();
    tick(50);
    expect(window.scrollY).toBe(2200);
    expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 2200, behavior: 'instant' });
    tick(5500);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('expires the original account-to-market return deadline without a late layout jump', async () => {
    const value = await coldMarketReturn();
    expect(window.scrollTo).not.toHaveBeenCalled();
    tick(5001);
    expect(window.scrollTo).not.toHaveBeenCalled();
    scrollY = 31;
    value.finishMarketLayout();
    tick(5500);
    expect(window.scrollY).toBe(31);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  async function marketNavigationCanonical(withIdentity = true) {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
    const view = await fixture();
    const params = new URLSearchParams({ page: 'simulation', retained: 'unchanged' });
    if (withIdentity) {
      params.set('market_observation_scope', 'real');
      params.set('market_observation_instrument', 'XSHG:510300');
      params.set('market_observation_kind', 'fixed');
    }
    location('/?' + params);
    window.history.replaceState(
      { laicaiPageScroll: { market: 2200, strategies: 0, simulation: 0 } },
      '',
      window.location.href,
    );
    let marketHeight = 300;
    Object.defineProperty(document.documentElement, 'scrollHeight', {
      configurable: true,
      get: () =>
        document.querySelector('[data-testid="workspace-simulation"]') ? 6000 : marketHeight,
    });
    const Simulation = view.slots.simulation.module.SimulationWorkspace;
    view.slots.simulation.module.SimulationWorkspace = (props: Props) => (
      <>
        <button onClick={props.onBack as () => void}>返回市场</button>
        <Simulation {...props} />
      </>
    );
    view.hold('simulation');
    const mounted = view.mount();
    await act(async () => {});
    await view.resolve('simulation');
    tick(50);
    scrollY = 900;
    vi.mocked(window.scrollTo).mockClear();
    fireEvent.click(screen.getByRole('button', { name: '返回市场' }));
    await act(async () => {});
    tick(100);
    expect(window.scrollTo).not.toHaveBeenCalled();
    const key = window.history.state.laicaiEntryId;
    return {
      view,
      key,
      canonicalUrl() {
        const url = new URL(window.location.href);
        url.searchParams.set('market_experiment_scope', 'real');
        url.searchParams.set('market_experiment_instrument', 'XSHG:510300');
        return url;
      },
      announce(url: URL, newEntry = false) {
        const state = newEntry
          ? { ...window.history.state, laicaiEntryId: crypto.randomUUID() }
          : window.history.state;
        if (newEntry) window.history.pushState(state, '', url);
        else window.history.replaceState(state, '', url);
        fireEvent(window, new Event('laicai:market-experiment-selection'));
      },
      finishMarketLayout() {
        marketHeight = 6000;
      },
      unmount() {
        mounted.unmount();
        view.client.clear();
      },
    };
  }

  it('keeps the original market navigation position across a same-entry same-identity canonical addition', async () => {
    const value = await marketNavigationCanonical();
    const url = value.canonicalUrl();
    value.announce(url);
    tick(50);
    expect(window.history.state.laicaiEntryId).toBe(value.key);
    expect(window.location.href).toBe(url.href);
    expect(window.history.state.laicaiEntryScroll).toBe(2200);
    expect(window.scrollTo).not.toHaveBeenCalled();
    value.finishMarketLayout();
    tick(50);
    expect(window.scrollY).toBe(2200);
    expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 2200, behavior: 'instant' });
    tick(5500);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('does not restart the five-second market navigation budget after canonicalization', async () => {
    const value = await marketNavigationCanonical();
    tick(4000);
    value.announce(value.canonicalUrl());
    tick(1000);
    expect(window.scrollTo).not.toHaveBeenCalled();
    scrollY = 31;
    value.finishMarketLayout();
    tick(5500);
    expect(window.scrollY).toBe(31);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('cancels market navigation rather than accepting a rewritten original query parameter', async () => {
    const value = await marketNavigationCanonical();
    const url = value.canonicalUrl();
    url.searchParams.set('retained', 'rewritten');
    value.announce(url);
    tick(50);
    scrollY = 31;
    value.finishMarketLayout();
    tick(5500);
    expect(window.scrollY).toBe(31);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('never carries navigation authority across a new entry, changed fragment, other identity or missing original identity', async () => {
    for (const violation of ['new-entry', 'fragment', 'other-identity', 'missing-identity']) {
      const value = await marketNavigationCanonical(violation !== 'missing-identity');
      const url = value.canonicalUrl();
      if (violation === 'fragment') url.hash = '#real-bars';
      if (violation === 'other-identity')
        url.searchParams.set('market_experiment_instrument', 'XSHG:510050');
      value.announce(url, violation === 'new-entry');
      tick(50);
      scrollY = 31;
      value.finishMarketLayout();
      tick(5500);
      expect(window.scrollY, violation).toBe(31);
      expect(window.scrollTo, violation).not.toHaveBeenCalled();
      expect(globalThis.fetch, violation).not.toHaveBeenCalled();
      value.unmount();
    }
  });
});
