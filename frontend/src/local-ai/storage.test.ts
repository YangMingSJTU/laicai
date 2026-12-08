import { webcrypto } from 'node:crypto';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { canonical, makeAnalysis, validAnalysis, validEvidence } from './contract';
import {
  createLocalAiStorage,
  FAVORITE_LIMIT,
  type PersistenceDriver,
  LocalStorageError,
} from './storage';
import { evidence, model } from './fixtures.test-support';

class MemoryDriver implements PersistenceDriver {
  data: Record<'favorites' | 'analyses', unknown[]> = { favorites: [], analyses: [] };
  fail = false;
  async read(store: 'favorites' | 'analyses') {
    return structuredClone(this.data[store]);
  }
  async write(store: 'favorites' | 'analyses', update: (rows: unknown[]) => unknown[]) {
    const next = update(structuredClone(this.data[store]));
    if (this.fail) throw new LocalStorageError();
    this.data[store] = structuredClone(next);
  }
  async clear(stores: ('favorites' | 'analyses')[]) {
    if (this.fail) throw new LocalStorageError();
    for (const store of stores) this.data[store] = [];
  }
}
beforeEach(() => vi.stubGlobal('crypto', webcrypto));
afterEach(() => vi.unstubAllGlobals());

it('canonicalizes keys but binds every original input/version/model field', async () => {
  const first = await makeAnalysis(evidence, model, 'TEST explanation');
  expect(await validAnalysis(first)).toBe(true);
  const reordered = Object.fromEntries(Object.entries(evidence).reverse());
  expect(canonical(reordered)).toBe(canonical(evidence));
  for (const mutate of [
    (value: typeof first) => {
      value.evidence.as_of = '2026-12-08T02:01:00Z';
    },
    (value: typeof first) => {
      value.evidence.items[0].facts[0].value = '100.21';
    },
    (value: typeof first) => {
      value.rule_version = 'other';
    },
    (value: typeof first) => {
      value.model.digest = 'b'.repeat(64);
    },
  ]) {
    const changed = structuredClone(first);
    mutate(changed);
    expect(await validAnalysis(changed)).toBe(false);
  }
});

it('freezes caller model identity before asynchronous hashing', async () => {
  const mutable = { ...model };
  const pending = makeAnalysis(evidence, mutable, 'TEST original model');
  mutable.digest = 'b'.repeat(64);
  const value = await pending;
  expect(value.model).toEqual(model);
  expect(await validAnalysis(value)).toBe(true);
});

it('rejects incomplete, duplicate or overlarge evidence rather than truncating it', () => {
  expect(validEvidence({ ...evidence, items: [] })).toBe(false);
  expect(validEvidence({ ...evidence, items: [evidence.items[0], evidence.items[0]] })).toBe(false);
  expect(validEvidence({ ...evidence, as_of: '2026-02-30T02:00:00Z' })).toBe(false);
  expect(validEvidence({ ...evidence, extra: true })).toBe(false);
});

it('accepts explicitly local TEST evidence and names up to the actual 120-character contract', async () => {
  const local = {
    ...evidence,
    items: [{ ...evidence.items[0], instrument_id: 'TEST:SH.600001', name: '测'.repeat(120) }],
  };
  expect(validEvidence(local)).toBe(true);
  const storage = createLocalAiStorage(new MemoryDriver());
  await storage.saveFavorite({ instrument_id: 'TEST:SH.600001', name: '测'.repeat(120) });
  expect((await storage.listFavorites())[0].name).toHaveLength(120);
  expect(validEvidence({ ...local, items: [{ ...local.items[0], name: '测'.repeat(121) }] })).toBe(
    false,
  );
});

it('preserves initial favorite time, caps at100 and does not silently evict', async () => {
  const driver = new MemoryDriver(),
    storage = createLocalAiStorage(driver);
  await storage.saveFavorite({ instrument_id: 'STOCK:SH.600519', name: 'TEST A' });
  const original = (await storage.listFavorites())[0];
  await storage.saveFavorite({ instrument_id: original.instrument_id, name: 'TEST renamed' });
  expect((await storage.listFavorites())[0]).toEqual({ ...original, name: 'TEST renamed' });
  for (let i = 0; i < FAVORITE_LIMIT - 1; i++)
    await storage.saveFavorite({
      instrument_id: `STOCK:SZ.${String(i).padStart(6, '0')}`,
      name: 'TEST',
    });
  await expect(
    storage.saveFavorite({ instrument_id: 'ETF:SH.510300', name: 'TEST ETF' }),
  ).rejects.toMatchObject({ code: 'full' });
  expect(await storage.listFavorites()).toHaveLength(100);
});

it('does not report failed local writes as saved and recovers without poisoning the queue', async () => {
  const driver = new MemoryDriver(),
    storage = createLocalAiStorage(driver);
  driver.fail = true;
  await expect(
    storage.saveFavorite({ instrument_id: 'ETF:SH.510300', name: 'TEST' }),
  ).rejects.toBeInstanceOf(LocalStorageError);
  expect(await storage.listFavorites()).toEqual([]);
  driver.fail = false;
  await storage.saveFavorite({ instrument_id: 'ETF:SH.510300', name: 'TEST' });
  expect(await storage.listFavorites()).toHaveLength(1);
});

it('keeps analysis clearing separate from favorites and serializes pending saves before clear', async () => {
  const driver = new MemoryDriver(),
    storage = createLocalAiStorage(driver);
  await storage.saveFavorite({ instrument_id: 'ETF:SH.510300', name: 'TEST' });
  const value = await makeAnalysis(evidence, model, 'TEST historical');
  const save = storage.saveAnalysis(value);
  const clear = storage.clearLocalAiData();
  await Promise.all([save, clear]);
  expect(await storage.listAnalyses()).toEqual([]);
  expect(await storage.listFavorites()).toHaveLength(1);
});

it('bounds analyses to20 while retaining original evidence clocks, never current signal data', async () => {
  const driver = new MemoryDriver(),
    storage = createLocalAiStorage(driver);
  for (let i = 0; i < 22; i++)
    await storage.saveAnalysis(await makeAnalysis(evidence, model, `TEST explanation${i}`));
  const rows = await storage.listAnalyses();
  expect(rows).toHaveLength(20);
  expect(rows.every((row) => row.evidence.as_of === evidence.as_of)).toBe(true);
  driver.data.analyses[0] = { ...(driver.data.analyses[0] as object), input_hash: 'f'.repeat(64) };
  await expect(storage.listAnalyses()).rejects.toMatchObject({ code: 'invalid' });
  expect(await storage.listFavorites()).toEqual([]);
});
