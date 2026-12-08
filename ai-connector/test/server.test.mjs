import test from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { request as httpRequest } from 'node:http';
import { createConnector, PAGES_ORIGIN } from '../src/server.mjs';

const revision = 'a'.repeat(64);
async function fixture(t, options = {}) {
  let calls = 0, finish;
  const runtime = {
    async inspect() { return { status: { runtime: 'codex', detected: true, version: '0.144.4', provider: 'fixture', model: 'test',
      config_revision: revision, test_allowed: true, reason_code: null } }; },
    async start() { calls++; return { result: new Promise((done) => { finish = done; }),
      cancel() { finish({ state: 'cancelled', reply: null, error_code: 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED' }); } }; },
  };
  const connector = createConnector({ runtime, port: 0, ...options });
  const address = await connector.listen();
  t.after(() => connector.close());
  const request = async (path, { method = 'GET', body, token, origin = PAGES_ORIGIN, headers = {} } = {}) => {
    const response = await fetch(`http://127.0.0.1:${address.port}${path}`, { method,
      headers: { ...(origin === null ? {} : { Origin: origin }), ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
    return { status: response.status, headers: response.headers, body: response.status === 204 ? null : await response.json() };
  };
  const pair = async () => (await request('/v1/pair', { method: 'POST', body: { code: connector.newPairingCode() } })).body.token;
  return { connector, runtime, request, pair, port: address.port, calls: () => calls, finish: (value) => finish(value) };
}

test('health is public and closed; sensitive status requires capability and exact Origin/Host', async (t) => {
  const f = await fixture(t);
  const health = await f.request('/health', { origin: null });
  assert.equal(health.status, 200); assert.deepEqual(Object.keys(health.body).sort(), ['contract', 'version', 'status', 'instance_id', 'pairing_required'].sort());
  assert.equal((await f.request('/v1/status')).status, 401);
  assert.equal((await f.request('/health', { origin: 'null' })).body.code, 'ORIGIN_NOT_ALLOWED');
  assert.equal((await f.request('/health', { origin: 'https://evil.test' })).status, 403);
  const badHost = await new Promise((done, fail) => {
    const req = httpRequest({ host: '127.0.0.1', port: f.port, path: '/health', headers: { Host: 'evil.test' } }, (res) => {
      let data = ''; res.on('data', (chunk) => { data += chunk; }); res.on('end', () => done(JSON.parse(data)));
    }); req.on('error', fail); req.end();
  });
  assert.equal(badHost.code, 'HOST_NOT_ALLOWED');
  assert.equal((await f.request('/health?x=1')).status, 404);
});

test('preflight allows only exact opted-in origin and known headers', async (t) => {
  const f = await fixture(t);
  const valid = await f.request('/v1/status', { method: 'OPTIONS', headers: { 'Access-Control-Request-Method': 'GET', 'Access-Control-Request-Headers': 'authorization' } });
  assert.equal(valid.status, 204); assert.equal(valid.headers.get('access-control-allow-origin'), PAGES_ORIGIN);
  assert.equal((await f.request('/v1/status', { method: 'OPTIONS', headers: { 'Access-Control-Request-Method': 'PUT' } })).status, 403);
});

test('pair code is one-use, token revocable and never part of status', async (t) => {
  const f = await fixture(t); const code = f.connector.pairingCode;
  const first = await f.request('/v1/pair', { method: 'POST', body: { code } });
  assert.match(first.body.token, /^[A-Za-z0-9_-]{43}$/);
  assert.equal((await f.request('/v1/pair', { method: 'POST', body: { code } })).status, 401);
  const status = await f.request('/v1/status', { token: first.body.token });
  assert.equal(status.status, 200); assert.ok(!JSON.stringify(status).includes(first.body.token));
  assert.equal((await f.request('/v1/session', { method: 'DELETE', token: first.body.token })).status, 200);
  assert.equal((await f.request('/v1/status', { token: first.body.token })).status, 401);
});

test('expired pairing and failed pairing limits reject capability issuance', async (t) => {
  let now = 0; const f = await fixture(t, { clock: () => now }); const code = f.connector.pairingCode; now = 600_001;
  assert.equal((await f.request('/v1/pair', { method: 'POST', body: { code } })).status, 401);
  for (let i = 0; i < 9; i++) await f.request('/v1/pair', { method: 'POST', body: { code: 'a'.repeat(32) } });
  assert.equal((await f.request('/v1/pair', { method: 'POST', body: { code } })).status, 429);
});

test('fixed test contract rejects prompts; same ID is idempotent and reads never launch', async (t) => {
  const f = await fixture(t), token = await f.pair(), request_id = randomUUID();
  const body = { request_id, config_revision: revision };
  assert.equal((await f.request('/v1/tests', { method: 'POST', token, body: { ...body, prompt: 'bad' } })).status, 400);
  assert.equal((await f.request('/v1/tests', { method: 'POST', token, body })).status, 202);
  await f.request('/v1/tests', { method: 'POST', token, body });
  await f.request(`/v1/tests/${request_id}`, { token }); assert.equal(f.calls(), 1);
  assert.equal((await f.request('/v1/tests', { method: 'POST', token, body: { ...body, request_id: randomUUID() } })).body.code, 'TEST_BUSY');
  f.finish({ state: 'completed', reply: '连接成功', error_code: null });
  await new Promise(setImmediate);
  assert.equal((await f.request(`/v1/tests/${request_id}`, { token })).body.state, 'completed');
});

test('configuration changes produce a retained known failed result with no model call', async (t) => {
  const f = await fixture(t), token = await f.pair(), request_id = randomUUID();
  const body = { request_id, config_revision: 'b'.repeat(64) };
  const start = await f.request('/v1/tests', { method: 'POST', token, body });
  assert.equal(start.body.state, 'failed'); assert.equal(start.body.error_code, 'CONFIGURATION_CHANGED');
  assert.deepEqual((await f.request(`/v1/tests/${request_id}`, { token })).body, start.body); assert.equal(f.calls(), 0);
});

test('task ownership, cancellation and session revoke do not affect another browser', async (t) => {
  const f = await fixture(t), token = await f.pair(), second = await f.pair(), request_id = randomUUID();
  await f.request('/v1/tests', { method: 'POST', token, body: { request_id, config_revision: revision } });
  assert.equal((await f.request(`/v1/tests/${request_id}`, { token: second })).status, 404);
  assert.equal((await f.request(`/v1/tests/${request_id}/cancel`, { method: 'POST', token: second, body: {} })).status, 404);
  await f.request(`/v1/tests/${request_id}/cancel`, { method: 'POST', token, body: {} });
  await new Promise(setImmediate);
  const stopped = await f.request(`/v1/tests/${request_id}`, { token });
  assert.equal(stopped.body.state, 'cancelled'); assert.equal(stopped.body.error_code, 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED');
  assert.equal((await f.request('/v1/status', { token: second })).status, 200);
});

test('invalid runner output never returns arbitrary text or invents success', async (t) => {
  const f = await fixture(t), token = await f.pair(), request_id = randomUUID();
  await f.request('/v1/tests', { method: 'POST', token, body: { request_id, config_revision: revision } });
  f.finish({ state: 'completed', reply: 'secret arbitrary response', error_code: null });
  await new Promise(setImmediate);
  const result = await f.request(`/v1/tests/${request_id}`, { token });
  assert.equal(result.body.state, 'unknown'); assert.equal(result.body.reply, null);
});
