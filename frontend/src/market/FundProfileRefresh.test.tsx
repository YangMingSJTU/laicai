import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FundProfile, ReportedFundAssets } from './FundProfile';
import { FUND_PROFILE_ID, fundProfileKey } from './fund-profile-api';
import { fundProfileRefreshKey } from './fund-profile-refresh-api';
import { fundProfileFixture, unavailableFundProfile } from './fund-profile.test-support';
import { fundProfileRefreshFixture } from './fund-profile-refresh.test-support';

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function setup() {
  const state = {
    refresh: fundProfileRefreshFixture() as unknown,
    refreshStatus: 200,
    profile: fundProfileFixture() as unknown,
    profileStatus: 200,
  };
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    const refresh = String(input).endsWith('/profile-refresh');
    return new Response(JSON.stringify(refresh ? state.refresh : state.profile), {
      status: refresh ? state.refreshStatus : state.profileStatus,
    });
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (id = FUND_PROFILE_ID, disabled = false) => (
    <QueryClientProvider client={client}>
      <FundProfile id={id} disabled={disabled} />
      <p>独立实验 · B · 90日</p>
    </QueryClientProvider>
  );
  const view = render(tree());
  return {
    state,
    fetch,
    client,
    ...view,
    update: (id = FUND_PROFILE_ID, disabled = false) => view.rerender(tree(id, disabled)),
    refreshCalls: () =>
      fetch.mock.calls.filter(([input]) => String(input).endsWith('/profile-refresh')),
    profileCalls: () => fetch.mock.calls.filter(([input]) => String(input).endsWith('/profile')),
  };
}
describe('same-page reported-profile operational refresh', () => {
  it('keeps one compact status and actual successful check time prominent, with evidence expanded inline', async () => {
    const source = setup();
    expect(await screen.findByText('按计划核查报告来源')).toBeVisible();
    expect(screen.getByText(/最近核查成功 2026\/10\/19 21:00:30/)).toBeVisible();
    expect(screen.queryByText('最近尝试')).toBeNull();
    expect(screen.getByText('1,643.21')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '展开报告资料与来源' }));
    expect(screen.getByRole('heading', { name: '资料自动核查' })).toBeVisible();
    expect(screen.getByText('最近尝试')).toBeVisible();
    expect(screen.getByText('下次核查计划')).toBeVisible();
    expect(screen.getByText(/实际核查确认来源与已存报告一致/)).toBeVisible();
    expect(screen.getByText(/后台扫描返回也不等于资料采集成功/)).toBeVisible();
    expect(screen.getByText('报告实际获取')).toBeVisible();
    expect(screen.getByText('独立实验 · B · 90日')).toBeVisible();
    expect(source.refreshCalls()).toHaveLength(1);
    expect(source.profileCalls()).toHaveLength(1);
    expect(screen.queryByRole('dialog')).toBeNull();
  });
  it.each([
    'disabled',
    'not_recorded',
    'in_progress',
    'unconfirmed',
    'retry_wait',
    'overdue',
  ] as const)('presents %s without claiming Worker availability or current fees', async (state) => {
    const source = setup();
    await screen.findByText('按计划核查报告来源');
    source.state.refresh = fundProfileRefreshFixture(state);
    fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
    const expected = {
      disabled: '本接口核查配置关闭',
      not_recorded: '等待首次核查记录',
      in_progress: '正在核查官方报告',
      unconfirmed: '上次核查尚未确认结束',
      retry_wait: '上次核查未完成，等待重试',
      overdue: '核查计划已过期，待核对',
    }[state];
    expect(await screen.findByText(expected)).toBeVisible();
    expect(screen.getByRole('region', { name: '基金资料' })).not.toHaveTextContent('Worker 在线');
    expect(screen.getByText('1,643.21')).toBeVisible();
  });
  it('shows the capped failure counter as at least six, while lower counts remain exact', async () => {
    const source = setup();
    await screen.findByText('按计划核查报告来源');
    fireEvent.click(screen.getByRole('button', { name: '展开报告资料与来源' }));
    for (const count of [5, 6]) {
      const refresh = fundProfileRefreshFixture('retry_wait');
      refresh.consecutive_failures = count;
      refresh.next_attempt_at = new Date(
        Date.parse(refresh.last_attempt_at!) + Math.min(15 * 2 ** (count - 1), 360) * 60_000,
      ).toISOString();
      source.state.refresh = refresh;
      fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
      await waitFor(() =>
        expect(
          screen
            .getByText('连续未成功次数')
            .nextElementSibling?.textContent?.startsWith(count === 6 ? '6+；' : '5；'),
        ).toBe(true),
      );
      expect(screen.getByText('连续未成功次数').nextElementSibling).not.toHaveTextContent(
        count === 6 ? /^6；/ : /^5\+/,
      );
    }
  });
  it.each([404, 503, 'bad200'] as const)(
    'withdraws operational status after %s, independently retaining the verified dated report',
    async (failure) => {
      const source = setup();
      await screen.findByText('按计划核查报告来源');
      source.state.refreshStatus = failure === 'bad200' ? 200 : failure;
      source.state.refresh =
        failure === 'bad200'
          ? { ...fundProfileRefreshFixture(), state: 'healthy' }
          : { private: 'PRIVATE' };
      fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
      expect(await screen.findByText('核查状态待确认')).toBeVisible();
      expect(screen.queryByText('按计划核查报告来源')).toBeNull();
      expect(screen.queryByText(/最近核查成功 2026/)).toBeNull();
      expect(screen.getByText('1,643.21')).toBeVisible();
      expect(screen.getByRole('region', { name: '基金资料' })).not.toHaveTextContent('PRIVATE');
      expect(source.client.getQueryData(fundProfileKey(FUND_PROFILE_ID))).toBeDefined();
      if (failure !== 503)
        expect(source.client.getQueryData(fundProfileRefreshKey(FUND_PROFILE_ID))).toBeUndefined();
    },
  );
  it('uses refresh 403 to withdraw the shared top and lower report, cancelling an old successful profile read', async () => {
    let forbidden = false,
      finish: (response: Response) => void = () => {};
    let profileSignal: AbortSignal | undefined;
    const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/profile-refresh'))
        return new Response(
          JSON.stringify(forbidden ? { private: 'PRIVATE' } : fundProfileRefreshFixture()),
          { status: forbidden ? 403 : 200 },
        );
      if (!forbidden) return new Response(JSON.stringify(fundProfileFixture()));
      profileSignal = init?.signal ?? undefined;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    });
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <dl aria-label="顶部行情">
          <ReportedFundAssets id={FUND_PROFILE_ID} fallback={<span>开盘</span>} />
        </dl>
        <FundProfile id={FUND_PROFILE_ID} />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getAllByText('1,643.21')).toHaveLength(2));
    forbidden = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
    await screen.findByRole('alert');
    expect(screen.queryByText('1,643.21')).toBeNull();
    expect(screen.getByLabelText('顶部行情')).toHaveTextContent('开盘');
    expect(screen.queryByText('按计划核查报告来源')).toBeNull();
    expect(profileSignal?.aborted).toBe(true);
    await act(async () => finish(new Response(JSON.stringify(fundProfileFixture()))));
    expect(client.getQueryData(fundProfileKey(FUND_PROFILE_ID))).toBeUndefined();
    expect(screen.queryByText('1,643.21')).toBeNull();
    expect(screen.getByRole('region', { name: '基金资料' })).not.toHaveTextContent('PRIVATE');
  });
  it('provides operational details inline before the first report has been collected', async () => {
    const source = setup();
    await screen.findByText('按计划核查报告来源');
    source.state.profile = unavailableFundProfile();
    source.state.refresh = fundProfileRefreshFixture('not_recorded');
    fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
    expect(await screen.findByText('基金资料尚未接入')).toBeVisible();
    expect(screen.getByText('尚无成功核查记录')).toBeVisible();
    fireEvent.click(screen.getByText('展开核查记录与计划'));
    expect(screen.getByText('尚无实际尝试依据')).toBeVisible();
    expect(screen.queryByText('0.00%')).toBeNull();
  });
  it.each([403, 404, 'bad200'] as const)(
    'withdraws refresh times immediately when report access returns %s',
    async (failure) => {
      const source = setup();
      await screen.findByText('按计划核查报告来源');
      source.state.profileStatus = failure === 'bad200' ? 200 : failure;
      source.state.profile =
        failure === 'bad200' ? { ...fundProfileFixture(), as_of: '2026-10-19' } : {};
      fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
      await screen.findByRole('alert');
      expect(screen.queryByText('按计划核查报告来源')).toBeNull();
      expect(screen.queryByText(/最近核查成功 2026/)).toBeNull();
      await waitFor(() =>
        expect(source.client.getQueryData(fundProfileRefreshKey(FUND_PROFILE_ID))).toBeUndefined(),
      );
    },
  );
  it('does not borrow the real operational status for another instrument or known withdrawn access', async () => {
    const source = setup();
    await screen.findByText('按计划核查报告来源');
    source.update(FUND_PROFILE_ID, true);
    expect(screen.getByText('基金资料展示已停用')).toBeVisible();
    expect(screen.queryByText('按计划核查报告来源')).toBeNull();
    await waitFor(() =>
      expect(source.client.getQueryData(fundProfileRefreshKey(FUND_PROFILE_ID))).toBeUndefined(),
    );
    source.update('TEST:PROFILE');
    expect(screen.queryByText('按计划核查报告来源')).toBeNull();
    expect(source.refreshCalls()).toHaveLength(1);
  });
  it('invalidates a stale status by monotonic time while a read hangs, despite wall-clock reversal', async () => {
    vi.useFakeTimers();
    let now = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const source = setup();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByText('按计划核查报告来源')).toBeVisible();
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>(() => {})),
    );
    fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
    now = 61000;
    vi.setSystemTime(new Date('2000-01-01T00:00:00Z'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60000);
    });
    expect(screen.getByText('核查状态待确认')).toBeVisible();
    expect(screen.queryByText('按计划核查报告来源')).toBeNull();
    expect(
      within(screen.getByRole('region', { name: '基金资料' })).getByText('1,643.21'),
    ).toBeVisible();
    expect(source.refreshCalls()).toHaveLength(1);
  });
});
