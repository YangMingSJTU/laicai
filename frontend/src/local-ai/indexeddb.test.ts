import { afterEach, expect, it, vi } from 'vitest';
import { indexedDbDriver, LocalStorageError } from './storage';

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
