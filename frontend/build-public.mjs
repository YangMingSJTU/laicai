import { randomUUID } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync, mkdirSync, readFileSync, renameSync, rmSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path';
import { URL, fileURLToPath } from 'node:url';
import process from 'node:process';

const frontend = fileURLToPath(new URL('.', import.meta.url));
const repository = resolve(frontend, '..');
const args = process.argv.slice(2);
if (args.length !== 0 && (args.length !== 2 || args[0] !== '--outDir' || !args[1]))
  throw new Error('Only --outDir <new-directory> is supported');
const target = resolve(frontend, args.length ? args[1] : 'dist-public');
const owned = (path) => {
  const result = resolve(path);
  const inside = relative(repository, result);
  if (
    !inside ||
    inside.startsWith('..') ||
    isAbsolute(inside) ||
    inside.split(sep).includes('.git')
  )
    throw new Error('Public build target must stay inside this repository');
  return result;
};
owned(target);
if (
  target === resolve(frontend) ||
  target === resolve(repository, '.local') ||
  target === resolve(frontend, 'dist')
)
  throw new Error('Public build target is not an independent output directory');
if (args.length && existsSync(target))
  throw new Error('Explicit public output must be a new directory');
if (existsSync(target)) {
  if (lstatSync(target).isSymbolicLink() || !lstatSync(target).isDirectory())
    throw new Error('Existing public output ownership is unknown');
  const manifest = JSON.parse(readFileSync(resolve(target, 'public-monitor-config.json'), 'utf8'));
  if (manifest.contract !== 'public-monitor-config/v1')
    throw new Error('Existing public output ownership is unknown');
}
const parent = dirname(target);
mkdirSync(owned(parent), { recursive: true });
const token = randomUUID().replaceAll('-', '');
const stage = owned(resolve(parent, `.public-build-${token}`));
const backup = owned(resolve(parent, `.dist-public-previous-${token}`));
const removeOwnedStage = (path) => {
  const checked = owned(path);
  if (checked !== stage && checked !== backup) throw new Error('Unknown temporary build directory');
  if (existsSync(checked) && lstatSync(checked).isSymbolicLink())
    throw new Error('Temporary build ownership is unknown');
  rmSync(checked, { recursive: true, force: true });
};
const result = spawnSync(
  process.execPath,
  [
    resolve(frontend, 'node_modules/vite/bin/vite.js'),
    'build',
    '--mode',
    'public',
    '--outDir',
    stage,
  ],
  {
    cwd: frontend,
    env: process.env,
    stdio: 'inherit',
    windowsHide: true,
  },
);
if (result.status !== 0 || result.error) {
  removeOwnedStage(stage);
  process.exitCode = result.status ?? 1;
} else {
  const manifest = JSON.parse(readFileSync(resolve(stage, 'public-monitor-config.json'), 'utf8'));
  if (manifest.contract !== 'public-monitor-config/v1' || !existsSync(resolve(stage, 'index.html')))
    throw new Error('Public build was not completed');
  let movedPrevious = false;
  try {
    if (existsSync(target)) {
      renameSync(owned(target), backup);
      movedPrevious = true;
    }
    renameSync(stage, owned(target));
  } catch (error) {
    if (movedPrevious && !existsSync(target)) renameSync(backup, owned(target));
    throw error;
  }
  if (movedPrevious) removeOwnedStage(backup);
}
