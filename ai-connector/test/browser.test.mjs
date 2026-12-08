import test from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createConnector, PAGES_ORIGIN } from '../src/server.mjs';

// This reaches the real HTTPS Pages origin with normal browser security enabled.
// Runtime is an explicit fake; no model executable, authentication or paid call exists.
test('real HTTPS Pages origin pairs with loopback connector after local-network permission', {
  skip: process.env.LAICAI_CONNECTOR_BROWSER_TEST !== '1',
}, async () => {
  const { chromium } = await import('../../frontend/node_modules/playwright/index.mjs');
  let calls = 0;
  const revision = 'a'.repeat(64);
  const connector = createConnector({ port: 0, runtime: {
    async inspect() { return { status: { runtime: 'codex', detected: true, version: '0.144.4', provider: 'TEST-fixture', model: 'TEST-no-model', config_revision: revision, test_allowed: true, reason_code: null } }; },
    async start() { calls++; return { result: Promise.resolve({ state: 'completed', reply: '连接成功', error_code: null }), cancel() {} }; },
  } });
  const address = await connector.listen();
  let browser;
  try {
    browser = await chromium.launch();
    const context = await browser.newContext();
    await context.grantPermissions(['local-network-access'], { origin: PAGES_ORIGIN });
    const page = await context.newPage();
    await page.goto(`${PAGES_ORIGIN}/laicai/`, { waitUntil: 'domcontentloaded', timeout: 30_000 });
    assert.equal(new URL(page.url()).origin, PAGES_ORIGIN);
    const result = await page.evaluate(async ({ base, code, request_id, revision }) => {
      const health = await fetch(`${base}/health`).then((res) => res.json());
      const paired = await fetch(`${base}/v1/pair`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code }) }).then((res) => res.json());
      const headers = { Authorization: `Bearer ${paired.token}`, 'Content-Type': 'application/json' };
      const status = await fetch(`${base}/v1/status`, { headers }).then((res) => res.json());
      await fetch(`${base}/v1/tests`, { method: 'POST', headers, body: JSON.stringify({ request_id, config_revision: revision }) });
      const tested = await fetch(`${base}/v1/tests/${request_id}`, { headers }).then((res) => res.json());
      await fetch(`${base}/v1/session`, { method: 'DELETE', headers });
      const revoked = await fetch(`${base}/v1/status`, { headers });
      return { health: health.status, provider: status.provider, state: tested.state, reply: tested.reply, revoked: revoked.status };
    }, { base: `http://127.0.0.1:${address.port}`, code: connector.pairingCode, request_id: randomUUID(), revision });
    assert.deepEqual(result, { health: 'ready', provider: 'TEST-fixture', state: 'completed', reply: '连接成功', revoked: 401 });
    assert.equal(calls, 1);
  } finally {
    await browser?.close(); await connector.close();
  }
});
