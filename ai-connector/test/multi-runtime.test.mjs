import test from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createConnector, PAGES_ORIGIN } from '../src/server.mjs';

async function fixture(t) {
  const calls = { codex: 0, antigravity: 0, qoder: 0 }, finish = {};
  const revision = 'a'.repeat(64);
  const runtimes = Object.fromEntries(Object.keys(calls).map((runtime) => [runtime, {
    async inspect() { return { status: { runtime, detected: true, version: 'TEST1', provider: runtime, model: null,
      config_revision: revision, test_allowed: true, reason_code: null,
      ...(runtime !== 'codex' ? { test_kind: 'connection' } : {}) } }; },
    async start() { calls[runtime]++; return { result: new Promise((resolve) => { finish[runtime] = resolve; }),
      cancel() { finish[runtime]({ state: 'cancelled', reply: null, error_code: 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED' }); } }; },
  }]));
  const connector = createConnector({ runtimes, port: 0 });
  const address = await connector.listen(); t.after(() => connector.close());
  async function request(path, method = 'GET', body, token) {
    const result = await fetch(`http://127.0.0.1:${address.port}${path}`, { method,
      headers: { Origin: PAGES_ORIGIN, ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}) });
    return { status: result.status, body: await result.json() };
  }
  const pair = async () => (await request('/v1/pair', 'POST', { code: connector.newPairingCode() })).body.token;
  const token = await pair();
  return { request: (path, method, body) => request(path, method, body, token), raw: request, pair, revision, runtimes, calls,
    finish: (runtime) => finish[runtime]({ state: 'completed', reply: '连接成功', error_code: null }) };
}

test('legacy Codex responses stay closed v1 while modern detection binds each runtime and test kind', async (t) => {
  const f = await fixture(t);
  const legacy = (await f.request('/v1/status')).body;
  assert.equal(legacy.contract, 'laicai-ai-status/v1'); assert.equal(legacy.runtime, 'codex');
  assert.equal(Object.hasOwn(legacy, 'test_kind'), false);
  for (const runtime of ['codex', 'antigravity', 'qoder']) {
    const status = (await f.request(`/v1/runtimes/${runtime}/status`)).body;
    assert.equal(status.contract, 'laicai-ai-status/v2'); assert.equal(status.runtime, runtime);
    assert.equal(status.test_kind, runtime !== 'codex' ? 'connection' : 'model');
  }
  assert.deepEqual(f.calls, { codex: 0, antigravity: 0, qoder: 0 });
  assert.equal((await f.raw('/v1/runtimes/qoder/status')).status, 401);
  assert.equal((await f.request('/v1/runtimes/arbitrary/status')).status, 404);
});

test('modern tasks bind owner, runtime and original ID; no cross-runtime replay or parallel tests', async (t) => {
  const f = await fixture(t), ticket = { request_id: randomUUID(), config_revision: f.revision };
  const path = '/v1/runtimes/qoder/tests';
  const first = await f.request(path, 'POST', ticket);
  assert.equal(first.status, 202); assert.equal(first.body.contract, 'laicai-ai-test/v2');
  assert.equal(first.body.runtime, 'qoder'); assert.equal(first.body.test_kind, 'connection');
  await f.request(path, 'POST', ticket); assert.equal(f.calls.qoder, 1);
  assert.equal((await f.request('/v1/runtimes/codex/tests', 'POST', ticket)).body.code, 'REQUEST_ID_CONFLICT');
  assert.equal((await f.request('/v1/runtimes/antigravity/tests', 'POST', { ...ticket, request_id: randomUUID() })).body.code, 'TEST_BUSY');
  assert.equal((await f.request(`/v1/tests/${ticket.request_id}`)).status, 404);
  assert.equal((await f.request(`/v1/runtimes/codex/tests/${ticket.request_id}/cancel`, 'POST', {})).status, 404);
  const other = await f.pair();
  assert.equal((await f.raw(`${path}/${ticket.request_id}`, 'GET', undefined, other)).status, 404);
  f.finish('qoder'); await new Promise(setImmediate);
  const finished = (await f.request(`${path}/${ticket.request_id}`)).body;
  assert.equal(finished.state, 'completed'); assert.equal(finished.runtime, 'qoder');
  assert.deepEqual(f.calls, { codex: 0, antigravity: 0, qoder: 1 });
});

test('connection verification cannot be represented as a model test; modern and legacy Codex remain recoverable', async (t) => {
  const f = await fixture(t), connection = { request_id: randomUUID(), config_revision: f.revision };
  await f.request('/v1/runtimes/antigravity/tests', 'POST', connection);
  f.finish('antigravity'); await new Promise(setImmediate);
  const ready = (await f.request(`/v1/runtimes/antigravity/tests/${connection.request_id}`)).body;
  assert.equal(ready.test_kind, 'connection'); assert.equal(ready.reply, '连接成功');
  const legacy = { ...connection, request_id: randomUUID() };
  assert.equal((await f.request('/v1/tests', 'POST', legacy)).body.contract, 'laicai-ai-test/v1');
  f.finish('codex'); await new Promise(setImmediate);
  const recovered = (await f.request(`/v1/runtimes/codex/tests/${legacy.request_id}`)).body;
  assert.equal(recovered.state, 'completed'); assert.equal(recovered.runtime, 'codex'); assert.equal(recovered.test_kind, 'model');
});

test('unavailable selected runtime never falls back to a different account or executes a prompt', async (t) => {
  const f = await fixture(t);
  f.runtimes.qoder.inspect = async () => ({ status: { runtime: 'qoder', detected: false, config_revision: null,
    test_allowed: false, test_kind: 'connection', reason_code: 'QODER_NOT_FOUND' } });
  const result = await f.request('/v1/runtimes/qoder/tests', 'POST', { request_id: randomUUID(), config_revision: f.revision });
  assert.equal(result.body.state, 'failed'); assert.equal(result.body.error_code, 'QODER_NOT_FOUND');
  assert.deepEqual(f.calls, { codex: 0, antigravity: 0, qoder: 0 });
  assert.equal((await f.request('/v1/runtimes/codex/tests', 'POST', { request_id: randomUUID(), config_revision: f.revision, prompt: 'arbitrary' })).status, 400);
});
