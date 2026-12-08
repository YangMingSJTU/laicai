import test from 'node:test';
import assert from 'node:assert/strict';
import { selectedConnection, invocationArgs, minimalEnvironment, createCodexRuntime, CODEX_OPENAI_TEST_PROVIDER, CODEX_VERSION } from '../src/runtime.mjs';
import { configurationIsIsolated, openaiConnectionIsSelected } from '../src/runner.mjs';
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

test('built-in OpenAI uses a private bounded alias without overriding native routing or auth', () => {
  const selected = selectedConnection('model="gpt-6.1-sol"\ncli_auth_credentials_store="keyring"');
  assert.equal(selected.provider, 'openai');
  assert.equal(selected.config.model_provider, CODEX_OPENAI_TEST_PROVIDER);
  assert.equal(selected.config.cli_auth_credentials_store, 'keyring');
  assert.equal(selected.config.model, 'gpt-6.1-sol');
  assert.deepEqual(selected.config.model_providers, { [CODEX_OPENAI_TEST_PROVIDER]: {
    name: 'OpenAI', wire_api: 'responses', requires_openai_auth: true,
    http_headers: { version: CODEX_VERSION },
    env_http_headers: { 'OpenAI-Organization': 'OPENAI_ORGANIZATION', 'OpenAI-Project': 'OPENAI_PROJECT' },
    request_max_retries: 0, stream_max_retries: 0, stream_idle_timeout_ms: 60_000, supports_websockets: false,
  } });
  for (const key of ['openai', 'ollama', 'lmstudio', CODEX_OPENAI_TEST_PROVIDER]) {
    assert.throws(() => selectedConnection(`[model_providers.${key}]\nname="inherited"`));
  }
  assert.throws(() => selectedConnection(`model_provider="${CODEX_OPENAI_TEST_PROVIDER}"`));
  assert.equal(selectedConnection('[model_providers.amazon-bedrock.aws]\nprofile="unused"').provider, 'openai');
});

test('effective OpenAI alias rejects changed model, routing, auth, retries or inherited headers', () => {
  const selected = selectedConnection('model="gpt-6.1-sol"');
  const config = isolatedSettings(selected);
  assert.equal(openaiConnectionIsSelected(config, selected), true);
  assert.equal(openaiConnectionIsSelected({ ...config, model_provider: 'openai' }, selected), false);
  assert.equal(openaiConnectionIsSelected({ ...config, model: 'different' }, selected), false);
  for (const change of [
    { base_url: 'https://unrelated.test' }, { env_key: 'OTHER_KEY' }, { auth: { command: 'unused' } },
    { requires_openai_auth: false }, { request_max_retries: 1 }, { supports_websockets: true },
    { http_headers: { version: CODEX_VERSION, Authorization: 'PRIVATE' } },
  ]) {
    const actual = { ...config, model_providers: { [CODEX_OPENAI_TEST_PROVIDER]: {
      ...config.model_providers[CODEX_OPENAI_TEST_PROVIDER], ...change,
    } } };
    assert.equal(openaiConnectionIsSelected(actual, selected), false);
  }
  const nativeNullable = { ...config, model_providers: { [CODEX_OPENAI_TEST_PROVIDER]: {
    ...config.model_providers[CODEX_OPENAI_TEST_PROVIDER], base_url: null, env_key: null, auth: null,
  } } };
  assert.equal(openaiConnectionIsSelected(nativeNullable, selected), true);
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

test('disabled native hooks admit passive state metadata while rejecting handlers and unknown fields', () => {
  const config = isolatedSettings(selectedConnection(''));
  const passive = { ...config, hooks: { ...config.hooks,
    state: { 'owned/hooks.json:pre_tool_use:0:0': { trusted_hash: 'a'.repeat(64), enabled: true } },
  } };
  assert.equal(configurationIsIsolated(passive), true);
  assert.equal(configurationIsIsolated({ ...passive, features: { ...passive.features, hooks: true } }), false);
  for (const hooks of [
    { ...passive.hooks, SessionStart: [{ hooks: [{ type: 'command', command: 'PRIVATE' }] }] },
    { ...passive.hooks, UnknownEvent: [] },
    { ...config.hooks, state: [] },
    { ...config.hooks, state: { owned: { command: 'PRIVATE' } } },
    { ...config.hooks, state: { owned: { enabled: 'true' } } },
    { ...config.hooks, state: { owned: { trusted_hash: {} } } },
  ]) assert.equal(configurationIsIsolated({ ...config, hooks }), false);
});

test('child environment excludes execution injection and unrelated secrets', () => {
  const env = minimalEnvironment({ PATH: 'native', NODE_OPTIONS: '--require private', UNRELATED_SECRET: 'private', ROUTE_KEY: 'secret', OPENAI_API_KEY: 'api', OPENAI_ORGANIZATION: 'org', OPENAI_PROJECT: 'project' }, 'ROUTE_KEY');
  assert.deepEqual(env, { PATH: 'native', ROUTE_KEY: 'secret', OPENAI_API_KEY: 'api', OPENAI_ORGANIZATION: 'org', OPENAI_PROJECT: 'project' });
});

test('missing executable returns sanitized disconnected status and never a model attempt', async () => {
  const runtime = createCodexRuntime({ executable: 'C:/not-installed/laicai-native.exe', env: {} });
  const { status } = await runtime.inspect();
  assert.equal(status.test_allowed, false); assert.equal(status.reason_code, 'CODEX_NOT_FOUND');
  assert.equal(status.config_revision, null); assert.ok(!JSON.stringify(status).includes('not-installed'));
});
