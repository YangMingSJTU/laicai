import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Instrument } from '../market/api';
import { jsonResponse } from '../market/api.test-support';
import { SimulationReadiness } from './SimulationReadiness';
import { CATEGORIES, getReadiness, validReadiness } from './readiness-api';
import {
  createReadinessTestService,
  deferredResponse,
  OTHER_INSTRUMENT,
  READINESS_INSTRUMENT,
  readinessFixture,
} from './readiness.test-support';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function setup(service = createReadinessTestService()) {
  const onBack = vi.fn();
  const fetch = vi.fn(service.fetch);
  vi.stubGlobal('fetch', fetch);
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <SimulationReadiness onBack={onBack} />
    </QueryClientProvider>,
  );
  return { service, fetch, onBack };
}

function noAccount() {
  expect(screen.getByText('尚未开放')).toBeVisible();
  expect(screen.getByText('没有虚构账户、初始收益或补造的历史订单。')).toBeVisible();
  expect(
    screen.queryByRole('button', { name: /创建账户|启用模拟|开始交易|开户/ }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByText(/初始资金|账户净值|累计收益|持仓数量|历史成交/),
  ).not.toBeInTheDocument();
}

describe('read-only simulation prerequisites', () => {
  it('waits for catalog and evidence without constructing missing values or an account', async () => {
    const service = createReadinessTestService();
    const catalog = deferredResponse();
    const readiness = deferredResponse();
    service.state.catalogGate = catalog.promise;
    service.state.gates.set(READINESS_INSTRUMENT.id, readiness.promise);
    setup(service);
    expect(screen.getByRole('status')).toHaveTextContent('正在读取可核验的品种');
    expect(service.calls).toHaveLength(1);
    noAccount();
    await act(async () =>
      catalog.resolve(
        jsonResponse({ items: [READINESS_INSTRUMENT], catalog_source: 'configured_candidate' }),
      ),
    );
    expect(await screen.findByText('正在读取服务端核验结果…')).toBeVisible();
    expect(screen.queryByText(/0 \/ 4|4 \/ 4/)).not.toBeInTheDocument();
    await act(async () => readiness.resolve(jsonResponse(readinessFixture())));
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
  });

  it('shows four missing categories and their same-page reasons without a made-up session', async () => {
    const { service, onBack } = setup();
    const user = userEvent.setup();
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(4);
    for (const category of ['行情覆盖', '交易日历', '公司行动', '交易规则']) {
      const card = within(screen.getByRole('article', { name: category }));
      expect(card.getByText('尚未通过')).toBeVisible();
      expect(card.getByText('尚无获准的自动数据证据')).toBeVisible();
    }
    noAccount();
    await user.click(screen.getByText('展开证据与阻断原因'));
    expect(screen.getByText('未接入 · 不使用演示数据兜底')).toBeVisible();
    expect(screen.getByText('无可用窗口，不按工作日猜测')).toBeVisible();
    expect(screen.getAllByText('EVIDENCE_MISSING')).toHaveLength(4);
    await user.click(screen.getByRole('button', { name: '返回市场观察' }));
    expect(onBack).toHaveBeenCalledOnce();
    expect(service.calls.every((call) => !call.init?.method || call.init.method === 'GET')).toBe(
      true,
    );
  });

  it('keeps an empty catalog empty instead of loading a demo identity', async () => {
    const service = createReadinessTestService([]);
    setup(service);
    expect(await screen.findByText('当前目录没有可核验品种。')).toBeVisible();
    expect(service.calls).toHaveLength(1);
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    noAccount();
  });

  it('sanitizes catalog failure and retries without falling back to demonstration data', async () => {
    const service = createReadinessTestService();
    service.state.catalogStatus = 503;
    setup(service);
    expect(await screen.findByRole('alert')).toHaveTextContent('品种目录读取失败');
    expect(screen.queryByText(/secret-diagnostics/)).not.toBeInTheDocument();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(service.calls).toHaveLength(1);
    service.state.catalogStatus = 200;
    await userEvent.click(screen.getByRole('button', { name: '重试品种目录' }));
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
    noAccount();
  });

  it('sanitizes readiness failure and retries without zero-filled or sample success', async () => {
    const service = createReadinessTestService();
    service.state.statuses.set(READINESS_INSTRUMENT.id, 503);
    setup(service);
    expect(await screen.findByRole('alert')).toHaveTextContent('数据门槛读取失败');
    expect(screen.queryByText(/secret-diagnostics/)).not.toBeInTheDocument();
    expect(screen.queryByText(/项数据前置通过/)).not.toBeInTheDocument();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    service.state.statuses.delete(READINESS_INSTRUMENT.id);
    await userEvent.click(screen.getByRole('button', { name: '重试数据核验' }));
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
    noAccount();
  });

  it('calls data_ready a point-in-time data check, never permission to open an account', async () => {
    const service = createReadinessTestService();
    service.state.responses.set(
      READINESS_INSTRUMENT.id,
      readinessFixture(READINESS_INSTRUMENT, true),
    );
    setup(service);
    expect(await screen.findByText('4 / 4 项数据前置通过')).toBeVisible();
    expect(screen.getAllByText('本次通过')).toHaveLength(4);
    expect(screen.getByText('本次数据核验通过；账户、账本和恢复仍需独立验收。')).toBeVisible();
    expect(screen.getByText(/只表示这个时点的结果，不是开户许可/)).toBeVisible();
    noAccount();
    await userEvent.click(screen.getByText('展开证据与阻断原因'));
    expect(screen.getByText(/每次订单提交前仍须重新检查/)).toBeVisible();
  });

  it('removes previous green evidence when a refresh fails, then recovers to blocked', async () => {
    const service = createReadinessTestService();
    service.state.responses.set(
      READINESS_INSTRUMENT.id,
      readinessFixture(READINESS_INSTRUMENT, true),
    );
    setup(service);
    expect(await screen.findByText('4 / 4 项数据前置通过')).toBeVisible();
    service.state.statuses.set(READINESS_INSTRUMENT.id, 503);
    await userEvent.click(screen.getByRole('button', { name: '重新核验' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('数据门槛读取失败');
    expect(screen.queryByText('4 / 4 项数据前置通过')).not.toBeInTheDocument();
    expect(screen.queryByText('本次通过')).not.toBeInTheDocument();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    service.state.statuses.delete(READINESS_INSTRUMENT.id);
    service.state.responses.set(READINESS_INSTRUMENT.id, readinessFixture());
    await userEvent.click(screen.getByRole('button', { name: '重试数据核验' }));
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
    noAccount();
  });

  it('withdraws previous green status as soon as a background refresh starts', async () => {
    const service = createReadinessTestService();
    service.state.responses.set(
      READINESS_INSTRUMENT.id,
      readinessFixture(READINESS_INSTRUMENT, true),
    );
    setup(service);
    await screen.findByText('4 / 4 项数据前置通过');
    const refresh = deferredResponse();
    service.state.gates.set(READINESS_INSTRUMENT.id, refresh.promise);
    await userEvent.click(screen.getByRole('button', { name: '重新核验' }));
    expect(await screen.findByText('— / 4 项数据前置通过')).toBeVisible();
    expect(screen.getByText('重新核验中，上次结果不代表当前状态。')).toBeVisible();
    expect(screen.getAllByText('正在核验')).toHaveLength(4);
    expect(screen.queryByText('本次通过')).not.toBeInTheDocument();
    expect(document.querySelectorAll('.sr-capability .badge-blue')).toHaveLength(0);
    expect(screen.getByRole('button', { name: '核验中…' })).toBeDisabled();
    await act(async () => refresh.resolve(jsonResponse(readinessFixture())));
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
  });

  it.each(['category', 'aggregate'] as const)(
    'expires %s validity by elapsed server-relative time without relying on the local date',
    async (boundary) => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
      const service = createReadinessTestService();
      const body = readinessFixture(READINESS_INSTRUMENT, true);
      body.checked_at = '2026-09-19T16:00:00+08:00';
      body.valid_until = '2026-09-19T16:00:02+08:00';
      for (const item of body.capabilities)
        item.valid_until = boundary === 'category' ? body.valid_until : '2026-09-19T16:00:10+08:00';
      service.state.responses.set(READINESS_INSTRUMENT.id, body);
      setup(service);
      await act(async () => vi.advanceTimersByTimeAsync(50));
      expect(screen.getByText('4 / 4 项数据前置通过')).toBeVisible();
      await act(async () => vi.advanceTimersByTimeAsync(2000));
      expect(screen.getByText('证据有效期已过，请重新核验。')).toBeVisible();
      expect(screen.getByText('— / 4 项数据前置通过')).toBeVisible();
      expect(screen.getAllByText('待重新核验')).toHaveLength(4);
      expect(screen.queryByText('本次通过')).not.toBeInTheDocument();
      expect(document.querySelectorAll('.sr-capability .badge-blue')).toHaveLength(0);
      noAccount();
    },
  );

  it('does not extend evidence lifetime by time spent waiting for the server response', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
    const service = createReadinessTestService();
    const pending = deferredResponse();
    service.state.gates.set(READINESS_INSTRUMENT.id, pending.promise);
    const body = readinessFixture(READINESS_INSTRUMENT, true);
    body.valid_until = '2026-09-19T08:00:01Z';
    for (const item of body.capabilities) item.valid_until = body.valid_until;
    setup(service);
    await act(async () => vi.advanceTimersByTimeAsync(50));
    expect(screen.getByText('正在读取服务端核验结果…')).toBeVisible();
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    await act(async () => pending.resolve(jsonResponse(body)));
    await act(async () => vi.advanceTimersByTimeAsync(50));
    expect(screen.getByText('证据有效期已过，请重新核验。')).toBeVisible();
    expect(screen.queryByText('4 / 4 项数据前置通过')).not.toBeInTheDocument();
    expect(document.querySelectorAll('.sr-capability .badge-blue')).toHaveLength(0);
  });

  it('aborts a previous instrument request and ignores its late green response', async () => {
    const service = createReadinessTestService([READINESS_INSTRUMENT, OTHER_INSTRUMENT]);
    const earlier = deferredResponse();
    service.state.gates.set(READINESS_INSTRUMENT.id, earlier.promise);
    setup(service);
    await screen.findByText('正在读取服务端核验结果…');
    await userEvent.selectOptions(
      screen.getByRole('combobox', { name: '核验品种' }),
      OTHER_INSTRUMENT.id,
    );
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
    const first = service.calls.find(
      (call) =>
        call.instrumentId === READINESS_INSTRUMENT.id &&
        call.path === '/api/v1/simulations/readiness',
    );
    expect(first?.init?.signal?.aborted).toBe(true);
    await act(async () =>
      earlier.resolve(jsonResponse(readinessFixture(READINESS_INSTRUMENT, true))),
    );
    expect(screen.queryByText('4 / 4 项数据前置通过')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox')).toHaveValue(OTHER_INSTRUMENT.id);
    await userEvent.click(screen.getByText('展开证据与阻断原因'));
    expect(screen.getByText(`${OTHER_INSTRUMENT.id} · CNY · Asia/Shanghai`)).toBeVisible();
  });

  it('does not retain the previous green cards while another instrument loads or fails', async () => {
    const service = createReadinessTestService([READINESS_INSTRUMENT, OTHER_INSTRUMENT]);
    service.state.responses.set(
      READINESS_INSTRUMENT.id,
      readinessFixture(READINESS_INSTRUMENT, true),
    );
    const next = deferredResponse();
    service.state.gates.set(OTHER_INSTRUMENT.id, next.promise);
    setup(service);
    await screen.findByText('4 / 4 项数据前置通过');
    await userEvent.selectOptions(screen.getByRole('combobox'), OTHER_INSTRUMENT.id);
    expect(await screen.findByText('正在读取服务端核验结果…')).toBeVisible();
    expect(screen.queryByText('本次通过')).not.toBeInTheDocument();
    await act(async () => next.resolve(jsonResponse({ detail: { code: 'FAIL' } }, 503)));
    expect(await screen.findByRole('alert')).toBeVisible();
    expect(screen.queryByText('4 / 4 项数据前置通过')).not.toBeInTheDocument();
    noAccount();
  });

  it('renders schema rejection as a failure instead of showing injected ready cards', async () => {
    const service = createReadinessTestService();
    service.state.responses.set(READINESS_INSTRUMENT.id, {
      ...readinessFixture(READINESS_INSTRUMENT, true),
      simulation_enabled: true,
    });
    setup(service);
    expect(await screen.findByRole('alert')).toHaveTextContent('服务响应与当前页面不兼容');
    expect(screen.queryByText('本次通过')).not.toBeInTheDocument();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    noAccount();
  });
});

describe('readiness API guards', () => {
  it('accepts exact blocked/ready contracts and fetches with no-store plus cancellation', async () => {
    expect(validReadiness(readinessFixture(), READINESS_INSTRUMENT)).toBe(true);
    expect(validReadiness(readinessFixture(READINESS_INSTRUMENT, true), READINESS_INSTRUMENT)).toBe(
      true,
    );
    const fetch = vi.fn(async () => jsonResponse(readinessFixture()));
    vi.stubGlobal('fetch', fetch);
    const abort = new AbortController();
    await getReadiness(READINESS_INSTRUMENT, abort.signal);
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/simulations/readiness?instrument_id=XTEST%3AREADINESS',
      { signal: abort.signal, cache: 'no-store', headers: { Accept: 'application/json' } },
    );
  });

  const invalidCases: [string, (body: Record<string, unknown>) => void, boolean?][] = [
    [
      'fixture mode',
      (body) => {
        body.data_mode = 'fixture';
      },
    ],
    [
      'fixture readiness',
      (body) => {
        body.fixture_data_ready = true;
      },
    ],
    [
      'fixture verification',
      (body) => {
        body.verification_status = 'fixture';
      },
    ],
    [
      'simulation enabled',
      (body) => {
        body.simulation_enabled = true;
      },
    ],
    [
      'missing simulation flag',
      (body) => {
        delete body.simulation_enabled;
      },
    ],
    [
      'identity mismatch',
      (body) => {
        body.instrument_id = 'XTEST:OTHER';
      },
    ],
    [
      'currency mismatch',
      (body) => {
        body.currency = 'USD';
      },
    ],
    [
      'venue mismatch',
      (body) => {
        body.venue = 'OTHER';
      },
    ],
    [
      'timezone mismatch',
      (body) => {
        body.timezone = 'UTC';
      },
    ],
    [
      'catalog verification mismatch',
      (body) => {
        body.verification_status = 'unverified';
      },
    ],
    [
      'array status',
      (body) => {
        body.status = ['blocked'];
      },
    ],
    [
      'array data mode',
      (body) => {
        body.data_mode = ['unavailable'];
      },
    ],
    [
      'array verification',
      (body) => {
        body.verification_status = ['verified'];
      },
    ],
    [
      'array capability status',
      (body) => {
        (body.capabilities as Record<string, unknown>[])[0].status = ['blocked'];
      },
    ],
    [
      'bad code hash',
      (body) => {
        body.execution_code_hash = 'not-a-hash';
      },
    ],
    [
      'missing clock timezone',
      (body) => {
        body.checked_at = '2026-09-19T08:00:00';
      },
    ],
    [
      'missing category',
      (body) => {
        (body.capabilities as unknown[]).pop();
      },
    ],
    [
      'duplicate category',
      (body) => {
        const list = body.capabilities as unknown[];
        list[3] = structuredClone(list[0]);
      },
    ],
    [
      'missing reasons',
      (body) => {
        body.reasons = [];
      },
    ],
    [
      'fake next session',
      (body) => {
        body.next_session = { opens_at: '2026-09-20T01:00:00Z', closes_at: '2026-09-20T07:00:00Z' };
      },
    ],
    [
      'fake validity',
      (body) => {
        body.valid_until = '2026-09-20T08:00:00Z';
      },
    ],
    [
      'contradictory formal readiness',
      (body) => {
        body.formal_data_ready = true;
      },
    ],
    [
      'ready but unavailable',
      (body) => {
        body.data_mode = 'unavailable';
      },
      true,
    ],
    [
      'ready with blocking reason',
      (body) => {
        body.reasons = [{ category: 'market', code: 'EVIDENCE_STALE', evidence_id: null }];
      },
      true,
    ],
    [
      'ready with expired validity',
      (body) => {
        body.valid_until = '2026-09-19T07:59:00Z';
      },
      true,
    ],
    [
      'ready with old category validity',
      (body) => {
        (body.capabilities as Record<string, unknown>[])[0].valid_until = '2026-09-19T07:59:00Z';
      },
      true,
    ],
    [
      'ready with category expiring at check',
      (body) => {
        (body.capabilities as Record<string, unknown>[])[0].valid_until = body.checked_at;
      },
      true,
    ],
    [
      'aggregate validity later than a category',
      (body) => {
        (body.capabilities as Record<string, unknown>[])[0].valid_until = '2026-09-19T08:01:00Z';
      },
      true,
    ],
    [
      'ready category also has a blocking reason',
      (body) => {
        body.data_mode = 'real';
        (body.capabilities as unknown[])[0] = readinessFixture(
          READINESS_INSTRUMENT,
          true,
        ).capabilities[0];
      },
    ],
    [
      'ready without category proof',
      (body) => {
        (body.capabilities as Record<string, unknown>[])[0].evidence_id = null;
      },
      true,
    ],
    [
      'ready with elapsed opening',
      (body) => {
        body.next_session = { opens_at: '2026-09-18T01:00:00Z', closes_at: '2026-09-20T07:00:00Z' };
      },
      true,
    ],
  ];
  it.each(invalidCases)('rejects %s', async (_name, mutate, ready = false) => {
    const body = readinessFixture(READINESS_INSTRUMENT, ready) as unknown as Record<
      string,
      unknown
    >;
    mutate(body);
    vi.stubGlobal('fetch', async () => jsonResponse(body));
    expect(validReadiness(body, READINESS_INSTRUMENT)).toBe(false);
    await expect(getReadiness(READINESS_INSTRUMENT)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it.each(['prefix', 'catalog-marker'] as const)(
    'does not promote fixture identity via %s',
    async (kind) => {
      const identity: Instrument = {
        ...READINESS_INSTRUMENT,
        ...(kind === 'prefix'
          ? { id: 'TEST:READINESS', venue: 'TEST' }
          : { verification_status: 'fixture' as const }),
      };
      const body = { ...readinessFixture(identity, true), verification_status: 'verified' };
      vi.stubGlobal('fetch', async () => jsonResponse(body));
      expect(validReadiness(body, identity)).toBe(false);
      await expect(getReadiness(identity)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );

  it('rejects unavailable evidence presented as four green categories', async () => {
    const body = {
      ...readinessFixture(),
      capabilities: readinessFixture(READINESS_INSTRUMENT, true).capabilities,
    };
    vi.stubGlobal('fetch', async () => jsonResponse(body));
    expect(validReadiness(body, READINESS_INSTRUMENT)).toBe(false);
    await expect(getReadiness(READINESS_INSTRUMENT)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it('rejects HTTP, transport, and non-JSON failures without exposing response diagnostics', async () => {
    vi.stubGlobal('fetch', async () => new Response('secret-diagnostics', { status: 503 }));
    await expect(getReadiness(READINESS_INSTRUMENT)).rejects.toMatchObject({
      code: 'READINESS_UNAVAILABLE',
      status: 503,
    });
    vi.stubGlobal('fetch', async () => {
      throw new TypeError('secret-network-config');
    });
    await expect(getReadiness(READINESS_INSTRUMENT)).rejects.toMatchObject({
      code: 'CONNECTION_FAILED',
    });
    vi.stubGlobal('fetch', async () => new Response('secret-html-diagnostics'));
    await expect(getReadiness(READINESS_INSTRUMENT)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it('does not translate an intentional cancellation into a retryable service error', async () => {
    const abort = new AbortController();
    const failure = new DOMException('cancelled', 'AbortError');
    abort.abort();
    vi.stubGlobal('fetch', async () => {
      throw failure;
    });
    await expect(getReadiness(READINESS_INSTRUMENT, abort.signal)).rejects.toBe(failure);
  });

  it('covers exactly the four server prerequisite categories', () => {
    expect(CATEGORIES).toEqual(['market', 'calendar', 'actions', 'rules']);
  });
});
