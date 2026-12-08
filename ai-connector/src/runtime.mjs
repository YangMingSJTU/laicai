import { startCodexTest } from './runner.mjs';
import { spawn } from 'node:child_process';
import { createHmac, randomBytes } from 'node:crypto';
import { lstat, readFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { delimiter, isAbsolute, join, resolve } from 'node:path';
import { parse } from 'smol-toml';

export const VERSION = '0.2.0';
export const CODEX_VERSION = '0.144.4';
export const CODEX_OPENAI_TEST_PROVIDER = 'laicai_openai_test';
export const TEST_PROMPT = '只回复连接成功';
export const MAX_OUTPUT_BYTES = 128 * 1024;
export const HOOK_EVENTS = Object.freeze(['PreToolUse', 'PermissionRequest', 'PostToolUse', 'PreCompact', 'PostCompact',
  'SessionStart', 'UserPromptSubmit', 'SubagentStart', 'SubagentStop', 'Stop']);
export const DISABLED_FEATURES = Object.freeze([
  'shell_tool', 'shell_snapshot', 'unified_exec', 'apps', 'browser_use',
  'browser_use_external', 'browser_use_full_cdp_access', 'computer_use',
  'in_app_browser', 'hooks', 'plugins', 'remote_plugin', 'memories', 'multi_agent',
  'multi_agent_v2', 'image_generation', 'code_mode', 'code_mode_host',
  'skill_mcp_dependency_install', 'workspace_dependencies', 'tool_suggest',
  'goals', 'realtime_conversation', 'current_time_reminder', 'auth_elicitation',
  'request_permissions_tool', 'default_mode_request_user_input', 'artifact', 'remote_control', 'network_proxy',
]);
const MODEL = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$/;
const PROVIDER = /^[A-Za-z0-9_-]{1,80}$/;
const ENV_KEY = /^[A-Z_][A-Z0-9_]{0,100}$/;
const ALLOWED_PROVIDER = new Set([
  'name', 'base_url', 'env_key', 'wire_api', 'requires_openai_auth',
  'request_max_retries', 'stream_max_retries', 'stream_idle_timeout_ms',
  'supports_websockets',
]);

export class RuntimeError extends Error {
  constructor(code) { super(code); this.code = code; }
}
const requireValue = (value, code = 'CODEX_CONFIG_UNSUPPORTED') => {
  if (!value) throw new RuntimeError(code);
};
const object = (value) => value && typeof value === 'object' && !Array.isArray(value);
function cleanUrl(value) {
  requireValue(typeof value === 'string' && value.length <= 1000);
  const url = new URL(value);
  requireValue(!url.username && !url.password && !url.search && !url.hash);
  requireValue(url.protocol === 'https:' || (url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)));
  requireValue(!/[\x00-\x20\x7f]/.test(value));
  return value;
}

/** Parse only connection fields; instructions, tools, hooks and arbitrary headers never propagate. */
export function selectedConnection(raw) {
  let input;
  try { input = parse(raw); } catch { throw new RuntimeError('CODEX_CONFIG_UNSUPPORTED'); }
  requireValue(object(input));
  requireValue(input.profile === undefined, 'CODEX_PROFILE_UNSUPPORTED');
  requireValue(['model_instructions_file', 'experimental_thread_config_endpoint', 'model_catalog_json',
    'experimental_compact_prompt_file', 'experimental_thread_store_endpoint', 'openai_base_url', 'chatgpt_base_url']
    .every((key) => input[key] === undefined), 'CODEX_INSTRUCTION_CONFIG_UNSUPPORTED');
  const provider = input.model_provider ?? 'openai';
  const model = input.model ?? null;
  requireValue(typeof provider === 'string' && PROVIDER.test(provider));
  requireValue(model === null || (typeof model === 'string' && MODEL.test(model)));
  requireValue(input.model_providers === undefined || object(input.model_providers));
  // Native 0.144.4 reserves built-in IDs. Never rewrite one or merge inherited
  // authentication/routing fields into the connector's private bounded alias.
  requireValue(['openai', 'ollama', 'lmstudio', CODEX_OPENAI_TEST_PROVIDER]
    .every((key) => !Object.hasOwn(input.model_providers ?? {}, key)));
  const config = { model_provider: provider };
  if (model !== null) config.model = model;
  if (input.cli_auth_credentials_store !== undefined) {
    requireValue(['file', 'keyring', 'auto'].includes(input.cli_auth_credentials_store));
    config.cli_auth_credentials_store = input.cli_auth_credentials_store;
  }
  const selected = input.model_providers?.[provider];
  requireValue(selected === undefined ? provider === 'openai' : object(selected));
  let environmentKey = null;
  if (selected !== undefined) {
    requireValue(Object.keys(selected).every((key) => ALLOWED_PROVIDER.has(key)));
    const next = {};
    requireValue(typeof selected.name === 'string' && selected.name.length > 0 && selected.name.length <= 80 && !/[\x00-\x1f\x7f]/.test(selected.name), 'CODEX_CONFIG_UNSUPPORTED');
    next.name = selected.name;
    if (selected.base_url !== undefined) next.base_url = cleanUrl(selected.base_url);
    if (selected.env_key !== undefined) {
      requireValue(typeof selected.env_key === 'string' && ENV_KEY.test(selected.env_key));
      environmentKey = selected.env_key;
      next.env_key = selected.env_key;
    }
    if (selected.wire_api !== undefined) {
      requireValue(selected.wire_api === 'responses');
      next.wire_api = selected.wire_api;
    }
    if (selected.requires_openai_auth !== undefined) {
      requireValue(typeof selected.requires_openai_auth === 'boolean');
      next.requires_openai_auth = selected.requires_openai_auth;
    }
    // A connector test is one bounded attempt, not the user's general failover/retry workflow.
    next.request_max_retries = 0;
    next.stream_max_retries = 0;
    next.stream_idle_timeout_ms = 60_000;
    next.supports_websockets = false;
    config.model_providers = { [provider]: next };
  } else {
    // Same native OpenAI auth and auth-dependent endpoint selection; only the
    // local registry ID and bounded transport settings differ from the built-in.
    config.model_provider = CODEX_OPENAI_TEST_PROVIDER;
    config.model_providers = { [CODEX_OPENAI_TEST_PROVIDER]: { name: 'OpenAI', wire_api: 'responses', requires_openai_auth: true,
      http_headers: { version: CODEX_VERSION },
      env_http_headers: { 'OpenAI-Organization': 'OPENAI_ORGANIZATION', 'OpenAI-Project': 'OPENAI_PROJECT' },
      request_max_retries: 0, stream_max_retries: 0, stream_idle_timeout_ms: 60_000, supports_websockets: false } };
  }
  if (input.model_reasoning_effort !== undefined) {
    requireValue(['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'].includes(input.model_reasoning_effort));
    config.model_reasoning_effort = input.model_reasoning_effort;
  }
  const disabledMcp = {}, disabledPlugins = {};
  for (const [source, target] of [[input.mcp_servers, disabledMcp], [input.plugins, disabledPlugins]]) {
    requireValue(source === undefined || object(source));
    for (const key of Object.keys(source ?? {})) {
      requireValue(/^[A-Za-z0-9_@./-]{1,160}$/.test(key));
      target[key] = { enabled: false };
    }
  }
  return { provider, model, config, environmentKey, disabledMcp, disabledPlugins };
}

function toml(value) {
  if (typeof value === 'string') return JSON.stringify(value);
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (Array.isArray(value)) return `[${value.map(toml).join(',')}]`;
  return `{${Object.entries(value).map(([key, child]) => `${JSON.stringify(key)}=${toml(child)}`).join(',')}}`;
}

export function isolatedSettings(connection, extra = {}) {
  const settings = {
    ...connection.config,
    ...extra,
    approval_policy: 'never', sandbox_mode: 'read-only',
    features: Object.fromEntries(DISABLED_FEATURES.map((name) => [name, false])),
    mcp_servers: connection.disabledMcp ?? {}, plugins: connection.disabledPlugins ?? {},
    hooks: Object.fromEntries(HOOK_EVENTS.map((key) => [key, []])), web_search: 'disabled',
    instructions: '', developer_instructions: '',
    otel: { exporter: 'none', trace_exporter: 'none', metrics_exporter: 'none', log_user_prompt: false },
    skills: { include_instructions: false, bundled: { enabled: false } },
    orchestrator: { skills: { enabled: false }, mcp: { enabled: false } },
    project_doc_max_bytes: 0, project_doc_fallback_filenames: [],
    shell_environment_policy: { inherit: 'none' },
    include_apps_instructions: false,
    notify: [], analytics: { enabled: false }, feedback: { enabled: false },
    history: { persistence: 'none' },
    check_for_update_on_startup: false,
  };
  return settings;
}

export function invocationArgs(connection, directory, extra = {}) {
  return ['app-server', '--listen', 'stdio://', '--strict-config',
    ...Object.entries(isolatedSettings(connection, extra)).flatMap(([key, value]) => ['-c', `${key}=${toml(value)}`])];
}

export function minimalEnvironment(env, environmentKey) {
  const keep = new Set(['PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'USERPROFILE', 'HOME',
    'APPDATA', 'LOCALAPPDATA', 'CODEX_HOME', 'HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY', 'NO_PROXY',
    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_ORGANIZATION', 'OPENAI_PROJECT']);
  if (environmentKey) keep.add(environmentKey.toUpperCase());
  const result = {};
  for (const [key, value] of Object.entries(env)) if (keep.has(key.toUpperCase()) && typeof value === 'string') result[key] = value;
  return result;
}

async function regular(path, cap = 1024 * 1024) {
  const before = await lstat(path);
  requireValue(before.isFile() && !before.isSymbolicLink() && before.size <= cap, 'CODEX_CONFIG_UNSUPPORTED');
  const bytes = await readFile(path);
  const after = await lstat(path);
  requireValue(before.ino === after.ino && before.size === after.size && before.mtimeMs === after.mtimeMs, 'CODEX_CONFIG_CHANGED');
  return bytes;
}

export async function findCodex({ env = process.env, platform = process.platform, executable } = {}) {
  const candidates = [];
  if (executable) {
    requireValue(isAbsolute(executable), 'CODEX_NOT_FOUND');
    candidates.push(executable);
  } else {
    if (platform === 'win32' && env.APPDATA) {
      const arch = process.arch === 'arm64' ? 'arm64' : 'x64';
      const triple = process.arch === 'arm64' ? 'aarch64-pc-windows-msvc' : 'x86_64-pc-windows-msvc';
      candidates.push(join(env.APPDATA, 'npm/node_modules/@openai/codex/node_modules/@openai', `codex-win32-${arch}`, 'vendor', triple, 'bin/codex.exe'));
    }
    for (const part of (env.PATH ?? env.Path ?? '').split(delimiter).filter(Boolean)) candidates.push(join(part, platform === 'win32' ? 'codex.exe' : 'codex'));
  }
  for (const candidate of candidates.slice(0, 100)) {
    try {
      const stat = await lstat(candidate);
      if (stat.isFile() && !stat.isSymbolicLink()) return resolve(candidate);
    } catch { /* The default installation may be absent; never render a path from an error. */ }
  }
  throw new RuntimeError('CODEX_NOT_FOUND');
}

function boundedRun(executable, args, options, timeout = 5000) {
  return new Promise((resolveRun, reject) => {
    let output = '', size = 0, failure = false;
    const child = spawn(executable, args, { ...options, shell: false, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] });
    const timer = setTimeout(() => { failure = true; child.kill(); }, timeout);
    child.stdout.on('data', (part) => {
      size += part.length;
      if (size > MAX_OUTPUT_BYTES) { failure = true; child.kill(); } else output += part.toString('utf8');
    });
    child.once('error', () => { failure = true; });
    child.once('close', (code) => {
      clearTimeout(timer);
      if (failure || code !== 0) reject(new RuntimeError('CODEX_DETECTION_FAILED'));
      else resolveRun(output);
    });
  });
}

export function createCodexRuntime({ env = process.env, executable, capabilityVerified = true } = {}) {
  const salt = randomBytes(32);
  async function inspect() {
    let detected = false, version = null, provider = null, model = null;
    try {
      const binary = await findCodex({ env, executable });
      const safeEnv = minimalEnvironment(env);
      const found = (await boundedRun(binary, ['--version'], { env: safeEnv })).trim();
      const match = /^codex-cli (\d+\.\d+\.\d+)$/.exec(found);
      requireValue(match, 'CODEX_VERSION_UNSUPPORTED');
      version = match[1]; detected = true;
      requireValue(version === CODEX_VERSION, 'CODEX_VERSION_UNSUPPORTED');
      const codeHome = env.CODEX_HOME ? resolve(env.CODEX_HOME) : join(env.USERPROFILE ?? env.HOME ?? homedir(), '.codex');
      let raw = '';
      try { raw = new TextDecoder('utf-8', { fatal: true }).decode(await regular(join(codeHome, 'config.toml'))); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
      const connection = selectedConnection(raw);
      provider = connection.provider; model = connection.model;
      const revision = createHmac('sha256', salt).update(JSON.stringify({ version, raw })).digest('hex');
      const status = { runtime: 'codex', detected, version, provider, model, config_revision: revision,
        test_allowed: capabilityVerified, reason_code: capabilityVerified ? null : 'CODEX_TOOL_ISOLATION_UNVERIFIED' };
      return { status, binary, connection, environment: minimalEnvironment(env, connection.environmentKey), codeHome,
        verify: async () => (await inspect()).status.config_revision === revision };
    } catch (error) {
      return { status: { runtime: 'codex', detected, version, provider, model, config_revision: null,
        test_allowed: false, reason_code: error instanceof RuntimeError ? error.code : 'CODEX_DETECTION_FAILED' } };
    }
  }
  return { inspect, start: startCodexTest };
}

export { startCodexTest } from './runner.mjs';
