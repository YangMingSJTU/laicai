import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough, Writable } from 'node:stream';
import { startAntigravityConnection } from '../src/antigravity-runner.mjs';
import { ANTIGRAVITY_VERSION } from '../src/antigravity-runtime.mjs';

function fakeProcess(mode = 'success') {
  const requests = []; let kills = 0, invocation;
  const spawnProcess = (binary, args, options) => {
    invocation = { binary, args, options };
    const child = new EventEmitter(); child.stdout = new PassThrough(); child.stderr = new PassThrough();
    let closed = false;
    const close = (code) => { if (!closed) { closed = true; setImmediate(() => child.emit('close', code)); } };
    const send = (value) => setImmediate(() => child.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...value }) + '\n'));
    child.kill = () => { kills++; close(null); return true; };
    child.stdin = new Writable({ write(bytes, _, done) {
      const request = JSON.parse(String(bytes)); requests.push(request); done();
      if (mode === 'hang') return;
      if (mode === 'output') { setImmediate(() => child.stderr.write('PRIVATE'.repeat(25000))); return; }
      if (request.id === 1) send({ id: 1, result: { protocolVersion: mode === 'version' ? 2 : 1, agentInfo: { name: 'Antigravity ACP Server', version: ANTIGRAVITY_VERSION }, agentCapabilities: { sessionCapabilities: { close: {} } } } });
      if (request.id === 2) {
        if (mode === 'auth') send({ id: 2, error: { code: -32000, message: 'Authentication required' } });
        else if (mode === 'error') send({ id: 2, error: { code: -32000, message: 'PRIVATE arbitrary detail' } });
        else if (mode === 'tool') send({ id: 20, method: 'session/request_permission', params: { private: 'PRIVATE' } });
        else if (mode === 'model') send({ method: 'session/update', params: { sessionId: 'TEST-session', update: { sessionUpdate: 'agent_message_chunk', content: { text: 'PRIVATE' } } } });
        else {
          if (mode === 'metadata') send({ method: 'session/update', params: { sessionId: 'TEST-session', update: { sessionUpdate: 'available_commands_update', availableCommands: [] } } });
          send({ id: 2, result: { sessionId: 'TEST-session' } });
        }
      }
      if (request.id === 3) send({ id: 3, result: {} });
    }, final(done) { done(); close(mode === 'exit' ? 1 : 0); } });
    return child;
  };
  return { spawnProcess, requests, kills: () => kills, invocation: () => invocation };
}
const plan = () => ({ binary: 'TEST-owned-native', environment: {}, status: { version: ANTIGRAVITY_VERSION, test_kind: 'connection', test_allowed: true } });

test('Antigravity connects and closes a fresh ACP session without ever requesting model inference', async () => {
  for (const mode of ['success', 'metadata']) {
    const fake = fakeProcess(mode), handle = await startAntigravityConnection(plan(), fake);
    assert.deepEqual(await handle.result, { state: 'completed', reply: '连接成功', error_code: null });
    assert.deepEqual(fake.requests.map((value) => value.method), ['initialize', 'session/new', 'session/close']);
    assert.deepEqual(fake.requests[0].params.clientCapabilities, { fs: { readTextFile: false, writeTextFile: false }, terminal: false });
    assert.deepEqual(fake.requests[1].params.mcpServers, []);
    assert.ok(fake.invocation().args.includes('--include-default-customizations=false'));
    assert.equal(fake.invocation().options.shell, false); assert.equal(fake.invocation().options.windowsHide, true);
  }
});

test('missing cached credentials are distinct from arbitrary private native errors', async () => {
  for (const [mode, code] of [['auth', 'ANTIGRAVITY_AUTH_REQUIRED'], ['error', 'ANTIGRAVITY_CONNECTION_FAILED']]) {
    const fake = fakeProcess(mode), handle = await startAntigravityConnection(plan(), fake), result = await handle.result;
    assert.equal(result.state, 'failed'); assert.equal(result.error_code, code); assert.ok(!JSON.stringify(result).includes('PRIVATE'));
  }
});

test('version mismatch, tools, unsolicited model output and unbounded output cannot be successful', async () => {
  for (const mode of ['version', 'tool', 'model', 'output', 'exit']) {
    const fake = fakeProcess(mode), handle = await startAntigravityConnection(plan(), fake), result = await handle.result;
    assert.notEqual(result.state, 'completed'); assert.equal(result.reply, null); assert.ok(!JSON.stringify(result).includes('PRIVATE'));
  }
});

test('changed configuration never starts a process; timeout and cancel stop only the owned child once', async () => {
  const changed = fakeProcess(), noStart = await startAntigravityConnection({ ...plan(), verify: async () => false }, changed);
  assert.equal((await noStart.result).error_code, 'CONFIGURATION_CHANGED'); assert.equal(changed.requests.length, 0);
  const timed = fakeProcess('hang'), handle = await startAntigravityConnection(plan(), { ...timed, timeout: 10 });
  assert.equal((await handle.result).error_code, 'TEST_TIMEOUT'); assert.equal(timed.kills(), 1);
  const cancelled = fakeProcess('hang'), second = await startAntigravityConnection(plan(), cancelled);
  second.cancel(); second.cancel(); assert.equal((await second.result).state, 'cancelled'); assert.equal(cancelled.kills(), 1);
});
