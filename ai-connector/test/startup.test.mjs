import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { createCodexRuntime, findCodex, invocationArgs, minimalEnvironment, MAX_OUTPUT_BYTES } from '../src/runtime.mjs';
import { configurationIsIsolated, openaiConnectionIsSelected } from '../src/runner.mjs';
import { ownedDirectory } from '../src/owned-directory.mjs';

// Uses the real pinned executable, an empty owned home and no credentials.
// Only initialize/config/read are sent: no thread, prompt, or model call exists.
test('native built-in OpenAI alias starts with strict config and preserves native auth routing', {
  skip: process.env.LAICAI_CODEX_STARTUP_TEST !== '1',
}, async () => {
  const owned = await ownedDirectory('laicai-startup-test-');
  let child;
  try {
    const home = join(owned.root, 'home'), directory = join(owned.root, 'work');
    await mkdir(home); await mkdir(directory);
    await writeFile(join(home, 'config.toml'), 'model="gpt-6.1-sol"\n[features]\nhooks=true\n'
      + '[hooks.state."owned/hooks.json:pre_tool_use:0:0"]\nenabled=true\ntrusted_hash="' + 'a'.repeat(64) + '"\n');
    const env = minimalEnvironment(process.env);
    for (const key of Object.keys(env)) if (/proxy|api_key|openai_(organization|project)/i.test(key)) delete env[key];
    env.CODEX_HOME = home;
    const executable = await findCodex();
    const plan = await createCodexRuntime({ env, executable }).inspect();
    assert.equal(plan.status.test_allowed, true);
    assert.equal(plan.codeHome, home);
    const sent = [], received = [];
    let config = null, size = 0, buffer = '', failure = null;
    const decoder = new StringDecoder('utf8');
    const exited = new Promise((resolveExit) => {
      child = spawn(plan.binary, invocationArgs(plan.connection, directory, {
        sqlite_home: owned.root, log_dir: owned.root,
      }), { cwd: directory, env: { ...plan.environment, CODEX_HOME: home, CODEX_SQLITE_HOME: owned.root },
        shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
      const stop = (code) => { failure ??= code; child.kill(); };
      const send = (value) => {
        sent.push(value.method);
        child.stdin.write(JSON.stringify(value) + '\n');
      };
      const timer = setTimeout(() => stop('NATIVE_STARTUP_TIMEOUT'), 10_000);
      child.stdout.on('data', (part) => {
        size += part.length;
        if (size > MAX_OUTPUT_BYTES) { stop('NATIVE_STARTUP_OUTPUT_LIMIT'); return; }
        buffer += decoder.write(part);
        let boundary;
        while ((boundary = buffer.indexOf('\n')) >= 0) {
          const line = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 1);
          if (!line.trim()) continue;
          try {
            const event = JSON.parse(line);
            if (event.error || event.method && event.id !== undefined) { stop('NATIVE_STARTUP_PROTOCOL'); return; }
            if (event.id === 1 && event.result) {
              received.push(1);
              send({ method: 'initialized' });
              send({ id: 2, method: 'config/read', params: { includeLayers: false } });
            } else if (event.id === 2 && event.result) {
              received.push(2); config = event.result.config;
              child.stdin.end();
            }
          } catch { stop('NATIVE_STARTUP_PROTOCOL'); }
        }
      });
      child.stderr.on('data', (part) => {
        size += part.length;
        if (size > MAX_OUTPUT_BYTES) stop('NATIVE_STARTUP_OUTPUT_LIMIT');
      });
      child.stdin.on('error', () => {});
      child.once('error', () => { failure ??= 'NATIVE_STARTUP_PROCESS'; });
      child.once('close', (code) => { clearTimeout(timer); resolveExit(code); });
      send({ id: 1, method: 'initialize', params: {
        clientInfo: { name: 'laicai_startup_regression', version: '0.2.0' }, capabilities: { experimentalApi: true },
      } });
    });
    assert.equal(await exited, 0, 'owned native startup must exit normally');
    assert.equal(failure, null);
    assert.deepEqual(sent, ['initialize', 'initialized', 'config/read']);
    assert.deepEqual(received, [1, 2]);
    assert.equal(configurationIsIsolated(config), true);
    assert.equal(config.features.hooks, false);
    assert.deepEqual(config.hooks.state, {
      'owned/hooks.json:pre_tool_use:0:0': { enabled: true, trusted_hash: 'a'.repeat(64) },
    });
    assert.equal(openaiConnectionIsSelected(config, plan.connection), true);
  } finally {
    await owned.remove();
  }
});
