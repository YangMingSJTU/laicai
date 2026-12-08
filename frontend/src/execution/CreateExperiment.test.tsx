import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CreateExperiment } from './CreateExperiment';
import { creationFixture, creationResponse } from './creation.test-support';
import type { AccountScope } from './accounts-api';
import type { CreationCommand } from './creation-api';
import type { DraftLeaveController } from '../strategies/draft-leave-guard';
import { useDraftNavigationGuard } from '../use-draft-navigation-guard';

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});
function setup(scope: AccountScope = 'fixture', ready = scope === 'fixture', integrated = false) {
  const f = creationFixture(scope, ready);
  const calls: { path: string; method: string; body: unknown; init: RequestInit }[] = [];
  let stored: CreationCommand | null = null;
  const state: {
    write: (body: CreationCommand) => Promise<Response>;
    lookup: 'created' | 'not_found';
    check: (body: unknown) => Promise<Response>;
  } = {
    write: async () => creationResponse(f.created, 201),
    lookup: 'created',
    check: async () => creationResponse(f.check),
  };
  const fetch = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), 'http://localhost');
    const body = init.body ? JSON.parse(String(init.body)) : null;
    calls.push({ path: url.pathname + url.search, method: init.method ?? 'GET', body, init });
    if (url.pathname === '/api/v1/strategies/drafts') return creationResponse({ items: [f.draft] });
    if (url.pathname === '/api/v1/strategies/releases')
      return creationResponse({ items: [f.release] });
    if (url.pathname === '/api/v1/simulations/creation-check') return state.check(body);
    if (url.pathname === '/api/v1/simulations' && init.method === 'POST') {
      stored = structuredClone(body);
      return state.write(body);
    }
    if (url.pathname.startsWith('/api/v1/simulations/creation-commands/'))
      return creationResponse({
        contract: 'simulation-creation-command/v1',
        idempotency_key: stored?.idempotency_key,
        scope,
        release_id: f.release.id,
        status: state.lookup,
        request: state.lookup === 'created' ? f.request : null,
        result: state.lookup === 'created' ? f.created : null,
      });
    throw new Error('UNAPPROVED_TEST_REQUEST');
  });
  vi.stubGlobal('fetch', fetch);
  const guards: DraftLeaveController[] = [];
  const onCreated = vi.fn();
  const onNavigate = vi.fn();
  function Integrated() {
    const guard = useDraftNavigationGuard();
    return (
      <>
        <CreateExperiment scope={scope} onCreated={onCreated} onLeaveGuard={guard.register} />
        <button onClick={() => guard.request(onNavigate)}>离开实验页</button>
        {guard.dialog}
      </>
    );
  }
  const view = render(
    integrated ? (
      <Integrated />
    ) : (
      <CreateExperiment
        scope={scope}
        onCreated={onCreated}
        onLeaveGuard={(guard) => {
          guards.push(guard);
          return () => {};
        }}
      />
    ),
  );
  async function configure() {
    fireEvent.click(screen.getByRole('button', { name: '配置新实验' }));
    await screen.findByRole('option', { name: f.draft.config.name });
    fireEvent.change(screen.getByLabelText('选择策略'), { target: { value: f.draft.id } });
    await screen.findByRole('option', { name: new RegExp(`^v${f.release.version}`) });
    fireEvent.change(screen.getByLabelText('冻结发布版本'), { target: { value: f.release.id } });
    fireEvent.change(screen.getByLabelText('实验名称'), { target: { value: f.request.name } });
    fireEvent.change(screen.getByLabelText('初始资金'), {
      target: { value: f.request.initial_cash },
    });
  }
  async function inspect() {
    await configure();
    fireEvent.click(screen.getByRole('button', { name: '检查创建条件' }));
    await screen.findByRole('heading', {
      name: ready ? '本次条件通过，尚未创建' : '暂不能创建实验',
    });
  }
  async function confirm() {
    await inspect();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: '确认创建实验' }));
  }
  return {
    f,
    calls,
    state,
    guards,
    onCreated,
    onNavigate,
    fetch,
    ...view,
    configure,
    inspect,
    confirm,
  };
}
describe('same-page normal experiment creation', () => {
  it('explains an absent per-order cap without inventing a limit or creating an account', async () => {
    const s = setup();
    Object.assign(s.f.check.execution!.rules, { max_order_quantity: null });
    await s.inspect();
    const summary = screen.getByText('完整费用、执行机会与独立基准');
    fireEvent.click(summary);
    const details = summary.closest('details')!;
    expect(within(details).getByText('未设置单笔数量上限')).toBeVisible();
    expect(within(details).queryByText('null', { exact: true })).not.toBeInTheDocument();
    expect(s.calls.filter((call) => call.method === 'POST').map((call) => call.path)).toEqual([
      '/api/v1/simulations/creation-check',
    ]);
  });
  it('does not read or write until the user opens and checks the form', async () => {
    const s = setup();
    expect(s.fetch).not.toHaveBeenCalled();
    await s.configure();
    expect(s.calls.map((c) => c.method)).toEqual(['GET', 'GET']);
    expect(screen.queryByRole('button', { name: '确认创建实验' })).not.toBeInTheDocument();
  });
  it('shows explicit real source blocking without granting permissions', async () => {
    const s = setup('real');
    await s.inspect();
    expect(screen.getByText('真实前瞻模拟来源用途尚未获准。')).toBeVisible();
    expect(screen.queryByRole('button', { name: '确认创建实验' })).not.toBeInTheDocument();
    expect(s.calls.filter((c) => c.method === 'POST')).toHaveLength(1);
    expect(s.calls.at(-1)?.path).toBe('/api/v1/simulations/creation-check');
  });
  it.each([
    ['CREATION_CAPITAL_BELOW_LOT', '初始资金不足最小交易单位'],
    ['CREATION_HISTORICAL_VOLUME_BELOW_LOT', '保守数量上限不足最小交易单位'],
  ])('shows the server-owned %s blocker without computing a local order', async (code, message) => {
    const s = setup('fixture', false);
    s.state.check = async () =>
      creationResponse({ ...s.f.check, reasons: [{ category: 'creation', code }] });
    await s.inspect();
    expect(screen.getByText(new RegExp(message))).toBeVisible();
    expect(screen.queryByRole('button', { name: '确认创建实验' })).not.toBeInTheDocument();
    expect(s.calls.filter((call) => call.method === 'POST').map((call) => call.path)).toEqual([
      '/api/v1/simulations/creation-check',
    ]);
  });
  it('confirms full frozen fees and creates both accounts without enabling them', async () => {
    const s = setup();
    await s.inspect();
    fireEvent.click(screen.getByText('完整费用、执行机会与独立基准'));
    expect(screen.getByText('最低手续费')).toBeVisible();
    expect(screen.getByText(/账户之间不汇总总资产或总收益/)).toBeVisible();
    expect(screen.getByRole('button', { name: '确认创建实验' })).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: '确认创建实验' }));
    const link = await screen.findByRole('link', { name: '打开本次实验账户' });
    const url = new URL(link.getAttribute('href')!, window.location.href);
    expect(url.searchParams.get('account')).toBe(s.f.created.id);
    expect(url.searchParams.get('account_release')).toBe(s.f.release.id);
    expect(url.searchParams.get('account_instrument')).toBe(s.f.created.instrument_id);
    expect(url.searchParams.get('simulation_scope')).toBe('fixture');
    expect(url.searchParams.get('account_from')).toBe('creation');
    expect(screen.getByRole('heading', { name: s.f.request.name })).toBeVisible();
    expect(screen.getByText(/两个账户零订单、零执行窗口/)).toBeVisible();
    expect(s.onCreated).toHaveBeenCalledExactlyOnceWith(s.f.created);
    const writes = s.calls.filter((c) => c.path === '/api/v1/simulations');
    expect(writes).toHaveLength(1);
    expect(writes[0].init).not.toHaveProperty('signal');
  });
  it('retains the original unknown command and resolves it only by exact key', async () => {
    const s = setup();
    s.state.write = async () => creationResponse({ detail: { code: 'UNCONFIRMED' } }, 503);
    await s.confirm();
    await screen.findByText('创建结果待确认');
    expect(screen.getByLabelText('实验名称')).toBeDisabled();
    expect(screen.getByRole('button', { name: '收起创建表单' })).toBeDisabled();
    expect(s.guards.at(-1)).toMatchObject({ busy: true, canSave: false });
    const command = s.calls.find((c) => c.path === '/api/v1/simulations')!.body as CreationCommand;
    s.state.lookup = 'not_found';
    fireEvent.click(screen.getByRole('button', { name: '核对本次创建结果' }));
    await screen.findByText(/尚未查到已确认结果/);
    expect(screen.queryByRole('link', { name: '打开本次实验账户' })).not.toBeInTheDocument();
    expect(s.guards.at(-1)?.busy).toBe(true);
    s.state.lookup = 'created';
    fireEvent.click(screen.getByRole('button', { name: '核对本次创建结果' }));
    await screen.findByRole('link', { name: '打开本次实验账户' });
    expect(s.calls.filter((c) => c.path === '/api/v1/simulations')).toHaveLength(1);
    expect(
      s.calls
        .filter((c) => c.path.startsWith('/api/v1/simulations/creation-commands/'))
        .every((c) => c.path.includes(command.idempotency_key)),
    ).toBe(true);
    await waitFor(() => expect(s.guards.at(-1)?.busy).toBe(false));
  });
  it('retries unknown submission with the exact same key and input, never a new command', async () => {
    const s = setup();
    s.state.write = async () => {
      throw new Error('SYNTHETIC_NETWORK_UNKNOWN');
    };
    await s.confirm();
    await screen.findByText('创建结果待确认');
    s.state.write = async () => creationResponse(s.f.created, 201);
    fireEvent.click(screen.getByRole('button', { name: '按原操作标识确认重试' }));
    await screen.findByRole('link', { name: '打开本次实验账户' });
    const writes = s.calls.filter((c) => c.path === '/api/v1/simulations');
    expect(writes).toHaveLength(2);
    expect(writes[1].body).toEqual(writes[0].body);
  });
  it('keeps a submitted write alive while ordinary readers are aborted on teardown', async () => {
    const s = setup();
    let finish!: (response: Response) => void;
    s.state.write = () =>
      new Promise((resolve) => {
        finish = resolve;
      });
    await s.confirm();
    await screen.findByText('正在提交本次创建…');
    const write = s.calls.find((c) => c.path === '/api/v1/simulations')!;
    expect(write.init).not.toHaveProperty('signal');
    s.unmount();
    await act(async () => {
      finish(creationResponse(s.f.created, 201));
    });
    expect(s.onCreated).not.toHaveBeenCalled();
  });
  it('withdraws a successful check on edited inputs and rejects a late cancelled check', async () => {
    const s = setup();
    await s.inspect();
    fireEvent.change(screen.getByLabelText('实验名称'), { target: { value: '第二个实验' } });
    expect(screen.queryByText('本次条件通过，尚未创建')).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    let finish!: (response: Response) => void;
    s.state.check = () =>
      new Promise((resolve) => {
        finish = resolve;
      });
    fireEvent.click(screen.getByRole('button', { name: '检查创建条件' }));
    await screen.findByRole('button', { name: '正在检查创建条件…' });
    fireEvent.change(screen.getByLabelText('实验名称'), { target: { value: '第三个实验' } });
    await act(async () => {
      finish(creationResponse(s.f.check));
    });
    expect(screen.queryByText('本次条件通过，尚未创建')).not.toBeInTheDocument();
    expect(screen.getByLabelText('实验名称')).toHaveValue('第三个实验');
  });
  it('clears preflight after explicit denial and preserves local inputs', async () => {
    const s = setup();
    s.state.write = async () =>
      creationResponse({ detail: { code: 'REVOKED', message: 'private' } }, 403);
    await s.confirm();
    await screen.findByRole('alert');
    expect(screen.getByRole('alert')).not.toHaveTextContent('private');
    expect(screen.getByLabelText('实验名称')).toHaveValue(s.f.request.name);
    expect(screen.getByLabelText('实验名称')).toBeEnabled();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });
  it('keeps the original intent unknown after a retry denial instead of claiming rollback', async () => {
    const s = setup();
    s.state.write = async () => creationResponse({}, 503);
    await s.confirm();
    await screen.findByText('创建结果待确认');
    s.state.write = async () => creationResponse({}, 403);
    fireEvent.click(screen.getByRole('button', { name: '按原操作标识确认重试' }));
    await waitFor(() =>
      expect(s.calls.filter((c) => c.path === '/api/v1/simulations')).toHaveLength(2),
    );
    await waitFor(() =>
      expect(
        within(screen.getByRole('region', { name: '新建模拟实验' })).getByText('创建结果待确认'),
      ).toBeVisible(),
    );
    expect(s.guards.at(-1)?.busy).toBe(true);
    expect(screen.getByLabelText('实验名称')).toBeDisabled();
  });
  it('holds the original mounted input and command through an App navigation decision', async () => {
    // jsdom dialog presentation is scoped here; this is not native-history evidence.
    const prototype = HTMLDialogElement.prototype;
    const show = Object.getOwnPropertyDescriptor(prototype, 'showModal');
    const close = Object.getOwnPropertyDescriptor(prototype, 'close');
    Object.defineProperty(prototype, 'showModal', {
      configurable: true,
      value() {
        this.setAttribute('open', '');
      },
    });
    Object.defineProperty(prototype, 'close', {
      configurable: true,
      value() {
        this.removeAttribute('open');
      },
    });
    try {
      const s = setup('fixture', true, true);
      s.state.write = async () => creationResponse({}, 503);
      await s.confirm();
      await screen.findByText('创建结果待确认');
      const original = s.calls.find((c) => c.path === '/api/v1/simulations')!.body;
      const input = screen.getByLabelText('实验名称');
      fireEvent.click(screen.getByRole('button', { name: '离开实验页' }));
      const dialog = screen.getByRole('dialog');
      expect(within(dialog).getByRole('button', { name: '放弃修改并继续' })).toBeDisabled();
      expect(within(dialog).getByRole('button', { name: '保存草稿并继续' })).toBeDisabled();
      fireEvent.click(within(dialog).getByRole('button', { name: '继续编辑' }));
      expect(s.onNavigate).not.toHaveBeenCalled();
      expect(screen.getByLabelText('实验名称')).toBe(input);
      expect(input).toHaveValue(s.f.request.name);
      fireEvent.click(screen.getByRole('button', { name: '核对本次创建结果' }));
      await screen.findByRole('link', { name: '打开本次实验账户' });
      expect(s.calls.filter((c) => c.path === '/api/v1/simulations').map((c) => c.body)).toEqual([
        original,
      ]);
      fireEvent.click(screen.getByRole('button', { name: '离开实验页' }));
      expect(s.onNavigate).toHaveBeenCalledTimes(1);
    } finally {
      if (show) Object.defineProperty(prototype, 'showModal', show);
      else Reflect.deleteProperty(prototype, 'showModal');
      if (close) Object.defineProperty(prototype, 'close', close);
      else Reflect.deleteProperty(prototype, 'close');
    }
  });
});
