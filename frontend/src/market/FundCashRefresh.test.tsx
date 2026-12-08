import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FundCashYield, FundCashYieldMetric } from './FundCashYield';
import { fundCashRecoveryFixture, fundCashRefreshFixture } from './fund-cash-refresh.test-support';
import { cashYieldFixture } from './fund-cash-yield.test-support';
import { useFundCashYield } from './use-fund-cash-yield';
import type { FundCashRefresh } from './fund-cash-refresh-api';
import { fundProfileKey } from './fund-profile-api';

const clients: QueryClient[] = [];
beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-23T06:00:00Z')));
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function Probe({ disabled = false }: { disabled?: boolean }) {
  const state = useFundCashYield(cashYieldFixture().overview, disabled);
  return (
    <>
      <dl aria-label="核心分配指标">
        <FundCashYieldMetric state={state} />
      </dl>
      <FundCashYield state={state} />
    </>
  );
}
function mount(initial: FundCashRefresh = fundCashRefreshFixture()) {
  const state = {
    response: initial,
    status: 200,
    pending: undefined as Promise<Response> | undefined,
  };
  const cash = cashYieldFixture().response;
  // A fresh synthetic GET may independently read the same original price and
  // source at this operational read clock; never change either input clock.
  cash.checked_at = initial.checked_at;
  cash.expires_at = initial.expires_at;
  const fetcher = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    expect(options?.method ?? 'GET').toBe('GET');
    expect(options?.body).toBeUndefined();
    if (url.pathname.endsWith('/cash-yield'))
      return new Response(JSON.stringify(cash), {
        headers: { 'content-type': 'application/json' },
      });
    expect(decodeURIComponent(url.pathname)).toBe(
      '/api/v1/instruments/XSHG:510300/fund-cash-refresh',
    );
    expect(url.search).toBe('');
    return (
      state.pending ??
      new Response(
        JSON.stringify(
          state.status === 200 ? state.response : { detail: { code: 'CLOSED_FAILURE' } },
        ),
        { status: state.status, headers: { 'content-type': 'application/json' } },
      )
    );
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const tree = (hidden = false, disabled = false) => (
    <QueryClientProvider client={client}>
      <Activity mode={hidden ? 'hidden' : 'visible'}>
        <Probe disabled={disabled} />
      </Activity>
    </QueryClientProvider>
  );
  return { ...render(tree()), tree, client, fetcher, state };
}
const core = () => screen.getByLabelText('核心分配指标');
const refresh = () => screen.getByLabelText('现金分配来源核查');
const status = () => screen.getByRole('status', { name: '来源核查状态' });
const refreshCalls = (fetcher: ReturnType<typeof vi.fn>) =>
  fetcher.mock.calls.filter(([url]) => String(url).includes('/fund-cash-refresh')).length;
const rateCalls = (fetcher: ReturnType<typeof vi.fn>) =>
  fetcher.mock.calls.filter(([url]) => String(url).includes('/cash-yield')).length;

describe('cash source schedule stays inline and independent of the price-bound rate', () => {
  it('hides recovery evidence during a pending read and after failure, then accepts only a fresh valid plan', async () => {
    const view = mount(fundCashRecoveryFixture());
    await waitFor(() =>
      expect(screen.getByLabelText('恢复计划')).toHaveTextContent('已登记未来核查计划'),
    );
    await waitFor(() => expect(core()).toHaveTextContent('2.46%'));
    fireEvent.click(within(refresh()).getByText('展开来源核查记录与计划'));
    let complete: (value: Response) => void = () => {};
    view.state.pending = new Promise((resolve) => {
      complete = resolve;
    });
    fireEvent.click(within(refresh()).getByRole('button', { name: '重新读取核查状态' }));
    await waitFor(() => expect(status()).toHaveTextContent('正在读取来源核查状态'));
    expect(screen.queryByLabelText('恢复计划')).not.toBeInTheDocument();
    expect(refresh()).not.toHaveTextContent('2'.repeat(32));
    expect(core()).toHaveTextContent('2.46%');
    await act(async () => complete(new Response('{}', { status: 503 })));
    await waitFor(() => expect(status()).toHaveTextContent('来源核查状态待确认'));
    expect(screen.queryByLabelText('恢复计划')).not.toBeInTheDocument();
    view.state.pending = undefined;
    view.state.response = fundCashRecoveryFixture('due');
    fireEvent.click(within(refresh()).getByRole('button', { name: '重新读取核查状态' }));
    await waitFor(() =>
      expect(screen.getByLabelText('恢复计划')).toHaveTextContent('计划时点已到，待后台核验'),
    );
    expect(core()).toHaveTextContent('2.46%');
    expect(rateCalls(view.fetcher)).toBe(1);
    expect(refreshCalls(view.fetcher)).toBe(3);
  });
  it.each([
    ['scheduled', '已登记未来核查计划'],
    ['due', '计划时点已到，待后台核验'],
    ['consumed', '已按恢复许可开始新核查'],
  ] as const)(
    'shows the %s recovery plan with original unknown and same-page details',
    async (state, label) => {
      const dto = fundCashRecoveryFixture(state),
        view = mount(dto);
      await waitFor(() => expect(screen.getByLabelText('恢复计划')).toHaveTextContent(label));
      expect(screen.getByLabelText('原核查结果')).toHaveTextContent('原核查结果仍未确认');
      expect(core()).toHaveTextContent('2.46%');
      const plan = screen.getByLabelText('恢复计划');
      expect(plan.querySelector('time')).toHaveAttribute(
        'dateTime',
        state === 'consumed' ? dto.recovery!.consumed_at : dto.recovery!.next_attempt_at,
      );
      const details = refresh().querySelector('details')!;
      expect(details.open).toBe(false);
      const location = window.location.href;
      fireEvent.click(within(refresh()).getByText('展开来源核查记录与计划'));
      expect(details.open).toBe(true);
      expect(details).toHaveTextContent(dto.recovery!.request_id);
      expect(details).toHaveTextContent(dto.recovery!.original_attempt_id);
      expect(details).toHaveTextContent('不证明原进程已退出');
      expect(details).not.toHaveTextContent('未安排自动重试');
      expect(within(refresh()).getAllByRole('button')).toHaveLength(1);
      expect(window.location.href).toBe(location);
      expect(refreshCalls(view.fetcher)).toBe(1);
      expect(rateCalls(view.fetcher)).toBe(1);
    },
  );
  it('shows a compact status and expands original plan and anchors without extra reads or navigation', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('现金分配来源按计划核查'));
    await waitFor(() => expect(core()).toHaveTextContent('2.46%'));
    expect(status()).toHaveTextContent('最近成功');
    const details = refresh().querySelector('details')!;
    expect(details.open).toBe(false);
    const location = window.location.href;
    fireEvent.click(within(refresh()).getByText('展开来源核查记录与计划'));
    await waitFor(() => expect(details.open).toBe(true));
    expect(within(details).getByText('a'.repeat(64))).toBeVisible();
    expect(within(details).getByText('b'.repeat(64))).toBeVisible();
    expect(details.querySelector('time[datetime="2026-10-23T16:05:00Z"]')).not.toBeNull();
    expect(details).toHaveTextContent('2026/10/24 00:05:00');
    expect(details).toHaveTextContent('首次事实时间保留');
    expect(details).toHaveTextContent('来源核查成功不代表分配率已经重新计算');
    expect(window.location.href).toBe(location);
    expect(refreshCalls(view.fetcher)).toBe(1);
    expect(rateCalls(view.fetcher)).toBe(1);
  });

  it.each([
    'not_recorded',
    'in_progress',
    'unconfirmed',
    'retry_wait',
    'overdue',
    'disabled',
  ] as const)(
    'keeps valid dated rate while showing the separate %s operational state',
    async (value) => {
      const dto = fundCashRefreshFixture(value);
      vi.spyOn(Date, 'now').mockReturnValue(Date.parse(dto.checked_at));
      const view = mount(dto);
      await waitFor(() =>
        expect(status().querySelector('[data-state]')).toHaveAttribute('data-state', value),
      );
      await waitFor(() => expect(core()).toHaveTextContent('2.46%'));
      fireEvent.click(within(refresh()).getByText('展开来源核查记录与计划'));
      if (value === 'unconfirmed') {
        expect(status()).toHaveTextContent('自动重试已暂停');
        expect(refresh()).toHaveTextContent('未安排自动重试');
        expect(refresh()).not.toHaveTextContent('2026/10/24 00:05');
      }
      if (value === 'disabled') {
        expect(status()).toHaveTextContent('配置关闭');
        expect(refresh()).toHaveTextContent('已关闭；不证明后台配置或在线');
      }
      if (value === 'not_recorded') expect(refresh()).not.toHaveTextContent('0.00%');
      expect(rateCalls(view.fetcher)).toBe(1);
    },
  );

  it.each([503, 502])(
    'rechecks only status on %i without erasing or recalculating the rate',
    async (httpStatus) => {
      const view = mount();
      await waitFor(() => expect(status()).toHaveTextContent('按计划核查'));
      await waitFor(() => expect(core()).toHaveTextContent('2.46%'));
      fireEvent.click(within(refresh()).getByText('展开来源核查记录与计划'));
      view.state.status = httpStatus;
      fireEvent.click(within(refresh()).getByRole('button', { name: '重新读取核查状态' }));
      await waitFor(() => expect(status()).toHaveTextContent('来源核查状态待确认'));
      expect(status()).not.toHaveTextContent('最近成功');
      expect(core()).toHaveTextContent('2.46%');
      expect(refreshCalls(view.fetcher)).toBe(2);
      expect(rateCalls(view.fetcher)).toBe(1);
      view.state.status = 200;
      fireEvent.click(within(refresh()).getByRole('button', { name: '重新读取核查状态' }));
      await waitFor(() => expect(status()).toHaveTextContent('按计划核查'));
      expect(rateCalls(view.fetcher)).toBe(1);
    },
  );

  it('hides an old successful status while a manual status-only read remains pending', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('按计划核查'));
    await waitFor(() => expect(core()).toHaveTextContent('2.46%'));
    let complete: (value: Response) => void = () => {};
    view.state.pending = new Promise((resolve) => {
      complete = resolve;
    });
    fireEvent.click(within(refresh()).getByText('展开来源核查记录与计划'));
    fireEvent.click(within(refresh()).getByRole('button', { name: '重新读取核查状态' }));
    await waitFor(() => expect(status()).toHaveTextContent('正在读取来源核查状态'));
    expect(status()).not.toHaveTextContent('最近成功');
    expect(core()).toHaveTextContent('2.46%');
    await act(async () => complete(new Response(JSON.stringify(fundCashRefreshFixture()))));
    await waitFor(() => expect(status()).toHaveTextContent('最近成功'));
  });

  it('withdraws cash values on status403 without erasing independent profile or price queries', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('按计划核查'));
    await waitFor(() => expect(core()).toHaveTextContent('2.46%'));
    const profileKey = fundProfileKey('XSHG:510300');
    const prices = ['service', 'independent-original-prices'];
    view.client.setQueryData(profileKey, { retained: 'profile' });
    view.client.setQueryData(prices, { retained: 'prices' });
    view.state.status = 403;
    fireEvent.click(within(refresh()).getByText('展开来源核查记录与计划'));
    fireEvent.click(within(refresh()).getByRole('button', { name: '重新读取核查状态' }));
    await waitFor(() => expect(core()).not.toHaveTextContent('2.46%'));
    expect(screen.queryByLabelText('现金分配来源核查')).not.toBeInTheDocument();
    expect(view.client.getQueryData(profileKey)).toEqual({ retained: 'profile' });
    expect(view.client.getQueryData(prices)).toEqual({ retained: 'prices' });
    expect(rateCalls(view.fetcher)).toBe(1);
  });
});
