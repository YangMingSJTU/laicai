import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import type { Release } from './api';
import { StrategyObservationPanel } from './StrategyObservationPanel';
import { StrategyWorkspace } from './StrategyWorkspace';
import { observationRuntimeKey } from './observation-api';
import {
  observationFixture,
  observationPageFixture,
  runningFixture,
  runtimeFixture,
} from './observation.test-support';
import {
  configFixture,
  createStrategyTestService,
  draftFixture,
  releaseFixture,
} from './strategy.test-support';

afterEach(() => vi.unstubAllGlobals());
function setup(
  releases: Release[],
  service = createStrategyTestService([], releases),
  workspace = false,
) {
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } },
  });
  const perform = vi.fn().mockResolvedValue(null);
  const view = render(
    <QueryClientProvider client={client}>
      {workspace ? (
        <StrategyWorkspace />
      ) : (
        <StrategyObservationPanel releases={releases} pending={false} perform={perform} />
      )}
    </QueryClientProvider>,
  );
  return { client, service, perform, ...view };
}
function observed() {
  const draft = draftFixture();
  const release = releaseFixture(draft);
  const row = observationFixture(release);
  const service = createStrategyTestService([draft], [release]);
  service.state.runtimes[release.id] = runningFixture(release, row);
  service.state.observations[release.id] = observationPageFixture(release, [row]);
  return { draft, release, row, service };
}
describe('generic published strategy observation panel', () => {
  it('does not request a runtime or manufacture observations without a release', async () => {
    const { service } = setup([]);
    expect(screen.getByText('尚无可启用版本')).toBeVisible();
    expect(service.calls).toHaveLength(0);
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
  });
  it('shows independent evidence and generic algorithm metrics, with provenance on the same page', async () => {
    const { release, service } = observed();
    release.config = configFixture('price-momentum');
    const row = observationFixture(release);
    service.state.runtimes[release.id] = runningFixture(release, row);
    service.state.observations[release.id] = observationPageFixture(release, [row]);
    setup([release], service);
    expect(await screen.findByText('观察调度已就绪')).toBeVisible();
    const record = within(await screen.findByRole('article'));
    expect(record.getByText('区间价格变化')).toBeVisible();
    expect(record.getByText('2.5%')).toBeVisible();
    expect(record.getByText('区间价格变化 2.5%；固定阈值 1%。')).toBeVisible();
    expect(record.getByText(row.explanation)).not.toBeVisible();
    expect(record.queryByText('短均线')).not.toBeInTheDocument();
    expect(screen.queryByText(/命中率|累计收益|已运行/)).not.toBeInTheDocument();
    await userEvent.setup().click(record.getByText('展开本条依据与来源'));
    expect(record.getByText('完整计算说明')).toBeVisible();
    expect(record.getByText(row.explanation)).toBeVisible();
    expect(record.getByText('test-snapshot-1')).toBeVisible();
    expect(record.getByText('输入样本数')).toBeVisible();
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
  });
  it('keeps insufficient history and fixture scope explicit instead of neutral and zero weights', async () => {
    const { release, service } = observed();
    release.config.instrument_ids = ['TEST:510300'];
    const row = observationFixture(release);
    Object.assign(row, {
      status: 'insufficient',
      direction: null,
      target_weight: null,
      cash_weight: null,
      metrics: [],
      reason_code: 'INSUFFICIENT_HISTORY',
      kind: 'initialization',
      explanation: '历史不足，暂不能形成判断。',
    });
    service.state.runtimes[release.id] = runningFixture(release, row);
    service.state.observations[release.id] = observationPageFixture(release, [row]);
    setup([release], service);
    expect(await screen.findByText('合成夹具观察 · 非真实市场结果')).toBeVisible();
    const record = within(await screen.findByRole('article'));
    expect(record.getByText('样本不足')).toBeVisible();
    expect(record.getAllByText('—')).toHaveLength(2);
    expect(record.queryByText('中性')).not.toBeInTheDocument();
    expect(record.queryByText('0%')).not.toBeInTheDocument();
    await userEvent.setup().click(record.getByText('展开本条依据与来源'));
    expect(record.getByText(/初始化只建立当前基线/)).toBeVisible();
  });
  it('displays frozen source names and references, linking only safe HTTP references', async () => {
    const { release, service, row } = observed();
    row.inputs.sources[0].evidence_refs.push(
      'javascript:alert(1)',
      'data:text/html,unsafe',
      'https://user:secret@example.com/private',
    );
    setup([release], service);
    const record = within(await screen.findByRole('article'));
    await userEvent.setup().click(record.getByText('展开本条依据与来源'));
    expect(record.getByText('test-source-daily-v1')).toBeVisible();
    expect(record.getByText('docs/test-source-audit.md')).toBeVisible();
    const link = record.getByRole('link');
    expect(link).toHaveAttribute('href', 'https://example.com/source-audit');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(link).toHaveAttribute('target', '_blank');
    for (const reference of row.inputs.sources[0].evidence_refs.slice(2)) {
      expect(record.getByText(reference)).toBeVisible();
      expect(record.queryByRole('link', { name: reference })).not.toBeInTheDocument();
    }
    expect(record.getByText('原始行情观察')).toBeVisible();
    expect(record.getByText('日历快照 / 证据')).toBeVisible();
  });
  it('polls only runtime every minute and preserves dirty draft, observation context and expanded evidence', async () => {
    const { release, row, service } = observed();
    const { client } = setup([release], service, true);
    await screen.findByText('观察调度已就绪');
    const input = await screen.findByLabelText('策略名称');
    fireEvent.change(input, { target: { value: '不要覆盖的本地草稿' } });
    const details = screen.getByText('展开本条依据与来源').closest('details')!;
    fireEvent.click(screen.getByText('展开本条依据与来源'));
    const reads = service.calls.filter((call) => call.path.endsWith('/observations')).length;
    const draftReads = service.calls.filter(
      (call) => call.path === `/api/v1/strategies/drafts/${service.state.drafts[0].id}`,
    ).length;
    const current = service.state.runtimes[release.id];
    service.state.runtimes[release.id] = {
      ...current,
      latest_observation: { ...row, id: 'new-observation' },
    };
    expect(
      client.getQueryCache().find({ queryKey: observationRuntimeKey(release) })?.options,
    ).toHaveProperty('refetchInterval', 60_000);
    await act(async () => {
      await client.invalidateQueries({ queryKey: observationRuntimeKey(release) });
    });
    expect(await screen.findByText(/后台已有新观察/)).toBeVisible();
    expect(input).toHaveValue('不要覆盖的本地草稿');
    expect(details).toHaveAttribute('open');
    expect(service.calls.filter((call) => call.path.endsWith('/observations'))).toHaveLength(reads);
    expect(
      service.calls.filter(
        (call) => call.path === `/api/v1/strategies/drafts/${service.state.drafts[0].id}`,
      ),
    ).toHaveLength(draftReads);
    expect(service.state.drafts[0].config.name).not.toBe('不要覆盖的本地草稿');
  });
  it('marks a failed runtime refresh unconfirmed instead of leaving a stale online claim', async () => {
    const { release, service } = observed();
    const { client } = setup([release], service);
    await screen.findByText('观察调度已就绪');
    service.state.failRuntime = true;
    await act(async () => {
      await client.invalidateQueries({ queryKey: observationRuntimeKey(release) });
    });
    expect(await screen.findByText('运行状态读取失败')).toBeVisible();
    expect(screen.getByText('尚未确认')).toBeVisible();
    expect(screen.queryByText('观察调度已就绪')).not.toBeInTheDocument();
    expect(screen.queryByText('后台在线')).not.toBeInTheDocument();
    expect(screen.getByRole('article')).toBeVisible();
    service.state.failRuntime = false;
    await userEvent.setup().click(screen.getByRole('button', { name: /重试此区块/ }));
    expect(await screen.findByText('观察调度已就绪')).toBeVisible();
  });
  it('uses the independently refreshed instance revision for intent commands', async () => {
    const { release, service } = observed();
    service.state.runtimes[release.id].instance.revision = 7;
    const { perform } = setup([release], service);
    await screen.findByText('观察调度已就绪');
    await userEvent.setup().click(screen.getByRole('button', { name: '暂停观察' }));
    expect(perform).toHaveBeenCalledWith({
      kind: 'instance',
      id: release.id,
      revision: 7,
      desired: 'paused',
    });
  });
  it('paginates one context, preserves loaded records on next-page failure and manually refreshes the entire set', async () => {
    const { release, service, row } = observed();
    const first = { ...observationPageFixture(release, [row]), next_cursor: 'page-two' };
    let nextFails = true;
    let generation = 1;
    const requests: URL[] = [];
    const fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      if (!url.pathname.endsWith('/observations')) return service.fetch(input, init);
      requests.push(url);
      if (url.searchParams.has('cursor')) {
        if (nextFails) return jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503);
        return jsonResponse({ ...first, items: [{ ...row, id: 'row-2' }], next_cursor: null });
      }
      return jsonResponse(
        generation === 1
          ? first
          : {
              ...first,
              context: 'new-context',
              items: [{ ...row, id: 'new-row' }],
              next_cursor: null,
            },
      );
    };
    setup([release], { ...service, fetch });
    await screen.findByRole('article');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: '再读取 20 条观察' }));
    expect(await screen.findByText('更多观察读取失败')).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(requests[1].searchParams.get('context')).toBe(first.context);
    nextFails = false;
    await user.click(screen.getByRole('button', { name: /重试此区块/ }));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(2));
    generation = 2;
    await user.click(screen.getByRole('button', { name: '刷新观察记录' }));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(1));
    expect(screen.getByRole('article').getAttribute('aria-label')).toContain('new-row');
    expect(requests.at(-1)?.searchParams.has('context')).toBe(false);
  });
  it('switches release and does not accept late results from the previous version', async () => {
    const { release, service, row } = observed();
    const other = structuredClone(release);
    other.id = 'release-two';
    other.instance.release_id = other.id;
    other.lifecycle.release_id = other.id;
    other.version = 2;
    other.strategy_version_id = 'version-two';
    other.config_hash = 'e'.repeat(64);
    service.state.releases.push(other);
    const later = observationPageFixture(release, [row]);
    let resolve!: (value: Response) => void;
    let oldSignal: AbortSignal | null | undefined;
    const fetch = (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes(`${release.id}/observations`)) {
        oldSignal = init?.signal;
        return new Promise<Response>((done) => {
          resolve = done;
        });
      }
      return service.fetch(input, init);
    };
    setup([release, other], { ...service, fetch });
    await screen.findByText('观察调度已就绪');
    fireEvent.change(screen.getByLabelText('观察版本'), { target: { value: other.id } });
    expect(await screen.findByText('尚无本版本观察')).toBeVisible();
    expect(oldSignal?.aborted).toBe(true);
    await act(async () => {
      resolve(jsonResponse(later));
    });
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.queryByText('观察调度已就绪')).not.toBeInTheDocument();
    expect(screen.getByLabelText('观察版本')).toHaveValue(other.id);
    expect(runtimeFixture(other).data_mode).toBe('real');
  });
});
