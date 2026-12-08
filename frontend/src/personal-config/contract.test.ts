import { describe, expect, it } from 'vitest';
import {
  CONFIG_FILE_LIMIT,
  parsePersonalConfig,
  readPersonalConfigFile,
  serializePersonalConfig,
  validatePersonalConfig,
} from './contract';

const row = {
  instrument_id: 'STOCK:SH.600519',
  name: 'TEST 观察',
  added_at: '2026-12-01T00:00:00.000Z',
};
const base = {
  format: 'laicai-personal-config',
  version: 2,
  exported_at: '2026-12-08T00:00:00.000Z',
  appearance: { theme: 'system' },
  watchlist: [row],
  ai: { runtime: 'codex' },
};
const encodedFile = (bytes: Uint8Array) =>
  ({ size: bytes.byteLength, arrayBuffer: async () => bytes.buffer }) as File;

it('round trips readable JSON without turning a system preference into a resolved color', () => {
  const source = serializePersonalConfig('system', [row], new Date(base.exported_at));
  expect(source).toContain('\n  "appearance"');
  expect(parsePersonalConfig(source)).toEqual(base);
  const next = validatePersonalConfig(base);
  next.watchlist[0].name = 'Changed';
  expect(base.watchlist[0].name).toBe('TEST 观察');
});

describe('closed portable configuration', () => {
  it.each([
    { ...base, token: 'must-not-import' },
    { ...base, ai: { runtime: 'codex', token: 'secret' } },
    { ...base, appearance: { theme: 'dark', api_key: 'secret' } },
    { ...base, watchlist: [{ ...row, quote: '100' }] },
    { ...base, watchlist: [row, row] },
    { ...base, watchlist: [{ ...row, instrument_id: '<script>' }] },
    { ...base, watchlist: [{ ...row, added_at: '2026-02-30T00:00:00Z' }] },
    { ...base, watchlist: [{ ...row, name: ' ' }] },
    { ...base, watchlist: [{ ...row, name: 'x'.repeat(121) }] },
    { ...base, appearance: { theme: 'automatic' } },
  ])('rejects invalid or unauthorized fields', (value) => {
    expect(() => parsePersonalConfig(JSON.stringify(value))).toThrow();
  });
  it('rejects future versions, duplicate escaped keys, oversized and malformed documents', () => {
    expect(() => parsePersonalConfig(JSON.stringify({ ...base, version: 3 }))).toThrow(
      expect.objectContaining({ code: 'version' }),
    );
    expect(() =>
      parsePersonalConfig(
        JSON.stringify(base).replace('"system"', '"system", "\\u0074heme":"dark"'),
      ),
    ).toThrow();
    expect(() =>
      parsePersonalConfig('{"format":"wrong",' + JSON.stringify(base).slice(1)),
    ).toThrow();
    expect(() => parsePersonalConfig(' '.repeat(CONFIG_FILE_LIMIT + 1))).toThrow(
      expect.objectContaining({ code: 'size' }),
    );
    expect(() => parsePersonalConfig('{')).toThrow();
  });
  it('accepts exactly100 unique rows and rejects overflow without truncation', () => {
    const rows = Array.from({ length: 100 }, (_, i) => ({
      ...row,
      instrument_id: `STOCK:SZ.${String(i).padStart(6, '0')}`,
    }));
    expect(validatePersonalConfig({ ...base, watchlist: rows }).watchlist).toHaveLength(100);
    expect(() => validatePersonalConfig({ ...base, watchlist: [...rows, row] })).toThrow();
  });
});

it('reads strict UTF-8 (including BOM) and rejects bad encodings before applying anything', async () => {
  const body = new TextEncoder().encode(JSON.stringify(base));
  const bom = new Uint8Array([0xef, 0xbb, 0xbf, ...body]);
  expect(await readPersonalConfigFile(encodedFile(bom))).toEqual(base);
  await expect(
    readPersonalConfigFile(encodedFile(new Uint8Array([0xff, 0xfe, 0x41]))),
  ).rejects.toMatchObject({ code: 'encoding' });
  await expect(
    readPersonalConfigFile({
      size: CONFIG_FILE_LIMIT + 1,
      arrayBuffer: () => {
        throw new Error('must not read');
      },
    } as unknown as File),
  ).rejects.toMatchObject({ code: 'size' });
});

it('imports legacy v1 without inventing AI preferences and binds v2 runtime choices', () => {
  const { ai, ...legacy } = base;
  expect(ai.runtime).toBe('codex');
  const old = { ...legacy, version: 1 };
  expect(parsePersonalConfig(JSON.stringify(old))).toEqual(old);
  for (const runtime of ['codex', 'antigravity', 'qoder'] as const) {
    expect(
      parsePersonalConfig(
        serializePersonalConfig('system', [row], new Date(base.exported_at), runtime),
      ).ai,
    ).toEqual({ runtime });
  }
  expect(() =>
    validatePersonalConfig({ ...base, ai: { runtime: 'qoder', token: 'not-allowed' } }),
  ).toThrow();
  expect(() => validatePersonalConfig({ ...base, ai: { runtime: 'shell' } })).toThrow();
});
