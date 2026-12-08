import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import type { Release } from './api';
import { ReleaseFocus } from './ReleaseFocus';
import { defaultPredictionTarget } from './prediction-target';
import { draftFixture, releaseFixture } from './strategy.test-support';

// This suite owns the original exact-publication boundary only. The real four
// result readers and their cancellation are covered by ReleaseFocus.results.test.
vi.mock('./ReleaseResults', () => ({ ReleaseResults: () => null }));

const A = '10000000-0000-4000-8000-000000000001';
const B = '20000000-0000-4000-8000-000000000002';
const INSTRUMENT = 'TEST:focus_a';
const clients: QueryClient[] = [];
function frozen(id = A, instrumentId = INSTRUMENT): Release {
  const value = releaseFixture(draftFixture());
  value.id = id;
  value.instance.release_id = id;
  value.lifecycle.release_id = id;
  value.version = 2;
  value.strategy_version_id = `strategy:${value.draft_id}:v2`;
  value.config.instrument_ids = [instrumentId];
  value.config.name = id === A ? '旧发布 A' : '另一个发布 B';
  return value;
}
type Target = { releaseId: string; instrumentId: string; scope: 'real' | 'fixture' };
const target: Target = { releaseId: A, instrumentId: INSTRUMENT, scope: 'fixture' };
function pending() {
  let resolve!: (value: Response) => void;
  return {
    promise: new Promise<Response>((done) => {
      resolve = done;
    }),
    resolve: (value: Response) => resolve(value),
  };
}
function setup(
  handler: (id: string, init?: RequestInit) => Response | Promise<Response> = () =>
    jsonResponse(frozen()),
  initial: Target = target,
) {
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    if (
      !url.pathname.startsWith('/api/v1/strategies/releases/') ||
      url.search ||
      (init?.method ?? 'GET') !== 'GET'
    )
      throw new Error('Only the exact release GET is allowed');
    return handler(url.pathname.split('/').at(-1)!, init);
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const onBack = vi.fn();
  const tree = (value: Target) => (
    <QueryClientProvider client={client}>
      <ReleaseFocus {...value} onBack={onBack} />
    </QueryClientProvider>
  );
  const view = render(tree(initial));
  return {
    ...view,
    client,
    fetch,
    onBack,
    changeTarget: (value: Target) => view.rerender(tree(value)),
  };
}
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
describe('exact read-only release focus', () => {
  it('opens frozen old A rather than newest draft B and only makes the exact release GET', async () => {
    const latestDraft = draftFixture(B);
    latestDraft.config.name = '最新草稿 B';
    const { fetch, onBack } = setup();
    expect(await screen.findByRole('heading', { level: 1, name: '旧发布 A' })).toBeVisible();
    expect(screen.getByText('发布版本 v2')).toBeVisible();
    expect(screen.getByText('双均线趋势')).toBeVisible();
    expect(screen.getByText(INSTRUMENT)).toBeVisible();
    expect(screen.queryByText(latestDraft.config.name)).toBeNull();
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(
      screen.queryByRole('button', {
        name: /^(?:保存|复制|发布版本|启用|暂停|停止|归档|运行回测)/,
      }),
    ).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(String(fetch.mock.calls[0][0])).toBe(`/api/v1/strategies/releases/${A}`);
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: 'GET', cache: 'no-store' });
    fireEvent.click(screen.getByRole('button', { name: '返回上一页' }));
    expect(onBack).toHaveBeenCalledOnce();
  });
  it('reads an archived release without restoring it or treating current instance state as historical execution', async () => {
    const value = frozen();
    value.archived = true;
    value.lifecycle.archived = true;
    value.instance.desired_state = 'running';
    value.instance.actual_state = 'running';
    value.instance.reason = 'PRIVATE_CURRENT_STATE';
    const { fetch } = setup(() => jsonResponse(value));
    expect(await screen.findByText('已归档 · 只读')).toBeVisible();
    expect(screen.getByText(/不代表账户在线、已成交或取得收益/)).toBeVisible();
    expect(screen.queryByText('PRIVATE_CURRENT_STATE')).toBeNull();
    expect(fetch).toHaveBeenCalledOnce();
  });
  it('keeps full configuration and publication references on the same page', async () => {
    const value = frozen();
    value.config.prediction_target = defaultPredictionTarget();
    value.config.note = '冻结研究说明';
    setup(() => jsonResponse(value));
    await screen.findByRole('heading', { level: 1, name: '旧发布 A' });
    const details = screen.getByText('展开冻结配置与发布依据').closest('details')!;
    expect(details).not.toHaveAttribute('open');
    fireEvent.click(screen.getByText('展开冻结配置与发布依据'));
    expect(details).toHaveAttribute('open');
    expect(within(details).getByText('短均线周期')).toBeVisible();
    expect(within(details).getByText('最少历史样本')).toBeVisible();
    expect(within(details).getByText('最低现金比例')).toBeVisible();
    expect(within(details).getByText('预测对象')).toBeVisible();
    expect(within(details).getByText('冻结研究说明')).toBeVisible();
    expect(within(details).getByText(value.strategy_version_id)).toBeVisible();
    expect(within(details).getByText(value.config_hash)).toBeVisible();
    expect(within(details).getByText(value.code_hash)).toBeVisible();
  });
  it('shows the actual price-momentum parameters, never MA defaults', async () => {
    const value = frozen();
    value.config.algorithm_id = 'price-momentum';
    value.config.parameters = { lookback: 21, threshold_ratio: '0.025' };
    value.config.minimum_history = 22;
    setup(() => jsonResponse(value));
    await screen.findByText('价格动量');
    fireEvent.click(screen.getByText('展开冻结配置与发布依据'));
    expect(screen.getByText('观察间隔')).toBeVisible();
    expect(screen.getByText('0.025')).toBeVisible();
    expect(screen.queryByText('短均线周期')).toBeNull();
  });
  it.each([
    {
      name: 'foreign release',
      change: (v: Release) => {
        v.id = B;
        v.instance.release_id = B;
        v.lifecycle.release_id = B;
      },
    },
    {
      name: 'foreign instrument',
      change: (v: Release) => {
        v.config.instrument_ids = ['TEST:other'];
      },
    },
    {
      name: 'real instrument in fixture scope',
      change: (v: Release) => {
        v.config.instrument_ids = ['XSHG:510300'];
      },
    },
    {
      name: 'bad hash',
      change: (v: Release) => {
        v.config_hash = 'PRIVATE_HASH';
      },
    },
    {
      name: 'false version identity',
      change: (v: Release) => {
        v.strategy_version_id = `strategy:${v.draft_id}:v3`;
      },
    },
    {
      name: 'backwards instance clock',
      change: (v: Release) => {
        v.instance.updated_at = '2026-09-16T10:59:59.999999Z';
      },
    },
    {
      name: 'backwards lifecycle clock',
      change: (v: Release) => {
        v.lifecycle.updated_at = '2026-09-16T10:59:59.999999Z';
      },
    },
    {
      name: 'incoherent risk',
      change: (v: Release) => {
        v.config.risk.max_position_weight = '1';
      },
    },
    {
      name: 'unregistered parameters',
      change: (v: Release) => {
        v.config.parameters = { fast_period: 20, slow_period: 5 };
      },
    },
  ])('rejects $name without showing a substitute or private response', async ({ change }) => {
    const value = frozen();
    change(value);
    setup(() => jsonResponse(value));
    expect(await screen.findByRole('heading', { name: '指定发布版本不可读取' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: '旧发布 A' })).toBeNull();
    expect(screen.queryByText(/PRIVATE_HASH/)).toBeNull();
  });
  it.each([
    { releaseId: 'bad', instrumentId: INSTRUMENT, scope: 'fixture' },
    { releaseId: A, instrumentId: 'bad identity', scope: 'fixture' },
    { releaseId: A, instrumentId: INSTRUMENT, scope: 'real' },
  ] as const)(
    'rejects invalid target before fetching: $releaseId/$instrumentId/$scope',
    async (invalid) => {
      const { fetch } = setup(undefined, invalid);
      await screen.findByRole('heading', { name: '发布版本链接无效' });
      expect(fetch).not.toHaveBeenCalled();
    },
  );
  it('reads an explicitly real matching identity without granting simulation or prediction permission', async () => {
    setup(() => jsonResponse(frozen(A, 'XSHG:510300')), {
      ...target,
      instrumentId: 'XSHG:510300',
      scope: 'real',
    });
    expect(await screen.findByText('真实范围 · 精确发布只读')).toBeVisible();
    expect(screen.queryByText('TEST 合成范围 · 非真实市场结果')).toBeNull();
    expect(screen.getByText(/不授予预测发行或模拟交易权限/)).toBeVisible();
  });
  it.each([403, 404, 503, 'invalid200'] as const)(
    'clears cached A after %s, including a subsequent unavailable remount',
    async (status) => {
      let phase = false;
      const { client, unmount } = setup(() =>
        !phase
          ? jsonResponse(frozen())
          : new Response('PRIVATE_RESPONSE', { status: status === 'invalid200' ? 200 : status }),
      );
      await screen.findByRole('heading', { name: '旧发布 A' });
      phase = true;
      fireEvent.click(screen.getByRole('button', { name: '刷新发布版本' }));
      await screen.findByRole('heading', { name: '指定发布版本不可读取' });
      expect(screen.queryByText('旧发布 A')).toBeNull();
      expect(screen.queryByText('PRIVATE_RESPONSE')).toBeNull();
      expect(client.getQueryData(['release-focus', A, 'fixture', INSTRUMENT])).toBeUndefined();
      unmount();
      render(
        <QueryClientProvider client={client}>
          <ReleaseFocus {...target} />
        </QueryClientProvider>,
      );
      await screen.findByRole('heading', { name: '指定发布版本不可读取' });
      expect(screen.queryByText('旧发布 A')).toBeNull();
    },
  );
  it.each([200, 403])(
    'aborts A on target switch and ignores its late %s response without withdrawing B',
    async (lateStatus) => {
      const delayed = pending();
      let oldSignal: AbortSignal | null | undefined;
      const { changeTarget } = setup((id, init) => {
        if (id === A) {
          oldSignal = init?.signal;
          return delayed.promise;
        }
        return jsonResponse(frozen(B));
      });
      await waitFor(() => expect(oldSignal).toBeDefined());
      changeTarget({ ...target, releaseId: B });
      expect(await screen.findByRole('heading', { name: '另一个发布 B' })).toBeVisible();
      expect(oldSignal!.aborted).toBe(true);
      await act(async () => {
        delayed.resolve(
          lateStatus === 200
            ? jsonResponse(frozen())
            : new Response('PRIVATE_OLD_REFUSAL', { status: 403 }),
        );
      });
      expect(screen.getByRole('heading', { name: '另一个发布 B' })).toBeVisible();
      expect(screen.queryByText('旧发布 A')).toBeNull();
      expect(screen.queryByRole('alert')).toBeNull();
    },
  );
  it('aborts an exact read on unmount', async () => {
    let signal: AbortSignal | null | undefined;
    const { unmount } = setup((_id, init) => {
      signal = init?.signal;
      return pending().promise;
    });
    await waitFor(() => expect(signal).toBeDefined());
    unmount();
    expect(signal!.aborted).toBe(true);
  });
  it('isolates the same release ID across explicit scope/instrument changes and does not clear other interfaces', async () => {
    const delayed = pending();
    let calls = 0;
    let signal: AbortSignal | null | undefined;
    const { client, changeTarget } = setup((_id, init) => {
      if (++calls === 1) {
        signal = init?.signal;
        return delayed.promise;
      }
      return jsonResponse(frozen(A, 'XSHG:510300'));
    });
    client.setQueryData(['strategy-workspace', 'draft', B], { name: 'separate draft' });
    client.setQueryData(['service', 'simulation-account', 'fixture', A], {
      cash: 'separate account',
    });
    await waitFor(() => expect(signal).toBeDefined());
    changeTarget({ ...target, instrumentId: 'XSHG:510300', scope: 'real' });
    expect(await screen.findByText('真实范围 · 精确发布只读')).toBeVisible();
    expect(signal!.aborted).toBe(true);
    await act(async () => delayed.resolve(new Response('PRIVATE_OLD_SCOPE', { status: 403 })));
    expect(screen.getByText('真实范围 · 精确发布只读')).toBeVisible();
    expect(screen.queryByText('TEST 合成范围 · 非真实市场结果')).toBeNull();
    expect(client.getQueryData(['strategy-workspace', 'draft', B])).toEqual({
      name: 'separate draft',
    });
    expect(client.getQueryData(['service', 'simulation-account', 'fixture', A])).toEqual({
      cash: 'separate account',
    });
  });
});
