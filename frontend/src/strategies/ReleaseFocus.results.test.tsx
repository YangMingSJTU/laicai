import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Release } from './api';
import { ReleaseFocus } from './ReleaseFocus';
import {
  observationFixture,
  observationPageFixture,
  runningFixture,
} from './observation.test-support';
import { createPredictionTestService, realPredictionFixture } from './prediction.test-support';
import { defaultPredictionTarget } from './prediction-target';
import {
  directoryRelease,
  directoryResponse,
  installReleaseDirectoryCrypto,
  releaseAccountsFixture,
  releaseBacktestsFixture,
} from './release-directory.test-support';

vi.mock('./BacktestChart', () => ({ BacktestChart: () => <div>Report chart test boundary</div> }));

type Family = 'parent' | 'runtime' | 'observations' | 'predictions' | 'accounts' | 'backtests';
type Call = {
  url: URL;
  method: string;
  signal?: AbortSignal | null;
  family: Family;
  release: Release;
};
type Override = (
  call: Call,
  normal: () => Promise<Response>,
) => Response | Promise<Response> | undefined;
const A = '10000000-0000-4000-8000-000000000001';
const B = '20000000-0000-4000-8000-000000000002';
const C = '30000000-0000-4000-8000-000000000003';
const clients: QueryClient[] = [];
beforeEach(() => installReleaseDirectoryCrypto(vi.stubGlobal));
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
function frozen(id = A, scope: 'real' | 'fixture' = 'fixture') {
  const release = directoryRelease(id, scope === 'fixture' ? 'TEST:PREDICTION' : 'XSHG:510300');
  release.version = id === C ? 3 : 2;
  release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
  release.config.name = id === A ? '固定旧版 A' : id === B ? '精确发布 B' : '最近发布 C';
  release.config.prediction_target = defaultPredictionTarget();
  release.archived = id === A;
  release.lifecycle.archived = release.archived;
  return release;
}
function deferred() {
  let resolve!: (value: Response) => void;
  return {
    promise: new Promise<Response>((done) => {
      resolve = done;
    }),
    resolve: (value: Response) => resolve(value),
  };
}
const rootOf = (id: string) => within(document.getElementById(id)!);
const articles = (id: string) => rootOf(id).queryAllByRole('article');
const target = (release: Release) => ({
  releaseId: release.id,
  instrumentId: release.config.instrument_ids[0],
  scope: release.config.instrument_ids[0].startsWith('TEST:')
    ? ('fixture' as const)
    : ('real' as const),
});

function setup(initial = frozen(), override?: Override) {
  const releases = [initial, frozen(B), frozen(C)];
  const byId = new Map(releases.map((release) => [release.id, release]));
  const predictions = new Map(
    releases.map((release) => {
      // Real-scope UI coverage uses its own postreview fixture, not upgraded TEST facts.
      const service = createPredictionTestService(
        target(release).scope === 'real' ? realPredictionFixture() : undefined,
      );
      Object.assign(service.release, release);
      service.state.rows = service.state.rows.map((row) => ({
        ...row,
        release_id: release.id,
        instrument_id: release.config.instrument_ids[0],
        data_mode: target(release).scope,
        config_hash: release.config_hash,
        strategy_code_hash: release.code_hash,
        explanation: `${release.config.name} 原预测 ${row.id}`,
      }));
      return [release.id, service] as const;
    }),
  );
  const calls: Call[] = [];
  const rejected: string[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = init?.method ?? 'GET';
    const route =
      /^\/api\/v1\/strategies\/releases\/([0-9a-f-]+)(?:\/(runtime|observations|accounts|backtests))?$/.exec(
        url.pathname,
      );
    const prediction = /^\/api\/v1\/predictions\/releases\/([0-9a-f-]+)$/.exec(url.pathname);
    const release = byId.get((route ?? prediction)?.[1] ?? '');
    if (method !== 'GET' || !release || (!route && !prediction)) {
      rejected.push(`${method} ${url.pathname}${url.search}`);
      throw new Error('Unexpected route outside the sealed readonly integration contract');
    }
    const family = (prediction ? 'predictions' : (route?.[2] ?? 'parent')) as Family;
    const expected = target(release);
    const allowed =
      family === 'parent' || family === 'runtime'
        ? []
        : family === 'observations'
          ? ['limit', 'context', 'cursor']
          : family === 'predictions'
            ? ['scope', 'limit', 'context', 'cursor']
            : [
                'scope',
                'instrument_id',
                'limit',
                'context',
                'cursor',
                ...(family === 'accounts' ? ['include_archived'] : []),
              ];
    const queries = [...url.searchParams.keys()];
    const valid =
      queries.length === new Set(queries).size &&
      queries.every((key) => allowed.includes(key)) &&
      (family === 'parent' || family === 'runtime' || url.searchParams.get('limit') === '20') &&
      (family !== 'predictions' ||
        ['formal', 'backfill'].includes(url.searchParams.get('scope') ?? '')) &&
      (!['accounts', 'backtests'].includes(family) ||
        (url.searchParams.get('scope') === expected.scope &&
          url.searchParams.get('instrument_id') === expected.instrumentId)) &&
      (family !== 'accounts' || url.searchParams.get('include_archived') === 'true');
    if (!valid) {
      rejected.push(`${method} ${url.pathname}${url.search}`);
      throw new Error('Unexpected query outside the sealed readonly integration contract');
    }
    const call: Call = { url, method, signal: init?.signal, family, release };
    calls.push(call);
    const normal = async () => {
      const offset = url.searchParams.has('cursor') ? 20 : 0;
      if (family === 'parent') return directoryResponse(release);
      if (family === 'predictions') return predictions.get(release.id)!.fetch(input, init);
      const row = observationFixture(release);
      row.explanation = `${release.config.name} 原观察`;
      if (family === 'runtime') return directoryResponse(runningFixture(release, row));
      if (family === 'observations')
        return directoryResponse({
          ...observationPageFixture(
            release,
            Array.from({ length: 21 }, (_, index) => ({
              ...row,
              id: `${release.id}:observation-${index + 1}`,
            })).slice(offset, offset + 20),
          ),
          next_cursor: offset ? null : 'observation-next',
        });
      if (family === 'accounts') {
        const page = releaseAccountsFixture(release, 21, offset);
        page.items = page.items.map((item) => ({
          ...item,
          name: `${release.config.name} ${item.name}`,
        }));
        return directoryResponse(page);
      }
      return directoryResponse(releaseBacktestsFixture(release, 21, offset));
    };
    return override?.(call, normal) ?? normal();
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (release: Release) => (
    <QueryClientProvider client={client}>
      <ReleaseFocus {...target(release)} />
    </QueryClientProvider>
  );
  const view = render(tree(initial));
  return {
    ...view,
    client,
    calls,
    rejected,
    fetcher,
    releases,
    tree,
    change: (release: Release) => view.rerender(tree(release)),
  };
}
async function ready(release = frozen()) {
  await screen.findByRole('heading', { level: 1, name: release.config.name });
  await rootOf('release-observations').findByText('观察调度已就绪');
  await rootOf('release-predictions').findByText('52.38%');
  await rootOf('release-accounts').findByText('本发布登记账户 21 个');
  await waitFor(() =>
    expect(rootOf('release-backtests').getAllByRole('listitem')).toHaveLength(20),
  );
}

describe('verified release and real readonly results integration', () => {
  it('keeps archived A pinned instead of newer draft B or release C, with only the six declared GETs', async () => {
    const { calls, rejected } = setup();
    await ready();
    expect(screen.getByText('已归档 · 只读')).toBeVisible();
    expect(screen.queryByRole('heading', { name: '精确发布 B' })).not.toBeInTheDocument();
    expect(screen.queryByText('最近发布 C')).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /启用|暂停|停止|创建|取消回测|发行|保存|发布$/ }),
    ).not.toBeInTheDocument();
    expect(calls).toHaveLength(6);
    expect(new Set(calls.map((call) => call.family))).toEqual(
      new Set(['parent', 'runtime', 'observations', 'predictions', 'accounts', 'backtests']),
    );
    expect(calls.every((call) => call.release.id === A && call.method === 'GET')).toBe(true);
    expect(rejected).toEqual([]);
    expect(screen.queryByText(/累计收益/)).not.toBeInTheDocument();
    const accountLink = rootOf('release-accounts').getAllByRole('link', { name: '查看账户' })[0];
    const url = new URL(accountLink.getAttribute('href')!, 'http://localhost');
    expect(url.searchParams.get('account_release')).toBe(A);
  });

  it('does not start any child read until the exact parent response is admitted', async () => {
    const gate = deferred();
    const release = frozen();
    const { calls } = setup(release, (call) =>
      call.family === 'parent' ? gate.promise : undefined,
    );
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(screen.getByRole('heading', { name: '正在读取指定发布版本' })).toBeVisible();
    expect(document.getElementById('release-accounts')).toBeNull();
    await act(async () => gate.resolve(directoryResponse(release)));
    await ready(release);
    expect(calls).toHaveLength(6);
  });

  it.each([403, 'invalid', 'other_release'] as const)(
    'never reads children after parent %s',
    async (failure) => {
      const { calls, rejected } = setup(frozen(), (call) =>
        call.family !== 'parent'
          ? undefined
          : failure === 403
            ? directoryResponse({}, 403)
            : directoryResponse(failure === 'invalid' ? {} : frozen(C)),
      );
      await screen.findByRole('heading', { name: '指定发布版本不可读取' });
      expect(calls.map((call) => call.family)).toEqual(['parent']);
      expect(document.getElementById('release-observations')).toBeNull();
      expect(rejected).toEqual([]);
    },
  );

  it.each([403, 'invalid'] as const)(
    'unmounts every old result and cancels independent unfinished reads on parent refresh %s',
    async (failure) => {
      let withdrawing = false;
      let deferChildren = false;
      const pending: {
        gate: ReturnType<typeof deferred>;
        call: Call;
        normal: () => Promise<Response>;
      }[] = [];
      const { calls, rejected } = setup(frozen(), (call, normal) => {
        if (call.family === 'parent' && withdrawing)
          return failure === 403 ? directoryResponse({}, 403) : directoryResponse({});
        if (call.family !== 'parent' && deferChildren) {
          const gate = deferred();
          pending.push({ gate, call, normal });
          return gate.promise;
        }
        return undefined;
      });
      await ready();
      deferChildren = true;
      for (const name of [
        '刷新运行核验',
        '刷新观察记录',
        '刷新整个预测记录区',
        '重新读取回测目录',
        '重新读取目录',
      ])
        fireEvent.click(screen.getByRole('button', { name }));
      await waitFor(() => expect(pending).toHaveLength(5));
      withdrawing = true;
      fireEvent.click(screen.getByRole('button', { name: '刷新发布版本' }));
      await screen.findByRole('heading', { name: '指定发布版本不可读取' });
      await waitFor(() => expect(pending.every((item) => item.call.signal?.aborted)).toBe(true));
      expect(
        screen.queryByRole('heading', { level: 1, name: '固定旧版 A' }),
      ).not.toBeInTheDocument();
      for (const id of [
        'release-observations',
        'release-predictions',
        'release-backtests',
        'release-accounts',
      ])
        expect(document.getElementById(id)).toBeNull();
      await act(async () => {
        for (const item of pending) item.gate.resolve(await item.normal());
      });
      expect(document.getElementById('release-accounts')).toBeNull();
      expect(calls.every((call) => call.release.id === A && call.method === 'GET')).toBe(true);
      expect(rejected).toEqual([]);
    },
  );

  it('does not revive late A results or withdraw B when the target has changed', async () => {
    const pending: {
      gate: ReturnType<typeof deferred>;
      call: Call;
      normal: () => Promise<Response>;
    }[] = [];
    const harness = setup(frozen(), (call, normal) => {
      if (call.release.id === A && call.family !== 'parent') {
        const gate = deferred();
        pending.push({ gate, call, normal });
        return gate.promise;
      }
      return undefined;
    });
    await waitFor(() => expect(pending).toHaveLength(5));
    const b = harness.releases[1];
    harness.change(b);
    await ready(b);
    expect(pending.every((item) => item.call.signal?.aborted)).toBe(true);
    await act(async () => {
      for (const item of pending) item.gate.resolve(await item.normal());
    });
    expect(screen.getByRole('heading', { level: 1, name: b.config.name })).toBeVisible();
    expect(screen.queryByText(/固定旧版 A 登记账户/)).not.toBeInTheDocument();
    expect(articles('release-accounts')).toHaveLength(20);
    expect(harness.calls.some((call) => call.release.id === C)).toBe(false);
    expect(harness.rejected).toEqual([]);
  });

  it.each(
    (['runtime', 'observations', 'predictions', 'accounts', 'backtests'] as const).flatMap(
      (family) => ([503, 409, 'invalid'] as const).map((failure) => ({ family, failure })),
    ),
  )(
    'isolates $family $failure from the verified release and every other result family',
    async ({ family, failure }) => {
      const { calls, rejected } = setup(frozen(), (call) =>
        call.family === family
          ? directoryResponse({}, failure === 'invalid' ? 200 : failure)
          : undefined,
      );
      await screen.findByRole('heading', { level: 1, name: '固定旧版 A' });
      const errors = {
        runtime: '运行状态读取失败',
        observations: '观察记录读取失败',
        predictions: '预测记录读取失败',
        accounts: '账户目录读取未完成',
        backtests: failure === 503 ? '回测目录读取未完成' : '回测目录需要重新核对',
      };
      await screen.findByRole('heading', { name: errors[family] });
      if (family !== 'runtime') await rootOf('release-observations').findByText('观察调度已就绪');
      if (family !== 'observations')
        await waitFor(() => expect(articles('release-observations')).toHaveLength(3));
      if (family !== 'predictions') await rootOf('release-predictions').findByText('52.38%');
      if (family !== 'accounts')
        await rootOf('release-accounts').findByText('本发布登记账户 21 个');
      if (family !== 'backtests')
        await waitFor(() =>
          expect(rootOf('release-backtests').getAllByRole('listitem')).toHaveLength(20),
        );
      expect(screen.getByRole('heading', { level: 1, name: '固定旧版 A' })).toBeVisible();
      expect(calls).toHaveLength(6);
      expect(rejected).toEqual([]);
    },
  );

  it('remounts every directory and record reader at a fresh first page instead of restoring prior cursors', async () => {
    const release = frozen();
    const harness = setup(release);
    await ready(release);
    for (const name of [
      '再读取 20 条观察',
      '再读取 20 条预测记录',
      '继续读取20项回测任务',
      '再读取 20 个账户',
    ])
      fireEvent.click(screen.getByRole('button', { name }));
    await waitFor(() => expect(articles('release-accounts')).toHaveLength(21));
    await waitFor(() =>
      expect(rootOf('release-backtests').getAllByRole('listitem')).toHaveLength(21),
    );
    await waitFor(() => expect(articles('release-predictions')).toHaveLength(25));
    await waitFor(() => expect(articles('release-observations')).toHaveLength(21));
    harness.unmount();
    render(harness.tree(release));
    await ready(release);
    for (const family of ['observations', 'predictions', 'accounts', 'backtests'] as const) {
      const reads = harness.calls.filter((call) => call.family === family);
      expect(reads).toHaveLength(3);
      expect(reads.at(-1)!.url.searchParams.has('cursor')).toBe(false);
      expect(reads.at(-1)!.url.searchParams.has('context')).toBe(false);
    }
    expect(articles('release-observations')).toHaveLength(3);
    expect(articles('release-predictions')).toHaveLength(20);
    expect(articles('release-accounts')).toHaveLength(20);
    expect(harness.rejected).toEqual([]);
  });

  it('keeps formal and backfill distinct without starting an input preview or another version', async () => {
    const { calls, rejected } = setup();
    await ready();
    fireEvent.click(screen.getByRole('tab', { name: '历史回填' }));
    expect(await rootOf('release-predictions').findByText('100.00%')).toBeVisible();
    expect(rootOf('release-predictions').queryByText('52.38%')).not.toBeInTheDocument();
    expect(
      calls
        .filter((call) => call.family === 'predictions')
        .map((call) => call.url.searchParams.get('scope')),
    ).toEqual(['formal', 'backfill']);
    expect(calls).toHaveLength(7);
    expect(rejected).toEqual([]);
  });

  it.each(
    (['accounts', 'backtests'] as const).flatMap((family) =>
      (['instrument_id', 'scope', 'config_hash', 'code_hash'] as const).map((field) => ({
        family,
        field,
      })),
    ),
  )(
    'rejects $family with mismatching $field while the other exact families remain readable',
    async ({ family, field }) => {
      const { rejected } = setup(frozen(), (call) => {
        if (call.family !== family) return undefined;
        const value =
          family === 'accounts'
            ? releaseAccountsFixture(call.release)
            : releaseBacktestsFixture(call.release);
        if (field === 'scope') value.scope = 'real';
        else value[field] = field === 'instrument_id' ? 'TEST:OTHER' : 'f'.repeat(64);
        return directoryResponse(value);
      });
      await screen.findByRole('heading', {
        name: family === 'accounts' ? '账户目录读取未完成' : '回测目录需要重新核对',
      });
      expect(screen.getByRole('heading', { level: 1, name: '固定旧版 A' })).toBeVisible();
      await rootOf('release-predictions').findByText('52.38%');
      await rootOf('release-observations').findByText('观察调度已就绪');
      if (family === 'accounts')
        await waitFor(() =>
          expect(rootOf('release-backtests').getAllByRole('listitem')).toHaveLength(20),
        );
      else await rootOf('release-accounts').findByText('本发布登记账户 21 个');
      expect(rejected).toEqual([]);
    },
  );

  it('uses explicit real identities throughout rather than following fixture defaults', async () => {
    const release = frozen(A, 'real');
    const { calls, rejected } = setup(release);
    await ready(release);
    expect(screen.queryByText('合成夹具观察 · 非真实市场结果')).not.toBeInTheDocument();
    expect(rootOf('release-predictions').getByText('真实行情 · 正式预测范围')).toBeVisible();
    for (const call of calls.filter((call) => ['accounts', 'backtests'].includes(call.family))) {
      expect(call.url.searchParams.get('scope')).toBe('real');
      expect(call.url.searchParams.get('instrument_id')).toBe('XSHG:510300');
    }
    expect(calls.every((call) => call.release.id === A)).toBe(true);
    expect(rejected).toEqual([]);
  });
});
