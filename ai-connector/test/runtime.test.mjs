import test from 'node:test';
import assert from 'node:assert/strict';
import { selectedConnection, invocationArgs, minimalEnvironment, createCodexRuntime } from '../src/runtime.mjs';
import { configurationIsIsolated } from '../src/runner.mjs';
import { isolatedSettings } from '../src/runtime.mjs';

test('sanitized provider configuration never accepts inline credentials, query tokens or profile indirection', () => {
  for (const raw of [
    'profile="private"',
    'model_provider="x"\n[model_providers.x]\nname="x"\nexperimental_bearer_token="PRIVATE"',
    'model_provider="x"\n[model_providers.x]\nname="x"\nhttp_headers={Authorization="PRIVATE"}',
    'model_provider="x"\n[model_providers.x]\nname="x"\nbase_url="https://host/v1?token=PRIVATE"',
    'model_instructions_file="C:/private.md"',
  ]) assert.throws(() => selectedConnection(raw));
});

test('only selected provider connection fields and environment variable names reach arguments', () => {
  const selected = selectedConnection('model="gpt-5.4"\nmodel_provider="switch"\ndeveloper_instructions="PRIVATE"\n[model_providers.switch]\nname="Local route"\nbase_url="http://127.0.0.1:15721/v1"\nenv_key="ROUTE_KEY"\n[mcp_servers.helper]\ncommand="PRIVATE_COMMAND"\n');
  const args = invocationArgs(selected, 'C:/owned/empty');
  assert.ok(!args.join(' ').includes('PRIVATE')); assert.ok(args.join(' ').includes('ROUTE_KEY'));
  assert.deepEqual(selected.disabledMcp, { helper: { enabled: false } });
  assert.equal(selected.config.model_providers.switch.request_max_retries, 0);
  assert.equal(args[0], 'app-server'); assert.ok(args.includes('stdio://'));
});

test('effective config gate rejects unsafe inherited table entries', () => {
  const config = isolatedSettings(selectedConnection(''));
  assert.equal(configurationIsIsolated(config), true);
  assert.equal(configurationIsIsolated({ ...config, mcp_servers: { bad: { enabled: true } } }), false);
  assert.equal(configurationIsIsolated({ ...config, hooks: { SessionStart: [{}] } }), false);
  assert.equal(configurationIsIsolated({ ...config, features: { ...config.features, shell_tool: true } }), false);
});

test('child environment excludes execution injection and unrelated secrets', () => {
  const env = minimalEnvironment({ PATH: 'native', NODE_OPTIONS: '--require private', UNRELATED_SECRET: 'private', ROUTE_KEY: 'secret', OPENAI_API_KEY: 'api' }, 'ROUTE_KEY');
  assert.deepEqual(env, { PATH: 'native', ROUTE_KEY: 'secret', OPENAI_API_KEY: 'api' });
});

test('missing executable returns sanitized disconnected status and never a model attempt', async () => {
  const runtime = createCodexRuntime({ executable: 'C:/not-installed/laicai-native.exe', env: {} });
  const { status } = await runtime.inspect();
  assert.equal(status.test_allowed, false); assert.equal(status.reason_code, 'CODEX_NOT_FOUND');
  assert.equal(status.config_revision, null); assert.ok(!JSON.stringify(status).includes('not-installed'));
});
