import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AiConnectionPanel } from './AiConnectionPanel';
import {
  CONNECTOR_ORIGIN,
  SESSION_KEY,
  parseStatus,
  parseTest,
  readStatus,
  readTest,
  testConnection,
  validTicket,
  type TestTicket,
} from './client';
import {
  RUNTIME_PREFERENCE_KEY,
  readRuntimePreference,
  runtimeSnapshot,
  setRuntimePreference,
  subscribeRuntimePreference,
  type RuntimeId,
} from './provider-preference';

const instance = '11111111-1111-4111-8111-111111111111';
const session = { instance_id: instance, token: 't'.repeat(43) };
const revision = 'a'.repeat(64);
const health = {
  contract: 'laicai-ai-connector/v1',
  version: '0.2.0',
  status: 'ready',
  instance_id: instance,
  pairing_required: true,
};
const kind = (runtime: RuntimeId) =>
  runtime === 'codex' ? ('model' as const) : ('connection' as const);
const status = (runtime: RuntimeId) => ({
  contract: 'laicai-ai-status/v2',
  instance_id: instance,
  runtime,
  test_kind: kind(runtime),
  detected: true,
  version: '1.2.3',
  provider: 'TEST-provider',
  model: 'TEST-' + runtime,
  config_revision: revision,
  test_allowed: true,
  reason_code: null,
});
const ticket = (runtime: RuntimeId): TestTicket => ({
  request_id: instance,
  config_revision: revision,
  runtime,
  protocol: 'v2',
  test_kind: kind(runtime),
});
const result = (
  runtime: RuntimeId,
  state = 'completed',
  identity = { request_id: instance, config_revision: revision },
) => ({
  contract: 'laicai-ai-test/v2',
  ...identity,
  runtime,
  test_kind: kind(runtime),
  state,
  started_at: '2026-12-08T00:00:00Z',
  finished_at: '2026-12-08T00:00:01Z',
  reply: state === 'completed' ? '连接成功' : null,
  error_code: state === 'completed' ? null : 'TEST_OUTCOME_UNKNOWN',
});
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
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.removeItem(SESSION_KEY);
  localStorage.removeItem(RUNTIME_PREFERENCE_KEY);
});
function save(runtime: RuntimeId, pending: TestTicket | null = null) {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ session, ticket: pending }));
  localStorage.setItem(RUNTIME_PREFERENCE_KEY, runtime);
}

it('binds modern statuses and results to the selected runtime and test kind', () => {
  expect(parseStatus(status('qoder'), session, 'qoder', 'v2').runtime).toBe('qoder');
  expect(() => parseStatus(status('codex'), session, 'qoder', 'v2')).toThrow();
  expect(() =>
    parseStatus({ ...status('antigravity'), test_kind: 'model' }, session, 'antigravity', 'v2'),
  ).toThrow();
  expect(() =>
    parseStatus({ ...status('qoder'), contract: 'laicai-ai-status/v1' }, session, 'qoder', 'v2'),
  ).toThrow();
  expect(parseTest(result('antigravity'), ticket('antigravity')).test_kind).toBe('connection');
  expect(() => parseTest(result('codex'), ticket('qoder'))).toThrow();
  expect(() =>
    parseTest({ ...result('antigravity'), test_kind: 'model' }, ticket('antigravity')),
  ).toThrow();
  expect(validTicket(ticket('qoder'))).toBe(true);
  expect(validTicket({ ...ticket('qoder'), protocol: 'v1' })).toBe(false);
  expect(validTicket({ ...ticket('antigravity'), test_kind: 'model' })).toBe(false);
  expect(validTicket({ ...ticket('qoder'), command: 'anything' })).toBe(false);
});

it('uses exact runtime endpoints and sends only the original two-field test identity', async () => {
  const fetcher = vi.fn(async (url: string) =>
    response(url.endsWith('/status') ? status('qoder') : result('qoder')),
  );
  vi.stubGlobal('fetch', fetcher);
  await readStatus(session, new AbortController().signal, 'qoder', 'v2');
  await testConnection(session, ticket('qoder'), new AbortController().signal);
  await readTest(session, ticket('qoder'), new AbortController().signal);
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
    CONNECTOR_ORIGIN + '/v1/runtimes/qoder/status',
    CONNECTOR_ORIGIN + '/v1/runtimes/qoder/tests',
    CONNECTOR_ORIGIN + '/v1/runtimes/qoder/tests/' + instance,
  ]);
  const post = (fetcher.mock.calls[1] as unknown as [string, RequestInit])[1];
  expect(JSON.parse(post.body as string)).toEqual({
    request_id: instance,
    config_revision: revision,
  });
  expect(post.credentials).toBe('omit');
});

it('changes only a passive local preference until the user explicitly checks the selected tool', async () => {
  save('codex');
  const fetcher = vi.fn(async (url: string) =>
    response(url.endsWith('/health') ? health : status('qoder')),
  );
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.change(screen.getByRole('combobox', { name: '本机 AI 工具' }), {
    target: { value: 'qoder' },
  });
  expect(fetcher).not.toHaveBeenCalled();
  expect(runtimeSnapshot()).toBe('qoder');
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!)).toEqual({ session, ticket: null });
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText('TEST-qoder');
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
    CONNECTOR_ORIGIN + '/health',
    CONNECTOR_ORIGIN + '/v1/runtimes/qoder/status',
  ]);
  fireEvent.change(screen.getByRole('combobox', { name: '本机 AI 工具' }), {
    target: { value: 'antigravity' },
  });
  expect(screen.queryByText('TEST-qoder')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '验证连接' })).toBeDisabled();
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it('ignores a late old runtime inspection after changing the selection', async () => {
  save('codex');
  let finish!: (response: Response) => void;
  const fetcher = vi.fn((url: string) =>
    url.endsWith('/health')
      ? Promise.resolve(response(health))
      : new Promise<Response>((resolve) => {
          finish = resolve;
        }),
  );
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await act(async () => {});
  fireEvent.change(screen.getByRole('combobox', { name: '本机 AI 工具' }), {
    target: { value: 'qoder' },
  });
  await act(async () => finish(response(status('codex'))));
  expect(screen.queryByText('TEST-codex')).not.toBeInTheDocument();
  expect(screen.getByRole('combobox')).toHaveValue('qoder');
  expect(screen.getByRole('button', { name: '验证连接' })).toBeDisabled();
});

it('retains a legacy pending Codex ticket despite a different preference and reconciles only the old GET', async () => {
  const pending = { request_id: instance, config_revision: revision };
  save('qoder', pending);
  const fetcher = vi.fn(async () =>
    response({
      contract: 'laicai-ai-test/v1',
      ...pending,
      state: 'completed',
      started_at: '2026-12-08T00:00:00Z',
      finished_at: '2026-12-08T00:00:01Z',
      reply: '连接成功',
      error_code: null,
    }),
  );
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  expect(screen.getByRole('combobox')).toHaveValue('codex');
  expect(screen.getByRole('combobox')).toBeDisabled();
  expect(fetcher).not.toHaveBeenCalled();
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!)).toEqual({ session, ticket: pending });
  fireEvent.click(screen.getByRole('button', { name: '核对上次测试' }));
  await act(async () => {});
  expect(fetcher).toHaveBeenCalledWith(
    CONNECTOR_ORIGIN + '/v1/tests/' + instance,
    expect.objectContaining({ method: 'GET' }),
  );
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('combobox')).toHaveValue('qoder');
});

it('pins an unresolved modern task across imported preferences and keeps its runtime on GET', async () => {
  const pending = ticket('antigravity');
  save('antigravity', pending);
  const fetcher = vi.fn(async () => response(result('antigravity', 'unknown')));
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  await act(async () => setRuntimePreference('qoder'));
  expect(screen.getByRole('combobox')).toHaveValue('antigravity');
  expect(screen.getByRole('combobox')).toBeDisabled();
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '核对上次测试' }));
  await screen.findByText('测试结果未确认');
  expect(fetcher).toHaveBeenCalledWith(
    CONNECTOR_ORIGIN + '/v1/runtimes/antigravity/tests/' + instance,
    expect.objectContaining({ method: 'GET' }),
  );
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!).ticket).toEqual(pending);
  expect(screen.getByRole('combobox')).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '清除旧授权并重新配对' }));
  expect(screen.getByRole('combobox')).toHaveValue('qoder');
  expect(localStorage.getItem(SESSION_KEY)).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it('labels Antigravity connection-only validation without claiming a model response', async () => {
  save('antigravity');
  const fetcher = vi.fn(async (url: string, options: RequestInit) => {
    if (url.endsWith('/health')) return response(health);
    if (url.endsWith('/status')) return response(status('antigravity'));
    return response(result('antigravity', 'completed', JSON.parse(options.body as string)));
  });
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText('TEST-antigravity');
  expect(screen.queryByRole('button', { name: '发送测试消息' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '验证连接' }));
  await screen.findByText('本机运行时连接已验证，尚未验证模型响应');
  expect(screen.queryByText('测试成功：连接成功')).not.toBeInTheDocument();
  const post = fetcher.mock.calls.find(([, options]) => options.method === 'POST')!;
  expect(Object.keys(JSON.parse(post[1].body as string))).toEqual([
    'request_id',
    'config_revision',
  ]);
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!).ticket).toBeNull();
});

it('explains an old connector limitation without trying a provider endpoint or a model', async () => {
  save('qoder');
  const fetcher = vi.fn(async () => response({ ...health, version: '0.1.0' }));
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '检测本机连接器' }));
  await screen.findByText(/当前本机连接器版本只支持 Codex/);
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: '验证连接' })).toBeDisabled();
});

it('keeps a preference save failure separate from session and does not notify success', () => {
  save('codex');
  const listener = vi.fn(),
    unsubscribe = subscribeRuntimePreference(listener);
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('TEST full');
  });
  expect(() => setRuntimePreference('qoder')).toThrow('AI_RUNTIME_PREFERENCE_SAVE_UNCONFIRMED');
  expect(runtimeSnapshot()).toBe('codex');
  expect(listener).not.toHaveBeenCalled();
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!)).toEqual({ session, ticket: null });
  unsubscribe();
});

it('does not export a false Codex default when the saved runtime is invalid or storage cannot be read', () => {
  expect(readRuntimePreference()).toBe('codex');
  localStorage.setItem(RUNTIME_PREFERENCE_KEY, 'unrecognized');
  expect(() => readRuntimePreference()).toThrow('AI_RUNTIME_PREFERENCE_INVALID');
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new Error('TEST denied');
  });
  expect(() => readRuntimePreference()).toThrow('AI_RUNTIME_PREFERENCE_READ_UNCONFIRMED');
  expect(runtimeSnapshot()).toBe('codex');
});

it('retains an unresolved original runtime when revocation fails and clears only after confirmed revocation', async () => {
  const pending = ticket('qoder');
  save('qoder', pending);
  let accepted = false;
  const fetcher = vi.fn(async () => {
    if (!accepted) throw new TypeError('TEST network');
    return response({ contract: 'laicai-ai-session-closed/v1', closed: true });
  });
  vi.stubGlobal('fetch', fetcher);
  render(<AiConnectionPanel />);
  fireEvent.click(screen.getByRole('button', { name: '撤销授权并请求停止' }));
  await screen.findByRole('alert');
  expect(JSON.parse(localStorage.getItem(SESSION_KEY)!).ticket).toEqual(pending);
  expect(screen.getByRole('combobox')).toHaveValue('qoder');
  expect(screen.getByRole('combobox')).toBeDisabled();
  accepted = true;
  fireEvent.click(screen.getByRole('button', { name: '撤销授权并请求停止' }));
  await screen.findByText(/已撤销本机授权并请求停止原任务/);
  expect(localStorage.getItem(SESSION_KEY)).toBeNull();
  expect(screen.getByRole('combobox')).not.toBeDisabled();
  expect(fetcher.mock.calls).toHaveLength(2);
  for (const call of fetcher.mock.calls as unknown as [string, RequestInit][]) {
    expect(call[0]).toBe(CONNECTOR_ORIGIN + '/v1/session');
    expect(call[1].method).toBe('DELETE');
  }
});
