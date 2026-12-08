import { spawn } from 'node:child_process';
import { createHmac, randomBytes } from 'node:crypto';
import { lstat, readFile, readdir } from 'node:fs/promises';
import { homedir } from 'node:os';
import { delimiter, isAbsolute, join, resolve } from 'node:path';
import { RuntimeError } from './runtime.mjs';
import { startAntigravityConnection } from './antigravity-runner.mjs';

export const ANTIGRAVITY_VERSION = '1.5.26';
const MAX_CONFIG_BYTES = 128 * 1024;
const reject = (code = 'ANTIGRAVITY_CONFIG_UNSUPPORTED') => { throw new RuntimeError(code); };
const object = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const safeName = (value) => typeof value === 'string' && value.length > 0 && value.length <= 160 && !/[\x00-\x1f\x7f]/.test(value);
const SETTINGS = new Set(['$schema', 'agentMode', 'colorScheme', 'lightColorScheme', 'darkColorScheme', 'altScreenMode',
  'toolPermission', 'artifactReviewPolicy', 'notifications', 'showTips', 'showFeedbackSurvey', 'editor', 'editorMode',
  'vimInsertFirst', 'allowNonWorkspaceAccess', 'enableTerminalSandbox', 'hideActiveItems', 'pickerGrouping', 'queuedMessages',
  'clearScrollbackOnResize', 'disableSlashCommands', 'historySize', 'model', 'modelProvider', 'trustedWorkspaces',
  'useTerminalCursor', 'permissions', 'effort', 'auth', 'gcp']);

export function antigravityEnvironment(env) {
  const keep = new Set(['PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'USERPROFILE', 'HOME',
    'APPDATA', 'LOCALAPPDATA', 'HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY', 'NO_PROXY', 'SSL_CERT_FILE', 'SSL_CERT_DIR',
    'GEMINI_API_KEY', 'GOOGLE_APPLICATION_CREDENTIALS', 'GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION']);
  return Object.fromEntries(Object.entries(env).filter(([key, value]) => keep.has(key.toUpperCase()) && typeof value === 'string'));
}

async function optionalStat(path) {
  try { return await lstat(path); } catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
async function plainDirectory(path) {
  const stat = await optionalStat(path);
  if (stat && (!stat.isDirectory() || stat.isSymbolicLink())) reject();
  return stat;
}
async function emptyDirectory(path) {
  if (await plainDirectory(path)) {
    // No credential files are opened. Personal customization entries are declined as a whole.
    if ((await readdir(path)).length !== 0) reject();
  }
}

/** Admit only ordinary settings. Never read OAuth/keyring/token files or rewrite user configuration. */
export async function inspectAntigravitySettings(home) {
  const base = join(home, '.gemini');
  await plainDirectory(base);
  await plainDirectory(join(base, 'antigravity-cli'));
  for (const name of ['AGENTS.md', 'GEMINI.md']) if (await optionalStat(join(base, name))) reject();
  for (const path of [join(base, 'config'), join(base, 'skills'), join(base, 'antigravity-cli', 'skills')]) await emptyDirectory(path);
  const path = join(base, 'antigravity-cli', 'settings.json');
  const before = await optionalStat(path);
  if (!before) return { raw: '', model: null, provider: 'google' };
  if (!before.isFile() || before.isSymbolicLink() || before.nlink !== 1 || before.size > MAX_CONFIG_BYTES) reject();
  const bytes = await readFile(path), after = await lstat(path);
  if (before.ino !== after.ino || before.size !== after.size || before.mtimeMs !== after.mtimeMs || bytes.length > MAX_CONFIG_BYTES) reject('CONFIGURATION_CHANGED');
  const raw = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  let settings;
  try { settings = JSON.parse(raw); } catch { reject(); }
  if (!object(settings) || !Object.keys(settings).every((key) => SETTINGS.has(key))) reject();
  if (settings.model !== undefined && settings.model !== '' && !safeName(settings.model)) reject();
  if (settings.modelProvider !== undefined && !['', 'gemini'].includes(settings.modelProvider)) reject();
  if (settings.auth !== undefined && (!object(settings.auth) || Object.keys(settings.auth).some((key) => key !== 'type') ||
    !['oauth-personal', 'oauth-business', 'gemini-api-key', 'agent-platform'].includes(settings.auth.type))) reject();
  if (settings.gcp !== undefined && (!object(settings.gcp) || Object.keys(settings.gcp).some((key) => !['project', 'location'].includes(key)) ||
    !Object.values(settings.gcp).every(safeName))) reject();
  return { raw, model: settings.model || null, provider: settings.modelProvider === 'gemini' ? 'gemini-api' : 'google' };
}

export async function findAntigravity({ env = process.env, platform = process.platform, executable } = {}) {
  const candidates = [];
  if (executable) {
    if (!isAbsolute(executable)) reject('ANTIGRAVITY_NOT_FOUND');
    candidates.push(executable);
  } else {
    if (platform === 'win32' && env.LOCALAPPDATA) candidates.push(join(env.LOCALAPPDATA, 'agy', 'bin', 'agy.exe'));
    const home = env.USERPROFILE ?? env.HOME ?? homedir();
    if (platform !== 'win32') candidates.push(join(home, '.local', 'bin', 'agy'));
    for (const part of (env.PATH ?? env.Path ?? '').split(delimiter).filter(Boolean)) candidates.push(join(part, platform === 'win32' ? 'agy.exe' : 'agy'));
  }
  for (const candidate of candidates.slice(0, 100)) {
    if (platform === 'win32' && !candidate.toLowerCase().endsWith('.exe')) continue;
    try {
      const stat = await lstat(candidate);
      if (stat.isFile() && !stat.isSymbolicLink()) return resolve(candidate);
    } catch { /* Missing tools are a normal disconnected state. */ }
  }
  reject('ANTIGRAVITY_NOT_FOUND');
}

function probe(binary, args, environment, spawnProcess = spawn) {
  return new Promise((done, fail) => {
    let bytes = 0, output = '', failed = false;
    const child = spawnProcess(binary, args, { env: environment, windowsHide: true, shell: false, stdio: ['ignore', 'pipe', 'pipe'] });
    const timer = setTimeout(() => { failed = true; child.kill(); }, 5000);
    const consume = (part) => {
      bytes += part.length;
      if (bytes > MAX_CONFIG_BYTES) { failed = true; child.kill(); } else output += part.toString('utf8');
    };
    child.stdout.on('data', consume); child.stderr.on('data', consume);
    child.once('error', () => { failed = true; });
    child.once('close', (code) => {
      clearTimeout(timer);
      if (failed || code !== 0) fail(new RuntimeError('ANTIGRAVITY_DETECTION_FAILED')); else done(output);
    });
  });
}

export function createAntigravityRuntime({ env = process.env, executable, spawnProcess } = {}) {
  const salt = randomBytes(32);
  async function inspect() {
    let detected = false, version = null, provider = null, model = null;
    try {
      const binary = await findAntigravity({ env, executable });
      const home = resolve(env.USERPROFILE ?? env.HOME ?? homedir());
      const settings = await inspectAntigravitySettings(home);
      const environment = antigravityEnvironment(env);
      const found = (await probe(binary, ['--version'], environment, spawnProcess)).trim();
      if (!/^\d+\.\d+\.\d+$/.test(found)) reject('ANTIGRAVITY_VERSION_UNSUPPORTED');
      detected = true; version = found;
      if (version !== ANTIGRAVITY_VERSION) reject('ANTIGRAVITY_VERSION_UNSUPPORTED');
      const help = await probe(binary, ['acp', '--help'], environment, spawnProcess);
      if (!['--include-default-customizations', '--disable-telemetry', '--log-file'].every((flag) => help.includes(flag))) reject('ANTIGRAVITY_VERSION_UNSUPPORTED');
      provider = settings.provider; model = settings.model;
      const identity = await lstat(binary);
      const revision = createHmac('sha256', salt).update(JSON.stringify({ binary, version, config: settings.raw, environment,
        identity: [identity.ino, identity.size, identity.mtimeMs, identity.ctimeMs] })).digest('hex');
      return { status: { runtime: 'antigravity', detected, version, provider, model, config_revision: revision,
        test_kind: 'connection', test_allowed: true, reason_code: null }, binary, environment,
        verify: async () => (await inspect()).status.config_revision === revision };
    } catch (error) {
      return { status: { runtime: 'antigravity', detected, version, provider, model, config_revision: null,
        test_kind: 'connection', test_allowed: false, reason_code: error instanceof RuntimeError ? error.code : 'ANTIGRAVITY_DETECTION_FAILED' } };
    }
  }
  return { inspect, start: startAntigravityConnection };
}
