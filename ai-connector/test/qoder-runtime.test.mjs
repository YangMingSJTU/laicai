import test from 'node:test';
import assert from 'node:assert/strict';
import { createQoderRuntime, qoderEnvironment, qoderInvocationArgs, qoderIsolatedSettings, qoderSelectedModel } from '../src/qoder-runtime.mjs';

test('Qoder connection arguments never contain a prompt or inherit custom instructions', () => {
  const args = qoderInvocationArgs({ configHome: 'C:/native-config', status: { model: 'auto' } });
  assert.equal(args[0], '--acp');
  assert.equal(args[args.indexOf('--tools') + 1], '');
  assert.equal(args[args.indexOf('--setting-sources') + 1], '');
  assert.equal(args[args.indexOf('--mcp-config') + 1], '{"mcpServers":{}}');
  assert.ok(args.includes('--strict-mcp-config')); assert.ok(args.includes('--no-session-persistence'));
  assert.ok(!args.includes('--print')); assert.ok(!args.includes('--system-prompt')); assert.ok(!args.includes('连接成功'));
  const config = qoderIsolatedSettings();
  assert.equal(config.disableAllHooks, true); assert.equal(config.skills.enabled, false);
  assert.deepEqual(config.permissions.deny, ['*']); assert.equal(config.general.enableAutoUpdate, false);
});

test('Qoder environment retains native profile locations but excludes keys, hooks and runtime injection', () => {
  assert.deepEqual(qoderEnvironment({ PATH: 'native', USERPROFILE: 'home', QODER_CONFIG_DIR: 'config',
    NODE_OPTIONS: '--require untrusted', QODER_PERSONAL_ACCESS_TOKEN: 'secret', QODER_AUTH_STDIN: 'secret',
    QODER_AGENT_SDK_AUTH_PAYLOAD_FILE: 'secret', QODER_MODEL: 'custom', QODER_FEATURE_WORKFLOWS_DISABLE: '0' }),
  { PATH: 'native', USERPROFILE: 'home', QODER_CONFIG_DIR: 'config', QODER_FEATURE_WORKFLOWS_DISABLE: '1' });
});

test('Qoder selected model has bounded display syntax and never exposes arbitrary settings', () => {
  assert.equal(qoderSelectedModel(''), 'auto');
  assert.equal(qoderSelectedModel('{"model":{"name":"claude-sonnet"},"hooks":{"private":"secret"}}'), 'claude-sonnet');
  assert.equal(qoderSelectedModel('{"model":{"name":"auto"}}', { QODER_MODEL: 'custom/provider' }), 'custom/provider');
  for (const raw of ['[]', 'null', '{', '{"model":"secret"}', '{"model":{"name":"token with spaces"}}']) {
    assert.throws(() => qoderSelectedModel(raw), { code: 'QODER_CONFIG_UNSUPPORTED' });
  }
});

test('Qoder missing native executable reports a sanitized connection status', async () => {
  const { status } = await createQoderRuntime({ executable: 'C:/not-installed/laicai-qoder.exe', env: {} }).inspect();
  assert.equal(status.test_kind, 'connection'); assert.equal(status.reason_code, 'QODER_NOT_FOUND');
  assert.equal(status.test_allowed, false); assert.equal(status.config_revision, null);
  assert.ok(!JSON.stringify(status).includes('not-installed'));
});
