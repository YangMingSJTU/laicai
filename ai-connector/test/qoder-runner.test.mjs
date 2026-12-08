import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough, Writable } from 'node:stream';
import { access } from 'node:fs/promises';
import { startQoderConnection } from '../src/qoder-runner.mjs';
import { MAX_OUTPUT_BYTES } from '../src/runtime.mjs';

const plan = () => ({ binary: 'native-qoder', configHome: 'native-config', environment: {},
  status: { version: '1.1.107', model: 'auto', test_allowed: true, test_kind: 'connection' }, verify: async () => true });
const initialization = { protocolVersion: 1, agentInfo: { name: 'qoder-cli', version: '1.1.107' },
  authMethods: [{ id: 'qodercli-login' }], agentCapabilities: { sessionCapabilities: { close: {} } } };

function fixture(respond, { autoClose = true } = {}) {
  const calls = [], child = new EventEmitter(); let options, kills = 0;
  child.stdout = new PassThrough(); child.stderr = new PassThrough();
  const emit = (event) => child.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...event }) + '\n');
  child.stdin = new Writable({ write(bytes, encoding, next) {
    const request = JSON.parse(bytes.toString()); calls.push(request);
    queueMicrotask(() => respond(request, emit, child)); next();
  } });
  child.kill = () => { kills++; if (autoClose) setImmediate(() => child.emit('close', 1)); return true; };
  return { child, calls, get kills() { return kills; }, get directory() { return options?.cwd; },
    spawnProcess(binary, args, value) { options = value; assert.equal(value.shell, false); assert.equal(value.windowsHide, true); return child; } };
}

function success(request, emit) {
  if (request.method === 'initialize') emit({ id: request.id, result: initialization });
  else if (request.method === 'session/new') emit({ id: request.id, result: { sessionId: 'test-session' } });
  else if (request.method === 'session/close') emit({ id: request.id, result: {} });
  else assert.fail('No other native requests are allowed');
}

test('Qoder authenticates a fresh session, closes it, and waits for the original process close', async () => {
  const native = fixture(success, { autoClose: false });
  const handle = await startQoderConnection(plan(), native);
  let resolved = false; handle.result.then(() => { resolved = true; });
  await new Promise((done) => setImmediate(done));
  assert.equal(resolved, false); assert.equal(native.kills, 1);
  native.child.emit('close', 1); // Owned termination is not a graceful-exit claim.
  assert.deepEqual(await handle.result, { state: 'completed', reply: '连接成功', error_code: null });
  assert.deepEqual(native.calls.map((value) => value.method), ['initialize', 'session/new', 'session/close']);
  assert.deepEqual(native.calls[0].params.clientCapabilities, { fs: { readTextFile: false, writeTextFile: false }, terminal: false });
  assert.deepEqual(native.calls[1].params.mcpServers, []);
  await assert.rejects(access(native.directory));
});

test('initialize alone never passes Qoder authentication and native login is required', async () => {
  const native = fixture((request, emit) => request.method === 'initialize' ? emit({ id: 1, result: initialization }) :
    emit({ id: 2, error: { code: -32000, message: 'Authentication required', data: 'PRIVATE' } }));
  const result = await (await startQoderConnection(plan(), native)).result;
  assert.deepEqual(result, { state: 'failed', reply: null, error_code: 'QODER_AUTH_REQUIRED' });
  assert.equal(native.calls.length, 2); assert.ok(!JSON.stringify(result).includes('PRIVATE'));
});

test('arbitrary Qoder server errors are not mislabeled as a missing login', async () => {
  const native = fixture((request, emit) => request.method === 'initialize' ? emit({ id: 1, result: initialization }) :
    emit({ id: 2, error: { code: -32000, message: 'PRIVATE provider failure' } }));
  assert.equal((await (await startQoderConnection(plan(), native)).result).error_code, 'QODER_CONNECTION_FAILED');
});

test('Qoder maps the native 1.1.107 authentication prefix without exposing its detail', async () => {
  const native = fixture((request, emit) => request.method === 'initialize' ? emit({ id: 1, result: initialization }) :
    emit({ id: 2, error: { code: -32000, message: 'Authentication required: Authentication is required.' } }));
  assert.equal((await (await startQoderConnection(plan(), native)).result).error_code, 'QODER_AUTH_REQUIRED');
});

test('Qoder rejects tool requests, model output and another session identity', async () => {
  for (const unexpected of [
    { id: 88, method: 'fs/read_text_file', params: {} },
    { method: 'session/update', params: { sessionId: 'test-session', update: { sessionUpdate: 'agent_message_chunk', content: 'PRIVATE' } } },
    { id: 77, result: {} },
  ]) {
    const native = fixture((request, emit) => request.method === 'initialize' ? emit({ id: 1, result: initialization }) : emit(unexpected));
    assert.equal((await (await startQoderConnection(plan(), native)).result).error_code, 'QODER_PROTOCOL_REJECTED');
    assert.equal(native.calls.length, 2);
  }
});

test('Qoder rejects changed runtime configuration before any child process starts', async () => {
  let spawned = false;
  const handle = await startQoderConnection({ ...plan(), verify: async () => false }, { spawnProcess() { spawned = true; } });
  assert.equal((await handle.result).error_code, 'CONFIGURATION_CHANGED'); assert.equal(spawned, false);
});

test('Qoder bounds process output and its original connection deadline', async () => {
  const noisy = fixture((request, emit, child) => child.stderr.write(Buffer.alloc(MAX_OUTPUT_BYTES + 1)));
  assert.equal((await (await startQoderConnection(plan(), noisy)).result).error_code, 'QODER_PROTOCOL_REJECTED');
  const silent = fixture(() => {});
  assert.equal((await (await startQoderConnection(plan(), { ...silent, timeout: 20 })).result).error_code, 'TEST_TIMEOUT');
});

test('Qoder cancel stops only its owned child and does not claim a remote result', async () => {
  const native = fixture(() => {});
  const handle = await startQoderConnection(plan(), native); handle.cancel();
  assert.deepEqual(await handle.result, { state: 'cancelled', reply: null, error_code: 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED' });
  assert.equal(native.kills, 1);
});
