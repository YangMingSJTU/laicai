import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AiConnectionPanel } from './AiConnectionPanel';
import {
  CONNECTOR_ORIGIN,
  SESSION_KEY,
  detectConnector,
  parseStatus,
  parseTest,
  readStatus,
  type Session,
} from './client';
import { RUNTIME_PREFERENCE_KEY } from './provider-preference';

const instance = '11111111-1111-4111-8111-111111111111';
const session: Session = { instance_id: instance, token: 't'.repeat(43) };
const revision = 'a'.repeat(64);
const health = {
  contract: 'laicai-ai-connector/v1',
  version: '0.1.0',
  status: 'ready',
  instance_id: instance,
  pairing_required: true,
};
const status = {
  contract: 'laicai-ai-status/v1',
  instance_id: instance,
  runtime: 'codex',
  detected: true,
  version: '0.144.4',
  provider: 'TEST-provider',
  model: 'TEST-model',
  config_revision: revision,
  test_allowed: true,
  reason_code: null,
};
const response = (value: unknown, code = 200) =>
  new Response(JSON.stringify(value), {
    status: code,
    headers: { 'content-type': 'application/json' },
  });
beforeEach(() => {
  localStorage.removeItem(SESSION_KEY);
  localStorage.removeItem(RUNTIME_PREFERENCE_KEY);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.removeItem(SESSION_KEY);
  localStorage.removeItem(RUNTIME_PREFERENCE_KEY);
});

describe('connector contracts', () => {
  it('rejects wrong instances, extra fields and contradictory execution permission', () => {
    expect(parseStatus(status, session)).toEqual(status);
    expect(() =>
      parseStatus({ ...status, instance_id: '22222222-2222-4222-8222-222222222222' }, session),
    ).toThrow();
    expect(() => parseStatus({ ...status, token: 'never' }, session)).toThrow();
    expect(() => parseStatus({ ...status, detected: false }, session)).toThrow();
    expect(() => parseStatus({ ...status, config_revision: null }, session)).toThrow();
  });
  it('binds test results to original task and configuration and requires actual success reply', () => {
    const ticket = { request_id: instance, config_revision: revision };
    const result = {
      contract: 'laicai-ai-test/v1',
      ...ticket,
      state: 'completed',
      started_at: '2026-12-08T00:00:00Z',
      finished_at: '2026-12-08T00:00:01Z',
      reply: '连接成功',
      error_code: null,
    };
    expect(parseTest(result, ticket)).toEqual(result);
    for (const change of [
      { config_revision: 'b'.repeat(64) },
      { request_id: '22222222-2222-4222-8222-222222222222' },
      { reply: null },
      { state: 'running' },
      { finished_at: '2026-12-07T00:00:00Z' },
      { error_code: 'CONTRADICTORY_ERROR' },
      { finished_at: null },
      { state: 'failed', reply: null, finished_at: null, error_code: 'FAILED' },
      { state: 'unknown', reply: null, error_code: null },
    ])
      expect(() => parseTest({ ...result, ...change }, ticket)).toThrow();
  });
  it('sends only to the fixed loopback origin without browser credentials or referrer', async () => {
    const fetcher = vi.fn(async () => response(status));
    vi.stubGlobal('fetch', fetcher);
    await readStatus(session, new AbortController().signal);
    expect(fetcher).toHaveBeenCalledWith(
      CONNECTOR_ORIGIN + '/v1/status',
      expect.objectContaining({
        credentials: 'omit',
        redirect: 'error',
        referrerPolicy: 'no-referrer',
        cache: 'no-store',
        headers: { Authorization: 'Bearer ' + session.token },
      }),
    );
  });
  it('rejects oversized responses and masks arbitrary server errors', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => response({ ...health, padding: 'x'.repeat(17000) })),
    );
    await expect(detectConnector(new AbortController().signal)).rejects.toThrow(
      'AI_CONNECTOR_ERROR',
    );
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => response({ message: 'private-secret' }, 500)),
    );
    await expect(detectConnector(new AbortController().signal)).rejects.not.toThrow(
      'private-secret',
    );
  });
});

it('does not probe or call a model on mount, including saved credentials', () => {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ session, ticket: null }));
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  expect(fetcher).not.toHaveBeenCalled();
  expect(screen.getByText('已保存本机授权 · 点击检测后恢复连接')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '发送测试消息' })).toBeDisabled();
});

it('detects and pairs explicitly without invoking a model, and keeps secrets out of the page', async () => {
  const fetcher = vi.fn(async (url: string) => {
    if (url.endsWith('/health')) return response(health);
    if (url.endsWith('/v1/pair')) return response({ contract: 'laicai-ai-session/v1', ...session });
    return response(status);
  });
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText('已找到连接器 · 等待本机配对');
  fireEvent.change(screen.getByLabelText('本机配对码'), {
    target: { value: 'pair-code-'.repeat(4) },
  });
  fireEvent.click(screen.getByRole('button', { name: '连接 Codex' }));
  await screen.findByText('TEST-model');
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
    CONNECTOR_ORIGIN + '/health',
    CONNECTOR_ORIGIN + '/v1/pair',
    CONNECTOR_ORIGIN + '/v1/status',
  ]);
  expect(document.body.textContent).not.toContain(session.token);
  expect(screen.queryByLabelText('本机配对码')).not.toBeInTheDocument();
});

it('retains an unknown original POST across remount and uses GET to reconcile without a second call', async () => {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ session, ticket: null }));
  let original: { request_id: string; config_revision: string };
  const fetcher = vi.fn(async (url: string, options: RequestInit) => {
    if (url.endsWith('/health')) return response(health);
    if (url.endsWith('/v1/status')) return response(status);
    if (options.method === 'POST') {
      original = JSON.parse(options.body as string);
      throw new TypeError('connection lost');
    }
    return response({
      contract: 'laicai-ai-test/v1',
      ...original,
      state: 'completed',
      started_at: '2026-12-08T00:00:00Z',
      finished_at: '2026-12-08T00:00:01Z',
      reply: '连接成功',
      error_code: null,
    });
  });
  vi.stubGlobal('fetch', fetcher);
  const mounted = render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText('TEST-model');
  fireEvent.click(screen.getByRole('button', { name: '发送测试消息' }));
  await screen.findByRole('alert');
  expect(screen.getByRole('button', { name: '发送测试消息' })).toBeDisabled();
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!).ticket).toEqual({
    ...original!,
    runtime: 'codex',
    protocol: 'v1',
    test_kind: 'model',
  });
  mounted.unmount();
  render(<AiConnectionPanel />);
  expect(fetcher.mock.calls.filter(([, options]) => options.method === 'POST')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '核对上次测试' }));
  await screen.findByText('测试成功：连接成功');
  expect(fetcher.mock.calls.filter(([, options]) => options.method === 'POST')).toHaveLength(1);
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!).ticket).toBeNull();
});

it('ignores a late connection response after the user stops waiting', async () => {
  let finish: (response: Response) => void = () => {};
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  fireEvent.click(screen.getByRole('button', { name: '停止本页等待' }));
  await act(async () => {
    finish(response(health));
  });
  expect(screen.getByText('尚未连接本机')).toBeInTheDocument();
});

it('preserves an unknown ticket when the connector restarts until an explicit local reset', async () => {
  const saved = { session, ticket: { request_id: instance, config_revision: revision } };
  localStorage.setItem(SESSION_KEY, JSON.stringify(saved));
  const fetcher = vi.fn(async () =>
    response({ ...health, instance_id: '22222222-2222-4222-8222-222222222222' }),
  );
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText(/连接器已重启，上次测试结果仍未确认/);
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!)).toEqual(saved);
  expect(screen.getByRole('button', { name: '核对上次测试' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '发送测试消息' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '清除旧授权并重新配对' }));
  expect(localStorage.getItem(SESSION_KEY)).toBeNull();
  expect(screen.getByLabelText('本机配对码')).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it('clears a new ticket after an explicit pre-start busy rejection without resubmitting', async () => {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ session, ticket: null }));
  const fetcher = vi.fn(async (url: string) => {
    if (url.endsWith('/health')) return response(health);
    if (url.endsWith('/status')) return response(status);
    return response({ contract: 'laicai-ai-error/v1', code: 'TEST_BUSY' }, 409);
  });
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText('TEST-model');
  fireEvent.click(screen.getByRole('button', { name: '发送测试消息' }));
  await screen.findByText(/本次请求在启动测试前被拒绝/);
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!).ticket).toBeNull();
  expect(fetcher.mock.calls.filter(([url]) => url.endsWith('/v1/tests'))).toHaveLength(1);
});

it('retains the started ticket when a later result poll is rate limited', async () => {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ session, ticket: null }));
  const fetcher = vi.fn(async (url: string, options: RequestInit) => {
    if (url.endsWith('/health')) return response(health);
    if (url.endsWith('/status')) return response(status);
    if (options.method === 'POST')
      return response(
        {
          contract: 'laicai-ai-test/v1',
          ...JSON.parse(options.body as string),
          state: 'running',
          started_at: '2026-12-08T00:00:00Z',
          finished_at: null,
          reply: null,
          error_code: null,
        },
        202,
      );
    return response({ contract: 'laicai-ai-error/v1', code: 'RATE_LIMITED' }, 429);
  });
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText('TEST-model');
  vi.useFakeTimers();
  try {
    await act(async () => fireEvent.click(screen.getByRole('button', { name: '发送测试消息' })));
    await act(async () => vi.advanceTimersByTimeAsync(1001));
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(SESSION_KEY)!).ticket).not.toBeNull();
    expect(screen.queryByText(/本次请求在启动测试前被拒绝/)).not.toBeInTheDocument();
    expect(fetcher.mock.calls.filter(([, options]) => options.method === 'POST')).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
});

it('offers an explicit local reset after revoked authorization without losing the unknown ticket first', async () => {
  const saved = { session, ticket: { request_id: instance, config_revision: revision } };
  localStorage.setItem(SESSION_KEY, JSON.stringify(saved));
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => response({ contract: 'laicai-ai-error/v1', code: 'PAIRING_REQUIRED' }, 401)),
  );
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '核对上次测试' }));
  await screen.findByRole('alert');
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!)).toEqual(saved);
  fireEvent.click(screen.getByRole('button', { name: '清除旧授权并重新配对' }));
  expect(localStorage.getItem(SESSION_KEY)).toBeNull();
  expect(screen.getByText(/上次测试结果仍未确认，此操作不会取消远端调用/)).toBeInTheDocument();
});
