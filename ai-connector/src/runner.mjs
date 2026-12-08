import { spawn } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { isDeepStrictEqual } from 'node:util';
import { ownedDirectory } from './owned-directory.mjs';
import { VERSION, TEST_PROMPT, MAX_OUTPUT_BYTES, DISABLED_FEATURES, HOOK_EVENTS, CODEX_OPENAI_TEST_PROVIDER, invocationArgs, RuntimeError } from './runtime.mjs';

function hooksAreIsolated(hooks) {
  const object = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
  if (!object(hooks)) return false;
  return Object.entries(hooks).every(([name, value]) => {
    if (HOOK_EVENTS.includes(name)) return Array.isArray(value) && value.length === 0;
    // Native 0.144.4 keeps passive enable/trust metadata beside event arrays.
    // It is not a handler; the separate features.hooks=false check remains required.
    if (name !== 'state' || !object(value)) return false;
    return Object.values(value).every((entry) => object(entry)
      && Object.entries(entry).every(([key, field]) => key === 'enabled' ? typeof field === 'boolean'
        : key === 'trusted_hash' && typeof field === 'string'));
  });
}

export function configurationIsIsolated(config) {
  const all = (value, predicate) => value && typeof value === 'object' && !Array.isArray(value) && Object.values(value).every(predicate);
  return config?.approval_policy === 'never' && config.sandbox_mode === 'read-only' && config.web_search === 'disabled'
    && DISABLED_FEATURES.every((key) => config.features?.[key] === false)
    && all(config.mcp_servers, (entry) => entry.enabled === false) && all(config.plugins, (entry) => entry.enabled === false)
    && hooksAreIsolated(config.hooks)
    && config.project_doc_max_bytes === 0 && config.developer_instructions === '' && config.instructions === ''
    && config.orchestrator?.skills?.enabled === false && config.orchestrator?.mcp?.enabled === false
    && config.skills?.include_instructions === false && config.skills?.bundled?.enabled === false;
}

/** The private OpenAI alias must retain the native authentication/endpoint defaults. */
export function openaiConnectionIsSelected(config, connection) {
  if (connection.provider !== 'openai') return true;
  const expected = connection.config.model_providers?.[CODEX_OPENAI_TEST_PROVIDER];
  const actual = config?.model_providers?.[CODEX_OPENAI_TEST_PROVIDER];
  return config?.model_provider === CODEX_OPENAI_TEST_PROVIDER
    && (connection.model === null || config.model === connection.model)
    && actual && typeof actual === 'object' && !Array.isArray(actual)
    && isDeepStrictEqual(Object.fromEntries(Object.entries(actual).filter(([, value]) => value !== null)), expected);
}

/** One private stdio app-server; no daemon, resume, shell shim or arbitrary prompt. */
export async function startCodexTest(plan, { timeout = 90_000, spawnProcess = spawn } = {}) {
  if (!plan.status.test_allowed) throw new RuntimeError('CODEX_TOOL_ISOLATION_UNVERIFIED');
  if (plan.verify && !await plan.verify()) return { result: Promise.resolve({ state: 'failed', reply: null, error_code: 'CONFIGURATION_CHANGED' }), cancel() {} };
  const owned = await ownedDirectory('laicai-ai-test-');
  const root = owned.root;
  const directory = join(root, 'work'); await mkdir(directory);
  let child, timer, stopReason = null, finalMessage = null, turnComplete = false, turnFinished = false, failed = false, size = 0, buffer = '';
  const decoder = new StringDecoder('utf8');
  let settled = false, threadId = null, turnSent = false;
  const result = new Promise((done) => {
    const stop = (reason) => { if (!stopReason) stopReason = reason; child?.kill(); };
    const finish = async (code) => {
      if (settled) return;
      settled = true; clearTimeout(timer);
      let value;
      if (stopReason) value = { state: stopReason === 'cancel' ? 'cancelled' : 'unknown', reply: null,
        error_code: stopReason === 'cancel' ? 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED' : stopReason === 'timeout' ? 'TEST_TIMEOUT' : 'CODEX_PROTOCOL_REJECTED' };
      else if (code === 0 && !failed && turnComplete && finalMessage === '连接成功') value = { state: 'completed', reply: '连接成功', error_code: null };
      else if (turnSent && (!turnFinished || code !== 0)) value = { state: 'unknown', reply: null, error_code: 'TEST_OUTCOME_UNKNOWN' };
      else value = { state: 'failed', reply: null, error_code: turnSent ? 'CODEX_TEST_FAILED' : 'CODEX_ISOLATION_REJECTED' };
      try { await owned.remove(); } catch { /* Never remove any unverified or user runtime directory. */ }
      done(value);
    };
    try {
      child = spawnProcess(plan.binary, invocationArgs(plan.connection, directory, { sqlite_home: root, log_dir: root }), {
        cwd: directory, env: { ...plan.environment, CODEX_HOME: plan.codeHome, CODEX_SQLITE_HOME: root },
        shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
      });
      const send = (value) => { if (!settled && !stopReason) child.stdin.write(JSON.stringify(value) + '\n'); };
      const consume = async (event) => {
        if (event.error) { failed = true; child.stdin.end(); return; }
        // No server-initiated approval, tool invocation or authentication request is accepted.
        if (event.method && event.id !== undefined) { stop('protocol'); return; }
        if (event.id === 1 && event.result) {
          send({ method: 'initialized' });
          send({ id: 2, method: 'config/read', params: { includeLayers: false } });
        } else if (event.id === 2 && event.result) {
          if (!configurationIsIsolated(event.result.config) || !openaiConnectionIsSelected(event.result.config, plan.connection)) {
            failed = true; child.stdin.end(); return;
          }
          send({ id: 3, method: 'thread/start', params: { cwd: directory, environments: [], runtimeWorkspaceRoots: [],
            dynamicTools: [], selectedCapabilityRoots: [], ephemeral: true, approvalPolicy: 'never', sandbox: 'read-only',
            baseInstructions: 'Reply only with 连接成功. Do not call any tools.', developerInstructions: '', config: {} } });
        } else if (event.id === 3 && event.result) {
          const info = event.result;
          if (typeof info.thread?.id !== 'string' || !Array.isArray(info.instructionSources) || info.instructionSources.length !== 0
            || (plan.verify && !await plan.verify())) { failed = true; child.stdin.end(); return; }
          threadId = info.thread.id; turnSent = true;
          send({ id: 4, method: 'turn/start', params: { threadId, input: [{ type: 'text', text: TEST_PROMPT }], environments: [] } });
        } else if (event.method === 'item/started' || event.method === 'item/completed') {
          const item = event.params?.item;
          if (!item || !['userMessage', 'agentMessage', 'reasoning'].includes(item.type)) { stop('tool'); return; }
          if (event.method === 'item/completed' && item.type === 'agentMessage') finalMessage = typeof item.text === 'string' ? item.text.trim() : null;
        } else if (event.method === 'turn/completed') {
          turnFinished = ['completed', 'failed', 'interrupted'].includes(event.params?.turn?.status) && event.params.threadId === threadId;
          turnComplete = turnFinished && event.params.turn.status === 'completed';
          child.stdin.end();
        } else if (event.method === 'error') { failed = true; child.stdin.end(); }
      };
      let chain = Promise.resolve();
      child.stdout.on('data', (part) => {
        size += part.length;
        if (size > MAX_OUTPUT_BYTES) { stop('output'); return; }
        buffer += decoder.write(part); let boundary;
        while ((boundary = buffer.indexOf('\n')) >= 0) {
          const line = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 1);
          if (!line.trim()) continue;
          try { const event = JSON.parse(line); chain = chain.then(() => consume(event)).catch(() => stop('protocol')); }
          catch { stop('protocol'); }
        }
      });
      // Diagnostics may contain credentials or arbitrary provider text: only count and discard.
      child.stderr.on('data', (part) => { size += part.length; if (size > MAX_OUTPUT_BYTES) stop('output'); });
      child.once('error', () => { failed = true; });
      child.once('close', (code) => { void chain.finally(() => finish(code)); });
      child.stdin.on('error', () => {});
      send({ id: 1, method: 'initialize', params: { clientInfo: { name: 'laicai_local_connector', version: VERSION }, capabilities: { experimentalApi: true } } });
      timer = setTimeout(() => stop('timeout'), timeout);
    } catch { failed = true; void finish(null); }
  });
  return { result, cancel() { if (!settled && !stopReason) { stopReason = 'cancel'; child?.kill(); } } };
}
