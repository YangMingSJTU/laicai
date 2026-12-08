import { validRuntime, type RuntimeId } from './provider-preference';

export const CONNECTOR_ORIGIN = 'http://127.0.0.1:11436';
export const SESSION_KEY = 'laicai.ai-connection.v1';
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const HASH = /^[a-f0-9]{64}$/;
export type Session = { instance_id: string; token: string };
export type TestKind = 'model' | 'connection';
export type ConnectorProtocol = 'v1' | 'v2';
export type RuntimeStatus = {
  contract: 'laicai-ai-status/v1' | 'laicai-ai-status/v2';
  instance_id: string;
  runtime: RuntimeId;
  test_kind?: TestKind;
  detected: boolean;
  version: string | null;
  provider: string | null;
  model: string | null;
  config_revision: string | null;
  test_allowed: boolean;
  reason_code: string | null;
};
type TicketIdentity = { request_id: string; config_revision: string };
export type TestTicket = TicketIdentity &
  (
    | { runtime?: never; protocol?: never; test_kind?: never }
    | { runtime: RuntimeId; protocol: ConnectorProtocol; test_kind: TestKind }
  );
export type TestResult = TestTicket & {
  contract: 'laicai-ai-test/v1' | 'laicai-ai-test/v2';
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
    (closed(value, 'request_id config_revision') ||
      (closed(value, 'request_id config_revision runtime protocol test_kind') &&
        validRuntime(value.runtime) &&
        ['v1', 'v2'].includes(value.protocol as string) &&
        (value.protocol !== 'v1' || value.runtime === 'codex') &&
        value.test_kind === (value.runtime === 'codex' ? 'model' : 'connection'))) &&
    typeof value.request_id === 'string' &&
    UUID.test(value.request_id) &&
    typeof value.config_revision === 'string' &&
    HASH.test(value.config_revision)
  );
}
export const ticketRuntime = (ticket: TestTicket): RuntimeId => ticket.runtime ?? 'codex';
export const ticketKind = (ticket: TestTicket): TestKind => ticket.test_kind ?? 'model';
export const ticketProtocol = (ticket: TestTicket): ConnectorProtocol => ticket.protocol ?? 'v1';
export function parseStatus(
  value: unknown,
  session: Session,
  runtime: RuntimeId = 'codex',
  protocol: ConnectorProtocol = 'v1',
): RuntimeStatus {
  requireValue(
    closed(
      value,
      'contract instance_id runtime detected version provider model config_revision test_allowed reason_code' +
        (protocol === 'v2' ? ' test_kind' : ''),
    ),
  );
  requireValue(
    value.contract === `laicai-ai-status/${protocol}` &&
      value.instance_id === session.instance_id &&
      value.runtime === runtime &&
      (protocol !== 'v1' || runtime === 'codex') &&
      (protocol !== 'v2' || value.test_kind === (runtime === 'codex' ? 'model' : 'connection')) &&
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
  requireValue(validTicket(ticket));
  const protocol = ticketProtocol(ticket);
  requireValue(
    closed(
      value,
      'contract request_id config_revision state started_at finished_at reply error_code' +
        (protocol === 'v2' ? ' runtime test_kind' : ''),
    ),
  );
  requireValue(
    value.contract === `laicai-ai-test/${protocol}` &&
      (protocol !== 'v2' ||
        (value.runtime === ticketRuntime(ticket) && value.test_kind === ticketKind(ticket))) &&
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
  return { ...value, ...ticket } as TestResult;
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
export async function inspectConnector(signal: AbortSignal) {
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
  requireValue(value.version === '0.1.0' || value.version === '0.2.0');
  return {
    instance_id: value.instance_id,
    protocol: value.version === '0.1.0' ? ('v1' as const) : ('v2' as const),
  };
}
export async function detectConnector(signal: AbortSignal) {
  return (await inspectConnector(signal)).instance_id;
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
export async function readStatus(
  session: Session,
  signal: AbortSignal,
  runtime: RuntimeId = 'codex',
  protocol: ConnectorProtocol = 'v1',
) {
  requireValue(validSession(session) && validRuntime(runtime));
  if (protocol === 'v1' && runtime !== 'codex')
    throw new ConnectorError('CONNECTOR_UPGRADE_REQUIRED');
  const path = protocol === 'v1' ? '/v1/status' : `/v1/runtimes/${runtime}/status`;
  return parseStatus(await request(path, { session, signal }), session, runtime, protocol);
}
const testsPath = (ticket: TestTicket) =>
  ticketProtocol(ticket) === 'v1' ? '/v1/tests' : `/v1/runtimes/${ticketRuntime(ticket)}/tests`;
export async function testConnection(session: Session, ticket: TestTicket, signal: AbortSignal) {
  requireValue(validSession(session) && validTicket(ticket));
  return parseTest(
    await request(testsPath(ticket), {
      method: 'POST',
      body: { request_id: ticket.request_id, config_revision: ticket.config_revision },
      session,
      signal,
    }),
    ticket,
  );
}
export async function readTest(session: Session, ticket: TestTicket, signal: AbortSignal) {
  requireValue(validSession(session) && validTicket(ticket));
  return parseTest(
    await request(testsPath(ticket) + '/' + ticket.request_id, { session, signal }),
    ticket,
  );
}
export async function cancelTest(session: Session, ticket: TestTicket, signal: AbortSignal) {
  requireValue(validSession(session) && validTicket(ticket));
  return parseTest(
    await request(testsPath(ticket) + '/' + ticket.request_id + '/cancel', {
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
    CONFIG_CHANGED: '所选工具的配置已变化，请重新检测后再测试。',
    CONFIGURATION_CHANGED: '所选工具的配置已变化，请重新检测后再测试。',
    CANCELLED_WAIT: '已停止本页等待；模型调用是否结束仍需核对。',
    INVALID_RESPONSE: '本机服务返回内容无法核对，请确认连接器版本。',
    CODEX_NOT_FOUND: '未检测到本机 Codex，请先安装后重新检测。',
    QODER_NOT_FOUND: '未检测到本机 Qoder CLI，请先安装并在原工具登录，再重新检测。',
    QODER_NATIVE_REQUIRED:
      '当前 Qoder 安装未提供可直接调用的原生程序，请按连接器说明配置官方 CLI。',
    QODER_VERSION_UNSUPPORTED:
      '当前 Qoder CLI 版本尚未通过本连接器核验，请查看安装说明中的支持版本。',
    QODER_CAPABILITY_UNSUPPORTED:
      '当前 Qoder 原生接口不满足受控连接条件，请检查 CLI 与连接器版本。',
    QODER_CONFIG_UNSUPPORTED:
      '当前 Qoder 配置暂不支持受控连接，请查看连接器诊断；原工具配置未修改。',
    QODER_CONFIG_CHANGED: 'Qoder 配置已变化，请重新检测后再验证。',
    QODER_DETECTION_FAILED: 'Qoder 检测未完成，请检查原工具是否能正常启动。',
    QODER_AUTH_REQUIRED: 'Qoder 尚未登录，请先在本机执行 qoder login，再重新验证。',
    QODER_CONNECTION_FAILED: 'Qoder 连接未通过，请检查原工具登录和连接状态。',
    QODER_PROTOCOL_REJECTED: 'Qoder 原生接口与受控连接条件不匹配，请检查支持版本。',
    ANTIGRAVITY_NOT_FOUND: '未检测到本机 Antigravity CLI，请先安装并在原工具登录，再重新检测。',
    ANTIGRAVITY_VERSION_UNSUPPORTED:
      '当前 Antigravity CLI 版本尚未通过本连接器核验，请查看安装说明中的支持版本。',
    ANTIGRAVITY_CONFIG_UNSUPPORTED:
      '当前 Antigravity 的扩展或启动设置不支持受控连接。请查看连接器诊断；原工具配置未修改。',
    ANTIGRAVITY_DETECTION_FAILED: 'Antigravity 检测未完成，请检查原工具是否能正常启动。',
    ANTIGRAVITY_CONNECTION_UNAVAILABLE: '当前 Antigravity 状态暂不能验证连接，请先重新检测。',
    ANTIGRAVITY_AUTH_REQUIRED:
      'Antigravity 尚未登录，请先在本机运行 agy 完成原工具登录，再重新验证。',
    ANTIGRAVITY_CONNECTION_FAILED: 'Antigravity 连接未通过，请检查原工具登录和连接状态。',
    ANTIGRAVITY_PROTOCOL_REJECTED:
      'Antigravity 原生接口与受控连接条件不匹配，请检查连接器与 CLI 的支持版本。',
    TEST_NOT_FOUND:
      '尚未找到原测试请求，不能确认它未执行。请继续核对，或撤销连接后重新配对；这不代表远端未处理或未计费。',
    TEST_TIMEOUT: '测试等待已超时，远端结果仍未确认。请核对原任务，不要重复提交。',
    TEST_OUTCOME_UNKNOWN: '原测试结果仍未确认，请核对原任务，不要重复提交。',
    LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED: '本机任务已停止，远端是否已处理仍未确认。',
    CONNECTOR_UPGRADE_REQUIRED:
      '当前本机连接器版本只支持 Codex。请更新连接器后再选择 Antigravity 或 Qoder。',
    NOT_FOUND: '当前连接器不支持所选运行时接口，请更新并重启本机连接器后重新配对。',
    CONFIG_UNSUPPORTED: '当前 Codex 配置暂不支持受控测试；原配置未被修改。',
    CODEX_CONFIG_UNSUPPORTED: '当前 Codex 配置暂不支持受控测试；原配置未被修改。',
  };
  return messages[label] ?? '本机操作未完成。请检查连接器状态或重新检测。';
}
