import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { StrategyOverview } from './StrategyOverview';
import {
  OVERVIEW_NOW,
  overviewFixture,
  overviewResponse,
  runningOverview,
} from './overview.test-support';
import { normalizeOverviewOptions, overviewFamily } from './overview-api';

beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(Date.parse(OVERVIEW_NOW)));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function service(initial = overviewFixture(6)) {
  const state = { value: initial as unknown, status: 200 };
  const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async () => overviewResponse(state.value, state.status),
  );
  vi.stubGlobal('fetch', fetch);
  return { state, fetch };
}
function mount(props: Parameters<typeof StrategyOverview>[0] = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  const view = (next: typeof props) => (
    <QueryClientProvider client={client}>
      <StrategyOverview {...next} />
      <input aria-label="独立编辑草稿" defaultValue="保留的研究假设" />
    </QueryClientProvider>
  );
  const result = render(view(props));
  return { ...result, client, update: (next: typeof props) => result.rerender(view(next)) };
}
const root = () => screen.getByRole('region', { name: '已发布策略运行总览' });
const rows = () => root().querySelectorAll('.strategy-overview-row');
describe('published strategy overview is a separate read owner', () => {
  it('shows four exact releases, expands locally and does not choose a current/best version', async () => {
    const source = service();
    mount();
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    expect(rows()).toHaveLength(4);
    expect(root()).toHaveTextContent('6 个发布版本 · 完整结果');
    expect(root()).toHaveTextContent('最近任务更新');
    expect(root()).not.toHaveTextContent('最近运行完成');
    expect(root()).not.toHaveTextContent('当前版本');
    fireEvent.click(screen.getByRole('button', { name: '展开更多发布版本（2）' }));
    expect(rows()).toHaveLength(6);
    expect(source.fetch).toHaveBeenCalledTimes(1);
    const first = rows()[0] as HTMLElement;
    expect(
      within(first).getByRole('link', { name: '查看固定版本' }).getAttribute('href'),
    ).toContain('release=10000000-0000-4000-8000-000000000001');
    expect(
      within(first).getByRole('link', { name: '查看固定版本' }).getAttribute('href'),
    ).toContain('release_scope=real');
    fireEvent.click(within(first).getByText('展开此版本配置与运行依据'));
    expect(first.querySelector('details')).toHaveAttribute('open');
    expect(first).toHaveTextContent('不含隐藏基准');
    expect(screen.queryByRole('button', { name: /启用|暂停|停止/ })).toBeNull();
  });
  it('keeps filters complete and server-owned, and does not request while editing fields', async () => {
    const source = service(overviewFixture(1));
    mount();
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    fireEvent.click(screen.getByText('筛选与排序', { exact: true }));
    fireEvent.change(screen.getByLabelText('搜索策略或品种'), { target: { value: '  %_  ' } });
    fireEvent.change(screen.getByLabelText('总览核验状态'), { target: { value: 'disabled' } });
    expect(source.fetch).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText('更多筛选', { exact: true }));
    fireEvent.change(screen.getByLabelText('总览市场分类'), { target: { value: 'a-shares' } });
    source.state.value = overviewFixture(0, {
      q: '%_',
      actual_state: 'disabled',
      category_id: 'a-shares',
    });
    fireEvent.click(screen.getByRole('button', { name: '应用筛选' }));
    await screen.findByText(/这个范围尚无匹配的已发布版本/);
    const query = new URL(String(source.fetch.mock.calls[1][0]), 'http://localhost').searchParams;
    expect(query.get('q')).toBe('%_');
    expect(query.get('category_id')).toBe('a-shares');
    expect(query.get('actual_state')).toBe('disabled');
    expect(source.fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });
  it('refreshes without changing a dirty editor or allowing navigation', async () => {
    const source = service(overviewFixture(1));
    const view = mount({ navigationLocked: true });
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    fireEvent.change(screen.getByLabelText('独立编辑草稿'), { target: { value: '尚未保存' } });
    expect(screen.queryByRole('link', { name: '查看固定版本' })).toBeNull();
    expect(screen.getByRole('button', { name: '查看固定版本' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '刷新运行总览' }));
    await waitFor(() => expect(source.fetch).toHaveBeenCalledTimes(2));
    expect(screen.getByLabelText('独立编辑草稿')).toHaveValue('尚未保存');
    view.update({ navigationLocked: false });
    await screen.findByRole('link', { name: '查看固定版本' });
  });
  it('withdraws current evidence immediately during refresh and on503, but marks the retained static snapshot', async () => {
    const source = service(runningOverview());
    mount();
    await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
    expect(within(rows()[0] as HTMLElement).getByText('观察调度就绪')).toBeVisible();
    let finish!: (value: Response) => void;
    source.fetch.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    fireEvent.click(screen.getByRole('button', { name: '刷新运行总览' }));
    await screen.findByText('当前状态待核对');
    expect(root()).toHaveAttribute('data-current', 'false');
    await act(async () => finish(overviewResponse({}, 503)));
    expect(await screen.findByText(/总览读取未完成/)).toBeVisible();
    expect(screen.getByRole('heading', { name: '独立研究版本 1' })).toBeVisible();
    expect(within(rows()[0] as HTMLElement).queryByText('观察调度就绪')).toBeNull();
    expect(screen.getByText('数量待核对')).toBeVisible();
  });
  it.each([403, 'invalid'] as const)(
    'clears the whole scope cache after %s and does not resurrect it after503',
    async (failure) => {
      const source = service(overviewFixture(1));
      const view = mount();
      await screen.findByRole('heading', { name: '独立研究版本 1' });
      view.client.setQueryData([...overviewFamily('real'), { fakeFilter: true }], {
        response: overviewFixture(),
      });
      source.state.status = failure === 403 ? 403 : 200;
      source.state.value = failure === 403 ? {} : { ...overviewFixture(), contract: 'old' };
      fireEvent.click(screen.getByRole('button', { name: '刷新运行总览' }));
      await screen.findByText(failure === 403 ? /总览读取权限已撤回/ : /总览响应未通过核验/);
      expect(rows()).toHaveLength(0);
      expect(
        view.client
          .getQueryCache()
          .findAll({ queryKey: overviewFamily('real') })
          .every((entry) => entry.state.data === undefined),
      ).toBe(true);
      source.state.status = 503;
      fireEvent.click(screen.getByRole('button', { name: '刷新运行总览' }));
      await screen.findByText(/总览读取未完成/);
      expect(rows()).toHaveLength(0);
    },
  );
  it('expires on monotonic time even when the wall clock moves backwards', async () => {
    vi.useFakeTimers({ toFake: ['performance', 'setTimeout', 'clearTimeout'] });
    const value = runningOverview();
    value.expires_at = '2026-09-16T11:00:00.060000Z';
    service(value);
    mount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(root()).toHaveAttribute('data-current', 'true');
    vi.mocked(Date.now).mockReturnValue(Date.parse(OVERVIEW_NOW) - 86_400_000);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(61);
    });
    expect(root()).toHaveAttribute('data-current', 'false');
    expect(within(rows()[0] as HTMLElement).queryByText('观察调度就绪')).toBeNull();
  });
  it('treats an exact zero TTL as expired rather than a fresh minute', async () => {
    const value = runningOverview();
    value.expires_at = value.checked_at;
    service(value);
    mount();
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    expect(root()).toHaveAttribute('data-current', 'false');
    expect(screen.getByText('当前状态待核对')).toBeVisible();
  });
  it('withdraws positive state while hidden, aborts the read and rejects late data before visible reload', async () => {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    const source = service(runningOverview());
    mount();
    await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
    let finish!: (value: Response) => void;
    source.fetch.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    fireEvent.click(screen.getByRole('button', { name: '刷新运行总览' }));
    await waitFor(() => expect(source.fetch).toHaveBeenCalledTimes(2));
    await act(async () => {
      visibility.mockReturnValue('hidden');
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(root()).toHaveAttribute('data-current', 'false');
    expect(source.fetch.mock.calls[1][1]?.signal?.aborted).toBe(true);
    const late = runningOverview();
    late.items[0].release.config.name = '迟到数据不可复活';
    await act(async () => finish(overviewResponse(late)));
    expect(screen.queryByRole('heading', { name: '迟到数据不可复活' })).toBeNull();
    await act(async () => {
      visibility.mockReturnValue('visible');
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await waitFor(() => expect(source.fetch).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
  });
  it('changes scope only explicitly, aborts old reads and rejects their late response', async () => {
    let resolveOld!: (response: Response) => void;
    let oldSignal: AbortSignal | undefined;
    const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('scope=fixture'))
        return overviewResponse(overviewFixture(1, { scope: 'fixture' }));
      oldSignal = init?.signal as AbortSignal;
      return new Promise<Response>((resolve) => {
        resolveOld = resolve;
      });
    });
    vi.stubGlobal('fetch', fetch);
    const view = mount();
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    view.update({ scope: 'fixture' });
    await screen.findByText('显式 TEST 夹具范围 · 非真实运行或业绩');
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    expect(oldSignal?.aborted).toBe(true);
    await act(async () => resolveOld(overviewResponse(overviewFixture(6))));
    expect(rows()).toHaveLength(1);
    expect(view.client.getQueryCache().findAll({ queryKey: overviewFamily('real') })).toHaveLength(
      0,
    );
    view.unmount();
    expect(
      view.client.getQueryCache().findAll({ queryKey: overviewFamily('fixture') }),
    ).toHaveLength(0);
  });
  it('keeps applied filters separate from in-progress text and preserves an archived intent', async () => {
    const value = overviewFixture(1, { include_archived: true });
    value.items[0].release.archived = value.items[0].release.lifecycle.archived = true;
    const source = service(overviewFixture(1));
    mount();
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    fireEvent.click(screen.getByText('筛选与排序', { exact: true }));
    fireEvent.click(screen.getByText('更多筛选', { exact: true }));
    fireEvent.click(screen.getByLabelText('含已归档'));
    source.state.value = value;
    fireEvent.click(screen.getByRole('button', { name: '应用筛选' }));
    await screen.findByText('已归档');
    expect(rows()[0]).toHaveTextContent('未启用');
    expect(rows()[0]).not.toHaveTextContent('已停止');
    expect(normalizeOverviewOptions({}).scope).toBe('real');
  });
  it('keeps filters closed initially and expands them in place without hiding version cores', async () => {
    const source = service(overviewFixture(1));
    mount();
    const user = userEvent.setup();
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    const summary = screen.getByText('筛选与排序', { selector: 'summary', exact: true });
    const panel = summary.closest('details')!;
    expect(panel).not.toHaveAttribute('open');
    expect(screen.getByLabelText('搜索策略或品种')).not.toBeVisible();
    expect(screen.getByRole('heading', { name: '独立研究版本 1' })).toBeVisible();
    await user.click(summary);
    expect(panel).toHaveAttribute('open');
    expect(screen.getByLabelText('搜索策略或品种')).toBeVisible();
    screen.getByLabelText('搜索策略或品种').focus();
    await user.keyboard('待应用的键盘输入');
    expect(screen.getByLabelText('搜索策略或品种')).toHaveValue('待应用的键盘输入');
    expect(source.fetch).toHaveBeenCalledTimes(1);
  });
  it('keeps full research text and instrument identity in same-page version details', async () => {
    const value = overviewFixture(1, { scope: 'fixture' });
    const hypothesis = '完整研究假设及明确限制。'.repeat(100);
    value.items[0].release.config.hypothesis = hypothesis;
    const identity = value.items[0].instrument.id;
    service(value);
    mount({ scope: 'fixture' });
    await screen.findByRole('heading', { name: '独立研究版本 1' });
    const row = rows()[0] as HTMLElement;
    expect(row.querySelector('.sov-description')).not.toHaveTextContent(identity);
    expect(row.querySelector('.sov-hypothesis')).toHaveTextContent(hypothesis);
    fireEvent.click(within(row).getByText('展开此版本配置与运行依据'));
    const details = row.querySelector<HTMLDetailsElement>('.sov-details')!;
    expect(details).toHaveAttribute('open');
    expect(within(details).getByText(hypothesis, { exact: true })).toBeVisible();
    expect(within(details).getByText(identity, { exact: true })).toBeVisible();
  });
});
