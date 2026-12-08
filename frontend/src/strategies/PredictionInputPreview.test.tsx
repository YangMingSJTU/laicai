import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { PredictionInputPreview } from './PredictionInputPreview';
import { ReleasePredictions } from './PredictionPanel';
import { StrategyApiError } from './api';
import { observationRuntimeKey } from './observation-api';
import { INPUT_NOW, predictionInputFixture } from './prediction-input.test-support';
import { createPredictionTestService } from './prediction.test-support';

beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(Date.parse(INPUT_NOW)));
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function setup() {
  const fixture = predictionInputFixture();
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = new URL(String(input), 'http://localhost').pathname;
    if (init?.method && init.method !== 'GET') throw new Error('Unexpected mutation');
    if (path === `/api/v1/strategies/releases/${fixture.release.id}/runtime`)
      return jsonResponse(fixture.runtime);
    if (path === `/api/v1/predictions/releases/${fixture.release.id}/input-preview`)
      return jsonResponse(fixture.preview);
    throw new Error(`Unlisted fixture route ${path}`);
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(<PredictionInputPreview release={fixture.release} />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  return { ...fixture, fetcher, client, ...view };
}
const clickCheck = () => userEvent.click(screen.getByRole('button', { name: '核对当前封存输入' }));
const result = () => screen.getByLabelText('本次输入核对结果');
describe('manual exact-observation input preview', () => {
  it('does not read on mount, and renders compact non-ready facts with same-page details', async () => {
    const state = setup();
    expect(state.fetcher).not.toHaveBeenCalled();
    expect(screen.getByText('TEST 工程核对 · 非真实预测许可')).toBeVisible();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    expect(state.fetcher).toHaveBeenCalledTimes(2);
    expect(String(state.fetcher.mock.calls[0][0])).toContain('/runtime');
    expect(String(state.fetcher.mock.calls[1][0])).toContain(
      `strategy_observation_id=${state.observation.id}`,
    );
    expect(result()).toHaveTextContent('1 项受阻');
    expect(result()).toHaveTextContent('未执行发行事务');
    expect(screen.queryByText('发行就绪')).not.toBeInTheDocument();
    await userEvent.click(screen.getByText('展开七项核对与封存事实', { exact: true }));
    const details = screen.getByLabelText('七项输入核对');
    expect(within(details).getAllByRole('listitem')).toHaveLength(7);
    expect(screen.getByText('原行情收取时点').nextElementSibling).toHaveTextContent(
      '2026-09-16 07:20 UTC',
    );
    await userEvent.click(screen.getByText('查看精确标识与证据引用'));
    expect(screen.getByText(state.preview.input_context_hash, { exact: true })).toBeVisible();
    expect(
      state.fetcher.mock.calls.every(
        ([, init]) => !init?.body && (!init?.method || init.method === 'GET'),
      ),
    ).toBe(true);
  });
  it('keeps the no-target release able to check its already sealed facts', async () => {
    const state = setup();
    delete state.release.config.prediction_target;
    Object.assign(state.preview, predictionInputFixture(state.release).preview);
    state.rerender(<PredictionInputPreview release={state.release} />);
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    await userEvent.click(screen.getByText('展开七项核对与封存事实'));
    expect(screen.getByText('未配置目标，不推算日期')).toBeVisible();
    expect(screen.getByText('行情样本')).toBeVisible();
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('does not invent an id or call preview if fresh runtime has no observation', async () => {
    const state = setup();
    state.runtime.latest_observation = null;
    await clickCheck();
    expect(await screen.findByText('当前尚无注册观察，未发送输入预检。')).toBeVisible();
    expect(state.fetcher).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
  });
  it('on selection 409 fresh-reads runtime and retries the new explicit id only once', async () => {
    const state = setup();
    const updated = structuredClone(state.runtime);
    updated.latest_observation!.id = '3'.repeat(64);
    const next = { ...state.preview, strategy_observation_id: updated.latest_observation!.id };
    state.fetcher
      .mockReset()
      .mockResolvedValueOnce(jsonResponse(state.runtime))
      .mockResolvedValueOnce(jsonResponse({ detail: { code: 'INPUT_SELECTION_CHANGED' } }, 409))
      .mockResolvedValueOnce(jsonResponse(updated))
      .mockResolvedValueOnce(jsonResponse(next));
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    expect(state.fetcher).toHaveBeenCalledTimes(4);
    expect(String(state.fetcher.mock.calls[3][0])).toContain(
      `strategy_observation_id=${'3'.repeat(64)}`,
    );
  });
  it('stops a second selection conflict without looping or retaining facts', async () => {
    const state = setup();
    state.fetcher
      .mockReset()
      .mockResolvedValueOnce(jsonResponse(state.runtime))
      .mockResolvedValueOnce(jsonResponse({ detail: { code: 'INPUT_SELECTION_CHANGED' } }, 409))
      .mockResolvedValueOnce(jsonResponse(state.runtime))
      .mockResolvedValueOnce(jsonResponse({ detail: { code: 'INPUT_SELECTION_CHANGED' } }, 409));
    await clickCheck();
    expect(await screen.findByText(/当前观察在核对期间再次变化/)).toBeVisible();
    expect(state.fetcher).toHaveBeenCalledTimes(4);
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
  });
  it('stops retrying if the second runtime has no observation', async () => {
    const state = setup();
    state.fetcher
      .mockReset()
      .mockResolvedValueOnce(jsonResponse(state.runtime))
      .mockResolvedValueOnce(jsonResponse({ detail: { code: 'INPUT_SELECTION_CHANGED' } }, 409))
      .mockResolvedValueOnce(jsonResponse({ ...state.runtime, latest_observation: null }));
    await clickCheck();
    await screen.findByText('当前尚无注册观察，未发送输入预检。');
    expect(state.fetcher).toHaveBeenCalledTimes(3);
  });
  it.each([403, 404, 503, 'invalid'] as const)(
    'withdraws previous facts on a later %s failure',
    async (failure) => {
      const state = setup();
      await clickCheck();
      await screen.findByLabelText('本次输入核对结果');
      state.fetcher
        .mockResolvedValueOnce(jsonResponse(state.runtime))
        .mockResolvedValueOnce(
          failure === 'invalid'
            ? jsonResponse({})
            : new Response('PRIVATE exception', { status: failure }),
        );
      await clickCheck();
      await screen.findByRole('alert');
      expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
      expect(screen.queryByText(state.preview.input_context_hash)).not.toBeInTheDocument();
      expect(screen.queryByText('PRIVATE exception')).not.toBeInTheDocument();
    },
  );
  it('clears old facts immediately when a new manual check starts', async () => {
    const state = setup();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    state.fetcher.mockImplementationOnce(() => new Promise(() => {}));
    await clickCheck();
    expect(screen.getByRole('button', { name: '正在核对…' })).toBeDisabled();
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
  });
  it.each(['release', 'target', 'instance'] as const)(
    'aborts and prevents a late result after changing %s',
    async (changed) => {
      const state = setup();
      let deliver!: (response: Response) => void;
      state.fetcher.mockResolvedValueOnce(jsonResponse(state.runtime)).mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            deliver = resolve;
          }),
      );
      await clickCheck();
      await waitFor(() => expect(state.fetcher).toHaveBeenCalledTimes(2));
      const next = structuredClone(state.release);
      if (changed === 'release') next.id = 'another-release';
      if (changed === 'target') next.config.prediction_target!.horizon_sessions = 10;
      if (changed === 'instance') next.instance.revision++;
      state.rerender(<PredictionInputPreview release={next} />);
      expect(state.fetcher.mock.calls[1][1]?.signal?.aborted).toBe(true);
      await act(async () => deliver(jsonResponse(state.preview)));
      expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
      expect(state.fetcher).toHaveBeenCalledTimes(2);
    },
  );
  it('aborts runtime on unmount and never advances a late runtime into preview', async () => {
    const state = setup();
    let deliver!: (response: Response) => void;
    state.fetcher.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          deliver = resolve;
        }),
    );
    await clickCheck();
    state.unmount();
    expect(state.fetcher.mock.calls[0][1]?.signal?.aborted).toBe(true);
    await act(async () => deliver(jsonResponse(state.runtime)));
    expect(state.fetcher).toHaveBeenCalledTimes(1);
  });
  it('removes facts on TTL and never rechecks automatically', async () => {
    vi.useFakeTimers();
    const state = setup();
    fireEvent.click(screen.getByRole('button', { name: '核对当前封存输入' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result()).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(screen.getByText('核对快照已过期，已撤下事实；请手动重新核对。')).toBeVisible();
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('refuses an already expired response and does not refresh it automatically', async () => {
    vi.mocked(Date.now).mockReturnValue(Date.parse(INPUT_NOW) + 60_001);
    const state = setup();
    await clickCheck();
    await screen.findByText('核对快照已过期，已撤下事实；请手动重新核对。');
    expect(state.fetcher).toHaveBeenCalledTimes(2);
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
  });
  it('uses missing markers, not zero, for invalid or unchecked sealed facts', async () => {
    const state = setup();
    state.preview.market = {
      record_status: 'invalid',
      sample_count: null,
      coverage_start: null,
      coverage_end: null,
      received_at: null,
    };
    state.preview.checks[1] = {
      category: 'sealed_input',
      status: 'blocked',
      reason_code: 'SEALED_INPUT_INVALID',
    };
    state.preview.checks[2] = {
      category: 'registered_observation',
      status: 'not_checked',
      reason_code: 'REGISTERED_INPUT_NOT_CHECKED',
    };
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    await userEvent.click(screen.getByText('展开七项核对与封存事实'));
    const facts = screen.getByLabelText('所选观察的封存事实');
    expect(within(facts).getByText('行情样本').nextElementSibling).toHaveTextContent('未核验');
    expect(facts).not.toHaveTextContent('行情样本0');
  });
  it.each(['head', 'revision', 'intent', 'missing'] as const)(
    'withdraws without fetching when another panel publishes fresh runtime %s changes',
    async (change) => {
      const state = setup();
      await clickCheck();
      await screen.findByLabelText('本次输入核对结果');
      const runtime = structuredClone(state.runtime);
      runtime.checked_at = '2026-09-16T11:00:00.000001+00:00';
      if (change === 'head') runtime.latest_observation!.id = '3'.repeat(64);
      if (change === 'revision') runtime.instance.revision++;
      if (change === 'intent') runtime.instance.desired_state = 'paused';
      if (change === 'missing') runtime.latest_observation = null;
      act(() => {
        state.client.setQueryData(observationRuntimeKey(state.release), runtime);
      });
      expect(screen.getByRole('alert')).toHaveTextContent('当前注册观察或实例已变化');
      expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
      expect(state.fetcher).toHaveBeenCalledTimes(2);
    },
  );
  it('does not let older cache success or removal withdraw a freshly checked preview', async () => {
    const state = setup();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    const old = structuredClone(state.runtime);
    old.checked_at = '2026-09-16T10:59:59.999999+00:00';
    old.latest_observation!.id = '3'.repeat(64);
    act(() => {
      state.client.setQueryData(observationRuntimeKey(state.release), old);
    });
    expect(result()).toBeInTheDocument();
    act(() => {
      state.client.removeQueries({ queryKey: observationRuntimeKey(state.release), exact: true });
    });
    expect(result()).toBeInTheDocument();
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('keeps matching fresh runtime updates, but explicit fresh cache removal withdraws', async () => {
    const state = setup();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    act(() => {
      state.client.setQueryData(observationRuntimeKey(state.release), state.runtime);
    });
    expect(result()).toBeInTheDocument();
    act(() => {
      state.client.removeQueries({ queryKey: observationRuntimeKey(state.release), exact: true });
    });
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('当前注册观察或实例已变化');
  });
  it.each([403, 404, 'invalid'] as const)(
    'withdraws on new shared runtime %s errors, not on a fetch-start replay',
    async (kind) => {
      const state = setup();
      await clickCheck();
      await screen.findByLabelText('本次输入核对结果');
      await act(async () => {
        await state.client
          .fetchQuery({
            queryKey: observationRuntimeKey(state.release),
            queryFn: () =>
              Promise.reject(
                new StrategyApiError(
                  kind === 'invalid' ? 0 : kind,
                  kind === 'invalid' ? 'INVALID_RESPONSE' : 'FORBIDDEN',
                ),
              ),
          })
          .catch(() => {});
      });
      expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
      expect(screen.getByRole('alert')).toBeVisible();
      expect(state.fetcher).toHaveBeenCalledTimes(2);
    },
  );
  it('does not interpret a shared runtime 503 as new withdrawal permission', async () => {
    const state = setup();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    await act(async () => {
      await state.client
        .fetchQuery({
          queryKey: observationRuntimeKey(state.release),
          queryFn: () => Promise.reject(new StrategyApiError(503, 'UNAVAILABLE')),
        })
        .catch(() => {});
    });
    expect(result()).toBeInTheDocument();
  });
  it('does not revive an in-flight result after a fresh runtime head change', async () => {
    const state = setup();
    let deliver!: (response: Response) => void;
    state.fetcher.mockResolvedValueOnce(jsonResponse(state.runtime)).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          deliver = resolve;
        }),
    );
    await clickCheck();
    await waitFor(() => expect(state.fetcher).toHaveBeenCalledTimes(2));
    const next = structuredClone(state.runtime);
    next.checked_at = '2026-09-16T11:00:01+00:00';
    next.latest_observation!.id = '3'.repeat(64);
    act(() => {
      state.client.setQueryData(observationRuntimeKey(state.release), next);
    });
    expect(state.fetcher.mock.calls[1][1]?.signal?.aborted).toBe(true);
    await act(async () => {
      deliver(jsonResponse(state.preview));
    });
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('当前注册观察或实例已变化');
  });
  it('rechecks expiry on focus even if a background tab delayed its timer', async () => {
    setup();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    vi.mocked(Date.now).mockReturnValue(Date.parse(INPUT_NOW) + 60_000);
    fireEvent.focus(window);
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(screen.getByText('核对快照已过期，已撤下事实；请手动重新核对。')).toBeVisible();
  });
  it('does not use a non-selection 409 as permission for another retry', async () => {
    const state = setup();
    state.fetcher
      .mockResolvedValueOnce(jsonResponse(state.runtime))
      .mockResolvedValueOnce(jsonResponse({ detail: { code: 'OTHER_CONFLICT' } }, 409));
    await clickCheck();
    await screen.findByRole('alert');
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('rejects a preview only one microsecond older than this fresh runtime', async () => {
    const state = setup();
    state.preview.checked_at = '2026-09-16T10:59:59.999999+00:00';
    state.preview.expires_at = '2026-09-16T11:00:59.999999+00:00';
    await clickCheck();
    await screen.findByRole('alert');
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('rejects current instance revision rollback even at the same check time', async () => {
    const state = setup();
    state.runtime.instance.revision = 3;
    state.preview.instance_revision = 2;
    state.preview.checks[2] = {
      category: 'registered_observation',
      status: 'blocked',
      reason_code: 'INSTANCE_REVISION_MISMATCH',
    };
    await clickCheck();
    await screen.findByRole('alert');
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('allows a newer current instance to be diagnosed without claiming its old observation is valid', async () => {
    const state = setup();
    state.preview.instance_revision = state.runtime.instance.revision + 1;
    state.preview.checks[2] = {
      category: 'registered_observation',
      status: 'blocked',
      reason_code: 'INSTANCE_REVISION_MISMATCH',
    };
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    expect(result()).toHaveTextContent('2 项受阻');
  });
  it.each([
    'RESEARCH_DISABLED',
    'SOURCE_NOT_VERIFIED',
    'CALENDAR_NOT_APPROVED',
    'SOURCE_COVERAGE_INCOMPLETE',
  ])('withdraws a prior preview on explicit fresh 200 runtime denial %s', async (reason) => {
    const state = setup();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    const runtime = structuredClone(state.runtime);
    runtime.checked_at = '2026-09-16T11:00:00.000001+00:00';
    runtime.instance.actual_state = 'blocked';
    runtime.instance.reason_code = reason;
    act(() => {
      state.client.setQueryData(observationRuntimeKey(state.release), runtime);
    });
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('当前注册观察或实例已变化');
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('cancels a late preview on a fresh 200 source denial without changing head/revision/intent', async () => {
    const state = setup();
    let deliver!: (response: Response) => void;
    state.fetcher.mockResolvedValueOnce(jsonResponse(state.runtime)).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          deliver = resolve;
        }),
    );
    await clickCheck();
    await waitFor(() => expect(state.fetcher).toHaveBeenCalledTimes(2));
    const runtime = structuredClone(state.runtime);
    runtime.checked_at = '2026-09-16T11:00:00.000001+00:00';
    runtime.instance.actual_state = 'blocked';
    runtime.instance.reason_code = 'SOURCE_NOT_VERIFIED';
    act(() => {
      state.client.setQueryData(observationRuntimeKey(state.release), runtime);
    });
    expect(state.fetcher.mock.calls[1][1]?.signal?.aborted).toBe(true);
    await act(async () => deliver(jsonResponse(state.preview)));
    expect(screen.queryByLabelText('本次输入核对结果')).not.toBeInTheDocument();
    expect(state.fetcher).toHaveBeenCalledTimes(2);
  });
  it('does not turn Worker lateness alone into a permission withdrawal', async () => {
    const state = setup();
    await clickCheck();
    await screen.findByLabelText('本次输入核对结果');
    const runtime = structuredClone(state.runtime);
    runtime.checked_at = '2026-09-16T11:00:00.000001+00:00';
    runtime.worker_status = 'late';
    runtime.instance.actual_state = 'blocked';
    runtime.instance.reason_code = 'WORKER_LATE';
    act(() => {
      state.client.setQueryData(observationRuntimeKey(state.release), runtime);
    });
    expect(result()).toBeInTheDocument();
  });
});

describe('input preview placement preserves prediction priority', () => {
  function records(service = createPredictionTestService(), focused = false) {
    vi.stubGlobal('fetch', service.fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<ReleasePredictions release={service.release} fixedScope="formal" focused={focused} />, {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });
    return service;
  }
  it('places the one manual preview after statistics, prediction records and the original append control', async () => {
    records();
    const stats = await screen.findByLabelText('完整预测快照统计');
    const preview = screen.getByRole('region', { name: '当前封存输入核对' });
    const firstRecord = screen.getAllByRole('article')[0];
    expect(stats.compareDocumentPosition(preview) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    expect(
      firstRecord.compareDocumentPosition(preview) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).not.toBe(0);
    const append = screen.getByRole('button', { name: '再读取 20 条预测记录' });
    expect(append.compareDocumentPosition(preview) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    const context = screen.getByText('当前统计上下文', { exact: true });
    expect(preview.compareDocumentPosition(context) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    expect(screen.getAllByRole('button', { name: '核对当前封存输入' })).toHaveLength(1);
  });
  it.each(['loading', 'error', 'empty', 'no-target'] as const)(
    'keeps exactly one manual preview available in the %s state',
    async (phase) => {
      const service = createPredictionTestService();
      if (phase === 'loading') service.fetch = () => new Promise(() => {});
      if (phase === 'error') service.fetch = async () => new Response(null, { status: 503 });
      if (phase === 'no-target') delete service.release.config.prediction_target;
      if (phase === 'empty') {
        service.state.rows = [];
        service.state.summary = {
          total: 0,
          matured: 0,
          valid: 0,
          unassessable: 0,
          pending: 0,
          awaiting_evaluation: 0,
          missing: 0,
          anomalous: 0,
          hits: 0,
          hit_rate: null,
          small_sample: true,
          decision_date_groups: 0,
          overlapping_horizons: false,
        };
      }
      records(service);
      if (phase === 'error') await screen.findByRole('heading', { name: '预测记录读取失败' });
      if (phase === 'empty') await screen.findByRole('heading', { name: '暂无此类预测记录' });
      if (phase === 'loading')
        expect(screen.getByRole('heading', { name: '正在读取预测记录' })).toBeVisible();
      if (phase === 'no-target')
        expect(screen.getByRole('heading', { name: '此版本仅做趋势观察' })).toBeVisible();
      expect(screen.getAllByRole('region', { name: '当前封存输入核对' })).toHaveLength(1);
      expect(screen.getByRole('button', { name: '核对当前封存输入' })).toBeEnabled();
    },
  );
  it('does not remount or discard a manual check when prediction records finish loading', async () => {
    const service = createPredictionTestService();
    const fixture = predictionInputFixture(service.release);
    const original = service.fetch;
    let finishRecords!: () => void;
    const gate = new Promise<void>((resolve) => {
      finishRecords = resolve;
    });
    service.fetch = async (input, init) => {
      const path = new URL(String(input), 'http://localhost').pathname;
      if (path.endsWith('/runtime')) return jsonResponse(fixture.runtime);
      if (path.endsWith('/input-preview')) return jsonResponse(fixture.preview);
      await gate;
      return original(input, init);
    };
    records(service);
    await clickCheck();
    const checked = await screen.findByLabelText('本次输入核对结果');
    await act(async () => {
      finishRecords();
    });
    await screen.findByLabelText('完整预测快照统计');
    expect(screen.getByLabelText('本次输入核对结果')).toBe(checked);
  });
  it.each([false, true])(
    'retains an in-flight manual preview through append and record failure, focused=%s',
    async (focused) => {
      const service = createPredictionTestService();
      const fixture = predictionInputFixture(service.release);
      const original = service.fetch;
      let finishPreview!: (response: Response) => void;
      const previewPending = new Promise<Response>((resolve) => {
        finishPreview = resolve;
      });
      let previewSignal: AbortSignal | null | undefined;
      let runtimeReads = 0;
      let previewReads = 0;
      service.fetch = async (input, init) => {
        const path = new URL(String(input), 'http://localhost').pathname;
        if (path.endsWith('/runtime')) {
          runtimeReads++;
          return jsonResponse(fixture.runtime);
        }
        if (path.endsWith('/input-preview')) {
          previewReads++;
          previewSignal = init?.signal;
          return previewPending;
        }
        return original(input, init);
      };
      records(service, focused);
      await screen.findByLabelText('完整预测快照统计');
      const preview = screen.getByRole('region', { name: '当前封存输入核对' });
      await clickCheck();
      const pendingButton = await screen.findByRole('button', { name: '正在核对…' });
      expect(pendingButton).toBeDisabled();
      await userEvent.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
      await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(25));
      expect(screen.getByRole('region', { name: '当前封存输入核对' })).toBe(preview);
      expect(screen.getByRole('button', { name: '正在核对…' })).toBe(pendingButton);
      service.state.failFirst = true;
      await userEvent.click(screen.getByRole('button', { name: '刷新整个预测记录区' }));
      await screen.findByRole('heading', { name: '预测记录读取失败' });
      expect(screen.getByRole('region', { name: '当前封存输入核对' })).toBe(preview);
      expect(screen.getByRole('button', { name: '正在核对…' })).toBe(pendingButton);
      expect(previewSignal?.aborted).toBe(false);
      await act(async () => {
        finishPreview(jsonResponse(fixture.preview));
      });
      await screen.findByLabelText('本次输入核对结果');
      expect(screen.getByRole('region', { name: '当前封存输入核对' })).toBe(preview);
      expect(runtimeReads).toBe(1);
      expect(previewReads).toBe(1);
    },
  );
});
