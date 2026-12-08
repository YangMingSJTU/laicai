/** Closed React ownership checks only; these are not normal API/PG/browser evidence. */
import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query';
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { SimulationWorkspace } from './SimulationWorkspace';
import { useResumeOperation } from './use-resume-operation';
import { accountFixture, accountService, resumeFixture } from './accounts.test-support';
import { creationFixture, creationResponse } from './creation.test-support';
import { decisionHistory } from './decisions.test-support';
import * as decisionsApi from './decisions-api';
import type { AccountDetail } from './accounts-api';
import type {
  DraftLeaveController,
  RegisterDraftLeaveGuard,
} from '../strategies/draft-leave-guard';

// Keep the real root, AccountView, decisions reader, creation form and resume
// owner. Passive report readers do not supply this test's receipts.
vi.mock('./SimulationReadiness', () => ({
  SimulationReadiness: () => <section>只读准备说明</section>,
}));
vi.mock('./AccountComparison', () => ({
  AccountComparison: () => <section>只读比较占位</section>,
}));
vi.mock('./BenchmarkAccount', () => ({ BenchmarkAccount: () => <section>只读基准占位</section> }));
vi.mock('./AccountValuation', () => ({ AccountValuation: () => <section>只读估值占位</section> }));
vi.mock('./CorporateActions', () => ({ CorporateActions: () => <section>只读行动占位</section> }));

const A = '10000000-0000-4000-8000-000000000001';
const B = '10000000-0000-4000-8000-000000000002';
const RELEASE = '20000000-0000-4000-8000-000000000001';
const CHECK = 'e'.repeat(64);
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((accept, decline) => {
    resolve = accept;
    reject = decline;
  });
  return { promise, resolve, reject };
}
function createdAccount(id = A, name = 'TEST 原实验 A') {
  const account = accountFixture(id);
  account.release_id = RELEASE;
  account.strategy_release.id = RELEASE;
  account.name = name;
  account.desired_state = 'created';
  account.revision = 0;
  account.cash = account.available_cash = account.initial_cash = '100000';
  account.frozen_cash = account.fees = '0';
  account.orders = [];
  account.order_count = 0;
  account.positions = [];
  account.events = [];
  account.source_context = [];
  return account;
}
function response(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    },
  });
}
type Call = { url: URL; method: string; body: Record<string, unknown> | null; init: RequestInit };
function receipt(call: Call, account: AccountDetail, status: 'found' | 'not_found') {
  return response({
    contract: 'simulation-resume-command/v1',
    account_id: account.id,
    instrument_id: account.instrument_id,
    data_mode: 'fixture',
    expected_revision: Number(call.url.searchParams.get('expected_revision')),
    check_id: call.url.searchParams.get('check_id'),
    idempotency_key: call.url.pathname.split('/resume-commands/')[1],
    status,
    result:
      status === 'not_found'
        ? null
        : {
            fact_id: 'f'.repeat(64),
            revision: 1,
            state_hash: '9'.repeat(64),
            binding_hash: account.binding_hash,
            processed_at: '2026-09-20T08:00:01.000000+00:00',
          },
  });
}
function running(account: AccountDetail, cash = account.cash!) {
  const first = resumeFixture(account, true).first_decision!;
  account.desired_state = 'running';
  account.revision = 1;
  account.cash = account.available_cash = cash;
  account.state_hash = '9'.repeat(64);
  account.processed_at = account.checked_at = '2026-09-20T08:00:01.000000+00:00';
  account.decision_schedule = {
    epoch: 'peer-original-window',
    status: 'waiting',
    reason_code: null,
    successor_reason_code: null,
    decision_close: first.closes_at,
    window_start: first.window_start,
    window_end: first.window_end,
    opens_at: first.opens_at,
    last_checked_at: null,
    next_check_at: first.window_start,
    order_id: null,
  };
  return account;
}
function setup(focused = false) {
  const first = createdAccount(),
    second = createdAccount(B, 'TEST 另一个实验 B');
  second.cash = second.available_cash = second.initial_cash = '200000';
  const service = accountService([first, second]),
    creation = creationFixture();
  const calls: Call[] = [];
  const state: {
    post: (call: Call) => Promise<Response>;
    lookup: (call: Call) => Promise<Response>;
    create: () => Promise<Response>;
    accountRead: ((call: Call) => Promise<Response>) | null;
  } = {
    post: async () => {
      throw new TypeError('closed lost reply');
    },
    lookup: async () => response({}, 503),
    create: async (): Promise<Response> => creationResponse(creation.created, 201),
    accountRead: null,
  };
  const fetch = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const call: Call = {
      url: new URL(String(input), 'http://localhost'),
      method: init.method ?? 'GET',
      body: init.body ? JSON.parse(String(init.body)) : null,
      init,
    };
    calls.push(call);
    if (call.url.pathname.endsWith('/resume') && call.method === 'POST') return state.post(call);
    if (call.url.pathname.includes('/resume-commands/')) return state.lookup(call);
    if (call.url.pathname.endsWith('/decisions')) {
      const account = call.url.pathname.includes('/' + A + '/') ? first : second;
      const history = decisionHistory(account);
      if (account.revision === 0) history.watermarks.last_fact_id = null;
      return response(history);
    }
    if (
      state.accountRead &&
      call.method === 'GET' &&
      call.url.pathname === '/api/v1/simulations/accounts/' + A
    )
      return state.accountRead(call);
    if (call.url.pathname === '/api/v1/strategies/drafts')
      return creationResponse({ items: [creation.draft] });
    if (call.url.pathname === '/api/v1/strategies/releases')
      return creationResponse({ items: [creation.release] });
    if (call.url.pathname === '/api/v1/simulations/creation-check')
      return creationResponse(creation.check);
    if (call.url.pathname === '/api/v1/simulations' && call.method === 'POST')
      return state.create();
    if (call.url.pathname.includes('/creation-commands/')) {
      const original = calls.find(
        (entry) => entry.url.pathname === '/api/v1/simulations' && entry.method === 'POST',
      );
      return creationResponse({
        contract: 'simulation-creation-command/v1',
        scope: 'fixture',
        release_id: creation.release.id,
        idempotency_key: original?.body?.idempotency_key,
        status: 'created',
        request: creation.request,
        result: creation.created,
      });
    }
    return service.fetch(input, init);
  });
  vi.stubGlobal('fetch', fetch);
  window.history.replaceState(
    {},
    '',
    '/?page=simulation&simulation_scope=fixture&account=' +
      A +
      (focused
        ? '&account_release=' + RELEASE + '&account_instrument=TEST%3AACCOUNT&account_from=creation'
        : ''),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const guards: DraftLeaveController[] = [];
  const active = { controller: null as DraftLeaveController | null };
  const register: RegisterDraftLeaveGuard = (controller) => {
    guards.push(controller);
    active.controller = controller;
    return () => {
      if (active.controller === controller) active.controller = null;
    };
  };
  const view = render(
    <QueryClientProvider client={client}>
      <SimulationWorkspace onBack={() => {}} onLeaveGuard={register} />
    </QueryClientProvider>,
  );
  async function submitResume() {
    fireEvent.click(await screen.findByRole('button', { name: '检查启用条件' }));
    fireEvent.click(await screen.findByRole('button', { name: '继续启用' }));
    fireEvent.click(
      within(screen.getByRole('group', { name: '确认启用运行' })).getByRole('button', {
        name: '确认启用运行',
      }),
    );
    await waitFor(() =>
      expect(
        calls.filter((call) => call.method === 'POST' && call.url.pathname.endsWith('/resume')),
      ).toHaveLength(1),
    );
  }
  async function submitCreation() {
    fireEvent.click(screen.getByRole('button', { name: '配置新实验' }));
    await screen.findByRole('option', { name: creation.draft.config.name });
    fireEvent.change(screen.getByLabelText('选择策略'), { target: { value: creation.draft.id } });
    await screen.findByRole('option', { name: new RegExp(`^v${creation.release.version}`) });
    fireEvent.change(screen.getByLabelText('冻结发布版本'), {
      target: { value: creation.release.id },
    });
    fireEvent.change(screen.getByLabelText('实验名称'), {
      target: { value: creation.request.name },
    });
    fireEvent.change(screen.getByLabelText('初始资金'), {
      target: { value: creation.request.initial_cash },
    });
    fireEvent.click(screen.getByRole('button', { name: '检查创建条件' }));
    await screen.findByRole('heading', { name: '本次条件通过，尚未创建' });
    fireEvent.click(
      within(screen.getByRole('region', { name: '新建模拟实验' })).getByRole('checkbox'),
    );
    fireEvent.click(screen.getByRole('button', { name: '确认创建实验' }));
  }
  const navigate = (address: string) =>
    act(() => {
      window.history.pushState({}, '', address);
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
  return {
    ...view,
    client,
    service,
    creation,
    first,
    second,
    state,
    calls,
    guards,
    active,
    submitResume,
    submitCreation,
    navigate,
  };
}
const resumePosts = (calls: Call[]) =>
  calls.filter((call) => call.method === 'POST' && call.url.pathname.endsWith('/resume'));
const lookupCalls = (calls: Call[]) =>
  calls.filter((call) => call.url.pathname.includes('/resume-commands/'));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('root resume owner peer integration', () => {
  it.each([
    { focused: true, confirmation: 'delivered POST' },
    { focused: false, confirmation: 'delivered POST' },
    { focused: true, confirmation: 'found receipt' },
    { focused: false, confirmation: 'found receipt' },
  ])(
    'refreshes decisions only after current account admission: focused=$focused, $confirmation',
    async ({ focused, confirmation }) => {
      const readDecisions = vi.spyOn(decisionsApi, 'getDecisions');
      const s = setup(focused),
        currentRead = deferred<Response>();
      await screen.findByRole('heading', { name: s.first.name });
      await screen.findByText('尚无已完成的消费结果；无记录不等于策略选择不交易。');
      const decisions = () =>
        s.calls.filter((call) => call.url.pathname.endsWith('/accounts/' + A + '/decisions'));
      const accountReads = () =>
        s.calls.filter(
          (call) => call.method === 'GET' && call.url.pathname.endsWith('/accounts/' + A),
        );
      const originalDecisions = decisions().length,
        originalReads = accountReads().length;
      expect(originalDecisions).toBe(1);
      s.state.accountRead = () => currentRead.promise;
      if (confirmation === 'delivered POST')
        s.state.post = async () => response(running(s.first, '77777'));
      await s.submitResume();
      if (confirmation === 'found receipt') {
        await screen.findByRole('heading', { name: '启用结果尚未确认' });
        s.state.lookup = async (call) => {
          running(s.first, '77777');
          return receipt(call, s.first, 'found');
        };
        fireEvent.click(screen.getByRole('button', { name: '核对本次启用结果' }));
      }
      await screen.findByRole('heading', { name: '本次启用登记已确认' });
      await waitFor(() => expect(accountReads()).toHaveLength(originalReads + 1));
      // Both entry forms must avoid a read bound to the old admitted account.
      expect(decisions()).toHaveLength(originalDecisions);
      expect(screen.queryAllByText('77,777.00')).toHaveLength(0);
      expect(accountReads().at(-1)?.init.signal?.aborted).toBe(false);
      await act(async () => currentRead.resolve(response(s.first)));
      await waitFor(() =>
        expect(screen.getByRole('heading', { name: s.first.name })).toBeVisible(),
      );
      await waitFor(() => expect(decisions()).toHaveLength(originalDecisions + 1));
      await waitFor(() => expect(screen.getByRole('button', { name: '刷新决策' })).toBeEnabled());
      expect(screen.getByText('等待后台检查')).toBeVisible();
      expect(screen.getAllByText('77,777.00')).not.toHaveLength(0);
      expect(resumePosts(s.calls)).toHaveLength(1);
      expect(resumePosts(s.calls)[0].init.signal).toBeUndefined();
      expect(lookupCalls(s.calls)).toHaveLength(confirmation === 'found receipt' ? 1 : 0);
      expect(decisions().every((call) => call.init.signal?.aborted === false)).toBe(true);
      expect(readDecisions.mock.calls.map(([account]) => account.revision)).toEqual([0, 1]);
      expect(
        s.client.getQueryData<{ watermarks: { account_revision: number } }>([
          'service',
          'account-decisions',
          'fixture',
          A,
          s.first.binding_hash,
        ])?.watermarks.account_revision,
      ).toBe(1);
    },
  );

  it('does not refresh an active decisions query after its owner leaves during the current-account read', async () => {
    const s = setup(true),
      currentRead = deferred<Response>();
    await screen.findByText('尚无已完成的消费结果；无记录不等于策略选择不交易。');
    const decisionKey = ['service', 'account-decisions', 'fixture', A, s.first.binding_hash];
    const stopObserving = new QueryObserver(s.client, {
      queryKey: decisionKey,
      queryFn: ({ signal }) => decisionsApi.getDecisions(s.first, 'fixture', signal),
      staleTime: Infinity,
    }).subscribe(() => {});
    s.state.accountRead = () => currentRead.promise;
    s.state.post = async () => response(running(s.first));
    await s.submitResume();
    await screen.findByRole('heading', { name: '本次启用登记已确认' });
    const read = s.calls.filter(
      (call) => call.method === 'GET' && call.url.pathname.endsWith('/accounts/' + A),
    );
    expect(read).toHaveLength(2);
    s.unmount();
    expect(read[1].init.signal?.aborted).toBe(true);
    await act(async () => currentRead.resolve(response(s.first)));
    expect(s.calls.filter((call) => call.url.pathname.endsWith('/decisions'))).toHaveLength(1);
    expect(s.client.getQueryState(decisionKey)?.isInvalidated).toBe(true);
    expect(resumePosts(s.calls)).toHaveLength(1);
    expect(resumePosts(s.calls)[0].init.signal).toBeUndefined();
    stopObserving();
    s.client.clear();
  });

  it('retains a pending original POST through account, scope, focus and invalid target changes', async () => {
    const s = setup(),
      pending = deferred<Response>();
    s.state.post = () => pending.promise;
    await s.submitResume();
    const original = resumePosts(s.calls)[0],
      key = String(original.body?.idempotency_key);
    expect(original.init.signal).toBeUndefined();
    const owner = s.active.controller?.owner;
    expect(s.active.controller?.busy).toBe(true);
    fireEvent.change(screen.getByLabelText('查看账户'), { target: { value: B } });
    await screen.findByRole('heading', { name: s.second.name });
    expect(
      within(screen.getByRole('group', { name: '启用操作核对' })).getByText(key),
    ).toBeVisible();
    s.navigate('/?page=simulation&simulation_scope=real');
    await screen.findByText('尚无实验账户');
    const creationNode = screen.getByRole('region', { name: '新建模拟实验' });
    s.navigate(
      '/?page=simulation&simulation_scope=fixture&account=' + A + '&account_release=broken',
    );
    await screen.findByText('账户上下文链接无效');
    expect(creationNode).not.toBeVisible();
    expect(creationNode.parentElement).toHaveAttribute('inert');
    expect(
      within(screen.getByRole('group', { name: '启用操作核对' })).getByText(key),
    ).toBeVisible();
    s.navigate(
      '/?page=simulation&simulation_scope=fixture&account=' +
        B +
        '&account_release=' +
        RELEASE +
        '&account_instrument=TEST%3AACCOUNT&account_from=creation',
    );
    await screen.findByRole('heading', { name: s.second.name });
    expect(screen.getByRole('region', { name: '新建模拟实验' })).toBe(creationNode);
    await act(async () => {
      pending.reject(new TypeError('closed missing response'));
    });
    await screen.findByRole('heading', { name: '启用结果尚未确认' });
    expect(s.active.controller).toMatchObject({ owner, busy: true });
    expect(new Set(s.guards.map((guard) => guard.owner))).toEqual(new Set([owner]));
    expect(resumePosts(s.calls)).toHaveLength(1);
    expect(original.init.signal).toBeUndefined();
    expect(screen.getByRole('heading', { name: s.second.name })).toBeVisible();
  });

  it('keeps the same original key on failed/not-found reads and acknowledges before a fresh exact account read', async () => {
    const s = setup();
    await s.submitResume();
    await screen.findByRole('heading', { name: '启用结果尚未确认' });
    const original = resumePosts(s.calls)[0],
      key = String(original.body?.idempotency_key);
    fireEvent.click(screen.getByRole('button', { name: '核对本次启用结果' }));
    await waitFor(() => expect(lookupCalls(s.calls)).toHaveLength(1));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '核对本次启用结果' })).toBeEnabled(),
    );
    s.state.lookup = async (call) => receipt(call, s.first, 'not_found');
    fireEvent.click(screen.getByRole('button', { name: '核对本次启用结果' }));
    await screen.findByText(/本次查询未见已提交回执/);
    expect(resumePosts(s.calls)).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: '使用原操作标识重试' }));
    fireEvent.click(
      within(screen.getByRole('group', { name: '确认原操作重试' })).getByRole('button', {
        name: '按原操作标识确认重试',
      }),
    );
    await waitFor(() => expect(resumePosts(s.calls)).toHaveLength(2));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '核对本次启用结果' })).toBeEnabled(),
    );
    expect(resumePosts(s.calls)[1].body).toEqual(original.body);
    expect(resumePosts(s.calls)[1].init.signal).toBeUndefined();
    s.navigate('/?page=simulation&simulation_scope=real');
    await screen.findByText('尚无实验账户');
    s.navigate('/?page=simulation&simulation_scope=fixture&account=' + A);
    await screen.findByRole('heading', { name: s.first.name });
    expect(screen.queryByRole('button', { name: '检查启用条件' })).not.toBeInTheDocument();
    s.state.lookup = async (call) => {
      running(s.first, '77777');
      return receipt(call, s.first, 'found');
    };
    const beforeReads = s.calls.filter(
      (call) => call.method === 'GET' && call.url.pathname.endsWith('/accounts/' + A),
    ).length;
    fireEvent.click(screen.getByRole('button', { name: '核对本次启用结果' }));
    await screen.findByRole('heading', { name: '本次启用登记已确认' });
    await waitFor(() =>
      expect(
        s.calls.filter(
          (call) => call.method === 'GET' && call.url.pathname.endsWith('/accounts/' + A),
        ).length,
      ).toBeGreaterThan(beforeReads),
    );
    expect(await screen.findAllByText('77,777.00')).not.toHaveLength(0);
    for (const call of lookupCalls(s.calls)) {
      expect(call.url.pathname).toContain('/accounts/' + A + '/resume-commands/' + key);
      expect(Object.fromEntries(call.url.searchParams)).toEqual({
        scope: 'fixture',
        expected_revision: '0',
        check_id: CHECK,
      });
      expect(call.init.signal).toBeInstanceOf(AbortSignal);
    }
    expect(resumePosts(s.calls)).toHaveLength(2);
    expect(s.active.controller?.busy).toBe(false);
  });

  it('retains the creation hold under the same owner when resume is acknowledged first', async () => {
    const s = setup(),
      creationPending = deferred<Response>();
    s.state.create = () => creationPending.promise;
    await s.submitResume();
    await screen.findByRole('heading', { name: '启用结果尚未确认' });
    const rootOwner = s.active.controller?.owner;
    await s.submitCreation();
    await screen.findByText('正在提交本次创建…');
    expect(s.active.controller).toMatchObject({ owner: rootOwner, busy: true });
    s.state.lookup = async (call) => {
      running(s.first);
      return receipt(call, s.first, 'found');
    };
    fireEvent.click(screen.getByRole('button', { name: '核对本次启用结果' }));
    await screen.findByRole('heading', { name: '本次启用登记已确认' });
    expect(s.active.controller).toMatchObject({ owner: rootOwner, busy: true });
    expect(s.active.controller?.name).toBe(s.creation.request.name);
    const creationNode = screen.getByRole('region', { name: '新建模拟实验' });
    s.navigate(
      '/?page=simulation&simulation_scope=fixture&account=' + A + '&account_release=invalid',
    );
    await screen.findByText('账户上下文链接无效');
    expect(creationNode).not.toBeVisible();
    await act(async () => {
      creationPending.reject(new TypeError('closed creation missing reply'));
    });
    expect(s.active.controller).toMatchObject({ owner: rootOwner, busy: true });
    s.navigate('/?page=simulation&simulation_scope=fixture&account=' + A);
    await screen.findByText('创建结果待确认');
    fireEvent.click(screen.getByRole('button', { name: '核对本次创建结果' }));
    await screen.findByText('实验已创建，尚未启用；两个账户未生成订单或执行窗口。');
    await waitFor(() =>
      expect(s.active.controller).toMatchObject({ owner: rootOwner, busy: false }),
    );
    expect(new Set(s.guards.map((guard) => guard.owner))).toEqual(new Set([rootOwner]));
    const creationPost = s.calls.find(
      (call) => call.url.pathname === '/api/v1/simulations' && call.method === 'POST',
    )!;
    expect(creationPost.init.signal).toBeUndefined();
    expect(resumePosts(s.calls)).toHaveLength(1);
  });

  it('retains the resume hold when a separate creation guard changes and completes first', async () => {
    const s = setup();
    await s.submitResume();
    await screen.findByRole('heading', { name: '启用结果尚未确认' });
    const rootOwner = s.active.controller?.owner,
      original = resumePosts(s.calls)[0];
    await s.submitCreation();
    await screen.findByText('实验已创建，尚未启用；两个账户未生成订单或执行窗口。');
    expect(s.active.controller).toMatchObject({
      owner: rootOwner,
      name: '账户启用／恢复登记',
      busy: true,
    });
    expect(
      within(screen.getByRole('group', { name: '启用操作核对' })).getByText(
        String(original.body?.idempotency_key),
      ),
    ).toBeVisible();
    expect(new Set(s.guards.map((guard) => guard.owner))).toEqual(new Set([rootOwner]));
    expect(resumePosts(s.calls)).toHaveLength(1);
  });
});

describe('resume owner adversarial lease isolation', () => {
  it('does not refresh original decisions from an active account read with a different immutable binding', async () => {
    const origin = createdAccount(),
      accepted = running(structuredClone(origin)),
      changed = { ...accepted, binding_hash: '8'.repeat(64) };
    const post = vi.fn(async () => response(accepted));
    vi.stubGlobal('fetch', post);
    const client = new QueryClient(),
      accountKey = ['service', 'simulation-account', 'fixture', A],
      decisionKey = ['service', 'account-decisions', 'fixture', A, origin.binding_hash];
    client.setQueryData(accountKey, { account: origin, readEpoch: 1 });
    client.setQueryData(decisionKey, decisionHistory(origin));
    const accountRead = vi.fn(async () => ({ account: changed, readEpoch: 2 })),
      decisionRead = vi.fn(async () => decisionHistory(origin));
    const stopAccount = new QueryObserver(client, {
      queryKey: accountKey,
      queryFn: accountRead,
      staleTime: Infinity,
    }).subscribe(() => {});
    const stopDecisions = new QueryObserver(client, {
      queryKey: decisionKey,
      queryFn: decisionRead,
      staleTime: Infinity,
    }).subscribe(() => {});
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result, unmount } = renderHook(() => useResumeOperation(), { wrapper });
    await act(async () => result.current.submit(origin, 'fixture', CHECK));
    expect(result.current.intent?.status).toBe('confirmed');
    expect(accountRead).toHaveBeenCalledTimes(1);
    expect(client.getQueryData(accountKey)).toEqual({ account: changed, readEpoch: 2 });
    expect(decisionRead).not.toHaveBeenCalled();
    expect(client.getQueryState(decisionKey)?.isInvalidated).toBe(true);
    expect(post).toHaveBeenCalledTimes(1);
    unmount();
    stopAccount();
    stopDecisions();
    client.clear();
  });

  it('ignores an aborted late GET after a second lookup confirms and a new lease starts', async () => {
    const first = createdAccount(),
      second = createdAccount(B, 'TEST 新 lease B'),
      calls: Call[] = [];
    const stale = deferred<Response>(),
      current = deferred<Response>();
    let lookupNumber = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
        const call: Call = {
          url: new URL(String(input), 'http://localhost'),
          method: init.method ?? 'GET',
          body: init.body ? JSON.parse(String(init.body)) : null,
          init,
        };
        calls.push(call);
        if (call.method === 'POST') throw new TypeError('closed unknown write');
        return ++lookupNumber === 1 ? stale.promise : current.promise;
      }),
    );
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useResumeOperation(), { wrapper }),
      firstConfirmed = vi.fn(),
      secondConfirmed = vi.fn();
    act(() => result.current.submit(first, 'fixture', CHECK, firstConfirmed));
    await waitFor(() => expect(result.current.intent?.status).toBe('unknown'));
    const oldKey = result.current.intent!.key;
    // Two synchronous reader starts exercise the abort/key guard even if UI
    // disabling normally prevents this adversarial same-render invocation.
    act(() => {
      void result.current.check();
      void result.current.check();
    });
    await waitFor(() => expect(lookupCalls(calls)).toHaveLength(2));
    const [staleCall, currentCall] = lookupCalls(calls);
    expect(staleCall.init.signal?.aborted).toBe(true);
    await act(async () => {
      current.resolve(receipt(currentCall, first, 'found'));
    });
    await waitFor(() => expect(result.current.intent?.status).toBe('confirmed'));
    expect(firstConfirmed).toHaveBeenCalledTimes(1);
    act(() => result.current.submit(second, 'fixture', CHECK, secondConfirmed));
    await waitFor(() => expect(result.current.intent?.status).toBe('unknown'));
    const newKey = result.current.intent!.key;
    expect(newKey).not.toBe(oldKey);
    await act(async () => {
      stale.resolve(receipt(staleCall, first, 'not_found'));
    });
    expect(result.current.intent).toMatchObject({
      key: newKey,
      account: { id: B },
      status: 'unknown',
      receipt: null,
    });
    expect(result.current.busy).toBe(true);
    expect(firstConfirmed).toHaveBeenCalledTimes(1);
    expect(secondConfirmed).not.toHaveBeenCalled();
    expect(resumePosts(calls).map((call) => call.body?.idempotency_key)).toEqual([oldKey, newKey]);
  });

  it('does not abort a submitted POST or publish its original callback after owner unmount', async () => {
    const account = createdAccount(),
      pending = deferred<Response>(),
      calls: Call[] = [],
      accepted = running(structuredClone(account));
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
        calls.push({
          url: new URL(String(input), 'http://localhost'),
          method: init.method ?? 'GET',
          body: JSON.parse(String(init.body)),
          init,
        });
        return pending.promise;
      }),
    );
    const client = new QueryClient(),
      invalidate = vi.spyOn(client, 'invalidateQueries');
    const staleRead = vi.fn(async () => ({ unchanged: true }));
    const staleKeys = [
      ['service', 'simulation-account', 'fixture', account.id],
      ['service', 'simulation-accounts', 'fixture'],
      ['service', 'account-decisions', 'fixture', account.id, account.binding_hash],
    ];
    const stopObserving = staleKeys.map((queryKey) => {
      client.setQueryData(queryKey, { unchanged: true });
      return new QueryObserver(client, {
        queryKey,
        queryFn: staleRead,
        staleTime: Infinity,
      }).subscribe(() => {});
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result, unmount } = renderHook(() => useResumeOperation(), { wrapper }),
      confirmed = vi.fn();
    act(() => result.current.submit(account, 'fixture', CHECK, confirmed));
    await waitFor(() => expect(calls).toHaveLength(1));
    unmount();
    expect(calls[0].init.signal).toBeUndefined();
    await act(async () => {
      pending.resolve(response(accepted));
    });
    expect(confirmed).not.toHaveBeenCalled();
    expect(calls).toHaveLength(1);
    expect(invalidate).toHaveBeenCalledTimes(3);
    expect(invalidate.mock.calls.every(([options]) => options?.refetchType === 'none')).toBe(true);
    expect(staleRead).not.toHaveBeenCalled();
    expect(staleKeys.every((queryKey) => client.getQueryState(queryKey)?.isInvalidated)).toBe(true);
    stopObserving.forEach((stop) => stop());
    client.clear();
  });
});
