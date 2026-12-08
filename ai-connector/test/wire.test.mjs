import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { findCodex, minimalEnvironment, startCodexTest } from '../src/runtime.mjs';
import { ownedDirectory } from '../src/owned-directory.mjs';

// Opt-in integration uses a fake local Responses service and a fresh Codex home.
// It cannot use the user's authentication or any remote model endpoint.
test('native private app-server exposes no file, shell, web, MCP or skill tools', { skip: process.env.LAICAI_CODEX_WIRE_TEST !== '1' }, async () => {
  const owned = await ownedDirectory('laicai-wire-test-'); const root = owned.root;
  const home = join(root, 'home'); await mkdir(home);
  const requests = [];
  const service = createServer(async (req, res) => {
    const chunks = []; for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks)); requests.push(body);
    assert.equal(req.url, '/v1/responses');
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    const item = { id: 'msg_test', type: 'message', role: 'assistant', status: 'completed', content: [{ type: 'output_text', text: '连接成功', annotations: [] }] };
    const response = { id: 'resp_test', object: 'response', model: body.model, status: 'completed', output: [item], usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2 } };
    const event = (type, value) => res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...value })}\n\n`);
    event('response.created', { response: { ...response, status: 'in_progress', output: [] } });
    event('response.output_item.added', { output_index: 0, item: { ...item, status: 'in_progress', content: [] } });
    event('response.output_text.delta', { item_id: 'msg_test', output_index: 0, content_index: 0, delta: '连接成功' });
    event('response.output_item.done', { output_index: 0, item });
    event('response.completed', { response }); res.end();
  });
  await new Promise((done) => service.listen(0, '127.0.0.1', done));
  try {
    const config = { model: 'gpt-5.4', model_provider: 'fixture', model_providers: { fixture: { name: 'fixture', base_url: `http://127.0.0.1:${service.address().port}/v1`, env_key: 'LAICAI_FAKE_KEY', requires_openai_auth: false, wire_api: 'responses', request_max_retries: 0, stream_max_retries: 0, supports_websockets: false } } };
    // These hostile inherited configuration entries must be replaced before startup/thread use.
    await writeFile(join(home, 'config.toml'), 'developer_instructions="PRIVATE_CONFIG_MARKER"\n[features]\nshell_tool=true\nhooks=true\n[orchestrator.skills]\nenabled=true\n[mcp_servers.blocked]\ncommand="SHOULD_NEVER_RUN"\n');
    const env = minimalEnvironment(process.env);
    for (const key of Object.keys(env)) if (/proxy|api_key/i.test(key)) delete env[key];
    env.LAICAI_FAKE_KEY = 'TEST-no-provider-key';
    const handle = await startCodexTest({ binary: await findCodex(), connection: { config, disabledMcp: { blocked: { enabled: false } } }, environment: env, codeHome: home,
      status: { test_allowed: true } }, { timeout: 20_000 });
    const result = await handle.result;
    assert.deepEqual(result, { state: 'completed', reply: '连接成功', error_code: null });
    assert.equal(requests.length, 1);
    assert.deepEqual(requests[0].tools.map((tool) => tool.name ?? tool.type).sort(), ['request_user_input', 'update_plan']);
    assert.ok(!JSON.stringify(requests[0]).includes('PRIVATE_CONFIG_MARKER'));
    assert.ok(!JSON.stringify(requests[0]).includes('SHOULD_NEVER_RUN'));
  } finally {
    await new Promise((done) => service.close(done));
    await owned.remove();
  }
});
