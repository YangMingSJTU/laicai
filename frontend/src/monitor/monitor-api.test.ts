import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getMonitorSnapshot,
  parseMonitorReceipt,
  parseMonitorSnapshot,
  validMonitorPrice,
  type MonitorCommand,
  type MonitorSnapshotV1,
} from './monitor-api';
import { monitorDemo } from './monitor-demo';

function activeSnapshot(): MonitorSnapshotV1 {
  const now = Date.now();
  const input = monitorDemo(now);
  input.source_id = input.alerts[0].source_id;
  input.alerts[0] = {
    ...input.alerts[0],
    active: true,
    quote_at: new Date(now - 10_000).toISOString(),
    triggered_at: new Date(now - 8_000).toISOString(),
    valid_until: new Date(now + 170_000).toISOString(),
  };
  return input;
}

afterEach(() => {
  vi.unstubAllGlobals();
});
describe('independent minute-monitor API boundary', () => {
  it('preserves decimal strings, complete identities and explicit closed-market data', () => {
    const input = monitorDemo();
    expect(parseMonitorSnapshot(input).instruments[0].last_price).toBe('4.012');
    expect(parseMonitorSnapshot(input).alerts[0].quote_id).toBe('b'.repeat(64));
    input.fresh_until = null;
    input.instruments = input.instruments.map((row) => ({
      ...row,
      availability: 'closed',
      reason: 'INTRADAY_CLOSED',
      last_price: null,
      previous_close: null,
    }));
    expect(parseMonitorSnapshot(input).quote_status).toBe('ready');
  });
  it('rejects malformed or stale-current facts instead of admitting partial rows', () => {
    const cases: unknown[] = [];
    const extra = monitorDemo();
    cases.push({ ...extra, unexpected: true });
    const duplicate = monitorDemo();
    duplicate.instruments.push(duplicate.instruments[0]);
    cases.push(duplicate);
    const nondecimal = monitorDemo();
    nondecimal.instruments[0].last_price = '4e0';
    cases.push(nondecimal);
    const stale = monitorDemo();
    stale.instruments[0].availability = 'stale';
    cases.push(stale);
    const future = monitorDemo();
    future.instruments[0].quote_at = new Date(Date.now() + 500_000).toISOString();
    cases.push(future);
    const publicLeak = monitorDemo();
    cases.push({
      ...publicLeak,
      alerts: [{ ...publicLeak.alerts[0], rule_snapshot: publicLeak.rules[0] }],
    });
    for (const value of cases)
      expect(() => parseMonitorSnapshot(value)).toThrow('INVALID_RESPONSE');
  });
  it('accepts only positive bounded ordinary decimal price text', () => {
    for (const value of ['0', '-1', '1e2', '01', '1,000', '1.123456789', '1000000000000'])
      expect(validMonitorPrice(value)).toBe(false);
    for (const value of ['0.00000001', '4.000', '999999999999.99999999'])
      expect(validMonitorPrice(value)).toBe(true);
  });
  it('binds active alerts to the current source, fresh instrument and enabled original rule version', () => {
    expect(parseMonitorSnapshot(activeSnapshot()).alerts[0].active).toBe(true);
    const changes: ((value: MonitorSnapshotV1) => void)[] = [
      (value) => {
        value.source_id = 'other-source';
      },
      (value) => {
        value.rules = [];
      },
      (value) => {
        value.rules[0].enabled = false;
      },
      (value) => {
        value.rules[0].version++;
      },
      (value) => {
        value.rules[0].instrument_id = value.instruments[1].instrument_id;
      },
      (value) => {
        value.rules[0].side = 'sell';
      },
      (value) => {
        value.rules[0].direction = 'cross_below';
      },
      (value) => {
        value.rules[0].threshold = '3.000';
      },
      (value) => {
        value.rules[0].updated_at = value.checked_at;
      },
      (value) => {
        value.instruments.shift();
      },
      (value) => {
        value.instruments[0].availability = 'unavailable';
        value.instruments[0].last_price = null;
      },
      (value) => {
        value.instruments[0].last_price = '3.99999999';
      },
      (value) => {
        value.alerts[0].price = '3.99999999';
      },
      (value) => {
        value.alerts[0].quote_at = new Date(Date.parse(value.checked_at) - 1_000).toISOString();
        value.alerts[0].triggered_at = value.checked_at;
        value.alerts[0].valid_until = new Date(
          Date.parse(value.checked_at) + 179_000,
        ).toISOString();
      },
      (value) => {
        value.alerts[0].valid_until = value.checked_at;
      },
      (value) => {
        value.alerts.push({
          ...value.alerts[0],
          active: false,
          id: 'f'.repeat(64),
          triggered_at: new Date(Date.parse(value.checked_at) - 1_000).toISOString(),
        });
      },
      (value) => {
        value.alerts.push({ ...value.alerts[0], id: 'd'.repeat(64) });
      },
    ];
    for (const change of changes) {
      const input = activeSnapshot();
      change(input);
      expect(() => parseMonitorSnapshot(input)).toThrow('INVALID_RESPONSE');
    }
  });
  it('checks active price sides with exact decimals beyond Number precision', () => {
    const input = activeSnapshot();
    input.rules[0].threshold = input.alerts[0].threshold = '999999999999.99999998';
    input.alerts[0].price = input.instruments[0].last_price = '999999999999.99999999';
    expect(parseMonitorSnapshot(input).alerts[0].active).toBe(true);
    input.instruments[0].last_price = '999999999999.99999997';
    expect(() => parseMonitorSnapshot(input)).toThrow('INVALID_RESPONSE');
    input.rules[0].direction = input.alerts[0].direction = 'cross_below';
    input.alerts[0].price = input.instruments[0].last_price;
    expect(parseMonitorSnapshot(input).alerts[0].active).toBe(true);
    input.instruments[0].last_price = '999999999999.99999999';
    expect(() => parseMonitorSnapshot(input)).toThrow('INVALID_RESPONSE');
  });
  it('requires JSON/no-store on successful reads and uses an isolated GET endpoint', async () => {
    const fetcher = vi.fn(
      async () =>
        new Response(JSON.stringify(monitorDemo()), {
          headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
        }),
    );
    vi.stubGlobal('fetch', fetcher);
    await getMonitorSnapshot();
    expect(fetcher).toHaveBeenCalledWith(
      '/api/v1/monitor',
      expect.objectContaining({ cache: 'no-store' }),
    );
    fetcher.mockResolvedValueOnce(
      new Response(JSON.stringify(monitorDemo()), {
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await expect(getMonitorSnapshot()).rejects.toThrow('INVALID_RESPONSE');
  });
  it('binds command confirmations to the original key, price, identity and version', () => {
    const rule = monitorDemo().rules[0];
    const command: MonitorCommand = {
      kind: 'create',
      request_id: '00000000-0000-4000-8000-000000000010',
      body: {
        instrument_id: rule.instrument_id,
        threshold: '4.0',
        side: rule.side,
        direction: rule.direction,
      },
    };
    const receipt = {
      contract: 'intraday-command/v1',
      request_id: command.request_id,
      status: 'confirmed',
      rule,
    };
    expect(parseMonitorReceipt(receipt, command).rule.threshold).toBe('4.000');
    expect(() => parseMonitorReceipt({ ...receipt, request_id: rule.id }, command)).toThrow(
      'INVALID_RESPONSE',
    );
    expect(() =>
      parseMonitorReceipt({ ...receipt, rule: { ...rule, threshold: '4.01' } }, command),
    ).toThrow('INVALID_RESPONSE');
    const toggle: MonitorCommand = {
      kind: 'enabled',
      request_id: command.request_id,
      rule_id: rule.id,
      expected_version: 1,
      enabled: false,
    };
    expect(() => parseMonitorReceipt(receipt, toggle)).toThrow('INVALID_RESPONSE');
    expect(
      parseMonitorReceipt({ ...receipt, rule: { ...rule, version: 2, enabled: false } }, toggle)
        .rule.enabled,
    ).toBe(false);
  });
});
