import { afterEach, expect, it, vi } from 'vitest';

// Closed synthetic data exercises parsing only; it is never written to the public snapshot.
const mocked = vi.hoisted(() => ({
  value: {
    contract: 'stock-classifications/v1',
    generated_at: '2026-12-08T10:00:00.000001Z',
    stocks: [
      {
        instrument_id: 'STOCK:SH.600001',
        name: 'TEST分类甲',
        industry: {
          source_id: 'baostock-stock-industry/v1',
          name: 'TEST行业',
          code: 'J66',
          standard: '证监会行业分类',
          updated_on: '2026-12-07',
          received_at: '2026-12-08T09:00:00Z',
          response_sha256: 'a'.repeat(64),
        },
        concepts: {
          status: 'available',
          source_id: 'eastmoney-concept-membership/v1',
          items: [{ id: 'BK0001', name: 'TEST概念' }],
          updated_on: null,
          received_at: '2026-12-08T09:30:00Z',
          response_sha256: ['b'.repeat(64), 'c'.repeat(64)],
        },
      },
    ],
  } as unknown,
}));
vi.mock('./snapshot.json', () => ({
  get default() {
    return mocked.value;
  },
}));
import { getStockClassification, parseStockClassifications } from './catalog';

function fixture() {
  return {
    contract: 'stock-classifications/v1',
    generated_at: '2026-12-08T10:00:00.000001Z',
    stocks: [
      {
        instrument_id: 'STOCK:SH.600001',
        name: 'TEST分类甲',
        industry: {
          source_id: 'baostock-stock-industry/v1',
          name: 'TEST行业',
          code: 'J66',
          standard: '证监会行业分类',
          updated_on: '2026-12-07' as string | null,
          received_at: '2026-12-08T09:00:00Z',
          response_sha256: 'a'.repeat(64),
        },
        concepts: {
          status: 'available',
          source_id: 'eastmoney-concept-membership/v1',
          items: [{ id: 'BK0001', name: 'TEST概念' }],
          updated_on: null as string | null,
          received_at: '2026-12-08T09:30:00Z' as string | null,
          response_sha256: ['b'.repeat(64), 'c'.repeat(64)],
        },
      },
    ],
  };
}
type Fixture = ReturnType<typeof fixture>;
afterEach(() => {
  mocked.value = fixture();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('exposes source dates and fixed URLs without inventing an unknown concept date', () => {
  const [row] = parseStockClassifications(fixture());
  expect(row.instrumentId).toBe('STOCK:SH.600001');
  expect(row.industry).toEqual({
    name: 'TEST行业',
    standard: '证监会行业分类',
    updatedOn: '2026-12-07',
    receivedAt: '2026-12-08T09:00:00Z',
    sourceLabel: 'BaoStock行业分类',
    sourceUrl: 'https://www.baostock.com/mainContent?file=stockIndustry.md',
  });
  expect(row.concepts.updatedOn).toBeNull();
  expect(row.concepts.sourceLabel).toBe('东方财富概念板块');
  expect(row.concepts.sourceUrl).toBe(
    'https://quote.eastmoney.com/center/boardlist.html#concept_board',
  );
});

it('independently admits the actual packaged snapshot without replacing it with the mocked fixture', async () => {
  const actual = await vi.importActual<{ default: unknown }>('./snapshot.json');
  const rows = parseStockClassifications(actual.default);
  expect(rows.length).toBeGreaterThan(0);
  expect(rows.length).toBeLessThanOrEqual(100);
  expect(rows.every((row) => !row.name.startsWith('TEST'))).toBe(true);
  expect(new Set(rows.map((row) => row.instrumentId)).size).toBe(rows.length);
});

it('looks up only an exact stock ID and name, without inferring ETF or renamed identities', () => {
  expect(getStockClassification('STOCK:SH.600001', 'TEST分类甲')?.name).toBe('TEST分类甲');
  for (const [id, name] of [
    ['STOCK:SH.600001', 'TEST分类乙'],
    ['STOCK:SZ.600001', 'TEST分类甲'],
    ['ETF:SH.510300', 'TEST分类甲'],
    ['TEST:SH.600001', 'TEST分类甲'],
    ['STOCK:SH.600002', 'TEST分类甲'],
    ['stock:sh.600001', 'TEST分类甲'],
  ])
    expect(getStockClassification(id, name)).toBeNull();
});

it('admits the explicitly scoped Shenzhen A-share identity without rewriting its venue', () => {
  const value = fixture();
  value.stocks[0].instrument_id = 'STOCK:SZ.000001';
  expect(parseStockClassifications(value)[0].instrumentId).toBe('STOCK:SZ.000001');
  value.stocks[0].instrument_id = 'STOCK:SZ.300001';
  expect(parseStockClassifications(value)[0].instrumentId).toBe('STOCK:SZ.300001');
});

it('keeps absent industry and unavailable concepts distinct from a source-reported empty result', () => {
  const value = fixture();
  const stock = value.stocks[0];
  Object.assign(stock, { industry: null });
  Object.assign(stock.concepts, {
    status: 'unavailable',
    source_id: 'no_source',
    items: [],
    updated_on: null,
    received_at: null,
    response_sha256: [],
  });
  const [unknown] = parseStockClassifications(value);
  expect(unknown.industry).toBeNull();
  expect(unknown.concepts).toEqual({
    status: 'unavailable',
    items: [],
    updatedOn: null,
    receivedAt: null,
    sourceLabel: '概念来源未接入',
    sourceUrl: '',
  });
  const reported = fixture();
  reported.stocks[0].concepts.status = 'not_reported';
  reported.stocks[0].concepts.items = [];
  const [empty] = parseStockClassifications(reported);
  expect(empty.concepts.status).toBe('not_reported');
  expect(empty.concepts.receivedAt).toBeTruthy();
});

it('preserves every concept at the 64-item bound and every stock at the 100-stock bound', () => {
  const value = fixture();
  value.stocks[0].concepts.items = Array.from({ length: 64 }, (_, i) => ({
    id: `BK${String(i).padStart(4, '0')}`,
    name: `TEST概念${i}`,
  }));
  value.stocks = Array.from({ length: 100 }, (_, i) => ({
    ...structuredClone(value.stocks[0]),
    instrument_id: `STOCK:SH.${String(600000 + i)}`,
    name: `TEST股票${i}`,
  }));
  const parsed = parseStockClassifications(value);
  expect(parsed).toHaveLength(100);
  expect(parsed[99].concepts.items).toHaveLength(64);
  expect(parsed[99].concepts.items[63].name).toBe('TEST概念63');
  value.stocks[99].concepts.items[63].id = 'not-a-concept';
  expect(() => parseStockClassifications(value)).toThrow('STOCK_CLASSIFICATIONS_INVALID');
});

it.each([
  [
    'stock overflow',
    (v: Fixture) => {
      v.stocks = Array.from({ length: 101 }, (_, i) => ({
        ...structuredClone(v.stocks[0]),
        instrument_id: `STOCK:SH.${600000 + i}`,
      }));
    },
  ],
  [
    'concept overflow',
    (v: Fixture) => {
      v.stocks[0].concepts.items = Array.from({ length: 65 }, (_, i) => ({
        id: `BK${String(i).padStart(4, '0')}`,
        name: `TEST概念${i}`,
      }));
    },
  ],
  ['duplicate stock', (v: Fixture) => v.stocks.push(structuredClone(v.stocks[0]))],
  [
    'duplicate concept ID',
    (v: Fixture) => v.stocks[0].concepts.items.push({ id: 'BK0001', name: 'TEST另名' }),
  ],
  [
    'duplicate concept name',
    (v: Fixture) => v.stocks[0].concepts.items.push({ id: 'BK0002', name: 'TEST概念' }),
  ],
  [
    'ETF masquerade',
    (v: Fixture) => {
      v.stocks[0].instrument_id = 'ETF:SH.510300';
    },
  ],
  [
    'TEST not public',
    (v: Fixture) => {
      v.stocks[0].instrument_id = 'TEST:SH.600001';
    },
  ],
  [
    'wrong venue shape',
    (v: Fixture) => {
      v.stocks[0].instrument_id = 'STOCK:SH600001';
    },
  ],
  [
    'index disguised as stock',
    (v: Fixture) => {
      v.stocks[0].instrument_id = 'STOCK:SH.000001';
    },
  ],
  [
    'ETF code disguised as stock',
    (v: Fixture) => {
      v.stocks[0].instrument_id = 'STOCK:SH.510300';
    },
  ],
  [
    'Shanghai code in Shenzhen',
    (v: Fixture) => {
      v.stocks[0].instrument_id = 'STOCK:SZ.600001';
    },
  ],
  [
    'blank stock name',
    (v: Fixture) => {
      v.stocks[0].name = ' ';
    },
  ],
  [
    'long stock name',
    (v: Fixture) => {
      v.stocks[0].name = 'x'.repeat(121);
    },
  ],
  [
    'control character',
    (v: Fixture) => {
      v.stocks[0].concepts.items[0].name = 'TEST\n概念';
    },
  ],
  [
    'replacement in stock name',
    (v: Fixture) => {
      v.stocks[0].name = 'TEST\uFFFD名称';
    },
  ],
  [
    'replacement in industry name',
    (v: Fixture) => {
      v.stocks[0].industry.name = 'TEST\uFFFD行业';
    },
  ],
  [
    'replacement in concept name',
    (v: Fixture) => {
      v.stocks[0].concepts.items[0].name = 'TEST\uFFFD概念';
    },
  ],
  [
    'arbitrary URL',
    (v: Fixture) => Object.assign(v.stocks[0].concepts, { source_url: 'https://example.test' }),
  ],
  [
    'ambiguous board source',
    (v: Fixture) => {
      v.stocks[0].concepts.source_id = 'boards_source';
    },
  ],
  [
    'wrong industry source',
    (v: Fixture) => {
      v.stocks[0].industry.source_id = 'eastmoney-concept-membership/v1';
    },
  ],
  [
    'mixed industry standard',
    (v: Fixture) => {
      v.stocks[0].industry.standard = '中国上市公司协会行业分类';
    },
  ],
  [
    'invalid industry code',
    (v: Fixture) => {
      v.stocks[0].industry.code = 'BANK';
    },
  ],
  [
    'missing industry hash',
    (v: Fixture) => {
      v.stocks[0].industry.response_sha256 = '';
    },
  ],
  [
    'missing concept directory hash',
    (v: Fixture) => {
      v.stocks[0].concepts.response_sha256.pop();
    },
  ],
  [
    'invalid concept hash',
    (v: Fixture) => {
      v.stocks[0].concepts.response_sha256[1] = 'bad';
    },
  ],
  [
    'duplicate source hashes',
    (v: Fixture) => {
      v.stocks[0].concepts.response_sha256[1] = v.stocks[0].concepts.response_sha256[0];
    },
  ],
  [
    'source hash overflow',
    (v: Fixture) => {
      v.stocks[0].concepts.response_sha256 = Array.from({ length: 9 }, (_, i) =>
        String(i).repeat(64),
      );
    },
  ],
  [
    'invalid concept code',
    (v: Fixture) => {
      v.stocks[0].concepts.items[0].id = 'sh000001';
    },
  ],
  [
    'available without concepts',
    (v: Fixture) => {
      v.stocks[0].concepts.items = [];
    },
  ],
  [
    'unknown with concepts',
    (v: Fixture) => {
      v.stocks[0].concepts.status = 'not_reported';
    },
  ],
  [
    'sourced unavailable',
    (v: Fixture) => {
      v.stocks[0].concepts.status = 'unavailable';
    },
  ],
  [
    'unbound no_source concepts',
    (v: Fixture) => {
      v.stocks[0].concepts.source_id = 'no_source';
    },
  ],
  [
    'invalid generated day',
    (v: Fixture) => {
      v.generated_at = '2026-02-30T10:00:00Z';
    },
  ],
  [
    'invalid source day',
    (v: Fixture) => {
      v.stocks[0].industry.updated_on = '2026-02-30';
    },
  ],
  [
    'future source day',
    (v: Fixture) => {
      v.stocks[0].industry.updated_on = '2026-12-09';
    },
  ],
  [
    'non-UTC receipt',
    (v: Fixture) => {
      v.stocks[0].industry.received_at = '2026-12-08T17:00:00+08:00';
    },
  ],
  [
    'future microsecond receipt',
    (v: Fixture) => {
      v.stocks[0].industry.received_at = '2026-12-08T10:00:00.000002Z';
    },
  ],
  [
    'missing receipt',
    (v: Fixture) => {
      v.stocks[0].concepts.received_at = null;
    },
  ],
])('rejects %s instead of partially salvaging or truncating', (_name, change) => {
  const value = fixture();
  change(value);
  expect(() => parseStockClassifications(value)).toThrow('STOCK_CLASSIFICATIONS_INVALID');
});

it('compares source dates with the Chinese receipt day without fabricating missing dates', () => {
  const value = fixture();
  value.generated_at = '2026-12-08T16:00:00.000001Z';
  value.stocks[0].industry.received_at = '2026-12-08T16:00:00Z';
  value.stocks[0].industry.updated_on = '2026-12-09';
  expect(parseStockClassifications(value)[0].industry?.updatedOn).toBe('2026-12-09');
  value.stocks[0].industry.updated_on = null;
  expect(parseStockClassifications(value)[0].industry?.updatedOn).toBeNull();
});

it('preserves the bounded complete membership and multi-page concept directory evidence', () => {
  const value = fixture();
  value.stocks[0].concepts.response_sha256 = Array.from({ length: 8 }, (_, i) =>
    String(i).repeat(64),
  );
  expect(parseStockClassifications(value)[0].concepts.items).toHaveLength(1);
  expect(value.stocks[0].concepts.response_sha256).toHaveLength(8);
});

it.each([
  null,
  [],
  {},
  { contract: 'stock-classifications/v1', generated_at: '2026-12-08T10:00:00Z' },
])('rejects missing snapshot structure %j', (value) => {
  expect(() => parseStockClassifications(value)).toThrow('STOCK_CLASSIFICATIONS_INVALID');
});

it('returns detached deep-frozen copies and does not make reads, timers or storage writes', () => {
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const timer = vi.spyOn(globalThis, 'setTimeout');
  const interval = vi.spyOn(globalThis, 'setInterval');
  const storage = vi.spyOn(Storage.prototype, 'setItem');
  const value = fixture();
  const rows = parseStockClassifications(value);
  value.stocks[0].concepts.items[0].name = 'changed after parsing';
  expect(rows[0].concepts.items[0].name).toBe('TEST概念');
  for (const obj of [
    rows,
    rows[0],
    rows[0].industry!,
    rows[0].concepts,
    rows[0].concepts.items,
    rows[0].concepts.items[0],
  ])
    expect(Object.isFrozen(obj)).toBe(true);
  expect(Reflect.set(rows[0], 'name', 'changed')).toBe(false);
  expect(fetcher).not.toHaveBeenCalled();
  expect(timer).not.toHaveBeenCalled();
  expect(interval).not.toHaveBeenCalled();
  expect(storage).not.toHaveBeenCalled();
});

it.each([null, {}, { contract: 'stock-classifications/v1', generated_at: 'bad', stocks: [] }])(
  'a damaged imported snapshot %j withdraws tags without throwing',
  async (value) => {
    mocked.value = value;
    vi.resetModules();
    const module = await import('./catalog');
    expect(() => module.getStockClassification('STOCK:SH.600001', 'TEST分类甲')).not.toThrow();
    expect(module.getStockClassification('STOCK:SH.600001', 'TEST分类甲')).toBeNull();
  },
);
