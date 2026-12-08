import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StrategyWorkspace } from './StrategyWorkspace';
import { createStrategyTestService, draftFixture, releaseFixture } from './strategy.test-support';
import { overviewFixture, overviewResponse, OVERVIEW_NOW } from './overview.test-support';
import { marketAnalysisMarkersKey } from '../market/analysis-markers-api';
import { marketSummariesKey } from '../market/market-summaries-api';

afterEach(() => vi.unstubAllGlobals());
function setup(service = createStrategyTestService([draftFixture()])) {
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <StrategyWorkspace />
    </QueryClientProvider>,
  );
  return { service, client, ...view };
}
async function rename(name = '我的趋势研究') {
  const input = await screen.findByLabelText('策略名称');
  fireEvent.change(input, { target: { value: name } });
  return input;
}
describe('persistent strategy workspace', () => {
  it('keeps the draft editor mounted while overview filters/refresh change and blocks dirty version navigation', async () => {
    const service = createStrategyTestService([draftFixture()]);
    const original = service.fetch;
    const overviewReads = vi.fn();
    service.fetch = async (input, init) => {
      if (String(input).includes('/strategies/overview?')) {
        overviewReads();
        return overviewResponse(overviewFixture(1));
      }
      return original(input, init);
    };
    const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.parse(OVERVIEW_NOW));
    try {
      setup(service);
      await screen.findByRole('heading', { name: '独立研究版本 1' });
      const editor = await rename('独立总览刷新不能丢失的输入');
      expect(screen.getByRole('button', { name: '查看固定版本' })).toBeDisabled();
      fireEvent.click(screen.getByRole('button', { name: '刷新运行总览' }));
      await waitFor(() => expect(overviewReads).toHaveBeenCalledTimes(2));
      expect(screen.getByLabelText('策略名称')).toBe(editor);
      expect(editor).toHaveValue('独立总览刷新不能丢失的输入');
      expect(service.state.writes).toBe(0);
      fireEvent.click(screen.getByRole('button', { name: '保存草稿' }));
      await waitFor(() => expect(overviewReads).toHaveBeenCalledTimes(3));
      expect(service.state.writes).toBe(1);
      expect(editor).toHaveValue('独立总览刷新不能丢失的输入');
    } finally {
      clock.mockRestore();
    }
  });
  it('prevents the version link from discarding dirty input or issuing writes', async () => {
    const draft = draftFixture();
    const service = createStrategyTestService([draft], [releaseFixture(draft)]);
    setup(service);
    await screen.findByRole('link', { name: '查看此版本' });
    await rename('尚未保存的研究假设');
    expect(screen.queryByRole('link', { name: '查看此版本' })).not.toBeInTheDocument();
    const disabled = screen.getByRole('button', { name: '查看此版本' });
    expect(disabled).toBeDisabled();
    const location = window.location.href;
    await userEvent.click(disabled);
    expect(window.location.href).toBe(location);
    expect(screen.getByLabelText('策略名称')).toHaveValue('尚未保存的研究假设');
    expect(service.state.writes).toBe(0);
  });
  it('does not navigate through a version link while an unrelated version command is pending', async () => {
    const draft = draftFixture();
    const service = createStrategyTestService([draft], [releaseFixture(draft)]);
    const original = service.fetch;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    service.fetch = async (input, init) => {
      if (init?.method === 'PUT') await gate;
      return original(input, init);
    };
    setup(service);
    await screen.findByRole('link', { name: '查看此版本' });
    const location = window.location.href;
    fireEvent.click(screen.getByRole('button', { name: '归档版本' }));
    try {
      const disabled = await screen.findByRole('button', { name: '查看此版本' });
      expect(disabled).toBeDisabled();
      expect(screen.queryByRole('link', { name: '查看此版本' })).not.toBeInTheDocument();
      await userEvent.click(disabled);
      expect(window.location.href).toBe(location);
      expect(screen.getByLabelText('策略名称')).toHaveValue(draft.config.name);
      expect(service.state.writes).toBe(0);
    } finally {
      await act(async () => {
        release();
      });
    }
    await waitFor(() => expect(service.state.writes).toBe(1));
  });
  it.each(['XSHG:510300', 'TEST:version'])(
    'opens a published version with its exact identity and derived scope without writing (%s)',
    async (instrumentId) => {
      const draft = draftFixture();
      draft.config.instrument_ids = [instrumentId];
      const released = releaseFixture(draft);
      const service = createStrategyTestService([draft], [released]);
      window.history.replaceState(
        null,
        '',
        '/?page=strategies&account=original-account&include_archived=1',
      );
      setup(service);
      const link = await screen.findByRole('link', { name: '查看此版本' });
      const target = new URL(link.getAttribute('href')!, window.location.href);
      expect(Object.fromEntries(target.searchParams)).toEqual({
        page: 'strategies',
        strategy_from: 'strategies',
        account: 'original-account',
        include_archived: '1',
        release: released.id,
        release_scope: instrumentId.startsWith('TEST:') ? 'fixture' : 'real',
        release_instrument: instrumentId,
      });
      expect(service.state.writes).toBe(0);
    },
  );
  it('keeps a large strategy list compact and allows inline expansion and name search', async () => {
    const drafts = Array.from({ length: 100 }, (_, index) => {
      const draft = draftFixture();
      draft.id = `00000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`;
      draft.config.name = `研究草稿 ${index + 1}`;
      return draft;
    });
    setup(createStrategyTestService(drafts));
    const sidebar = within(screen.getByRole('complementary', { name: '策略列表' }));
    await sidebar.findByText('研究草稿 1', { exact: true });
    expect(sidebar.getAllByRole('listitem')).toHaveLength(3);
    const user = userEvent.setup();
    await user.click(sidebar.getByRole('button', { name: /展开更多策略/ }));
    expect(sidebar.getAllByRole('listitem')).toHaveLength(13);
    fireEvent.change(sidebar.getByRole('searchbox'), { target: { value: '研究草稿 100' } });
    expect(sidebar.getAllByRole('listitem')).toHaveLength(1);
    expect(sidebar.getByRole('button', { name: /研究草稿 100/ })).toBeVisible();
  });
  it('archives only list visibility and can restore a read-only version without changing configuration', async () => {
    const draft = draftFixture();
    const released = releaseFixture(draft);
    released.instance.desired_state = 'running';
    released.instance.actual_state = 'blocked';
    const service = createStrategyTestService([draft], [released]);
    const { client } = setup(service);
    client.setQueryData(marketAnalysisMarkersKey, { prior: 'registration count' });
    client.setQueryData(marketSummariesKey, { prior: 'independent quote' });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '归档版本' }));
    await waitFor(() => expect(service.state.releases[0].archived).toBe(true));
    expect(client.getQueryState(marketAnalysisMarkersKey)?.isInvalidated).toBe(true);
    expect(client.getQueryState(marketSummariesKey)?.isInvalidated).toBe(false);
    client.setQueryData(marketAnalysisMarkersKey, { prior: 'after archive count' });
    expect(service.state.releases[0].instance.desired_state).toBe('running');
    await user.click(screen.getByLabelText(/显示已归档/));
    await user.click(await screen.findByRole('button', { name: '恢复版本' }));
    await waitFor(() => expect(service.state.releases[0].archived).toBe(false));
    expect(client.getQueryState(marketAnalysisMarkersKey)?.isInvalidated).toBe(true);
    expect(client.getQueryState(marketSummariesKey)?.isInvalidated).toBe(false);
    expect(service.state.releases[0].config).toEqual(released.config);
  });
  it('creates a saved draft from the second registered template without invented performance', async () => {
    const { service } = setup(createStrategyTestService());
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /价格动量/ }));
    await user.click(screen.getByRole('button', { name: '创建草稿' }));
    expect(await screen.findByLabelText('动量阈值')).toHaveValue(0.01);
    expect(service.state.drafts[0].config.algorithm_id).toBe('price-momentum');
    expect(service.state.drafts[0].config.parameters.threshold_ratio).toBe('0.01');
    expect(screen.queryByText(/累计收益|关联账户：0|年化收益/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '发布此修订' })).toBeDisabled();
  });
  it('saves, validates, explicitly publishes and separately enables a source-blocked intent', async () => {
    const { service, client } = setup();
    client.setQueryData(marketAnalysisMarkersKey, { prior: 'registration count' });
    client.setQueryData(marketSummariesKey, { prior: 'independent quote' });
    const user = userEvent.setup();
    await rename();
    expect(screen.getByRole('button', { name: '校验已保存草稿' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '校验已保存草稿' })).toBeEnabled(),
    );
    expect(service.state.drafts[0].revision).toBe(2);
    await user.click(screen.getByRole('button', { name: '校验已保存草稿' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '发布此修订' })).toBeEnabled());
    expect(client.getQueryState(marketAnalysisMarkersKey)?.isInvalidated).toBe(false);
    await user.click(screen.getByRole('button', { name: '发布此修订' }));
    expect(screen.getByRole('button', { name: '确认发布版本' })).toBeDisabled();
    expect(service.state.releases).toHaveLength(0);
    await user.click(screen.getByLabelText('我理解发布只冻结研究配置，不启动调度，也不执行交易。'));
    await user.click(screen.getByRole('button', { name: '确认发布版本' }));
    expect(await screen.findByRole('button', { name: '启用观察调度' })).toBeEnabled();
    expect(client.getQueryState(marketAnalysisMarkersKey)?.isInvalidated).toBe(true);
    expect(client.getQueryState(marketSummariesKey)?.isInvalidated).toBe(false);
    client.setQueryData(marketAnalysisMarkersKey, { prior: 'new published count' });
    expect(service.state.releases[0].instance.desired_state).toBe('disabled');
    await user.click(screen.getByRole('button', { name: '启用观察调度' }));
    await user.click(screen.getByLabelText('我理解启用意图不等于已开始采集或交易。'));
    await user.click(screen.getByRole('button', { name: '确认启用观察' }));
    expect(await screen.findByText('希望启用')).toBeVisible();
    expect(await screen.findByText('前置条件未满足')).toBeVisible();
    expect(service.state.releases[0].instance.actual_state).toBe('blocked');
    expect(client.getQueryState(marketAnalysisMarkersKey)?.isInvalidated).toBe(false);
    const original = structuredClone(service.state.releases[0]);
    await user.click(screen.getByRole('button', { name: '复制为新草稿' }));
    await waitFor(() => expect(service.state.drafts).toHaveLength(2));
    await rename('副本上的新假设');
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '保存草稿' })).toBeDisabled());
    expect(service.state.releases[0]).toEqual(original);
    expect(service.state.drafts[0].origin_release_id).toBe(original.id);
  });
  it('keeps local input after a revision conflict and reloads only after explicit discard', async () => {
    const { service } = setup();
    const user = userEvent.setup();
    await rename('绝不能丢的本地假设');
    service.state.drafts[0].revision = 2;
    service.state.drafts[0].config.name = '另一窗口保存的名称';
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    expect(await screen.findByRole('heading', { name: '草稿版本发生冲突' })).toBeVisible();
    expect(screen.getByLabelText('策略名称')).toHaveValue('绝不能丢的本地假设');
    await user.click(screen.getByRole('button', { name: '重新载入' }));
    expect(screen.getByLabelText('策略名称')).toHaveValue('绝不能丢的本地假设');
    await user.click(screen.getByRole('button', { name: '放弃本地修改并载入' }));
    await waitFor(() =>
      expect(screen.getByLabelText('策略名称')).toHaveValue('另一窗口保存的名称'),
    );
  });
  it('reuses an idempotency key when a committed save acknowledgement is lost', async () => {
    const { service } = setup();
    const user = userEvent.setup();
    await rename('等待确认的研究');
    service.state.loseSaveResponse = true;
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    expect(await screen.findByRole('heading', { name: '操作未完成' })).toBeVisible();
    expect(screen.getByLabelText('策略名称')).toHaveValue('等待确认的研究');
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '保存草稿' })).toBeDisabled());
    const saves = service.calls.filter((item) => item.method === 'PATCH');
    expect(saves).toHaveLength(2);
    expect(saves[0].body.idempotency_key).toBe(saves[1].body.idempotency_key);
    expect(service.state.writes).toBe(1);
    expect(service.state.drafts[0].revision).toBe(2);
  });
  it('locks writes until acknowledgement and does not dispatch duplicate saves', async () => {
    const service = createStrategyTestService([draftFixture()]);
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    setup(service);
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === 'PATCH') await gate;
      return service.fetch(input, init);
    });
    await rename();
    const save = screen.getByRole('button', { name: '保存草稿' });
    fireEvent.click(save);
    fireEvent.click(save);
    await waitFor(() => expect(save).toBeDisabled());
    expect(screen.getByLabelText('策略名称')).toBeDisabled();
    expect(
      within(screen.getByRole('complementary', { name: '策略列表' })).getByRole('button', {
        name: '新建',
      }),
    ).toBeDisabled();
    await act(async () => release!());
    await waitFor(() =>
      expect(service.calls.filter((item) => item.method === 'PATCH')).toHaveLength(1),
    );
  });
  it('keeps dirty input when a background draft refresh fails', async () => {
    const { service, client } = setup();
    await rename('故障期间保留的输入');
    service.state.failDetail = true;
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['strategy-workspace', 'draft'] });
    });
    expect(
      await screen.findByRole('heading', { name: '草稿刷新失败，本地输入仍保留' }),
    ).toBeVisible();
    expect(screen.getByLabelText('策略名称')).toHaveValue('故障期间保留的输入');
  });
  it('reports saved validation errors without treating invalid drafts as published', async () => {
    setup();
    const user = userEvent.setup();
    fireEvent.change(await screen.findByLabelText('最小历史长度'), { target: { value: 2 } });
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '校验已保存草稿' })).toBeEnabled(),
    );
    await user.click(screen.getByRole('button', { name: '校验已保存草稿' }));
    expect(await screen.findByText(/当前规则至少需要 20 条日线/)).toBeVisible();
    expect(screen.getByRole('button', { name: '发布此修订' })).toBeDisabled();
  });
});
