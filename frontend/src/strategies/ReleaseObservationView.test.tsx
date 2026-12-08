import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { ReleaseObservationView } from './ReleaseObservationView';
import { ReadonlyReleasePredictions } from './PredictionPanel';
import { observationRuntimeKey } from './observation-api';
import {
  observationFixture,
  observationPageFixture,
  runningFixture,
} from './observation.test-support';
import { createPredictionTestService } from './prediction.test-support';
import { createStrategyTestService, draftFixture, releaseFixture } from './strategy.test-support';

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  for (const client of clients.splice(0)) client.clear();
  vi.unstubAllGlobals();
});
function clientFixture() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  return client;
}
function mount(view: React.ReactNode, client = clientFixture()) {
  return { ...render(<QueryClientProvider client={client}>{view}</QueryClientProvider>), client };
}
function observed() {
  const draft = draftFixture();
  const release = releaseFixture(draft);
  const row = observationFixture(release);
  const service = createStrategyTestService([draft], [release]);
  service.state.runtimes[release.id] = runningFixture(release, row);
  service.state.observations[release.id] = observationPageFixture(release, [row]);
  return { release, row, service };
}

describe('exact release readonly observation view', () => {
  it('shows direction, target, original times and separate checked intent without write controls', async () => {
    const { release, service, row } = observed();
    vi.stubGlobal('fetch', service.fetch);
    const { client } = mount(<ReleaseObservationView release={release} />);
    const summary = within(await screen.findByLabelText('本发布版本运行与观察摘要'));
    await waitFor(() => expect(summary.getByText('观察调度已就绪')).toBeVisible());
    expect(summary.getByText('希望启用')).toBeVisible();
    expect(summary.getByText('偏多')).toBeVisible();
    expect(summary.getByText(/目标仓位 90%/)).toBeVisible();
    expect(summary.getByText(/生成（UTC）/)).toBeVisible();
    expect(summary.getByText(/原有效至（UTC）/)).toBeVisible();
    expect(summary.getByText(/历史观察不是当前有效信号/)).toBeVisible();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /启用|暂停|停止|发布|保存/ }),
    ).not.toBeInTheDocument();
    const record = within(await screen.findByRole('article'));
    await userEvent.click(record.getByText('展开本条依据与来源'));
    expect(record.getByText(row.explanation)).toBeVisible();
    expect(record.getByText(row.inputs.input_hash)).toBeVisible();
    const options = client
      .getQueryCache()
      .find({ queryKey: observationRuntimeKey(release) })!.options;
    expect(options).toMatchObject({
      staleTime: 30_000,
      refetchInterval: 60_000,
      refetchOnMount: 'always',
    });
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(service.calls).toHaveLength(2);
  });

  it('keeps an insufficient TEST observation explicit rather than neutral or zero', async () => {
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
    });
    service.state.runtimes[release.id] = runningFixture(release, row);
    service.state.observations[release.id] = observationPageFixture(release, [row]);
    vi.stubGlobal('fetch', service.fetch);
    mount(<ReleaseObservationView release={release} />);
    await screen.findByRole('article');
    expect(screen.getByText('合成夹具观察 · 非真实市场结果')).toBeVisible();
    expect(screen.getAllByText('样本不足').length).toBeGreaterThan(0);
    expect(screen.queryByText('中性')).not.toBeInTheDocument();
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
    expect(screen.getByText(/目标仓位 未形成目标/)).toBeVisible();
  });

  it('keeps the immutable history readable when the runtime check fails', async () => {
    const { release, service } = observed();
    service.state.failRuntime = true;
    vi.stubGlobal('fetch', service.fetch);
    mount(<ReleaseObservationView release={release} />);
    await screen.findByRole('heading', { name: '运行状态读取失败' });
    expect(await screen.findByRole('article')).toBeVisible();
    expect(screen.queryByText('后台在线')).not.toBeInTheDocument();
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
  });

  it('keeps a verified runtime separate from a failed history read', async () => {
    const { release, service } = observed();
    service.state.failObservations = true;
    vi.stubGlobal('fetch', service.fetch);
    mount(<ReleaseObservationView release={release} />);
    await screen.findByText('观察调度已就绪');
    expect(await screen.findByRole('heading', { name: '观察记录读取失败' })).toBeVisible();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
  });

  it.each(['runtime', 'observations'] as const)(
    'rejects another release in the %s response without fallback',
    async (family) => {
      const { release, service } = observed();
      const wrong =
        family === 'runtime'
          ? service.state.runtimes[release.id]
          : service.state.observations[release.id];
      wrong.release_id = '10000000-0000-4000-8000-000000000099';
      vi.stubGlobal('fetch', service.fetch);
      mount(<ReleaseObservationView release={release} />);
      await screen.findByRole('heading', {
        name: family === 'runtime' ? '运行状态读取失败' : '观察记录读取失败',
      });
      expect(service.calls.every((call) => call.path.includes(release.id))).toBe(true);
      expect(service.calls).toHaveLength(2);
    },
  );

  it('does not refresh or replace the fixed history when only runtime is polled', async () => {
    const { release, service, row } = observed();
    vi.stubGlobal('fetch', service.fetch);
    const { client } = mount(<ReleaseObservationView release={release} />);
    await screen.findByRole('article');
    await userEvent.click(screen.getByText('展开本条依据与来源'));
    const details = screen.getByText('展开本条依据与来源').closest('details');
    service.state.runtimes[release.id] = runningFixture(release, { ...row, id: 'new-observation' });
    await act(async () => {
      await client.invalidateQueries({ queryKey: observationRuntimeKey(release) });
    });
    expect(await screen.findByText(/后台已有新观察/)).toBeVisible();
    expect(details).toHaveAttribute('open');
    expect(service.calls.filter((call) => call.path.endsWith('/observations'))).toHaveLength(1);
  });

  it('starts a fresh first page after remount instead of replaying prior context and cursor', async () => {
    const { release, service, row } = observed();
    const urls: URL[] = [];
    const original = service.fetch;
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      if (!url.pathname.endsWith('/observations')) return original(input, init);
      urls.push(url);
      return jsonResponse({
        ...observationPageFixture(release, [
          url.searchParams.has('cursor') ? { ...row, id: 'older-row' } : row,
        ]),
        next_cursor: url.searchParams.has('cursor') ? null : 'original-next',
      });
    });
    const client = clientFixture();
    const first = mount(<ReleaseObservationView release={release} />, client);
    await screen.findByRole('article');
    await userEvent.click(screen.getByRole('button', { name: '再读取 20 条观察' }));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(2));
    expect(urls[1].searchParams.get('context')).toBe(`context:${release.id}:1`);
    first.unmount();
    mount(<ReleaseObservationView release={release} />, client);
    await waitFor(() => expect(urls).toHaveLength(3));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(1));
    expect(urls[2].searchParams.get('cursor')).toBeNull();
    expect(urls[2].searchParams.get('context')).toBeNull();
  });

  it.each([403, 404, 'invalid'] as const)(
    'withdraws only history after a %s continuation',
    async (failure) => {
      const { release, service, row } = observed();
      const original = service.fetch;
      vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input), 'http://localhost');
        if (!url.pathname.endsWith('/observations')) return original(input, init);
        return url.searchParams.has('cursor')
          ? failure === 'invalid'
            ? jsonResponse({})
            : new Response('PRIVATE', { status: failure })
          : jsonResponse({ ...observationPageFixture(release, [row]), next_cursor: 'next' });
      });
      mount(<ReleaseObservationView release={release} />);
      await screen.findByRole('article');
      await userEvent.click(screen.getByRole('button', { name: '再读取 20 条观察' }));
      await screen.findByRole('heading', { name: '观察记录读取失败' });
      expect(screen.queryByRole('article')).not.toBeInTheDocument();
      expect(screen.getByText('观察调度已就绪')).toBeVisible();
      expect(screen.queryByText('PRIVATE')).not.toBeInTheDocument();
    },
  );
});

describe('exact release readonly prediction view', () => {
  it('reads only the exact release, with no editor, issuer or input-check controls', async () => {
    const service = createPredictionTestService();
    service.release.archived = true;
    vi.stubGlobal('fetch', service.fetch);
    mount(<ReadonlyReleasePredictions release={service.release} />);
    expect(await screen.findByText('52.38%')).toBeVisible();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /核对当前封存输入|发行|保存|发布/ }),
    ).not.toBeInTheDocument();
    expect(service.strategies.calls).toHaveLength(0);
    expect(service.calls).toHaveLength(1);
    expect(service.calls[0]).toMatchObject({
      releaseId: service.release.id,
      scope: 'formal',
      cursor: null,
    });
  });

  it('keeps formal and backfill snapshots separate and reads a fresh first page when returning', async () => {
    const service = createPredictionTestService();
    vi.stubGlobal('fetch', service.fetch);
    mount(<ReadonlyReleasePredictions release={service.release} />);
    await screen.findByText('52.38%');
    await userEvent.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(25));
    await userEvent.click(screen.getByRole('tab', { name: '历史回填' }));
    expect(await screen.findByText('100.00%')).toBeVisible();
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: '正式预测' }));
    await screen.findByText('52.38%');
    expect(screen.getAllByRole('article')).toHaveLength(20);
    expect(service.calls.at(-1)).toMatchObject({ scope: 'formal', cursor: null, context: null });
    expect(service.strategies.calls).toHaveLength(0);
  });

  it('starts fresh after a real remount with the same client', async () => {
    const service = createPredictionTestService();
    vi.stubGlobal('fetch', service.fetch);
    const client = clientFixture();
    const first = mount(<ReadonlyReleasePredictions release={service.release} />, client);
    await screen.findByText('52.38%');
    await userEvent.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(25));
    first.unmount();
    service.state.generation = 2;
    mount(<ReadonlyReleasePredictions release={service.release} />, client);
    await screen.findByText('52.38%');
    expect(service.calls).toHaveLength(3);
    expect(service.calls[2]).toMatchObject({ context: null, cursor: null });
    expect(screen.getAllByRole('article')).toHaveLength(20);
  });

  it('does not read preview or predictions for an observation-only release', () => {
    const service = createPredictionTestService();
    delete service.release.config.prediction_target;
    vi.stubGlobal('fetch', service.fetch);
    mount(<ReadonlyReleasePredictions release={service.release} />);
    expect(screen.getByRole('heading', { name: '此版本仅做趋势观察' })).toBeVisible();
    expect(service.calls).toHaveLength(0);
    expect(service.strategies.calls).toHaveLength(0);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it.each([403, 404, 'invalid'] as const)(
    'withdraws predictions and scoring after a %s continuation',
    async (failure) => {
      const service = createPredictionTestService();
      const original = service.fetch;
      vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
        new URL(String(input), 'http://localhost').searchParams.has('cursor')
          ? Promise.resolve(
              failure === 'invalid'
                ? jsonResponse({})
                : new Response('PRIVATE', { status: failure }),
            )
          : original(input, init),
      );
      mount(<ReadonlyReleasePredictions release={service.release} />);
      await screen.findByText('52.38%');
      await userEvent.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
      await screen.findByRole('heading', { name: '预测记录读取失败' });
      expect(screen.queryByRole('article')).not.toBeInTheDocument();
      expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
      expect(service.strategies.calls).toHaveLength(0);
    },
  );

  it('preserves denied export permission instead of probing the export endpoint', async () => {
    const service = createPredictionTestService();
    service.state.rows = service.state.rows.map((row) => ({
      ...row,
      export_permission: { allowed: false, reason_code: 'DERIVED_EXPORT_NOT_ALLOWED' },
    }));
    vi.stubGlobal('fetch', service.fetch);
    mount(<ReadonlyReleasePredictions release={service.release} />);
    await screen.findByText('52.38%');
    const row = within(screen.getAllByRole('article')[0]);
    fireEvent.click(row.getByText('展开解释、时点与来源'));
    const download = row.getByRole('button', { name: '下载本条 JSON' });
    expect(download).toBeDisabled();
    fireEvent.click(download);
    expect(service.calls.some((call) => call.path.endsWith('/export'))).toBe(false);
  });

  it('reads evaluation history only on expansion and starts fresh after remount', async () => {
    const service = createPredictionTestService();
    vi.stubGlobal('fetch', service.fetch);
    const client = clientFixture();
    const first = mount(<ReadonlyReleasePredictions release={service.release} />, client);
    await screen.findByText('52.38%');
    expect(service.calls.some((call) => call.path.endsWith('/evaluations'))).toBe(false);
    const expand = async () => {
      const row = within(screen.getByRole('article', { name: '预测记录 prediction-5' }));
      await userEvent.click(row.getByText('展开解释、时点与来源'));
      await userEvent.click(row.getByText('查看评估修订记录'));
      await row.findByText('评估 v2 · 已评估 · 命中');
      return row;
    };
    const row = await expand();
    await userEvent.click(row.getByRole('button', { name: '再读取 20 条评估修订' }));
    await row.findByText('评估 v1 · 已评估 · 未命中');
    first.unmount();
    mount(<ReadonlyReleasePredictions release={service.release} />, client);
    await screen.findByText('52.38%');
    const returned = await expand();
    expect(returned.queryByText('评估 v1 · 已评估 · 未命中')).not.toBeInTheDocument();
    const reads = service.calls.filter((call) => call.path.endsWith('/evaluations'));
    expect(reads).toHaveLength(3);
    expect(reads[2]).toMatchObject({
      context: `opaque:${service.release.id}:formal:1`,
      cursor: null,
    });
  });

  it.each([403, 'invalid'] as const)(
    'withdraws prior evaluation versions after a %s evaluation continuation',
    async (failure) => {
      const service = createPredictionTestService();
      const original = service.fetch;
      vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input), 'http://localhost');
        return url.pathname.endsWith('/evaluations') && url.searchParams.has('cursor')
          ? Promise.resolve(
              failure === 'invalid'
                ? jsonResponse({})
                : new Response('PRIVATE', { status: failure }),
            )
          : original(input, init);
      });
      mount(<ReadonlyReleasePredictions release={service.release} />);
      await screen.findByText('52.38%');
      const row = within(screen.getByRole('article', { name: '预测记录 prediction-5' }));
      await userEvent.click(row.getByText('展开解释、时点与来源'));
      await userEvent.click(row.getByText('查看评估修订记录'));
      await row.findByText('评估 v2 · 已评估 · 命中');
      await userEvent.click(row.getByRole('button', { name: '再读取 20 条评估修订' }));
      await row.findByRole('heading', { name: '评估修订读取失败' });
      expect(row.queryByText('评估 v2 · 已评估 · 命中')).not.toBeInTheDocument();
      expect(screen.getByText('52.38%')).toBeVisible();
    },
  );
});
