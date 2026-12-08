import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough, Writable } from 'node:stream';
import { startCodexTest } from '../src/runner.mjs';
import { selectedConnection, isolatedSettings, TEST_PROMPT, CODEX_OPENAI_TEST_PROVIDER } from '../src/runtime.mjs';

function fakeProcess(mode) {
  const requests = []; let kills = 0;
  const spawnProcess = () => {
    const child = new EventEmitter(); child.stdout = new PassThrough(); child.stderr = new PassThrough();
    let closed = false;
    const close = (code) => { if (!closed) { closed = true; setImmediate(() => child.emit('close', code)); } };
    const send = (value) => setImmediate(() => {
      const bytes = Buffer.from(JSON.stringify(value) + '\n');
      if (mode === 'utf8') for (const byte of bytes) child.stdout.write(Buffer.from([byte]));
      else child.stdout.write(bytes);
    });
    child.kill = () => { kills++; close(null); return true; };
    child.stdin = new Writable({
      write(bytes, _, done) {
        const request = JSON.parse(String(bytes)); requests.push(request); done();
        if (mode === 'hang') return;
        if (mode === 'output') { setImmediate(() => child.stderr.write('x'.repeat(150_000))); return; }
        if (request.id === 1) send({ id: 1, result: {} });
        if (request.id === 2) {
          const config = isolatedSettings(selectedConnection(''));
          if (mode === 'alias') config.model_providers[CODEX_OPENAI_TEST_PROVIDER].base_url = 'https://unrelated.test';
          send({ id: 2, result: { config } });
        }
        if (request.id === 3) send({ id: 3, result: { thread: { id: 'fixture-thread' }, instructionSources: mode === 'instructions' ? [{}] : [] } });
        if (request.id === 4) {
          if (mode === 'exit') close(1);
          else if (mode === 'tool') send({ id: 7, method: 'item/commandExecution/requestApproval', params: {} });
          else {
            send({ method: 'item/completed', params: { item: { type: 'agentMessage', text: mode === 'arbitrary' ? 'PRIVATE' : '连接成功' } } });
            send({ method: 'turn/completed', params: { threadId: 'fixture-thread', turn: { status: 'completed' } } });
          }
        }
      }, final(done) { done(); close(0); },
    });
    return child;
  };
  return { spawnProcess, requests, kills: () => kills };
}
const plan = () => ({ binary: 'owned-native', codeHome: 'owned-fixture', connection: selectedConnection(''), environment: {}, status: { test_allowed: true } });

test('runner sends only the fixed prompt with no environments; config is verified before the turn', async () => {
  const fake = fakeProcess('success');
  const handle = await startCodexTest(plan(), fake); const result = await handle.result;
  assert.equal(result.state, 'completed');
  const turn = fake.requests.find((entry) => entry.method === 'turn/start');
  assert.deepEqual(turn.params.input, [{ type: 'text', text: TEST_PROMPT }]); assert.deepEqual(turn.params.environments, []);
  assert.ok(fake.requests.findIndex((entry) => entry.method === 'config/read') < fake.requests.findIndex((entry) => entry.method === 'turn/start'));
});

test('changed configuration and unexpected instructions never start a model turn', async () => {
  const fake = fakeProcess('success'); const first = await startCodexTest({ ...plan(), verify: async () => false }, fake);
  assert.equal((await first.result).error_code, 'CONFIGURATION_CHANGED'); assert.equal(fake.requests.length, 0);
  const secondFake = fakeProcess('instructions'); const second = await startCodexTest(plan(), secondFake);
  assert.equal((await second.result).state, 'failed'); assert.ok(!secondFake.requests.some((r) => r.method === 'turn/start'));
});

test('an inherited private alias route fails before thread or model creation', async () => {
  const fake = fakeProcess('alias');
  const handle = await startCodexTest(plan(), fake);
  assert.deepEqual(await handle.result, { state: 'failed', reply: null, error_code: 'CODEX_ISOLATION_REJECTED' });
  assert.ok(!fake.requests.some((entry) => ['thread/start', 'turn/start'].includes(entry.method)));
});

test('tool requests, oversized output and arbitrary replies cannot become a successful result', async () => {
  for (const mode of ['tool', 'output', 'arbitrary']) {
    const fake = fakeProcess(mode), handle = await startCodexTest(plan(), fake), result = await handle.result;
    assert.notEqual(result.state, 'completed'); assert.equal(result.reply, null); assert.ok(!JSON.stringify(result).includes('PRIVATE'));
  }
});

test('timeout is unknown without retry, and cancel only terminates the owned process', async () => {
  const fake = fakeProcess('hang'), handle = await startCodexTest(plan(), { ...fake, timeout: 10 });
  assert.equal((await handle.result).state, 'unknown'); assert.equal(fake.kills(), 1); assert.equal(fake.requests.length, 1);
  const cancelFake = fakeProcess('hang'), cancellable = await startCodexTest(plan(), cancelFake);
  cancellable.cancel(); cancellable.cancel();
  assert.equal((await cancellable.result).error_code, 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED'); assert.equal(cancelFake.kills(), 1);
});

test('UTF-8 split across process chunks preserves the exact Chinese response', async () => {
  const fake = fakeProcess('utf8'), handle = await startCodexTest(plan(), fake);
  assert.deepEqual(await handle.result, { state: 'completed', reply: '连接成功', error_code: null });
});

test('native exit after submitting a turn preserves unknown outcome', async () => {
  const fake = fakeProcess('exit'), handle = await startCodexTest(plan(), fake);
  assert.deepEqual(await handle.result, { state: 'unknown', reply: null, error_code: 'TEST_OUTCOME_UNKNOWN' });
});
