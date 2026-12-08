import { spawn } from 'node:child_process';
import { createHash, createHmac, randomBytes } from 'node:crypto';
import { lstat, readFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { delimiter, isAbsolute, join, resolve } from 'node:path';
import { RuntimeError, MAX_OUTPUT_BYTES } from './runtime.mjs';
import { startQoderConnection } from './qoder-runner.mjs';

export const QODER_VERSION = '1.1.107';
const MODEL = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$/;
const REQUIRED_FLAGS = ['--tools', '--disallowed-tools', '--strict-mcp-config', '--mcp-config',
  '--setting-sources', '--settings', '--no-session-persistence', '--permission-mode', '--model', '--config-dir'];
const object = (value) => value && typeof value === 'object' && !Array.isArray(value);
const requireValue = (value, code = 'QODER_CONFIG_UNSUPPORTED') => { if (!value) throw new RuntimeError(code); };

/** Keep authentication in the native runtime. No PAT, SDK payload, hook, prompt or Node injection is inherited. */
export function qoderEnvironment(env) {
  const allowed = new Set(['PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'HOME', 'USERPROFILE',
    'APPDATA', 'LOCALAPPDATA', 'QODER_CONFIG_DIR', 'HTTPS_PROXY', 'HTTP_PROXY',
    'ALL_PROXY', 'NO_PROXY', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS']);
  const clean = Object.fromEntries(Object.entries(env).filter(([key, value]) => allowed.has(key.toUpperCase()) && typeof value === 'string'));
  return { ...clean, QODER_FEATURE_WORKFLOWS_DISABLE: '1' };
}

export function qoderSelectedModel(raw, env = {}) {
  let settings;
  try { settings = raw ? JSON.parse(raw) : {}; } catch { throw new RuntimeError('QODER_CONFIG_UNSUPPORTED'); }
  requireValue(object(settings));
  requireValue(settings.model === undefined || object(settings.model));
  const model = env.QODER_MODEL ?? settings.model?.name ?? 'auto';
  requireValue(typeof model === 'string' && MODEL.test(model));
  return model;
}

/** These controls are native Qoder 1.1.107 settings, never copied from a user's configuration. */
export function qoderIsolatedSettings() {
  return {
    disableAllHooks: true, hooksConfig: { enabled: false }, hooks: {},
    general: { enableAutoUpdate: false, enableNotifications: false, maxAttempts: 1,
      retryFetchErrors: false, fileCheckpointing: { enabled: false }, plan: { enabled: false },
      sessionRetention: { enabled: false } },
    context: { loadMemoryFromIncludeDirectories: false }, agentsMdExcludes: ['**'],
    skills: { enabled: false }, experimental: { enableAgents: false }, autoMemoryEnabled: false,
    permissions: { deny: ['*'], additionalDirectories: [] },
    privacy: { usageStatisticsEnabled: false }, aiCodeStatistics: { enabled: false },
  };
}

export function qoderInvocationArgs(plan) {
  return ['--acp', '--config-dir', plan.configHome, '--no-session-persistence', '--tools', '',
    '--disallowed-tools', '*', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
    '--setting-sources', '', '--disable-builtin-skills', '--settings', JSON.stringify(qoderIsolatedSettings()),
    '--permission-mode', 'dont_ask', '--model', plan.status.model];
}

async function regular(path, cap) {
  const before = await lstat(path);
  requireValue(before.isFile() && !before.isSymbolicLink() && before.size <= cap);
  const raw = await readFile(path);
  const after = await lstat(path);
  requireValue(before.ino === after.ino && before.size === after.size && before.mtimeMs === after.mtimeMs, 'QODER_CONFIG_CHANGED');
  return raw;
}

export async function findQoder({ env = process.env, executable, platform = process.platform } = {}) {
  const candidates = [];
  if (executable) {
    requireValue(isAbsolute(executable), 'QODER_NOT_FOUND');
    requireValue(platform !== 'win32' || /\.exe$/i.test(executable), 'QODER_NATIVE_REQUIRED');
    candidates.push(executable);
  } else {
    const home = env.USERPROFILE ?? env.HOME ?? homedir();
    const suffix = platform === 'win32' ? '.exe' : '';
    for (const part of [join(home, '.local', 'bin'), join(home, '.qoder', 'bin'), ...(env.PATH ?? env.Path ?? '').split(delimiter).filter(Boolean)]) {
      for (const name of ['qoder', 'qodercli']) candidates.push(join(part, name + suffix));
    }
  }
  for (const candidate of candidates.slice(0, 100)) {
    try {
      const stat = await lstat(candidate);
      if (stat.isFile() && !stat.isSymbolicLink()) return resolve(candidate);
    } catch { /* Missing optional runtime; do not expose its path. */ }
  }
  throw new RuntimeError('QODER_NOT_FOUND');
}

function boundedRun(binary, args, environment) {
  return new Promise((done, reject) => {
    let size = 0, output = '', failed = false;
    const child = spawn(binary, args, { env: environment, windowsHide: true, shell: false, stdio: ['ignore', 'pipe', 'ignore'] });
    const timer = setTimeout(() => { failed = true; child.kill(); }, 5000);
    child.stdout.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_OUTPUT_BYTES) { failed = true; child.kill(); } else output += chunk.toString('utf8');
    });
    child.once('error', () => { failed = true; });
    child.once('close', (code) => {
      clearTimeout(timer);
      if (failed || code !== 0) reject(new RuntimeError('QODER_DETECTION_FAILED')); else done(output);
    });
  });
}

export function createQoderRuntime({ env = process.env, executable } = {}) {
  const salt = randomBytes(32);
  async function inspect() {
    let detected = false, version = null, model = null;
    try {
      const binary = await findQoder({ env, executable });
      const environment = qoderEnvironment(env);
      const rawVersion = (await boundedRun(binary, ['--version'], environment)).trim();
      requireValue(/^\d+\.\d+\.\d+$/.test(rawVersion), 'QODER_VERSION_UNSUPPORTED');
      version = rawVersion; detected = true;
      requireValue(version === QODER_VERSION, 'QODER_VERSION_UNSUPPORTED');
      const help = await boundedRun(binary, ['--help'], environment);
      requireValue(REQUIRED_FLAGS.every((flag) => help.includes(flag)), 'QODER_CAPABILITY_UNSUPPORTED');
      const configHome = env.QODER_CONFIG_DIR ? resolve(env.QODER_CONFIG_DIR) : join(env.USERPROFILE ?? env.HOME ?? homedir(), '.qoder');
      let raw = '';
      try { raw = new TextDecoder('utf-8', { fatal: true }).decode(await regular(join(configHome, 'settings.json'), 1024 * 1024)); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
      model = qoderSelectedModel(raw, env);
      const binarySha = createHash('sha256').update(await regular(binary, 256 * 1024 * 1024)).digest('hex');
      const revision = createHmac('sha256', salt).update(JSON.stringify({ binary, binarySha, version, raw, model, configHome, environment })).digest('hex');
      return { status: { runtime: 'qoder', detected, version, provider: 'qoder', model, config_revision: revision,
        test_kind: 'connection', test_allowed: true, reason_code: null },
      binary, environment, configHome, verify: async () => (await inspect()).status.config_revision === revision };
    } catch (error) {
      return { status: { runtime: 'qoder', detected, version, provider: detected ? 'qoder' : null, model,
        config_revision: null, test_kind: 'connection', test_allowed: false,
        reason_code: error instanceof RuntimeError ? error.code : 'QODER_DETECTION_FAILED' } };
    }
  }
  return { inspect, start: startQoderConnection };
}
