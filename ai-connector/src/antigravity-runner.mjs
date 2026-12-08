import { spawn } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { ownedDirectory } from './owned-directory.mjs';
import { MAX_OUTPUT_BYTES, RuntimeError, VERSION } from './runtime.mjs';

/** A connection/authentication handshake only: never sends a prompt or accepts any tool call. */
export async function startAntigravityConnection(plan, { timeout = 90_000, spawnProcess = spawn } = {}) {
  if (!plan.status.test_allowed) throw new RuntimeError('ANTIGRAVITY_CONNECTION_UNAVAILABLE');
  if (plan.verify && !await plan.verify()) return { result: Promise.resolve({ state: 'failed', reply: null, error_code: 'CONFIGURATION_CHANGED' }), cancel() {} };
  const owned = await ownedDirectory('laicai-antigravity-connect-');
  const directory = join(owned.root, 'work'); await mkdir(directory);
  let child, timer, settled = false, stopping = null, failure = null, stage = 0, session = null, observedSession = null, connected = false, total = 0, buffer = '';
  const decoder = new StringDecoder('utf8');
  let stopOwned = () => {};
  const result = new Promise((done) => {
    const stop = (reason) => {
      if (settled || stopping) return;
      stopping = reason; child?.kill();
    };
    stopOwned = stop;
    const finish = async (code) => {
      if (settled) return;
      settled = true; clearTimeout(timer);
      let value;
      if (stopping) value = { state: stopping === 'cancel' ? 'cancelled' : 'unknown', reply: null,
        error_code: stopping === 'cancel' ? 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED' : stopping === 'timeout' ? 'TEST_TIMEOUT' : 'ANTIGRAVITY_PROTOCOL_REJECTED' };
      else if (failure) value = { state: 'failed', reply: null, error_code: failure };
      else if (connected && code === 0) value = { state: 'completed', reply: '连接成功', error_code: null };
      else value = { state: 'unknown', reply: null, error_code: 'TEST_OUTCOME_UNKNOWN' };
      try { await owned.remove(); } catch { /* Leave an unconfirmed owned directory instead of guessing cleanup. */ }
      done(value);
    };
    try {
      child = spawnProcess(plan.binary, ['acp', '--include-default-customizations=false', '--disable-telemetry', '--log-file', join(owned.root, 'acp.log')], {
        cwd: directory, env: plan.environment, shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
      });
      const send = (value) => { if (!settled && !stopping) child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...value }) + '\n'); };
      const consume = (event) => {
        if (!event || typeof event !== 'object' || Array.isArray(event) || event.jsonrpc !== '2.0') { stop('protocol'); return; }
        // A server may not ask this connection test to read files, execute tools, authenticate or call a model.
        if (event.method) {
          const metadata = ['session_info_update', 'available_commands_update', 'current_mode_update', 'config_option_update'];
          const id = event.params?.sessionId;
          if (event.id !== undefined || event.method !== 'session/update' || ![2, 3].includes(stage) ||
            typeof id !== 'string' || !/^[A-Za-z0-9_.:-]{1,200}$/.test(id) ||
            !metadata.includes(event.params?.update?.sessionUpdate) ||
            (session !== null && session !== id) || (observedSession !== null && observedSession !== id)) { stop('protocol'); return; }
          observedSession = id; // Metadata is discarded; it cannot become output or trigger a prompt.
          return;
        }
        if (event.id !== stage || ![1, 2, 3].includes(stage)) { stop('protocol'); return; }
        if (event.error) {
          failure = event.error.code === -32000 && event.error.message === 'Authentication required' ? 'ANTIGRAVITY_AUTH_REQUIRED' : 'ANTIGRAVITY_CONNECTION_FAILED';
          child.stdin.end(); return;
        }
        if (!event.result || typeof event.result !== 'object') { stop('protocol'); return; }
        if (stage === 1) {
          const value = event.result;
          if (value.protocolVersion !== 1 || value.agentInfo?.name !== 'Antigravity ACP Server' || value.agentInfo.version !== plan.status.version ||
            !value.agentCapabilities?.sessionCapabilities?.close) { stop('protocol'); return; }
          stage = 2;
          send({ id: 2, method: 'session/new', params: { cwd: directory, mcpServers: [] } });
        } else if (stage === 2) {
          session = event.result.sessionId;
          if (typeof session !== 'string' || !/^[A-Za-z0-9_.:-]{1,200}$/.test(session) || (observedSession !== null && observedSession !== session)) { stop('protocol'); return; }
          stage = 3;
          send({ id: 3, method: 'session/close', params: { sessionId: session } });
        } else {
          connected = true; stage = 4; child.stdin.end();
        }
      };
      child.stdout.on('data', (part) => {
        total += part.length;
        if (total > MAX_OUTPUT_BYTES) { stop('output'); return; }
        buffer += decoder.write(part);
        let boundary;
        while ((boundary = buffer.indexOf('\n')) >= 0 && !stopping) {
          const line = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 1);
          if (!line.trim()) continue;
          try { consume(JSON.parse(line)); } catch { stop('protocol'); }
        }
      });
      child.stderr.on('data', (part) => { total += part.length; if (total > MAX_OUTPUT_BYTES) stop('output'); });
      child.stdin.on('error', () => { stop('protocol'); });
      child.once('error', () => { failure = 'ANTIGRAVITY_CONNECTION_FAILED'; });
      child.once('close', (code) => { if (buffer.trim()) failure = 'ANTIGRAVITY_PROTOCOL_REJECTED'; void finish(code); });
      timer = setTimeout(() => stop('timeout'), timeout);
      stage = 1;
      send({ id: 1, method: 'initialize', params: { protocolVersion: 1, clientInfo: { name: 'laicai-connector', version: VERSION },
        clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false } } });
    } catch { failure = 'ANTIGRAVITY_CONNECTION_FAILED'; void finish(null); }
  });
  return { result, cancel() { stopOwned('cancel'); } };
}
