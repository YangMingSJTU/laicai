export const CONNECTOR_ORIGIN = 'http://127.0.0.1:11436';
export const SESSION_KEY = 'laicai.ai-connection.v1';
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const HASH = /^[a-f0-9]{64}$/;
export type Session = { instance_id: string; token: string };
export type RuntimeStatus = {
  contract: 'laicai-ai-status/v1';
  instance_id: string;
  runtime: 'codex';
  detected: boolean;
  version: string | null;
  provider: string | null;
  model: string | null;
  config_revision: string | null;
  test_allowed: boolean;
  reason_code: string | null;
};
export type TestTicket = { request_id: string; config_revision: string };
export type TestResult = TestTicket & {
  contract: 'laicai-ai-test/v1';
  state: 'running' | 'completed' | 'failed' | 'cancel_requested' | 'cancelled' | 'unknown';
  started_at: string;
  finished_at: string | null;
  reply: '连接成功' | null;
  error_code: string | null;
};
export class ConnectorError extends Error {
  constructor(public code: string) {
    super('AI_CONNECTOR_ERROR');
  }
}
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const closed = (value: unknown, keys: string): value is Record<string, unknown> =>
  object(value) &&
  Object.keys(value).length === keys.split(' ').length &&
  keys.split(' ').every((key) => Object.hasOwn(value, key));
const shortText = (value: unknown): value is string =>
  typeof value === 'string' &&
  value.length > 0 &&
  value.length <= 200 &&
  !Array.from(value).some(
    (character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127,
  );
const nullableText = (value: unknown) => value === null || shortText(value);
const code = (value: unknown) =>
  value === null || (typeof value === 'string' && /^[A-Z][A-Z0-9_]{0,95}$/.test(value));
const utc = (value: unknown) =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(value) &&
  Number.isFinite(Date.parse(value));
function requireValue(ok: unknown): asserts ok {
  if (!ok) throw new ConnectorError('INVALID_RESPONSE');
}
export function validSession(value: unknown): value is Session {
  return (
    closed(value, 'instance_id token') &&
    typeof value.instance_id === 'string' &&
    UUID.test(value.instance_id) &&
    typeof value.token === 'string' &&
    /^[A-Za-z0-9_-]{43}$/.test(value.token)
  );
}
export function validTicket(value: unknown): value is TestTicket {
  return (
    closed(value, 'request_id config_revision') &&
    typeof value.request_id === 'string' &&
    UUID.test(value.request_id) &&
    typeof value.config_revision === 'string' &&
    HASH.test(value.config_revision)
  );
}
export function parseStatus(value: unknown, session: Session): RuntimeStatus {
  requireValue(
    closed(
      value,
      'contract instance_id runtime detected version provider model config_revision test_allowed reason_code',
    ),
  );
  requireValue(
    value.contract === 'laicai-ai-status/v1' &&
      value.instance_id === session.instance_id &&
      value.runtime === 'codex' &&
      typeof value.detected === 'boolean' &&
      typeof value.test_allowed === 'boolean' &&
      [value.version, value.provider, value.model].every(nullableText) &&
      code(value.reason_code) &&
      (value.config_revision === null ||
        (typeof value.config_revision === 'string' && HASH.test(value.config_revision))),
  );
  requireValue(
    !value.test_allowed ||
      (value.detected && value.config_revision !== null && value.reason_code === null),
  );
  return value as RuntimeStatus;
}
export function parseTest(value: unknown, ticket: TestTicket): TestResult {
  requireValue(
    closed(
      value,
      'contract request_id config_revision state started_at finished_at reply error_code',
    ),
  );
  requireValue(
    value.contract === 'laicai-ai-test/v1' &&
      value.request_id === ticket.request_id &&
      value.config_revision === ticket.config_revision &&
      ['running', 'completed', 'failed', 'cancel_requested', 'cancelled', 'unknown'].includes(
        value.state as string,
      ) &&
      utc(value.started_at) &&
      (value.finished_at === null || utc(value.finished_at)) &&
      (value.reply === null || value.reply === '连接成功') &&
      code(value.error_code),
  );
  requireValue((value.state === 'completed') === (value.reply === '连接成功'));
  const running = ['running', 'cancel_requested'].includes(value.state as string);
  requireValue(running === (value.finished_at === null));
  requireValue(value.state !== 'completed' || value.error_code === null);
  requireValue(running || value.state === 'completed' || value.error_code !== null);
  requireValue(
    !['running', 'cancel_requested'].includes(value.state as string) || value.finished_at === null,
  );
  requireValue(
    value.finished_at === null ||
      Date.parse(value.finished_at as string) >= Date.parse(value.started_at as string),
  );
  return value as TestResult;
}
async function request(
  path: string,
  options: { session?: Session; method?: string; body?: unknown; signal: AbortSignal },
) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  options.signal.addEventListener('abort', abort, { once: true });
  if (options.signal.aborted) controller.abort();
  let timedOut = false;
  const timeout = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, 10_000);
  try {
    const response = await fetch(CONNECTOR_ORIGIN + path, {
      method: options.method ?? 'GET',
      headers: {
        ...(options.session ? { Authorization: 'Bearer ' + options.session.token } : {}),
        ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: controller.signal,
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      referrerPolicy: 'no-referrer',
    });
    if (
      !response.headers.get('content-type')?.toLowerCase().startsWith('application/json') ||
      !response.body
    )
      throw new ConnectorError('INVALID_RESPONSE');
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      while (true) {
        const chunk = await reader.read();
        if (chunk.done) break;
        size += chunk.value.length;
        requireValue(size <= 16 * 1024);
        chunks.push(chunk.value);
      }
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.length;
    }
    let value: unknown;
    try {
      value = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
    } catch {
      throw new ConnectorError('INVALID_RESPONSE');
    }
    if (!response.ok) {
      if (
        response.status === 401 &&
        closed(value, 'contract code') &&
        value.contract === 'laicai-ai-error/v1' &&
        value.code === 'PAIRING_CODE_INVALID'
      )
        throw new ConnectorError('PAIRING_CODE_INVALID');
      if (response.status === 401) throw new ConnectorError('SESSION_EXPIRED');
      if (
        closed(value, 'contract code') &&
        value.contract === 'laicai-ai-error/v1' &&
        code(value.code) &&
        value.code
      )
        throw new ConnectorError(value.code as string);
      throw new ConnectorError('REQUEST_REJECTED');
    }
    return value;
  } catch (error) {
    if (error instanceof ConnectorError) throw error;
    if (options.signal.aborted) throw new ConnectorError('CANCELLED_WAIT');
    throw new ConnectorError(timedOut ? 'TIMEOUT' : 'NETWORK');
  } finally {
    clearTimeout(timeout);
    options.signal.removeEventListener('abort', abort);
  }
}
export async function detectConnector(signal: AbortSignal) {
  const value = await request('/health', { signal });
  requireValue(closed(value, 'contract version status instance_id pairing_required'));
  requireValue(
    value.contract === 'laicai-ai-connector/v1' &&
      shortText(value.version) &&
      value.status === 'ready' &&
      typeof value.instance_id === 'string' &&
      UUID.test(value.instance_id) &&
      value.pairing_required === true,
  );
  return value.instance_id;
}
export async function pairConnector(pairCode: string, signal: AbortSignal): Promise<Session> {
  if (!/^[A-Za-z0-9_-]{16,128}$/.test(pairCode.trim()))
    throw new ConnectorError('PAIR_CODE_INVALID');
  const value = await request('/v1/pair', {
    method: 'POST',
    body: { code: pairCode.trim() },
    signal,
  });
  requireValue(
    closed(value, 'contract instance_id token') && value.contract === 'laicai-ai-session/v1',
  );
  const session = { instance_id: value.instance_id, token: value.token };
  requireValue(validSession(session));
  return session;
}
export async function readStatus(session: Session, signal: AbortSignal) {
  requireValue(validSession(session));
  return parseStatus(await request('/v1/status', { session, signal }), session);
}
export async function testConnection(session: Session, ticket: TestTicket, signal: AbortSignal) {
  requireValue(validSession(session) && validTicket(ticket));
  return parseTest(
    await request('/v1/tests', { method: 'POST', body: ticket, session, signal }),
    ticket,
  );
}
export async function readTest(session: Session, ticket: TestTicket, signal: AbortSignal) {
  requireValue(validSession(session) && validTicket(ticket));
  return parseTest(await request('/v1/tests/' + ticket.request_id, { session, signal }), ticket);
}
export async function cancelTest(session: Session, ticket: TestTicket, signal: AbortSignal) {
  requireValue(validSession(session) && validTicket(ticket));
  return parseTest(
    await request('/v1/tests/' + ticket.request_id + '/cancel', {
      method: 'POST',
      body: {},
      session,
      signal,
    }),
    ticket,
  );
}
export async function disconnect(session: Session, signal: AbortSignal) {
  requireValue(validSession(session));
  const value = await request('/v1/session', { method: 'DELETE', session, signal });
  requireValue(
    closed(value, 'contract closed') &&
      value.contract === 'laicai-ai-session-closed/v1' &&
      value.closed === true,
  );
}
export function connectorMessage(error: unknown): string {
  const label = error instanceof ConnectorError ? error.code : '';
  const messages: Record<string, string> = {
    NETWORK: '无法连接本机服务。请先启动连接器，并检查浏览器是否允许本地网络访问。',
    TIMEOUT: '本机请求超时。测试调用的结果尚未确认，请核对原任务，不要重复提交。',
    SESSION_EXPIRED: '本机授权已失效，连接器重启后需要重新配对。',
    PAIR_CODE_INVALID: '请填写连接器窗口中显示的完整配对码。',
    PAIRING_INVALID: '配对码无效或已使用，请查看本机连接器窗口。',
    PAIRING_CODE_INVALID: '配对码无效、已使用或已过期，请在连接器窗口输入 new-code 获取新码。',
    CONFIG_CHANGED: 'Codex 配置已变化，请重新检测后再测试。',
    CONFIGURATION_CHANGED: 'Codex 配置已变化，请重新检测后再测试。',
    CANCELLED_WAIT: '已停止本页等待；模型调用是否结束仍需核对。',
    INVALID_RESPONSE: '本机服务返回内容无法核对，请确认连接器版本。',
    CODEX_NOT_FOUND: '未检测到本机 Codex，请先安装后重新检测。',
    CONFIG_UNSUPPORTED: '当前 Codex 配置暂不支持受控测试；原配置未被修改。',
    CODEX_CONFIG_UNSUPPORTED: '当前 Codex 配置暂不支持受控测试；原配置未被修改。',
  };
  return messages[label] ?? '本机操作未完成。请检查连接器状态或重新检测。';
}
