import { createServer } from 'node:http';
import { randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';
import { VERSION, RuntimeError } from './runtime.mjs';

export const PORT = 11436;
export const PAGES_ORIGIN = 'https://yangmingsjtu.github.io';
export const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const HASH = /^[a-f0-9]{64}$/;
const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const TEST_KINDS = { codex: 'model', antigravity: 'connection', qoder: 'connection' };
const object = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const exact = (value, keys) => object(value) && Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
class HttpError extends Error { constructor(status, code) { super(code); this.status = status; this.code = code; } }
const demand = (value, status, code) => { if (!value) throw new HttpError(status, code); };
const same = (a, b) => typeof a === 'string' && typeof b === 'string' && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));
function originValue(value) {
  const parsed = new URL(value);
  demand(parsed.origin === value && (value === PAGES_ORIGIN || (parsed.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(parsed.hostname))), 400, 'ORIGIN_NOT_ALLOWED');
  return value;
}

async function body(req) {
  demand(req.headers['content-type'] === 'application/json', 415, 'JSON_REQUIRED');
  demand(req.headers['content-encoding'] === undefined, 415, 'JSON_REQUIRED');
  demand(req.headers['transfer-encoding'] === undefined, 400, 'REQUEST_INVALID');
  const length = req.headers['content-length'];
  demand(typeof length === 'string' && /^(?:0|[1-9][0-9]{0,4})$/.test(length) && Number(length) <= 4096, 413, 'REQUEST_TOO_LARGE');
  let size = 0; const chunks = [];
  for await (const chunk of req) {
    size += chunk.length; demand(size <= 4096, 413, 'REQUEST_TOO_LARGE'); chunks.push(chunk);
  }
  demand(size === Number(length), 400, 'REQUEST_INVALID');
  try { return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks))); }
  catch { throw new HttpError(400, 'REQUEST_INVALID'); }
}

/** A session-lifetime, origin-bound capability server. It has no market or arbitrary-prompt endpoint. */
export function createConnector({ runtime, runtimes, allowedOrigins = [PAGES_ORIGIN], port = PORT,
  clock = () => Date.now(), pairingLifetime = 10 * 60_000 } = {}) {
  const registry = { ...(runtime ? { codex: runtime } : {}), ...runtimes };
  demand(Object.keys(registry).length > 0 && Object.entries(registry).every(([id, adapter]) =>
    ['codex', 'antigravity', 'qoder'].includes(id) && adapter && typeof adapter.inspect === 'function' && typeof adapter.start === 'function'), 500, 'RUNTIME_INVALID');
  const origins = new Set(allowedOrigins.map(originValue));
  const instanceId = randomUUID();
  const sessions = new Map(), tasks = new Map();
  let pairingCode, pairingUntil, failedPairings = 0, pairWindow = clock(), stopping = false, reserved = false;
  let activeTask = null;
  function newPairingCode() {
    pairingCode = randomBytes(24).toString('base64url'); pairingUntil = clock() + pairingLifetime;
    failedPairings = 0; pairWindow = clock(); return pairingCode;
  }
  newPairingCode();
  function publicTask(task, modern = false) {
    return { contract: modern ? 'laicai-ai-test/v2' : 'laicai-ai-test/v1',
      ...(modern ? { runtime: task.runtime, test_kind: task.kind } : {}), request_id: task.id, state: task.state,
      config_revision: task.revision, started_at: task.startedAt, finished_at: task.finishedAt,
      reply: task.reply, error_code: task.error };
  }
  function respond(res, status, value, origin) {
    const headers = { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
      'Content-Type': 'application/json; charset=utf-8', 'Vary': 'Origin',
      'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'" };
    if (origin && origins.has(origin)) headers['Access-Control-Allow-Origin'] = origin;
    const bytes = Buffer.from(JSON.stringify(value));
    res.writeHead(status, { ...headers, 'Content-Length': bytes.length }); res.end(bytes);
  }
  function session(req, origin) {
    const auth = req.headers.authorization;
    demand(typeof auth === 'string' && auth.startsWith('Bearer ') && TOKEN.test(auth.slice(7)), 401, 'PAIRING_REQUIRED');
    const key = auth.slice(7), entry = sessions.get(key);
    demand(entry && entry.origin === origin, 401, 'PAIRING_REQUIRED');
    const now = clock();
    if (now - entry.window >= 60_000) { entry.window = now; entry.count = 0; }
    demand(++entry.count <= 180, 429, 'RATE_LIMITED');
    return { key, entry };
  }
  async function cancel(task) {
    if (!['running', 'cancel_requested'].includes(task.state)) return;
    task.state = 'cancel_requested';
    task.error = 'CANCELLATION_PENDING';
    task.cancelRequested = true;
    task.handle?.cancel();
  }
  async function launch(task, plan, adapter) {
    try {
      const handle = await adapter.start(plan);
      task.handle = handle;
      if (task.cancelRequested) handle.cancel();
      const result = await handle.result;
      demand(exact(result, ['state', 'reply', 'error_code']) && ['completed', 'failed', 'cancelled', 'unknown'].includes(result.state), 500, 'RUNTIME_RESULT_INVALID');
      demand(result.state === 'completed' ? result.reply === '连接成功' && result.error_code === null : result.reply === null && typeof result.error_code === 'string' && /^[A-Z_]{1,80}$/.test(result.error_code), 500, 'RUNTIME_RESULT_INVALID');
      task.state = result.state; task.reply = result.reply; task.error = result.error_code;
    } catch {
      task.state = 'unknown'; task.reply = null; task.error = 'TEST_OUTCOME_UNKNOWN';
    } finally {
      task.finishedAt = new Date(clock()).toISOString();
      task.handle = null;
      if (activeTask === task) activeTask = null;
    }
  }
  const server = createServer(async (req, res) => {
    let origin;
    try {
      demand(!stopping, 503, 'CONNECTOR_STOPPING');
      const address = server.address();
      demand(typeof address === 'object' && address && req.headers.host === `127.0.0.1:${address.port}`, 403, 'HOST_NOT_ALLOWED');
      demand(['127.0.0.1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress), 403, 'HOST_NOT_ALLOWED');
      const rawHeaders = req.rawHeaders.filter((_, i) => i % 2 === 0).map((x) => x.toLowerCase());
      demand(['host', 'origin', 'authorization', 'content-type', 'content-length'].every((key) => rawHeaders.filter((value) => value === key).length <= 1), 400, 'REQUEST_INVALID');
      origin = req.headers.origin;
      // Local health requests without Origin may verify liveness but never pair or inspect configuration.
      demand(origin === undefined && req.url === '/health' && req.method === 'GET' || typeof origin === 'string' && origins.has(origin), 403, 'ORIGIN_NOT_ALLOWED');
      demand(typeof req.url === 'string' && !/[?#%\\]/.test(req.url), 404, 'NOT_FOUND');
      if (req.method === 'OPTIONS') {
        demand(origin && origins.has(origin), 403, 'ORIGIN_NOT_ALLOWED');
        demand(['GET', 'POST', 'DELETE'].includes(req.headers['access-control-request-method']), 403, 'METHOD_NOT_ALLOWED');
        const requested = String(req.headers['access-control-request-headers'] ?? '').toLowerCase().split(',').map((v) => v.trim()).filter(Boolean);
        demand(requested.every((v) => ['authorization', 'content-type'].includes(v)), 403, 'HEADERS_NOT_ALLOWED');
        res.writeHead(204, { 'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Methods': 'GET, POST, DELETE',
          'Access-Control-Allow-Headers': 'Authorization, Content-Type', 'Access-Control-Allow-Private-Network': 'true',
          'Access-Control-Max-Age': '300', 'Cache-Control': 'no-store', 'Vary': 'Origin' }); res.end(); return;
      }
      if (req.method === 'GET' && req.url === '/health') {
        respond(res, 200, { contract: 'laicai-ai-connector/v1', version: VERSION, status: 'ready', instance_id: instanceId, pairing_required: true }, origin); return;
      }
      if (req.method === 'POST' && req.url === '/v1/pair') {
        if (clock() - pairWindow >= 60_000) { failedPairings = 0; pairWindow = clock(); }
        demand(failedPairings < 10, 429, 'PAIRING_RATE_LIMITED');
        const value = await body(req);
        demand(exact(value, ['code']) && typeof value.code === 'string' && /^[A-Za-z0-9_-]{32}$/.test(value.code), 400, 'REQUEST_INVALID');
        failedPairings += 1;
        demand(pairingCode && clock() <= pairingUntil && same(value.code, pairingCode), 401, 'PAIRING_CODE_INVALID');
        demand(sessions.size < 8, 409, 'SESSION_LIMIT');
        pairingCode = null;
        const token = randomBytes(32).toString('base64url');
        sessions.set(token, { origin, window: clock(), count: 0, id: randomUUID() });
        respond(res, 200, { contract: 'laicai-ai-session/v1', instance_id: instanceId, token }, origin); return;
      }
      const { key, entry } = session(req, origin);
      const selected = /^\/v1\/runtimes\/(codex|antigravity|qoder)(\/status|\/tests(?:\/[a-f0-9-]{36}(?:\/cancel)?)?)$/.exec(req.url);
      const modern = selected !== null;
      const runtimeId = selected?.[1] ?? 'codex';
      const path = selected ? '/v1' + selected[2] : req.url;
      const adapter = registry[runtimeId];
      const runtimeRequired = path === '/v1/status' || path === '/v1/tests' || path.startsWith('/v1/tests/');
      if (runtimeRequired) demand(adapter, 404, 'RUNTIME_NOT_AVAILABLE');
      if (req.method === 'GET' && path === '/v1/status') {
        const { status } = await adapter.inspect();
        demand(status.runtime === runtimeId, 500, 'RUNTIME_INVALID');
        const { test_kind = 'model', ...fields } = status;
        demand(test_kind === TEST_KINDS[runtimeId], 500, 'RUNTIME_INVALID');
        respond(res, 200, { ...fields, contract: modern ? 'laicai-ai-status/v2' : 'laicai-ai-status/v1',
          instance_id: instanceId, ...(modern ? { test_kind } : {}) }, origin); return;
      }
      if (req.method === 'DELETE' && req.url === '/v1/session') {
        demand(!req.headers['content-length'] || req.headers['content-length'] === '0', 400, 'REQUEST_INVALID');
        if (activeTask?.owner === entry.id) await cancel(activeTask);
        sessions.delete(key);
        respond(res, 200, { contract: 'laicai-ai-session-closed/v1', closed: true }, origin); return;
      }
      if (req.method === 'POST' && path === '/v1/tests') {
        const value = await body(req);
        demand(exact(value, ['request_id', 'config_revision']) && UUID.test(value.request_id) && HASH.test(value.config_revision), 400, 'REQUEST_INVALID');
        const old = tasks.get(value.request_id);
        if (old) {
          demand(old.owner === entry.id && old.revision === value.config_revision && old.runtime === runtimeId, 409, 'REQUEST_ID_CONFLICT');
          respond(res, 200, publicTask(old, modern), origin); return;
        }
        demand(tasks.size < 100, 409, 'TASK_LIMIT');
        demand(!reserved && activeTask === null, 409, 'TEST_BUSY');
        reserved = true;
        let plan;
        try {
          plan = await adapter.inspect();
          demand(plan.status.runtime === runtimeId && (plan.status.test_kind ?? 'model') === TEST_KINDS[runtimeId], 500, 'RUNTIME_INVALID');
          demand(sessions.has(key) && !stopping, 401, 'PAIRING_REQUIRED');
          const task = { id: value.request_id, owner: entry.id, runtime: runtimeId,
            kind: plan.status.test_kind ?? 'model', revision: value.config_revision, state: 'running',
            startedAt: new Date(clock()).toISOString(), finishedAt: null, reply: null, error: null, handle: null, cancelRequested: false };
          if (!plan.status.test_allowed || plan.status.config_revision !== value.config_revision) {
            task.state = 'failed'; task.finishedAt = task.startedAt;
            task.error = !plan.status.test_allowed ? plan.status.reason_code ?? 'TEST_UNAVAILABLE' : 'CONFIGURATION_CHANGED';
            tasks.set(task.id, task); respond(res, 200, publicTask(task, modern), origin); return;
          }
          tasks.set(task.id, task); activeTask = task;
          task.finished = launch(task, plan, adapter);
          respond(res, 202, publicTask(task, modern), origin); return;
        } finally { reserved = false; }
      }
      const match = /^\/v1\/tests\/([a-f0-9-]{36})(\/cancel)?$/.exec(path);
      if (match && UUID.test(match[1])) {
        const task = tasks.get(match[1]);
        demand(task?.owner === entry.id && task.runtime === runtimeId, 404, 'TEST_NOT_FOUND');
        if (req.method === 'GET' && !match[2]) { respond(res, 200, publicTask(task, modern), origin); return; }
        if (req.method === 'POST' && match[2]) {
          demand(exact(await body(req), []), 400, 'REQUEST_INVALID');
          await cancel(task); respond(res, 200, publicTask(task, modern), origin); return;
        }
      }
      throw new HttpError(404, 'NOT_FOUND');
    } catch (error) {
      if (!res.headersSent) respond(res, error instanceof HttpError ? error.status : 500,
        { contract: 'laicai-ai-error/v1', code: error instanceof HttpError ? error.code : error instanceof RuntimeError ? error.code : 'CONNECTOR_REQUEST_FAILED' }, origin);
      else res.destroy();
    }
  });
  server.headersTimeout = 5000; server.requestTimeout = 10_000; server.keepAliveTimeout = 1000;
  server.maxConnections = 12;
  return {
    server, instanceId, get pairingCode() { return pairingCode; }, newPairingCode,
    async listen() { await new Promise((done, fail) => { server.once('error', fail); server.listen(port, '127.0.0.1', () => { server.off('error', fail); done(); }); }); return server.address(); },
    async close() {
      stopping = true; sessions.clear(); pairingCode = null;
      const ownedTask = activeTask;
      if (ownedTask) await cancel(ownedTask);
      await new Promise((done) => { server.close(done); server.closeIdleConnections(); });
      await ownedTask?.finished;
    },
  };
}
