import { mkdtemp, lstat, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';

/** A freshly created directory is the only recursive-cleanup target we accept. */
export async function ownedDirectory(prefix) {
  if (!/^laicai-[a-z-]+-$/.test(prefix)) throw new Error('OWNED_DIRECTORY_PREFIX_INVALID');
  const root = await mkdtemp(join(tmpdir(), prefix));
  const original = await lstat(root);
  return { root, async remove() {
    const target = resolve(root), identity = await lstat(target);
    const same = (a, b) => process.platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b;
    if (!same(dirname(target), resolve(tmpdir())) || !basename(target).startsWith(prefix)
      || !identity.isDirectory() || identity.isSymbolicLink() || identity.ino !== original.ino
      || identity.birthtimeMs !== original.birthtimeMs) throw new Error('OWNED_DIRECTORY_CHANGED');
    await rm(target, { recursive: true });
  } };
}
