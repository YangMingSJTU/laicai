import snapshot from './snapshot.json';

export type StockClassification = Readonly<{
  instrumentId: string;
  name: string;
  industry: Readonly<{
    name: string;
    standard: string;
    updatedOn: string | null;
    receivedAt: string;
    sourceLabel: string;
    sourceUrl: string;
  }> | null;
  concepts: Readonly<{
    status: 'available' | 'unavailable' | 'not_reported';
    items: readonly Readonly<{ id: string; name: string }>[];
    updatedOn: string | null;
    receivedAt: string | null;
    sourceLabel: string;
    sourceUrl: string;
  }>;
}>;

const INDUSTRY_SOURCE = 'baostock-stock-industry/v1';
const CONCEPT_SOURCE = 'eastmoney-concept-membership/v1';
const INDUSTRY_URL = 'https://www.baostock.com/mainContent?file=stockIndustry.md';
const CONCEPT_URL = 'https://quote.eastmoney.com/center/boardlist.html#concept_board';
// This catalog is scoped to ordinary Shanghai/Shenzhen A shares, never indices or ETFs.
const STOCK_ID = /^STOCK:(?:SH\.6[0-9]{5}|SZ\.[03][0-9]{5})$/;
const UTC = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(?:Z|\+00:00)$/;

function requireValue(ok: unknown): asserts ok {
  if (!ok) throw new Error('STOCK_CLASSIFICATIONS_INVALID');
}
function closed(value: unknown, keys: string): asserts value is Record<string, unknown> {
  requireValue(value !== null && typeof value === 'object' && !Array.isArray(value));
  const names = keys.split(' ');
  requireValue(
    Object.keys(value).length === names.length && names.every((key) => Object.hasOwn(value, key)),
  );
}
function text(value: unknown, max = 120): asserts value is string {
  requireValue(
    typeof value === 'string' &&
      value.length > 0 &&
      value.length <= max &&
      value.trim() === value &&
      !Array.from(value).some((character) => {
        const code = character.charCodeAt(0);
        return code < 32 || (code >= 127 && code <= 159) || code === 0xfffd;
      }),
  );
}
function hash(value: unknown) {
  requireValue(typeof value === 'string' && /^[a-f0-9]{64}$/.test(value));
}
function clock(value: unknown): asserts value is string {
  requireValue(typeof value === 'string' && UTC.test(value));
  requireValue(
    Number.isFinite(Date.parse(value)) &&
      new Date(value).toISOString().slice(0, 19) === value.slice(0, 19),
  );
}
function micros(value: string) {
  const parts = UTC.exec(value)!;
  return BigInt(Date.parse(parts[1] + 'Z')) * 1000n + BigInt((parts[2] ?? '').padEnd(6, '0'));
}
function sourceDay(value: unknown, receivedAt: string): asserts value is string | null {
  if (value === null) return;
  requireValue(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value));
  const parsed = Date.parse(value + 'T00:00:00Z');
  requireValue(Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 10) === value);
  // Both admitted providers report Chinese calendar dates, distinct from receipt UTC clocks.
  const receivedDay = new Date(Date.parse(receivedAt) + 8 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10);
  requireValue(value <= receivedDay);
}

function industry(value: unknown, generatedAt: string): StockClassification['industry'] {
  if (value === null) return null;
  closed(value, 'source_id name code standard updated_on received_at response_sha256');
  requireValue(value.source_id === INDUSTRY_SOURCE && value.standard === '证监会行业分类');
  text(value.name);
  requireValue(typeof value.code === 'string' && /^[A-Z][0-9]{2}$/.test(value.code));
  clock(value.received_at);
  requireValue(micros(value.received_at) <= micros(generatedAt));
  sourceDay(value.updated_on, value.received_at);
  hash(value.response_sha256);
  return Object.freeze({
    name: value.name,
    standard: value.standard,
    updatedOn: value.updated_on,
    receivedAt: value.received_at,
    sourceLabel: 'BaoStock行业分类',
    sourceUrl: INDUSTRY_URL,
  });
}

function concepts(value: unknown, generatedAt: string): StockClassification['concepts'] {
  closed(value, 'status source_id items updated_on received_at response_sha256');
  requireValue(Array.isArray(value.items) && value.items.length <= 64);
  requireValue(Array.isArray(value.response_sha256));
  if (value.source_id === 'no_source') {
    requireValue(
      value.status === 'unavailable' &&
        value.items.length === 0 &&
        value.updated_on === null &&
        value.received_at === null &&
        value.response_sha256.length === 0,
    );
    return Object.freeze({
      status: 'unavailable',
      items: Object.freeze([]),
      updatedOn: null,
      receivedAt: null,
      sourceLabel: '概念来源未接入',
      sourceUrl: '',
    });
  }
  requireValue(value.source_id === CONCEPT_SOURCE);
  requireValue(value.status === 'available' || value.status === 'not_reported');
  requireValue((value.status === 'available') === value.items.length > 0);
  // Preserve the membership response plus every bounded concept-directory page.
  requireValue(value.response_sha256.length >= 2 && value.response_sha256.length <= 8);
  value.response_sha256.forEach(hash);
  requireValue(new Set(value.response_sha256).size === value.response_sha256.length);
  clock(value.received_at);
  requireValue(micros(value.received_at) <= micros(generatedAt));
  sourceDay(value.updated_on, value.received_at);
  const ids = new Set<string>();
  const names = new Set<string>();
  const items = value.items.map((item: unknown) => {
    closed(item, 'id name');
    requireValue(typeof item.id === 'string' && /^BK[0-9]{4}$/.test(item.id));
    text(item.name);
    requireValue(!ids.has(item.id) && !names.has(item.name));
    ids.add(item.id);
    names.add(item.name);
    return Object.freeze({ id: item.id, name: item.name });
  });
  return Object.freeze({
    status: value.status,
    items: Object.freeze(items),
    updatedOn: value.updated_on,
    receivedAt: value.received_at,
    sourceLabel: '东方财富概念板块',
    sourceUrl: CONCEPT_URL,
  });
}

/** Parse a complete bounded snapshot; no truncation, network, timing or business writes. */
export function parseStockClassifications(value: unknown): readonly StockClassification[] {
  closed(value, 'contract generated_at stocks');
  requireValue(value.contract === 'stock-classifications/v1');
  clock(value.generated_at);
  const generatedAt = value.generated_at;
  requireValue(Array.isArray(value.stocks) && value.stocks.length <= 100);
  const ids = new Set<string>();
  return Object.freeze(
    value.stocks.map((stock: unknown) => {
      closed(stock, 'instrument_id name industry concepts');
      requireValue(typeof stock.instrument_id === 'string' && STOCK_ID.test(stock.instrument_id));
      text(stock.name);
      requireValue(!ids.has(stock.instrument_id));
      ids.add(stock.instrument_id);
      return Object.freeze({
        instrumentId: stock.instrument_id,
        name: stock.name,
        industry: industry(stock.industry, generatedAt),
        concepts: concepts(stock.concepts, generatedAt),
      });
    }),
  );
}

let catalog: readonly StockClassification[] = [];
try {
  catalog = parseStockClassifications(snapshot);
} catch {
  // Untrusted or damaged static metadata withdraws tags only, never the recommendation.
}
const byId = new Map(catalog.map((row) => [row.instrumentId, row]));

export function getStockClassification(
  instrumentId: string,
  name: string,
): StockClassification | null {
  if (typeof instrumentId !== 'string' || typeof name !== 'string' || !STOCK_ID.test(instrumentId))
    return null;
  const row = byId.get(instrumentId);
  return row?.name === name ? row : null;
}
