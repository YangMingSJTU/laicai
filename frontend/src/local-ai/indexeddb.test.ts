import { afterEach, expect, it, vi } from 'vitest';
import {
  createLocalAiStorage,
  favoritesRevision,
  indexedDbDriver,
  LocalStorageError,
} from './storage';

function idb() {
  const rows = { result: [] as unknown[], onsuccess: undefined as (() => void) | undefined };
  const store = { getAll: vi.fn(() => rows), clear: vi.fn(), put: vi.fn() };
  const tx = {
    oncomplete: undefined as (() => void) | undefined,
    onabort: undefined as (() => void) | undefined,
    onerror: undefined as (() => void) | undefined,
    objectStore: vi.fn(() => store),
    abort: vi.fn(() => tx.onabort?.()),
  };
  const db = {
    close: vi.fn(),
    objectStoreNames: {
      length: 2,
      contains: (name: string) => ['favorites', 'analyses'].includes(name),
    },
    transaction: vi.fn(() => tx),
  };
  const request = {
    result: db,
    onsuccess: undefined as (() => void) | undefined,
    onerror: undefined as (() => void) | undefined,
    onblocked: undefined as (() => void) | undefined,
  };
  vi.stubGlobal('indexedDB', { open: vi.fn(() => request) });
  return { request, db, tx, rows, store };
}
afterEach(() => vi.unstubAllGlobals());

it('does not call a row request success a committed read and closes the original DB', async () => {
  const fake = idb();
  let resolved = false;
  const pending = indexedDbDriver.read('favorites').then((rows) => {
    resolved = true;
    return rows;
  });
  fake.request.onsuccess?.();
  await Promise.resolve();
  expect(fake.store.getAll).toHaveBeenCalledWith(undefined, 101);
  fake.rows.onsuccess?.();
  await Promise.resolve();
  expect(resolved).toBe(false);
  fake.tx.oncomplete?.();
  expect(await pending).toEqual([]);
  expect(fake.db.close).toHaveBeenCalledTimes(1);
});

it('preserves the 100-favorite limit error through a real transaction abort boundary', async () => {
  const fake = idb();
  const pending = indexedDbDriver.write('favorites', () => {
    throw new LocalStorageError('full');
  });
  const expected = expect(pending).rejects.toMatchObject({ code: 'full' });
  fake.request.onsuccess?.();
  await Promise.resolve();
  fake.rows.onsuccess?.();
  await expected;
  expect(fake.tx.abort).toHaveBeenCalledTimes(1);
  expect(fake.store.clear).not.toHaveBeenCalled();
  expect(fake.store.put).not.toHaveBeenCalled();
  expect(fake.db.close).toHaveBeenCalledTimes(1);
});

it('does not report writes successful when their eventual transaction aborts', async () => {
  const fake = idb();
  const pending = indexedDbDriver.write('analyses', () => [{ id: 'TEST:record' }]);
  const expected = expect(pending).rejects.toBeInstanceOf(LocalStorageError);
  fake.request.onsuccess?.();
  await Promise.resolve();
  fake.rows.onsuccess?.();
  expect(fake.store.put).toHaveBeenCalledWith({ id: 'TEST:record' });
  fake.tx.onabort?.();
  await expected;
  expect(fake.db.close).toHaveBeenCalledTimes(1);
});

it('rejects blocked upgrades and closes a later open result without adopting it', async () => {
  const fake = idb();
  const pending = indexedDbDriver.read('analyses');
  const expected = expect(pending).rejects.toBeInstanceOf(LocalStorageError);
  fake.request.onblocked?.();
  await expected;
  fake.request.onsuccess?.();
  expect(fake.db.close).toHaveBeenCalledTimes(1);
  expect(fake.db.transaction).not.toHaveBeenCalled();
});

const importedFavorite = {
  instrument_id: 'STOCK:SH.600519',
  name: 'Imported stock',
  added_at: '2026-12-08T01:00:00Z',
};

it('imports in one original favorites transaction and notifies only after commit', async () => {
  const fake = idb();
  const changed = vi.fn();
  const storage = createLocalAiStorage(indexedDbDriver, changed);
  let resolved = false;
  const pending = storage
    .importFavorites([importedFavorite], 'merge', favoritesRevision([]))
    .then((rows) => {
      resolved = true;
      return rows;
    });
  await Promise.resolve();
  fake.request.onsuccess?.();
  await Promise.resolve();
  fake.rows.onsuccess?.();
  await Promise.resolve();
  expect(fake.db.transaction).toHaveBeenCalledTimes(1);
  expect(fake.db.transaction).toHaveBeenCalledWith(['favorites'], 'readwrite');
  expect(fake.tx.objectStore).toHaveBeenCalledTimes(1);
  expect(fake.tx.objectStore).toHaveBeenCalledWith('favorites');
  expect(fake.store.clear).toHaveBeenCalledTimes(1);
  expect(fake.store.put).toHaveBeenCalledExactlyOnceWith(importedFavorite);
  expect(resolved).toBe(false);
  expect(changed).not.toHaveBeenCalled();
  fake.tx.oncomplete?.();
  expect(await pending).toEqual([importedFavorite]);
  expect(changed).toHaveBeenCalledTimes(1);
  expect(fake.db.close).toHaveBeenCalledTimes(1);
});

it('does not notify or report an import successful when its transaction later aborts', async () => {
  const fake = idb();
  const changed = vi.fn();
  const storage = createLocalAiStorage(indexedDbDriver, changed);
  const pending = storage.importFavorites([importedFavorite], 'replace', favoritesRevision([]));
  const expected = expect(pending).rejects.toMatchObject({ code: 'unavailable' });
  await Promise.resolve();
  fake.request.onsuccess?.();
  await Promise.resolve();
  fake.rows.onsuccess?.();
  expect(fake.store.put).toHaveBeenCalledWith(importedFavorite);
  fake.tx.onabort?.();
  await expected;
  expect(changed).not.toHaveBeenCalled();
  expect(fake.db.close).toHaveBeenCalledTimes(1);
});

it('aborts stale preview imports before any clear or put in the original transaction', async () => {
  const fake = idb();
  fake.rows.result = [importedFavorite];
  const changed = vi.fn();
  const storage = createLocalAiStorage(indexedDbDriver, changed);
  const pending = storage.importFavorites([], 'replace', favoritesRevision([]));
  const expected = expect(pending).rejects.toMatchObject({ code: 'conflict' });
  await Promise.resolve();
  fake.request.onsuccess?.();
  await Promise.resolve();
  fake.rows.onsuccess?.();
  await expected;
  expect(fake.tx.abort).toHaveBeenCalledTimes(1);
  expect(fake.store.clear).not.toHaveBeenCalled();
  expect(fake.store.put).not.toHaveBeenCalled();
  expect(changed).not.toHaveBeenCalled();
  expect(fake.db.close).toHaveBeenCalledTimes(1);
});
