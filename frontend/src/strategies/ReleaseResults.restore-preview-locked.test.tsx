import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ReleaseResults } from './ReleaseResults';
import { PredictionFocus } from './PredictionFocus';
import { jsonResponse } from '../market/api.test-support';
import { createPredictionTestService } from './prediction.test-support';
import {
  observationFixture,
  observationPageFixture,
  runningFixture,
} from './observation.test-support';
import {
  directoryResponse,
  installReleaseDirectoryCrypto,
  releaseAccountsFixture,
  releaseBacktestsFixture,
} from './release-directory.test-support';

const preview = vi.hoisted(() => ({ active: false }));
vi.mock('../platform/restore-preview-mode', async (original) => ({
  ...(await original<typeof import('../platform/restore-preview-mode')>()),
  get restorePreviewMode() {
    return preview.active;
  },
}));
const clients: QueryClient[] = [];
beforeEach(() => installReleaseDirectoryCrypto(vi.stubGlobal));
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  preview.active = false;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it.each([false, true])(
  'preserves fixed release result readers with restore preview=%s',
  async (restore) => {
    preview.active = restore;
    const predictions = createPredictionTestService();
    const release = predictions.release;
    release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
    const calls: URL[] = [];
    const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), location.href);
      calls.push(url);
      if (url.pathname === `/api/v1/strategies/releases/${release.id}/accounts`)
        return directoryResponse(releaseAccountsFixture(release, 0));
      if (url.pathname === `/api/v1/strategies/releases/${release.id}/backtests`)
        return directoryResponse(releaseBacktestsFixture(release, 0));
      if (url.pathname === `/api/v1/strategies/releases/${release.id}/runtime`)
        return jsonResponse(runningFixture(release));
      if (url.pathname === `/api/v1/strategies/releases/${release.id}/observations`)
        return jsonResponse(observationPageFixture(release, [observationFixture(release)]));
      return predictions.fetch(input, init);
    });
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <ReleaseResults release={release} />
      </QueryClientProvider>,
    );
    await waitFor(() =>
      expect(
        calls.some((url) => url.pathname.endsWith('/accounts')) &&
          calls.some((url) => url.pathname.endsWith('/backtests')),
      ).toBe(true),
    );
    expect(
      await screen.findByText('本次已核对目录为空；没有登记的关联账户，不代表已启用模拟。'),
    ).toBeVisible();
    expect(await screen.findByText('此发布尚无登记回测任务')).toBeVisible();
    expect(document.getElementById('release-observations')).toBeInTheDocument();
    expect(document.getElementById('release-predictions')).toBeInTheDocument();
    if (restore) {
      expect(screen.getByText('本次预览暂不读取观察记录')).toBeVisible();
      expect(screen.getByText('本次预览暂不读取预测记录')).toBeVisible();
      expect(
        calls.filter(
          (url) =>
            /\/(observations|runtime)$/.test(url.pathname) ||
            url.pathname.startsWith('/api/v1/predictions/'),
        ),
      ).toHaveLength(0);
      expect(screen.queryByText('总记录')).not.toBeInTheDocument();
    } else {
      await waitFor(() =>
        expect(
          calls.some((url) => url.pathname.endsWith('/observations')) &&
            calls.some((url) => url.pathname.startsWith('/api/v1/predictions/')),
        ).toBe(true),
      );
      expect(await screen.findByText('总记录')).toBeVisible();
      expect(
        await screen.findByRole('article', { name: '观察记录 2026-09-16 observation-1' }),
      ).toBeVisible();
      expect(screen.queryByText('本次预览暂不读取观察记录')).not.toBeInTheDocument();
    }
  },
);

it('keeps direct prediction links explicitly unread in preview without issuing a release, input or prediction request', async () => {
  preview.active = true;
  const fetch = vi.fn(async () => {
    throw new Error('Preview must not issue a prediction read');
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <PredictionFocus
        releaseId="10000000-0000-4000-8000-000000000001"
        scope="formal"
        mode="fixture"
      />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('本次预览暂不读取预测记录')).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: /发行/ })).not.toBeInTheDocument();
});
