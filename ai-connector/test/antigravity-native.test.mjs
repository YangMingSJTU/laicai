import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { ownedDirectory } from '../src/owned-directory.mjs';
import { createAntigravityRuntime } from '../src/antigravity-runtime.mjs';

test('official Antigravity native ACP rejects an isolated unauthenticated session without any model prompt', {
  skip: !process.env.LAICAI_ANTIGRAVITY_NATIVE,
}, async () => {
  const owned = await ownedDirectory('laicai-antigravity-wire-');
  try {
    const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => ['PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP'].includes(key.toUpperCase())));
    Object.assign(env, { HOME: owned.root, USERPROFILE: owned.root, APPDATA: join(owned.root, 'roaming'), LOCALAPPDATA: join(owned.root, 'local') });
    await mkdir(env.APPDATA); await mkdir(env.LOCALAPPDATA);
    const runtime = createAntigravityRuntime({ env, executable: process.env.LAICAI_ANTIGRAVITY_NATIVE });
    const plan = await runtime.inspect();
    assert.equal(plan.status.test_allowed, true);
    assert.equal(plan.status.test_kind, 'connection');
    const handle = await runtime.start(plan);
    assert.deepEqual(await handle.result, { state: 'failed', reply: null, error_code: 'ANTIGRAVITY_AUTH_REQUIRED' });
  } finally { await owned.remove(); }
});
