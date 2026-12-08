import { afterEach, describe, expect, it, vi } from 'vitest';
import { AccountApiError, exportLedger, ledgerError, parseLedgerExport } from './accounts-api';
import {
  accountFixture,
  ledgerFixture,
  ledgerResponse,
  registeredAccountFixture,
} from './accounts.test-support';

afterEach(() => vi.unstubAllGlobals());
const statement = () => ledgerFixture() as unknown as Record<string, unknown>;
const record = (value: unknown) => value as Record<string, unknown>;
const entries = (value: unknown) => value as Record<string, unknown>[];
const registeredColumns = {
  registered_observation_id: 'id',
  registered_run_id: 'run_id',
  registered_attempt: 'attempt',
  registered_instance_revision: 'instance_revision',
  registered_input_hash: 'input_hash',
  registered_result_hash: 'result_hash',
  registered_contract_hash: 'contract_hash',
  registered_generated_at: 'generated_at',
  registered_recorded_at: 'recorded_at',
  registered_valid_until: 'valid_until',
} as const;
function decisionSource(account = accountFixture()) {
  const context = account.source_context[0];
  return {
    fact_id: '1'.padStart(64, '0'),
    sequence: 1,
    kind: 'decision',
    snapshot_id: context.snapshot_id,
    calendar_id: context.calendar_id,
    observation_id: context.observation_id,
    receipt_id: null,
    source_id: null,
    input_hash: 'a'.repeat(64),
    received_at: null,
    ...Object.fromEntries(
      Object.entries(registeredColumns).map(([field, key]) => [
        field,
        context.registered_observation?.[key] ?? null,
      ]),
    ),
  };
}

describe('strict ledger statement boundary', () => {
  it('reads the exact current fixture facts without modifying their values', () => {
    const account = accountFixture();
    const value = ledgerFixture(account);
    const before = structuredClone(value);
    expect(parseLedgerExport(value, account, 'fixture')).toBe(value);
    expect(value).toEqual(before);
  });
  it.each([
    ['contract', 'another/v1'],
    ['export_kind', 'backup'],
    ['ledger_id', 'bad-hash'],
    ['orders', []],
    ['events', []],
    ['facts', null],
    ['source_refs', null],
    ['notes', []],
    ['notes', ['']],
  ])('rejects invalid or incomplete %s', (field, value) => {
    expect(() =>
      parseLedgerExport({ ...statement(), [field]: value }, accountFixture(), 'fixture'),
    ).toThrow('LEDGER_RESPONSE_INVALID');
  });
  it.each([
    ['id', 'other-account'],
    ['role', 'benchmark'],
    ['instrument_id', 'XSHG:510300'],
    ['data_mode', 'real'],
    ['revision', 4],
    ['revision', '3'],
    ['currency', 'USD'],
    ['release_id', 'other-release'],
    ['state_hash', 'c'.repeat(64)],
    ['binding_hash', 'd'.repeat(64)],
    ['cash', '0'],
  ])('rejects foreign account metadata %s', (field, value) => {
    const body = statement();
    record(body.account)[field] = value;
    expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
  });
  it.each(['cash', 'frozen_cash', 'available_cash', 'trading_fees', 'realized_pnl'])(
    'never accepts numeric or missing balance %s',
    (field) => {
      const body = statement();
      record(body.balances)[field] = 0;
      expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
        'LEDGER_RESPONSE_INVALID',
      );
      delete record(body.balances)[field];
      expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
        'LEDGER_RESPONSE_INVALID',
      );
    },
  );
  it.each([
    'cash',
    'frozen',
    'quantity',
    'cost',
    'receivable',
    'payable',
    'realized_pnl',
    'commission',
    'tax',
  ])('rejects numeric rather than decimal-string event %s', (field) => {
    const body = statement();
    entries(body.events)[0][field] = 0;
    expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
  });
  it.each([
    '2026-02-30T08:00:00Z',
    '2026-09-20T24:00:00Z',
    '2026-09-20T08:00:00',
    '0000-01-01T00:00:00Z',
  ])('rejects impossible or naive fact instant %s', (instant) => {
    const body = statement();
    entries(body.facts)[0].processed_at = instant;
    expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
  });
  it.each(['top', 'account', 'balances', 'order', 'event', 'fact', 'position'])(
    'rejects unreviewed extra data at %s, including raw provider fields',
    (level) => {
      const body = statement();
      const target =
        level === 'top'
          ? body
          : level === 'account'
            ? record(body.account)
            : level === 'balances'
              ? record(body.balances)
              : level === 'position'
                ? entries(record(body.balances).positions)[0]
                : entries(body[`${level}s`])[0];
      target.raw_provider_data = { credentials: 'must-not-download' };
      expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
        'LEDGER_RESPONSE_INVALID',
      );
    },
  );
  it('binds source references to known fact sequence without inventing decision receipt time', () => {
    const body = statement();
    const source = decisionSource();
    body.source_refs = [source];
    expect(parseLedgerExport(body, accountFixture(), 'fixture')).toBe(body);
    source.received_at = '2026-09-20T08:00:00Z' as unknown as null;
    expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
    source.received_at = null;
    source.sequence = 2;
    expect(() => parseLedgerExport(body, accountFixture(), 'fixture')).toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
  });
  it('accepts only registered identifiers, hashes and clocks matching the displayed frozen source', () => {
    const account = registeredAccountFixture();
    const body = ledgerFixture(account) as unknown as Record<string, unknown>;
    const source = decisionSource(account);
    body.source_refs = [source];
    const before = structuredClone(body);
    expect(parseLedgerExport(body, account, 'fixture')).toBe(body);
    expect(body).toEqual(before);
    for (const field of ['observation_id', ...Object.keys(registeredColumns)]) {
      const changed = structuredClone(body);
      entries(changed.source_refs)[0][field] = null;
      expect(() => parseLedgerExport(changed, account, 'fixture')).toThrow(
        'LEDGER_RESPONSE_INVALID',
      );
    }
    const changed = structuredClone(body);
    entries(changed.source_refs)[0].publication = { private_provider_proof: 'NEVER_DOWNLOAD' };
    expect(() => parseLedgerExport(changed, account, 'fixture')).toThrow('LEDGER_RESPONSE_INVALID');
  });
  it('does not attach a registered observation to a confirmation or accept foreign market provenance', () => {
    const account = registeredAccountFixture();
    const body = ledgerFixture(account) as unknown as Record<string, unknown>;
    const source = decisionSource(account);
    body.source_refs = [source];
    source.snapshot_id = 'foreign-snapshot';
    expect(() => parseLedgerExport(body, account, 'fixture')).toThrow('LEDGER_RESPONSE_INVALID');
    source.snapshot_id = account.source_context[0].snapshot_id;
    source.kind = 'confirmation';
    entries(body.facts)[0].operation = 'confirm';
    expect(() => parseLedgerExport(body, account, 'fixture')).toThrow('LEDGER_RESPONSE_INVALID');
  });
  it('preserves high precision decimal text in a statement', () => {
    const account = accountFixture();
    account.cash = '999999999999999999.01';
    account.available_cash = '999999999999994999.01';
    account.positions[0].quantity = '9007199254740993.123456789012';
    const body = ledgerFixture(account);
    expect(parseLedgerExport(body, account, 'fixture').balances).toEqual(body.balances);
  });
  it('requires every operation at the displayed revision, its chain and final state', () => {
    const account = accountFixture();
    const body = statement();
    body.facts = entries(body.facts).slice(0, -1);
    expect(() => parseLedgerExport(body, account, 'fixture')).toThrow('LEDGER_RESPONSE_INVALID');
    body.facts = ledgerFixture().facts;
    entries(body.facts)[1].previous_hash = 'c'.repeat(64);
    expect(() => parseLedgerExport(body, account, 'fixture')).toThrow('LEDGER_RESPONSE_INVALID');
    body.facts = ledgerFixture().facts;
    entries(body.facts).at(-1)!.result_hash = 'c'.repeat(64);
    expect(() => parseLedgerExport(body, account, 'fixture')).toThrow('LEDGER_RESPONSE_INVALID');
    body.facts = ledgerFixture().facts;
    entries(body.facts)[0].id = 'not-a-hash';
    expect(() => parseLedgerExport(body, account, 'fixture')).toThrow('LEDGER_RESPONSE_INVALID');
  });
});

describe('read-only ledger download protocol', () => {
  it.each(['json', 'csv'] as const)(
    'downloads validated %s with explicit revision and only GET',
    async (format) => {
      const fetch = vi.fn().mockResolvedValue(ledgerResponse(accountFixture(), format));
      vi.stubGlobal('fetch', fetch);
      const blob = await exportLedger(accountFixture(), 'fixture', format);
      expect(blob.size).toBeGreaterThan(0);
      const [path, init] = fetch.mock.calls[0];
      const url = new URL(path, 'http://localhost');
      expect(url.pathname).toBe('/api/v1/simulations/accounts/fixture-account-1/export');
      expect(Object.fromEntries(url.searchParams)).toEqual({
        scope: 'fixture',
        format,
        expected_revision: '3',
      });
      expect(init).toMatchObject({ cache: 'no-store' });
      expect(init.method ?? 'GET').toBe('GET');
      expect(init.body).toBeUndefined();
      if (format === 'csv')
        expect([...new Uint8Array(await blob.arrayBuffer()).slice(0, 3)]).toEqual([
          0xef, 0xbb, 0xbf,
        ]);
    },
  );
  it('never probes a real-scope export endpoint', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(exportLedger(accountFixture(), 'real', 'json')).rejects.toMatchObject({
      status: 403,
      code: 'DERIVED_EXPORT_NOT_ALLOWED',
    });
    const foreign = accountFixture();
    foreign.data_mode = 'real';
    await expect(exportLedger(foreign, 'fixture', 'json')).rejects.toMatchObject({ status: 403 });
    expect(fetch).not.toHaveBeenCalled();
  });
  it('denies a matching real account export independently of successful account reads', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const real = { ...accountFixture(), data_mode: 'real' as const, instrument_id: 'XSHG:510300' };
    await expect(exportLedger(real, 'real', 'json')).rejects.toMatchObject({
      status: 403,
      code: 'DERIVED_EXPORT_NOT_ALLOWED',
    });
    expect(fetch).not.toHaveBeenCalled();
  });
  it('rejects an unknown runtime format before sending a request', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(exportLedger(accountFixture(), 'fixture', 'xml' as 'json')).rejects.toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each([
    ['X-Laicai-Account-Id', 'other'],
    ['X-Laicai-Account-Revision', '4'],
    ['X-Laicai-State-Hash', 'c'.repeat(64)],
    ['X-Laicai-Binding-Hash', 'd'.repeat(64)],
    ['X-Laicai-Data-Mode', 'real'],
    ['X-Laicai-Currency', 'USD'],
    ['X-Laicai-Ledger-Id', 'bad'],
    ['Cache-Control', 'public'],
    ['X-Content-Type-Options', ''],
    ['Content-Type', 'text/html'],
  ])('rejects changed or unsafe %s header', async (header, value) => {
    const response = ledgerResponse();
    response.headers.set(header, value);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(exportLedger(accountFixture(), 'fixture', 'json')).rejects.toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
  });
  it.each([403, 409, 503])(
    'shows safe local guidance for %i without proxy-body leakage',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(new Response('private://secret', { status })),
      );
      const error = await exportLedger(accountFixture(), 'fixture', 'json').catch(
        (reason: unknown) => reason,
      );
      expect(error).toBeInstanceOf(AccountApiError);
      expect(ledgerError(error)).not.toContain('secret');
      expect(ledgerError(error)).toContain(
        status === 409 ? '版本已变化' : status === 403 ? '未获允许' : '导出失败',
      );
    },
  );
  it('rejects a header/body ledger identity mismatch', async () => {
    const response = ledgerResponse();
    response.headers.set('X-Laicai-Ledger-Id', 'f'.repeat(64));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(exportLedger(accountFixture(), 'fixture', 'json')).rejects.toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
  });
  it.each(['record_type\r\naccount\r\n', '\uFEFFunexpected_header\r\naccount\r\n'])(
    'rejects a CSV without BOM or required schema header',
    async (body) => {
      const headers = ledgerResponse(accountFixture(), 'csv').headers;
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body, { headers })));
      await expect(exportLedger(accountFixture(), 'fixture', 'csv')).rejects.toThrow(
        'LEDGER_RESPONSE_INVALID',
      );
    },
  );
  it('rejects undecodable UTF8 rather than replacing bytes silently', async () => {
    const headers = ledgerResponse().headers;
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(new Uint8Array([0xff, 0xfe]), { headers })),
    );
    await expect(exportLedger(accountFixture(), 'fixture', 'json')).rejects.toThrow(
      'LEDGER_RESPONSE_INVALID',
    );
  });
});
