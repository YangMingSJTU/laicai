import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { ownedDirectory } from '../src/owned-directory.mjs';
import { ANTIGRAVITY_VERSION, antigravityEnvironment, createAntigravityRuntime, findAntigravity, inspectAntigravitySettings } from '../src/antigravity-runtime.mjs';

test('Antigravity environment drops executable injection and unrelated credentials', () => {
  assert.deepEqual(antigravityEnvironment({ PATH: 'native', USERPROFILE: 'private-home', GEMINI_API_KEY: 'TEST', NODE_OPTIONS: 'PRIVATE', OPENAI_API_KEY: 'PRIVATE', AGY_OVERRIDE: 'PRIVATE' }),
    { PATH: 'native', USERPROFILE: 'private-home', GEMINI_API_KEY: 'TEST' });
});

test('default Windows native location is supported, but shell wrappers are rejected', async () => {
  const owned = await ownedDirectory('laicai-antigravity-test-');
  try {
    await mkdir(join(owned.root, 'agy', 'bin'), { recursive: true });
    const binary = join(owned.root, 'agy', 'bin', 'agy.exe'); await writeFile(binary, 'TEST native');
    assert.equal(await findAntigravity({ env: { LOCALAPPDATA: owned.root }, platform: 'win32' }), binary);
    await writeFile(join(owned.root, 'agy.cmd'), 'TEST wrapper');
    await assert.rejects(findAntigravity({ env: {}, executable: join(owned.root, 'agy.cmd'), platform: 'win32' }), { code: 'ANTIGRAVITY_NOT_FOUND' });
  } finally { await owned.remove(); }
});

test('connection preflight does not read tokens and declines startup extensions or shell settings', async () => {
  const owned = await ownedDirectory('laicai-antigravity-test-');
  try {
    const base = join(owned.root, '.gemini'); await mkdir(join(base, 'antigravity-cli'), { recursive: true });
    await writeFile(join(base, 'oauth_creds.json'), 'must not parse private credentials');
    assert.equal((await inspectAntigravitySettings(owned.root)).model, null);
    const settings = join(base, 'antigravity-cli', 'settings.json');
    await writeFile(settings, JSON.stringify({ model: 'Gemini 4 Hydrogen', modelProvider: 'gemini' }));
    assert.equal((await inspectAntigravitySettings(owned.root)).model, 'Gemini 4 Hydrogen');
    for (const value of [{ statusLine: { command: 'PRIVATE' } }, { auth: { type: 'oauth-personal', token: 'PRIVATE' } }, { modelProvider: 'unknown' }]) {
      await writeFile(settings, JSON.stringify(value));
      await assert.rejects(inspectAntigravitySettings(owned.root), { code: 'ANTIGRAVITY_CONFIG_UNSUPPORTED' });
    }
    await writeFile(settings, '{}');
    await mkdir(join(base, 'config')); await writeFile(join(base, 'config', 'hooks.json'), 'PRIVATE NEVER PARSE');
    await assert.rejects(inspectAntigravitySettings(owned.root), { code: 'ANTIGRAVITY_CONFIG_UNSUPPORTED' });
  } finally { await owned.remove(); }
});

test('native version and capability checks produce an opaque revision that changes with config', async () => {
  const owned = await ownedDirectory('laicai-antigravity-test-');
  try {
    const binary = join(owned.root, 'agy.exe'); await writeFile(binary, 'TEST native');
    let version = ANTIGRAVITY_VERSION;
    const spawnProcess = (_binary, args) => {
      const child = new EventEmitter(); child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.kill = () => {};
      setImmediate(() => { child.stdout.write(args[0] === '--version' ? version : '--include-default-customizations --disable-telemetry --log-file'); child.emit('close', 0); });
      return child;
    };
    const runtime = createAntigravityRuntime({ env: { USERPROFILE: owned.root, GEMINI_API_KEY: 'PRIVATE_TEST_KEY' }, executable: binary, spawnProcess });
    const first = await runtime.inspect();
    assert.equal(first.status.runtime, 'antigravity'); assert.equal(first.status.test_kind, 'connection'); assert.equal(first.status.test_allowed, true);
    assert.match(first.status.config_revision, /^[a-f0-9]{64}$/); assert.equal(await first.verify(), true);
    assert.ok(!JSON.stringify(first.status).includes('PRIVATE_TEST_KEY')); assert.ok(!JSON.stringify(first.status).includes(owned.root));
    await mkdir(join(owned.root, '.gemini', 'antigravity-cli'), { recursive: true });
    await writeFile(join(owned.root, '.gemini', 'antigravity-cli', 'settings.json'), '{"model":"TEST-model"}');
    assert.equal(await first.verify(), false);
    version = '99.0.0'; assert.equal((await runtime.inspect()).status.reason_code, 'ANTIGRAVITY_VERSION_UNSUPPORTED');
  } finally { await owned.remove(); }
});

test('missing installation is an explicit sanitized unavailable status', async () => {
  const status = (await createAntigravityRuntime({ env: {}, executable: 'C:/not-installed/TEST-agy.exe' }).inspect()).status;
  assert.equal(status.detected, false); assert.equal(status.test_allowed, false); assert.equal(status.reason_code, 'ANTIGRAVITY_NOT_FOUND');
});
