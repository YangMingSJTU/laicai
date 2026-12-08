import { spawn } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { ownedDirectory } from './owned-directory.mjs';
import { MAX_OUTPUT_BYTES, RuntimeError, VERSION } from './runtime.mjs';
import { qoderInvocationArgs } from './qoder-runtime.mjs';

const object = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const sessionId = (value) => typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,200}$/.test(value);

/** Authenticate a fresh native ACP session and close it; never sends a prompt or a tool response. */
export async function startQoderConnection(plan, { timeout = 90_000, spawnProcess = spawn } = {}) {
  if (!plan.status.test_allowed) throw new RuntimeError('QODER_CONNECTION_UNAVAILABLE');
  if (plan.verify && !await plan.verify()) return { result: Promise.resolve({ state: 'failed', reply: null, error_code: 'CONFIGURATION_CHANGED' }), cancel() {} };
  const owned = await ownedDirectory('laicai-qoder-connect-');
  const directory = join(owned.root, 'work'); await mkdir(directory);
  let child, timer, settled = false, stopping = null, failure = null, stage = 0, session = null, observedSession = null;
  let connected = false, total = 0, buffer = '', nativeError = false, rejected = false;
  const decoder = new StringDecoder('utf8');
  let stopOwned = () => {};
  const result = new Promise((done) => {
    const stop = (reason) => {
      if (settled || stopping) return;
      stopping = reason; child?.kill();
    };
    stopOwned = stop;
    const finish = async () => {
      if (settled) return;
      settled = true; clearTimeout(timer);
      let value;
      if (stopping && !['verified', 'failed'].includes(stopping)) value = { state: stopping === 'cancel' ? 'cancelled' : 'unknown', reply: null,
        error_code: stopping === 'cancel' ? 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED' : stopping === 'timeout' ? 'TEST_TIMEOUT' : 'QODER_PROTOCOL_REJECTED' };
      else if (nativeError || rejected || buffer.trim()) value = { state: 'unknown', reply: null, error_code: 'QODER_PROTOCOL_REJECTED' };
      else if (failure) value = { state: 'failed', reply: null, error_code: failure };
      else if (connected && stopping === 'verified') value = { state: 'completed', reply: '连接成功', error_code: null };
      else value = { state: 'unknown', reply: null, error_code: 'TEST_OUTCOME_UNKNOWN' };
      // A completed result requires the original process's close event and verified owned cleanup.
      try { await owned.remove(); } catch { value = { state: 'unknown', reply: null, error_code: 'QODER_CLEANUP_UNCONFIRMED' }; }
      done(value);
    };
    try {
      child = spawnProcess(plan.binary, qoderInvocationArgs(plan), { cwd: directory,
        env: { ...plan.environment, QODER_CONFIG_DIR: plan.configHome }, shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
      const send = (value) => { if (!settled && !stopping) child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...value }) + '\n'); };
      const consume = (event) => {
        if (!object(event) || event.jsonrpc !== '2.0') { stop('protocol'); return; }
        if (event.method !== undefined) {
          const metadata = ['session_info_update', 'available_commands_update', 'current_mode_update', 'config_option_update'];
          const id = event.params?.sessionId;
          if (event.id !== undefined || event.method !== 'session/update' || ![2, 3].includes(stage) || !sessionId(id) ||
            !metadata.includes(event.params?.update?.sessionUpdate) ||
            (session !== null && session !== id) || (observedSession !== null && observedSession !== id)) { stop('protocol'); return; }
          observedSession = id; return; // Never expose metadata or let it trigger a request.
        }
        if (event.id !== stage || ![1, 2, 3].includes(stage) || ('result' in event) === ('error' in event)) { stop('protocol'); return; }
        if (event.error) {
          const authMessage = typeof event.error.message === 'string' &&
            (event.error.message === 'Authentication required' || event.error.message.startsWith('Authentication required: '));
          failure = stage === 2 && event.error.code === -32000 && authMessage ? 'QODER_AUTH_REQUIRED' : 'QODER_CONNECTION_FAILED';
          child.stdin.end(); stop('failed'); return;
        }
        if (!object(event.result)) { stop('protocol'); return; }
        if (stage === 1) {
          const value = event.result;
          if (value.protocolVersion !== 1 || value.agentInfo?.name !== 'qoder-cli' || value.agentInfo.version !== plan.status.version ||
            !value.agentCapabilities?.sessionCapabilities?.close || !Array.isArray(value.authMethods) ||
            !value.authMethods.some((method) => method.id === 'qodercli-login')) { stop('protocol'); return; }
          stage = 2; send({ id: 2, method: 'session/new', params: { cwd: directory, mcpServers: [] } });
        } else if (stage === 2) {
          session = event.result.sessionId;
          if (!sessionId(session) || (observedSession !== null && observedSession !== session)) { stop('protocol'); return; }
          stage = 3; send({ id: 3, method: 'session/close', params: { sessionId: session } });
        } else {
          connected = true; stage = 4; child.stdin.end();
          // Qoder 1.1.107 ACP stays resident after EOF. This is an owned stop, not a graceful-exit claim.
          stop('verified');
        }
      };
      child.stdout.on('data', (part) => {
        total += part.length;
        if (total > MAX_OUTPUT_BYTES) { rejected = true; stop('output'); return; }
        buffer += decoder.write(part);
        let boundary;
        while ((boundary = buffer.indexOf('\n')) >= 0 && !stopping) {
          const line = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 1);
          if (!line.trim()) continue;
          try { consume(JSON.parse(line)); } catch { stop('protocol'); }
        }
      });
      child.stderr.on('data', (part) => { total += part.length; if (total > MAX_OUTPUT_BYTES) { rejected = true; stop('output'); } });
      child.stdin.on('error', () => { if (!stopping) stop('protocol'); });
      child.once('error', () => { nativeError = true; });
      child.once('close', () => { buffer += decoder.end(); void finish(); });
      timer = setTimeout(() => stop('timeout'), timeout);
      stage = 1;
      send({ id: 1, method: 'initialize', params: { protocolVersion: 1, clientInfo: { name: 'laicai-connector', version: VERSION },
        clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false } } });
    } catch { failure = 'QODER_CONNECTION_FAILED'; void finish(); }
  });
  return { result, cancel() { stopOwned('cancel'); } };
}
