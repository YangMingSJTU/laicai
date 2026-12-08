import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  emptyReportReading,
  readReportReading,
  reportCountPreference,
  reportReadingKey,
  reportVisibleCount,
  REPORT_DETAIL_KEYS,
  REPORT_READING_CONTRACT,
  REPORT_READING_MAX_COUNT,
  REPORT_READING_MAX_IDENTITIES,
  REPORT_READING_MAX_RAW,
  REPORT_READING_STORAGE,
  saveReportReading,
  validReportReadingIdentity,
  type ReportReading,
  type ReportReadingIdentity,
} from './strategy-report-reading';

const identity: ReportReadingIdentity = {
  scope: 'fixture',
  instrumentId: 'TEST:REPORT-READING',
  releaseId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  reportHash: 'a'.repeat(64),
};
const reading = (): ReportReading => ({
  details: Object.fromEntries(
    REPORT_DETAIL_KEYS.map((key) => [key, true]),
  ) as ReportReading['details'],
  counts: { strategyTrades: 60, strategyPositions: 40, strategyEvents: 80, benchmarkTrades: 100 },
});
function store(items: unknown[], extra = {}) {
  sessionStorage.setItem(
    REPORT_READING_STORAGE,
    JSON.stringify({ contract: REPORT_READING_CONTRACT, items, ...extra }),
  );
}
const item = () => ({ identity, reading: reading() });
const saved = () => JSON.parse(sessionStorage.getItem(REPORT_READING_STORAGE)!);
beforeEach(() => sessionStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe('independent bounded immutable-report reading preferences', () => {
  it('stores only the complete identity, six booleans and four presentation counts', () => {
    saveReportReading(identity, reading());
    expect(saved()).toEqual({ contract: REPORT_READING_CONTRACT, items: [item()] });
    expect(readReportReading(identity)).toEqual(reading());
    expect(sessionStorage.getItem('laicai.market-disclosures.v1')).toBeNull();
    expect(sessionStorage.getItem('laicai.market-query-intents.v1')).toBeNull();
    expect(Object.values(reading().details)).toHaveLength(6);
    expect(Object.values(reading().counts)).toHaveLength(4);
  });

  it('isolates scope, instrument, release and immutable report hash', () => {
    saveReportReading(identity, reading());
    const others: ReportReadingIdentity[] = [
      { ...identity, scope: 'real', instrumentId: 'XSHG:600519' },
      { ...identity, instrumentId: 'TEST:OTHER' },
      { ...identity, releaseId: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb' },
      { ...identity, reportHash: 'b'.repeat(64) },
    ];
    for (const other of others) expect(readReportReading(other)).toEqual(emptyReportReading());
    expect(readReportReading(identity)).toEqual(reading());
  });

  it.each([
    null,
    [],
    {},
    { ...identity, scope: 'demo' },
    { ...identity, scope: 'real' },
    { ...identity, instrumentId: 'XSHG:600519' },
    { ...identity, instrumentId: 'TEST:has space' },
    { ...identity, instrumentId: 'TEST:' + 'a'.repeat(48) },
    { ...identity, releaseId: identity.releaseId.toUpperCase() },
    { ...identity, reportHash: 'A'.repeat(64) },
    { ...identity, reportHash: 'a'.repeat(63) },
    { ...identity, reportHash: 'a'.repeat(64) + '\n' },
    { ...identity, cursor: 'untrusted' },
  ])('rejects illegal or extended identity %j before accessing storage', (candidate) => {
    const get = vi.spyOn(Storage.prototype, 'getItem');
    const set = vi.spyOn(Storage.prototype, 'setItem');
    expect(validReportReadingIdentity(candidate)).toBe(false);
    const bad = candidate as ReportReadingIdentity;
    expect(reportReadingKey(bad)).toBeNull();
    expect(readReportReading(bad)).toEqual(emptyReportReading());
    saveReportReading(bad, reading());
    expect(get).not.toHaveBeenCalled();
    expect(set).not.toHaveBeenCalled();
  });

  it.each([0, 1, 19, 21, 39, 20.5, -20, 10_020, Infinity, NaN, '20', null])(
    'rejects a noncanonical persisted display count %j',
    (count) => {
      const invalid = reading();
      invalid.counts.strategyTrades = count as number;
      store([{ identity, reading: invalid }]);
      expect(readReportReading(identity)).toEqual(emptyReportReading());
      const set = vi.spyOn(Storage.prototype, 'setItem');
      saveReportReading(identity, invalid);
      expect(set).not.toHaveBeenCalled();
    },
  );

  it.each([
    () => [{ ...item(), amount: '1000000' }],
    () => [{ identity, reading: { ...reading(), cursor: 'hidden-page' } }],
    () => [{ identity, reading: { ...reading(), details: { ...reading().details, other: true } } }],
    () => [{ identity, reading: { ...reading(), counts: { ...reading().counts, page: 2 } } }],
    () => [{ identity, reading: { ...reading(), details: { ...reading().details, manifest: 1 } } }],
    () => [{ identity, reading: { details: {}, counts: {} } }],
    () => [{ identity: { ...identity, permission: true }, reading: reading() }],
    () => [item(), item()],
    () => [{ identity: { ...identity, scope: 'real' }, reading: reading() }],
  ])(
    'rejects unknown fields, non-booleans or duplicate identities in a saved envelope',
    (items) => {
      store(items());
      expect(readReportReading(identity)).toEqual(emptyReportReading());
    },
  );

  it('rejects unknown envelope fields, wrong contracts, malformed JSON and oversized raw storage', () => {
    store([item()], { selectedReport: identity.reportHash });
    expect(readReportReading(identity)).toEqual(emptyReportReading());
    store([item()], { contract: 'strategy-report-reading/v2' });
    expect(readReportReading(identity)).toEqual(emptyReportReading());
    for (const raw of ['{', 'null', '[]', ' '.repeat(REPORT_READING_MAX_RAW + 1)]) {
      sessionStorage.setItem(REPORT_READING_STORAGE, raw);
      expect(readReportReading(identity)).toEqual(emptyReportReading());
    }
  });

  it('rejects duplicate JSON fields and noncanonical encodings instead of admitting their last value', () => {
    saveReportReading(identity, reading());
    const original = sessionStorage.getItem(REPORT_READING_STORAGE)!;
    const duplicate = original.replace('"manifest":true', '"manifest":false,"manifest":true');
    const duplicateContract = original.replace(
      '"contract":"strategy-report-reading/v1"',
      '"contract":"untrusted","contract":"strategy-report-reading/v1"',
    );
    for (const raw of [
      duplicate,
      duplicateContract,
      `${original}\n`,
      original.replace('60', '6e1'),
    ]) {
      sessionStorage.setItem(REPORT_READING_STORAGE, raw);
      expect(readReportReading(identity)).toEqual(emptyReportReading());
    }
  });

  it('keeps at most100 identities and moves only explicitly saved preferences to the newest end', () => {
    for (let index = 0; index <= REPORT_READING_MAX_IDENTITIES; index++) {
      saveReportReading(
        { ...identity, reportHash: index.toString(16).padStart(64, '0') },
        reading(),
      );
    }
    const all = saved().items;
    expect(all).toHaveLength(100);
    expect(all[0].identity.reportHash).toBe('1'.padStart(64, '0'));
    expect(all.at(-1).identity.reportHash).toBe('64'.padStart(64, '0'));
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    readReportReading(all[0].identity);
    expect(writes).not.toHaveBeenCalled();
    saveReportReading(all[0].identity, emptyReportReading());
    expect(saved().items.at(-1).identity).toEqual(all[0].identity);
    expect(sessionStorage.getItem(REPORT_READING_STORAGE)!.length).toBeLessThan(
      REPORT_READING_MAX_RAW,
    );
  });

  it('rejects more than100 stored identities rather than trusting an unbounded input', () => {
    store(
      Array.from({ length: 101 }, (_, index) => ({
        ...item(),
        identity: { ...identity, reportHash: index.toString(16).padStart(64, '0') },
      })),
    );
    expect(readReportReading(identity)).toEqual(emptyReportReading());
  });

  it('survives blocked storage reads and writes without serializing an error', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('private failure', 'SecurityError');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('private failure', 'QuotaExceededError');
    });
    expect(readReportReading(identity)).toEqual(emptyReportReading());
    expect(() => saveReportReading(identity, reading())).not.toThrow();
  });

  it('retains a bounded20-step preference while displaying only actual immutable rows', () => {
    expect(reportCountPreference(21)).toBe(40);
    expect(reportCountPreference(10_020)).toBe(REPORT_READING_MAX_COUNT);
    expect(reportCountPreference(Infinity)).toBe(20);
    expect(reportVisibleCount(40, 25)).toBe(25);
    expect(reportVisibleCount(40, 0)).toBe(0);
    expect(reportVisibleCount(40, 45)).toBe(40);
    expect(reportVisibleCount(40, -1)).toBe(0);
    expect(reportVisibleCount(21, 45)).toBe(20);
    expect(reportVisibleCount(10_000, 12)).toBe(12);
  });
});
