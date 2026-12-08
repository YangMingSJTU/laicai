import { useEffect } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { createStrategyTestService, draftFixture } from './strategies/strategy.test-support';
import { creationFixture, creationResponse } from './execution/creation.test-support';
import { accountService } from './execution/accounts.test-support';
// Prepare the real business modules outside assertion deadlines. Their independent
// lazy-loading tests continue to own module delay/rejection behavior.
import './strategies/StrategyWorkspace';
import './execution/SimulationWorkspace';

vi.mock('./market/PriceChart', () => ({ default: () => <div aria-label="测试走势图" /> }));
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));
vi.mock('./platform/ApiRuntimeStatus', () => ({ ApiRuntimeStatus: () => null }));
vi.mock('./platform/AccessSessionControl', () => ({ AccessSessionControl: () => null }));
vi.mock('./platform/SecurityAuditHistory', () => ({ SecurityAuditHistory: () => null }));
vi.mock('./market/CatalogWatchlist', () => ({
  CatalogWatchlist: function MarketProbe() {
    // A tiny target-effect probe, not a claim about quote/source coverage. It
    // remains paused in Activity and makes premature market activation observable.
    useEffect(() => {
      void fetch('/api/v1/instruments').catch(() => undefined);
    }, []);
    return <section aria-label="市场目标探针">市场读取区</section>;
  },
}));

const clients: QueryClient[] = [];
const dialogPrototype = HTMLDialogElement.prototype;
const originalShowModal = Object.getOwnPropertyDescriptor(dialogPrototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(dialogPrototype, 'close');
beforeEach(() => {
  // jsdom lacks the native methods. Model only their actual open-attribute
  // transitions; top-layer modality/inertness remain native browser assertions.
  Object.defineProperty(dialogPrototype, 'showModal', {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.setAttribute('open', '');
    },
  });
  Object.defineProperty(dialogPrototype, 'close', {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.removeAttribute('open');
    },
  });
  sessionStorage.setItem('laicai.mode', '"real"');
  window.history.replaceState({ unrelated: 'keep' }, '', '/?page=strategies');
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (originalShowModal) Object.defineProperty(dialogPrototype, 'showModal', originalShowModal);
  else Reflect.deleteProperty(dialogPrototype, 'showModal');
  if (originalClose) Object.defineProperty(dialogPrototype, 'close', originalClose);
  else Reflect.deleteProperty(dialogPrototype, 'close');
});

type Destination = 'brand' | 'market' | 'simulation' | 'demo';
const destinations: Destination[] = ['brand', 'market', 'simulation', 'demo'];
const localName = '尚未保存且不能被导航吞掉的研究假设';
const dialog = () => screen.getByRole('dialog');
function control(destination: Destination) {
  if (destination === 'brand') return screen.getByRole('button', { name: '策略观察台首页' });
  if (destination === 'demo') return screen.getByLabelText('数据模式');
  return within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
    name: destination === 'market' ? '市场' : '模拟盘',
  });
}
async function setup(service = createStrategyTestService([draftFixture()])) {
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    (input, init) => service.fetch(input, init),
  );
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
  const input = await screen.findByLabelText('策略名称');
  await screen.findByRole('heading', { name: '还没有发布版本' });
  return { service, fetcher, client, input };
}
async function edit() {
  const input = await screen.findByLabelText('策略名称');
  fireEvent.change(input, { target: { value: localName } });
  expect(input).toHaveValue(localName);
  return input;
}
async function prepare(destination: Destination) {
  if (destination === 'demo')
    await userEvent.click(screen.getByRole('button', { name: '预览设置' }));
}
function request(destination: Destination) {
  const trigger = control(destination);
  trigger.focus();
  if (destination === 'demo') fireEvent.change(trigger, { target: { value: 'demo' } });
  else fireEvent.click(trigger);
  return trigger;
}
function reads(fetcher: Awaited<ReturnType<typeof setup>>['fetcher']) {
  return fetcher.mock.calls
    .filter(([, init]) => !init?.method || init.method === 'GET')
    .map(([input]) => String(input));
}
function saves(service: ReturnType<typeof createStrategyTestService>) {
  return service.calls.filter((item) => item.method === 'PATCH');
}
function onlySave(service: ReturnType<typeof createStrategyTestService>, attempts = 1) {
  const writes = service.calls.filter((item) => item.method !== 'GET');
  expect(writes).toHaveLength(attempts);
  expect(writes.every((item) => item.method === 'PATCH')).toBe(true);
  expect(
    writes.every((item) => item.path === `/api/v1/strategies/drafts/${service.state.drafts[0].id}`),
  ).toBe(true);
  expect(service.state.releases).toHaveLength(0);
}
async function arrived(destination: Destination, input: HTMLElement) {
  await waitFor(() => expect(input.isConnected).toBe(false));
  const params = new URLSearchParams(window.location.search);
  expect(params.get('page')).toBe(
    destination === 'demo'
      ? 'strategies'
      : destination === 'simulation'
        ? 'simulation'
        : destination === 'brand'
          ? 'monitor'
          : 'market',
  );
  if (destination === 'demo') expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
  else expect(sessionStorage.getItem('laicai.mode')).toBe('"real"');
}

describe('real strategy editor and App-owned draft departure', () => {
  it('does not bypass an unknown experiment command when the strategy tab is requested', async () => {
    const f = creationFixture();
    const accounts = accountService([]);
    const service = createStrategyTestService([f.draft]);
    let command: Record<string, unknown> | undefined;
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input), window.location.href);
        if (url.pathname === '/api/v1/strategies/releases')
          return Promise.resolve(creationResponse({ items: [f.release] }));
        if (url.pathname === '/api/v1/simulations/creation-check')
          return Promise.resolve(creationResponse(f.check));
        if (url.pathname === '/api/v1/simulations' && init?.method === 'POST') {
          command = JSON.parse(String(init.body));
          return Promise.resolve(creationResponse({}, 503));
        }
        if (url.pathname.startsWith('/api/v1/simulations/accounts'))
          return accounts.fetch(input, init);
        return service.fetch(input, init);
      }),
    );
    window.history.replaceState({}, '', '/?page=simulation&simulation_scope=fixture');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '配置新实验' }));
    await screen.findByRole('option', { name: f.draft.config.name });
    fireEvent.change(screen.getByLabelText('选择策略'), { target: { value: f.draft.id } });
    await screen.findByRole('option', { name: new RegExp(`^v${f.release.version}`) });
    fireEvent.change(screen.getByLabelText('冻结发布版本'), { target: { value: f.release.id } });
    fireEvent.change(screen.getByLabelText('实验名称'), { target: { value: f.request.name } });
    fireEvent.change(screen.getByLabelText('初始资金'), {
      target: { value: f.request.initial_cash },
    });
    fireEvent.click(screen.getByRole('button', { name: '检查创建条件' }));
    await screen.findByText('本次条件通过，尚未创建');
    fireEvent.click(
      within(screen.getByRole('region', { name: '新建模拟实验' })).getByRole('checkbox'),
    );
    fireEvent.click(screen.getByRole('button', { name: '确认创建实验' }));
    await screen.findByText('创建结果待确认');
    const originalCommand = structuredClone(command);
    const input = screen.getByLabelText('实验名称');
    const href = window.location.href;
    const entry = structuredClone(window.history.state);
    fireEvent.click(
      within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
        name: '策略',
      }),
    );
    expect(within(dialog()).getByRole('button', { name: '放弃修改并继续' })).toBeDisabled();
    expect(screen.getByLabelText('实验名称')).toBe(input);
    expect(window.location.href).toBe(href);
    expect(window.history.state).toEqual(entry);
    expect(command).toEqual(originalCommand);
    fireEvent.click(within(dialog()).getByRole('button', { name: '继续编辑' }));
    expect(screen.getByText('创建结果待确认')).toBeVisible();
    expect(input).toHaveValue(f.request.name);
  });
  it.each(destinations)(
    'cancels %s without changing DOM, URL, entry, focus or target reads',
    async (destination) => {
      const { service, fetcher } = await setup();
      const input = await edit();
      await prepare(destination);
      const href = window.location.href;
      const state = structuredClone(window.history.state);
      const length = window.history.length;
      const initialReads = reads(fetcher);
      const trigger = request(destination);
      const warning = dialog();
      expect(within(warning).getByRole('button', { name: '保存草稿并继续' })).toBeEnabled();
      expect(within(warning).getByRole('button', { name: '放弃修改并继续' })).toBeEnabled();
      expect(screen.getByLabelText('策略名称')).toBe(input);
      expect(input).toHaveValue(localName);
      expect(window.location.href).toBe(href);
      expect(window.history.state).toEqual(state);
      expect(window.history.length).toBe(length);
      expect(sessionStorage.getItem('laicai.mode')).toBe('"real"');
      expect(reads(fetcher)).toEqual(initialReads);
      await userEvent.click(within(warning).getByRole('button', { name: '继续编辑' }));
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(screen.getByLabelText('策略名称')).toBe(input);
      expect(input).toHaveValue(localName);
      expect(window.location.href).toBe(href);
      expect(window.history.state).toEqual(state);
      expect(window.history.length).toBe(length);
      await waitFor(() => expect(trigger).toHaveFocus());
      expect(reads(fetcher)).toEqual(initialReads);
      expect(service.state.writes).toBe(0);
    },
  );

  it.each(destinations)(
    'explicitly discards local input for %s without saving or creating a release',
    async (destination) => {
      const { service } = await setup();
      const original = structuredClone(service.state.drafts[0]);
      const input = await edit();
      await prepare(destination);
      request(destination);
      await userEvent.click(within(dialog()).getByRole('button', { name: '放弃修改并继续' }));
      await arrived(destination, input);
      expect(service.state.drafts[0]).toEqual(original);
      expect(service.state.writes).toBe(0);
      expect(service.calls.filter((item) => item.method !== 'GET')).toEqual([]);
    },
  );

  it.each(destinations)(
    'saves exactly once before continuing to %s without validation or publication',
    async (destination) => {
      const { service } = await setup();
      const input = await edit();
      await prepare(destination);
      request(destination);
      await userEvent.click(within(dialog()).getByRole('button', { name: '保存草稿并继续' }));
      await arrived(destination, input);
      onlySave(service);
      expect(service.state.writes).toBe(1);
      expect(service.state.drafts[0].revision).toBe(2);
      expect(service.state.drafts[0].config.name).toBe(localName);
    },
  );

  it('does not confirm the already active strategy tab or save local input', async () => {
    const { service } = await setup();
    const input = await edit();
    await userEvent.click(
      within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
        name: '策略',
      }),
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByLabelText('策略名称')).toBe(input);
    expect(input).toHaveValue(localName);
    expect(service.state.writes).toBe(0);
  });

  it('keeps the same input and original entry after a save revision conflict', async () => {
    const { service } = await setup();
    const input = await edit();
    service.state.conflictSave = true;
    const href = window.location.href;
    const state = structuredClone(window.history.state);
    request('market');
    await userEvent.click(within(dialog()).getByRole('button', { name: '保存草稿并继续' }));
    await screen.findByRole('heading', { name: '草稿版本发生冲突' });
    expect(screen.getByLabelText('策略名称')).toBe(input);
    expect(input).toHaveValue(localName);
    expect(window.location.href).toBe(href);
    expect(window.history.state).toEqual(state);
    expect(service.state.writes).toBe(0);
    onlySave(service);
  });

  it('retains an unconfirmed committed save and retries its original key before leaving', async () => {
    const { service } = await setup();
    const input = await edit();
    service.state.loseSaveResponse = true;
    const href = window.location.href;
    request('market');
    await userEvent.click(within(dialog()).getByRole('button', { name: '保存草稿并继续' }));
    await screen.findByRole('heading', { name: '操作未完成' });
    expect(screen.getByLabelText('策略名称')).toBe(input);
    expect(input).toHaveValue(localName);
    expect(window.location.href).toBe(href);
    expect(service.state.writes).toBe(1);
    expect(saves(service)).toHaveLength(1);
    // A failure may keep the dialog open or return focus to the original editor;
    // either way the next attempt must use the original command identity.
    if (!screen.queryByRole('dialog')) request('market');
    await userEvent.click(within(dialog()).getByRole('button', { name: '保存草稿并继续' }));
    await arrived('market', input);
    onlySave(service, 2);
    expect(saves(service)[0].body.idempotency_key).toBe(saves(service)[1].body.idempotency_key);
    expect(service.state.writes).toBe(1);
    expect(service.state.drafts[0].revision).toBe(2);
  });

  it('cannot discard a pending save; continuing editing neither cancels nor duplicates it', async () => {
    const service = createStrategyTestService([draftFixture()]);
    const original = service.fetch;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let signal: AbortSignal | null | undefined;
    service.fetch = async (input, init) => {
      if (init?.method === 'PATCH') {
        signal = init.signal;
        await gate;
      }
      return original(input, init);
    };
    const { fetcher } = await setup(service);
    const input = await edit();
    try {
      await userEvent.click(screen.getByRole('button', { name: '保存草稿' }));
      await waitFor(() =>
        expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1),
      );
      request('simulation');
      const warning = dialog();
      expect(within(warning).getByRole('button', { name: '放弃修改并继续' })).toBeDisabled();
      expect(within(warning).getByRole('button', { name: '保存草稿并继续' })).toBeDisabled();
      await userEvent.click(within(warning).getByRole('button', { name: '继续编辑' }));
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(screen.getByLabelText('策略名称')).toBe(input);
      expect(input).toHaveValue(localName);
      expect(input).toBeDisabled();
      expect(signal?.aborted ?? false).toBe(false);
      expect(new URLSearchParams(window.location.search).get('page')).toBe('strategies');
      expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1);
      expect(service.state.writes).toBe(0);
    } finally {
      await act(async () => {
        release();
        await gate;
      });
    }
    await waitFor(() => expect(service.state.writes).toBe(1));
    await waitFor(() => expect(screen.getByRole('button', { name: '保存草稿' })).toBeDisabled());
    expect(signal?.aborted ?? false).toBe(false);
    onlySave(service);
  });

  it('marks the three read families stale without premature GETs when a confirmed save still leaves, then freshly reads them on return', async () => {
    const service = createStrategyTestService([draftFixture()]);
    const original = service.fetch;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    service.fetch = async (input, init) => {
      if (init?.method === 'PATCH') await gate;
      return original(input, init);
    };
    const { client, fetcher } = await setup(service);
    const input = await edit();
    const paths = [
      '/api/v1/strategies/drafts',
      '/api/v1/strategies/releases',
      '/api/v1/strategies/overview',
    ];
    const counts = () =>
      paths.map(
        (path) =>
          service.calls.filter((item) => item.method === 'GET' && item.path === path).length,
      );
    const draftKey = ['strategy-workspace', 'drafts'];
    const releaseKey = ['strategy-workspace', 'releases', service.state.drafts[0].id];
    const overviewFamily = ['strategy-overview', 'v1', 'real'];
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    expect(counts()).toEqual([1, 1, 1]);
    try {
      request('market');
      await userEvent.click(within(dialog()).getByRole('button', { name: '保存草稿并继续' }));
      await waitFor(() =>
        expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1),
      );
      expect(counts()).toEqual([1, 1, 1]);
      await act(async () => {
        release();
        await gate;
      });
      await arrived('market', input);
      expect(counts()).toEqual([1, 1, 1]);
      expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
        { queryKey: draftKey, refetchType: 'none' },
        { queryKey: ['strategy-workspace', 'releases'], refetchType: 'none' },
        { queryKey: overviewFamily, refetchType: 'none' },
      ]);
      expect(client.getQueryState(draftKey)?.isInvalidated).toBe(true);
      expect(client.getQueryState(releaseKey)?.isInvalidated).toBe(true);
      // The overview intentionally removes its private read family on unmount;
      // a subsequent mount must obtain a fresh checked result rather than reuse it.
      expect(client.getQueryCache().findAll({ queryKey: overviewFamily })).toHaveLength(0);
      onlySave(service);
      expect(service.state.writes).toBe(1);
      expect(service.state.drafts[0].revision).toBe(2);
      await userEvent.click(
        within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
          name: '策略',
        }),
      );
      const restored = await screen.findByLabelText('策略名称');
      await waitFor(() => expect(counts()).toEqual([2, 2, 2]));
      await waitFor(() => {
        expect(client.getQueryState(draftKey)?.isInvalidated).toBe(false);
        expect(client.getQueryState(releaseKey)?.isInvalidated).toBe(false);
      });
      expect(restored).not.toBe(input);
      expect(restored).toHaveValue(localName);
      expect(screen.getByText('草稿修订 2', { exact: true })).toBeVisible();
      expect(service.state.writes).toBe(1);
    } finally {
      await act(async () => {
        release();
        await gate;
      });
    }
  });

  it('refreshes the three active read families after a save ACK when continuing editing revoked the departure lease', async () => {
    const service = createStrategyTestService([draftFixture()]);
    const original = service.fetch;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    service.fetch = async (input, init) => {
      if (init?.method === 'PATCH') await gate;
      return original(input, init);
    };
    const { client, fetcher } = await setup(service);
    const input = await edit();
    const href = window.location.href;
    const entry = structuredClone(window.history.state);
    const paths = [
      '/api/v1/strategies/drafts',
      '/api/v1/strategies/releases',
      '/api/v1/strategies/overview',
    ];
    const counts = () =>
      paths.map(
        (path) =>
          service.calls.filter((item) => item.method === 'GET' && item.path === path).length,
      );
    const draftKey = ['strategy-workspace', 'drafts'];
    const releaseKey = ['strategy-workspace', 'releases', service.state.drafts[0].id];
    const overviewFamily = ['strategy-overview', 'v1', 'real'];
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    expect(counts()).toEqual([1, 1, 1]);
    try {
      request('market');
      await userEvent.click(within(dialog()).getByRole('button', { name: '保存草稿并继续' }));
      await waitFor(() =>
        expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1),
      );
      await userEvent.click(within(dialog()).getByRole('button', { name: '继续编辑' }));
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(screen.getByLabelText('策略名称')).toBe(input);
      expect(input).toBeDisabled();
      expect(counts()).toEqual([1, 1, 1]);
      await act(async () => {
        release();
        await gate;
      });
      await waitFor(() => expect(counts()).toEqual([2, 2, 2]));
      await waitFor(() => {
        expect(client.getQueryState(draftKey)?.isInvalidated).toBe(false);
        expect(client.getQueryState(releaseKey)?.isInvalidated).toBe(false);
      });
      expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
        { queryKey: draftKey, refetchType: 'active' },
        { queryKey: ['strategy-workspace', 'releases'], refetchType: 'active' },
        { queryKey: overviewFamily, refetchType: 'active' },
      ]);
      expect(screen.getByLabelText('策略名称')).toBe(input);
      expect(input).toHaveValue(localName);
      expect(input).toBeEnabled();
      expect(screen.getByText('草稿修订 2', { exact: true })).toBeVisible();
      expect(window.location.href).toBe(href);
      expect(window.history.state).toEqual(entry);
      expect(service.state.writes).toBe(1);
      expect(service.state.drafts[0].revision).toBe(2);
      expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1);
      onlySave(service);
    } finally {
      await act(async () => {
        release();
        await gate;
      });
    }
  });

  it.each(['scrollend', 'pagehide'] as const)(
    'keeps an unknown target untouched on %s after controlled synthetic popstate until explicit admission',
    async (eventName) => {
      const { service, fetcher } = await setup();
      const input = await edit();
      const targetState = { external: 'unknown-entry', nested: { untouched: ['original', 7] } };
      const targetHref = new URL('/?page=market#unknown-controlled-target', window.location.href)
        .href;
      const initialReads = reads(fetcher);
      // This deliberately injects an unowned entry plus an event as an App-level
      // side-effect boundary test. It is not real native traversal evidence.
      window.history.replaceState(targetState, '', targetHref);
      const initialLength = window.history.length;
      const replace = vi.spyOn(window.history, 'replaceState');
      const push = vi.spyOn(window.history, 'pushState');
      fireEvent(window, new PopStateEvent('popstate', { state: targetState }));
      expect(dialog()).toBeVisible();
      expect(screen.getByLabelText('策略名称')).toBe(input);
      expect(input).toHaveValue(localName);
      expect(window.history.state).toEqual(targetState);
      expect(window.location.href).toBe(targetHref);
      expect(replace).not.toHaveBeenCalled();
      expect(push).not.toHaveBeenCalled();

      fireEvent(window, new Event(eventName));
      expect(window.history.state).toEqual(targetState);
      expect(window.location.href).toBe(targetHref);
      expect(window.history.length).toBe(initialLength);
      expect(replace).not.toHaveBeenCalled();
      expect(push).not.toHaveBeenCalled();
      expect(screen.getByLabelText('策略名称')).toBe(input);
      expect(input).toHaveValue(localName);
      expect(reads(fetcher)).toEqual(initialReads);
      expect(service.state.writes).toBe(0);

      await userEvent.click(within(dialog()).getByRole('button', { name: '放弃修改并继续' }));
      await waitFor(() => expect(input.isConnected).toBe(false));
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(window.location.href).toBe(targetHref);
      expect(window.history.length).toBe(initialLength);
      expect(window.history.state).toEqual({
        ...targetState,
        laicaiEntryId: expect.stringMatching(/^[0-9a-f-]{36}$/),
        laicaiEntryPosition: {
          scope: expect.stringMatching(/^[0-9a-f-]{36}$/),
          index: 0,
        },
      });
      expect(replace).toHaveBeenCalledTimes(1);
      expect(push).not.toHaveBeenCalled();
      await waitFor(() => expect(reads(fetcher)).toHaveLength(initialReads.length + 1));
      expect(reads(fetcher).at(-1)).toBe('/api/v1/instruments');
      expect(service.state.writes).toBe(0);
      expect(service.calls.filter((item) => item.method !== 'GET')).toEqual([]);
    },
  );
});
