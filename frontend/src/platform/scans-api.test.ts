import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getScans,
  FINANCIAL_SCANS,
  parseScansResponse,
  SCAN_COVERAGE,
  SCAN_SCOPES,
  SCAN_REASONS,
  scansError,
  ScansApiError,
  type ScanItem,
  type ScansResponse,
} from './scans-api';
import type { AlertScope } from './alerts-api';

const CHECKED = '2026-10-13T08:00:00.000100Z';
const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function item(key: ScanItem['key'], state: ScanItem['state'] = 'fresh'): ScanItem {
  return {
    key,
    execution_scope: SCAN_SCOPES[key],
    state,
    reason_code: SCAN_REASONS[state],
    started_at: ['fresh', 'failed'].includes(state)
      ? '2026-10-13T07:59:00Z'
      : state === 'late'
        ? '2026-10-13T07:56:58Z'
        : state === 'running'
          ? '2026-10-13T07:59:00Z'
          : null,
    last_scan: ['fresh', 'failed'].includes(state)
      ? '2026-10-13T07:59:30Z'
      : state === 'late'
        ? '2026-10-13T07:56:59Z'
        : null,
    outcome:
      state === 'failed' ? 'raised' : state === 'fresh' || state === 'late' ? 'returned' : null,
  };
}
function page(
  scope: AlertScope = 'real',
  mode: ScansResponse['worker_mode'] = 'full',
): ScansResponse {
  return {
    scope,
    checked_at: CHECKED,
    expires_at: '2026-10-13T08:01:00.000100Z',
    threshold_seconds: 180,
    worker_mode: mode,
    configuration_match: mode === null ? 'unrecorded' : 'matched',
    cycle_started_at: mode === null ? null : '2026-10-13T07:50:00Z',
    coverage: [...SCAN_COVERAGE],
    items: SCAN_COVERAGE.map((key) => {
      const execution = SCAN_SCOPES[key];
      const skip =
        scope === 'fixture' && execution === 'real'
          ? 'COMPONENT_OTHER_SCOPE'
          : mode === 'research_only' && FINANCIAL_SCANS.includes(key)
            ? 'RESEARCH_ONLY_NOT_SCHEDULED'
            : null;
      return skip
        ? { ...item(key, 'not_scheduled'), reason_code: skip }
        : item(key, mode === null ? 'missing' : 'fresh');
    }),
  };
}
function replace(value: ScansResponse, key: ScanItem['key'], replacement: ScanItem) {
  value.items[SCAN_COVERAGE.indexOf(key)] = replacement;
}
describe('strict fifteen-component scan contract', () => {
  it('requires the current v5 fifteen-component order including independent cash sources', () => {
    expect(SCAN_COVERAGE).toEqual([
      'market_collection',
      'registered_observation',
      'market_research',
      'fund_distributions',
      'fund_profiles',
      'fund_cash_sources',
      'stock_profiles',
      'stock_daily',
      'backtest',
      'prediction',
      'corporate_action',
      'account_valuation',
      'account_comparison',
      'decision_window',
      'order_confirmation',
    ]);
  });
  it.each(['real', 'fixture'] as const)(
    'accepts all fixed components in %s without rebranding shared scans',
    (scope) => {
      const value = page(scope);
      expect(parseScansResponse(value, scope)).toBe(value);
      expect(Object.keys(value)).toHaveLength(9);
      expect(value.items.filter((record) => record.execution_scope === 'shared')).toHaveLength(8);
    },
  );
  it('reads actual isolated fixture/shared heartbeats while keeping all real item clocks null', () => {
    const value = page('fixture');
    expect(
      parseScansResponse(value, 'fixture').items.filter((record) => record.state === 'fresh'),
    ).toHaveLength(8);
    expect(
      value.items
        .filter((record) => record.execution_scope === 'real')
        .every(
          (record) =>
            record.started_at === null &&
            record.last_scan === null &&
            record.outcome === null &&
            record.reason_code === 'COMPONENT_OTHER_SCOPE',
        ),
    ).toBe(true);
  });
  it('represents research-only fixture financial skipping as mode coverage rather than financial offline', () => {
    const value = page('fixture', 'research_only');
    expect(parseScansResponse(value, 'fixture')).toEqual(value);
    expect(
      value.items.filter((record) => record.reason_code === 'RESEARCH_ONLY_NOT_SCHEDULED'),
    ).toHaveLength(5);
    expect(value.items.filter((record) => record.state === 'fresh')).toHaveLength(3);
  });
  it.each(['real', 'fixture'] as const)(
    'accepts %s without a recorded cycle only as missing/invalid/opposite-scope',
    (scope) => {
      const value = page(scope, null);
      expect(parseScansResponse(value, scope)).toEqual(value);
      replace(value, 'market_research', item('market_research', 'invalid'));
      expect(parseScansResponse(value, scope)).toEqual(value);
    },
  );
  it.each([
    'market_collection',
    'fund_distributions',
    'fund_profiles',
    'fund_cash_sources',
    'stock_profiles',
    'stock_daily',
  ] as const)('allows explicit disabled %s but not an inferred mode change', (key) => {
    const value = page();
    replace(value, key, item(key, 'disabled'));
    expect(parseScansResponse(value, 'real')).toEqual(value);
  });
  it('accepts one actual configuration mismatch without inventing a second one', () => {
    const value = page();
    value.configuration_match = 'mismatch';
    value.items[0] = {
      ...item('market_collection', 'invalid'),
      reason_code: 'SCAN_CONFIGURATION_MISMATCH',
    };
    expect(parseScansResponse(value, 'real')).toEqual(value);
    expect(value.items[3].state).toBe('fresh');
  });
  it('keeps profile configuration mismatch independent from distribution collection', () => {
    const value = page();
    value.configuration_match = 'mismatch';
    replace(value, 'fund_profiles', {
      ...item('fund_profiles', 'invalid'),
      reason_code: 'SCAN_CONFIGURATION_MISMATCH',
    });
    expect(parseScansResponse(value, 'real')).toBe(value);
    expect(value.items[SCAN_COVERAGE.indexOf('fund_distributions')].state).toBe('fresh');
  });
  it.each(['fund_cash_sources', 'stock_profiles', 'stock_daily'] as const)(
    'keeps independently disabled and mismatched %s separate from fund collection',
    (key) => {
      const value = page();
      value.configuration_match = 'mismatch';
      replace(value, key, {
        ...item(key, 'invalid'),
        reason_code: 'SCAN_CONFIGURATION_MISMATCH',
      });
      expect(parseScansResponse(value, 'real')).toBe(value);
      expect(value.items[SCAN_COVERAGE.indexOf('fund_profiles')].state).toBe('fresh');
      expect(value.items[SCAN_COVERAGE.indexOf('fund_distributions')].state).toBe('fresh');
    },
  );
  it.each(SCAN_COVERAGE)(
    'limits dispatch_errors to discovery/registration/dispatch components: %s',
    (key) => {
      const scope = 'real';
      const value = page(scope);
      replace(value, key, { ...item(key), outcome: 'dispatch_errors' });
      const allowed = [
        'market_research',
        'corporate_action',
        'account_valuation',
        'account_comparison',
        'decision_window',
      ].includes(key);
      if (allowed) expect(parseScansResponse(value, scope)).toEqual(value);
      else expect(() => parseScansResponse(value, scope)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['pending', 'running', 'failed'] as const)(
    'preserves actual %s phase without treating start as completion',
    (state) => {
      const value = page();
      value.cycle_started_at = '2026-10-13T07:59:00Z';
      replace(value, 'registered_observation', item('registered_observation', state));
      expect(parseScansResponse(value, 'real')).toEqual(value);
    },
  );
  it.each(['returned', 'running', 'pending'] as const)(
    'anchors late %s on finish/start/cycle respectively',
    (phase) => {
      const value = page();
      const record = item('market_research', 'late');
      if (phase !== 'returned') {
        record.last_scan = null;
        record.outcome = null;
        record.started_at = phase === 'running' ? '2026-10-13T07:56:59Z' : null;
      }
      replace(value, 'market_research', record);
      expect(parseScansResponse(value, 'real')).toEqual(value);
    },
  );
  it('keeps an old raised scan failed instead of converting it to stale success', () => {
    const value = page();
    value.cycle_started_at = '2026-10-12T07:00:00Z';
    replace(value, 'market_research', {
      ...item('market_research', 'failed'),
      started_at: '2026-10-12T07:10:00Z',
      last_scan: '2026-10-12T07:11:00Z',
    });
    expect(parseScansResponse(value, 'real').items[2].state).toBe('failed');
  });
  it.each(['fresh', 'running', 'pending'] as const)(
    'uses the earliest %s deadline including the exact 180s boundary',
    (state) => {
      const value = page();
      value.expires_at = CHECKED;
      if (state === 'pending') {
        value.cycle_started_at = '2026-10-13T07:57:00.000100Z';
        replace(value, 'market_research', item('market_research', 'pending'));
      } else if (state === 'running')
        replace(value, 'market_research', {
          ...item('market_research', 'running'),
          started_at: '2026-10-13T07:57:00.000100Z',
        });
      else
        replace(value, 'market_research', {
          ...item('market_research'),
          started_at: '2026-10-13T07:56:59Z',
          last_scan: '2026-10-13T07:57:00.000100Z',
        });
      expect(parseScansResponse(value, 'real')).toEqual(value);
    },
  );
  it('preserves a one-microsecond remaining lifetime', () => {
    const value = page();
    value.items[0].started_at = '2026-10-13T07:56:59Z';
    value.items[0].last_scan = '2026-10-13T07:57:00.000101Z';
    value.expires_at = '2026-10-13T08:00:00.000101Z';
    expect(parseScansResponse(value, 'real')).toEqual(value);
  });
  const bad: [string, (value: ScansResponse) => void][] = [
    [
      'extra top field',
      (v) => {
        Object.assign(v, { token: 'private' });
      },
    ],
    [
      'missing top field',
      (v) => {
        Reflect.deleteProperty(v, 'cycle_started_at');
      },
    ],
    [
      'wrong scope',
      (v) => {
        v.scope = 'fixture';
      },
    ],
    [
      'wrong threshold',
      (v) => {
        Object.assign(v, { threshold_seconds: 181 });
      },
    ],
    [
      'incomplete coverage',
      (v) => {
        v.coverage.pop();
      },
    ],
    [
      'reordered coverage',
      (v) => {
        v.coverage.reverse();
      },
    ],
    [
      'reordered items',
      (v) => {
        v.items.reverse();
      },
    ],
    [
      'missing component',
      (v) => {
        v.items.pop();
      },
    ],
    [
      'duplicate component',
      (v) => {
        v.items[1].key = 'market_collection';
      },
    ],
    [
      'old two-component contract',
      (v) => {
        v.items = v.items.slice(0, 2);
        v.coverage = v.coverage.slice(0, 2);
      },
    ],
    [
      'retired fourteen-component v4 contract',
      (v) => {
        v.coverage = v.coverage.filter((key) => key !== 'fund_cash_sources');
        v.items = v.items.filter((record) => record.key !== 'fund_cash_sources');
      },
    ],
    [
      'retired thirteen-component contract',
      (v) => {
        v.coverage = v.coverage.filter(
          (key) => key !== 'fund_cash_sources' && key !== 'stock_daily',
        );
        v.items = v.items.filter(
          (record) => record.key !== 'fund_cash_sources' && record.key !== 'stock_daily',
        );
      },
    ],
    [
      'retired twelve-component contract',
      (v) => {
        v.coverage = v.coverage.filter(
          (key) => key !== 'fund_cash_sources' && key !== 'stock_profiles' && key !== 'stock_daily',
        );
        v.items = v.items.filter(
          (record) =>
            record.key !== 'fund_cash_sources' &&
            record.key !== 'stock_profiles' &&
            record.key !== 'stock_daily',
        );
      },
    ],
    [
      'retired eleven-component contract',
      (v) => {
        v.coverage = v.coverage.filter(
          (key) =>
            key !== 'fund_profiles' &&
            key !== 'fund_cash_sources' &&
            key !== 'stock_profiles' &&
            key !== 'stock_daily',
        );
        v.items = v.items.filter(
          (record) =>
            record.key !== 'fund_profiles' &&
            record.key !== 'fund_cash_sources' &&
            record.key !== 'stock_profiles' &&
            record.key !== 'stock_daily',
        );
      },
    ],
    [
      'extra item secret',
      (v) => {
        Object.assign(v.items[0], { error: 'private' });
      },
    ],
    [
      'missing phase',
      (v) => {
        Reflect.deleteProperty(v.items[0], 'outcome');
      },
    ],
    [
      'unknown state',
      (v) => {
        Object.assign(v.items[0], { state: 'online' });
      },
    ],
    [
      'prototype state',
      (v) => {
        Object.assign(v.items[0], { state: 'toString' });
      },
    ],
    [
      'unknown raw reason',
      (v) => {
        Object.assign(v.items[0], { reason_code: 'private-token' });
      },
    ],
    [
      'wrong reason',
      (v) => {
        v.items[0].reason_code = 'SCAN_OVERDUE';
      },
    ],
    [
      'wrong catalog scope',
      (v) => {
        v.items[2].execution_scope = 'fixture';
      },
    ],
    [
      'scope coercion',
      (v) => {
        Object.assign(v.items[0], { execution_scope: ['real'] });
      },
    ],
    [
      'mode coercion',
      (v) => {
        Object.assign(v, { worker_mode: ['full'] });
      },
    ],
    [
      'configuration coercion',
      (v) => {
        Object.assign(v, { configuration_match: ['matched'] });
      },
    ],
    [
      'unrecorded with mode',
      (v) => {
        v.configuration_match = 'unrecorded';
      },
    ],
    [
      'mode missing but cycle present',
      (v) => {
        v.worker_mode = null;
      },
    ],
    [
      'cycle missing but mode present',
      (v) => {
        v.cycle_started_at = null;
      },
    ],
    [
      'future cycle',
      (v) => {
        v.cycle_started_at = '2026-10-13T08:00:00.000101Z';
      },
    ],
    [
      'start before cycle',
      (v) => {
        v.items[0].started_at = '2026-10-13T07:49:59.999999Z';
      },
    ],
    [
      'future start',
      (v) => {
        v.items[0].started_at = '2026-10-13T08:00:00.000101Z';
      },
    ],
    [
      'finish before start',
      (v) => {
        v.items[0].last_scan = '2026-10-13T07:58:59.999999Z';
      },
    ],
    [
      'future finish',
      (v) => {
        v.items[0].last_scan = '2026-10-13T08:00:00.000101Z';
      },
    ],
    [
      'fresh without start',
      (v) => {
        v.items[0].started_at = null;
      },
    ],
    [
      'fresh without finish',
      (v) => {
        v.items[0].last_scan = null;
      },
    ],
    [
      'fresh without outcome',
      (v) => {
        v.items[0].outcome = null;
      },
    ],
    [
      'fresh raised',
      (v) => {
        v.items[0].outcome = 'raised';
      },
    ],
    [
      'fresh beyond boundary',
      (v) => {
        v.items[0].started_at = '2026-10-13T07:56:59Z';
        v.items[0].last_scan = '2026-10-13T07:57:00.000099Z';
      },
    ],
    [
      'late at boundary',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'late'),
          last_scan: '2026-10-13T07:57:00.000100Z',
        });
      },
    ],
    [
      'pending with started time',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'pending'),
          started_at: '2026-10-13T07:59:00Z',
        });
      },
    ],
    [
      'pending finished',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'pending'),
          last_scan: '2026-10-13T07:59:30Z',
        });
      },
    ],
    [
      'old pending not late',
      (v) => {
        replace(v, 'market_collection', item('market_collection', 'pending'));
      },
    ],
    [
      'old running not late',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'running'),
          started_at: '2026-10-13T07:56:59Z',
        });
      },
    ],
    [
      'running with outcome',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'running'),
          outcome: 'returned',
        });
      },
    ],
    [
      'running with no start',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'running'),
          started_at: null,
        });
      },
    ],
    [
      'failed no finish',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'failed'),
          last_scan: null,
        });
      },
    ],
    [
      'failed returned outcome',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'failed'),
          outcome: 'returned',
        });
      },
    ],
    [
      'untrusted invalid time',
      (v) => {
        replace(v, 'market_collection', {
          ...item('market_collection', 'invalid'),
          last_scan: '2026-10-13T07:59:30Z',
        });
      },
    ],
    [
      'registered disabled',
      (v) => {
        replace(v, 'registered_observation', item('registered_observation', 'disabled'));
      },
    ],
    [
      'same-scope not scheduled',
      (v) => {
        replace(v, 'market_collection', item('market_collection', 'not_scheduled'));
      },
    ],
    [
      'old fixture scope imports heartbeat into the current contract',
      (v) => {
        replace(v, 'corporate_action', { ...item('corporate_action'), execution_scope: 'fixture' });
      },
    ],
    [
      'opposite-scope wrong skip',
      (v) => {
        v.items[SCAN_COVERAGE.indexOf('corporate_action')].reason_code = 'COMPONENT_OTHER_SCOPE';
      },
    ],
    [
      'matched config with mismatch item',
      (v) => {
        v.items[0] = {
          ...item('market_collection', 'invalid'),
          reason_code: 'SCAN_CONFIGURATION_MISMATCH',
        };
      },
    ],
    [
      'mismatch config no evidence',
      (v) => {
        v.configuration_match = 'mismatch';
      },
    ],
    [
      'mismatch on wrong component',
      (v) => {
        v.configuration_match = 'mismatch';
        v.items[1] = {
          ...item('registered_observation', 'invalid'),
          reason_code: 'SCAN_CONFIGURATION_MISMATCH',
        };
      },
    ],
    [
      'expiry before checked',
      (v) => {
        v.expires_at = '2026-10-13T08:00:00.000099Z';
      },
    ],
    [
      'expiry extended',
      (v) => {
        v.expires_at = '2026-10-13T08:01:00.000101Z';
      },
    ],
    [
      'expiry shortened arbitrarily',
      (v) => {
        v.expires_at = '2026-10-13T08:00:59Z';
      },
    ],
  ];
  it.each(bad)('rejects %s', (_, mutate) => {
    const value = page();
    mutate(value);
    expect(() => parseScansResponse(value, 'real')).toThrow('INVALID_RESPONSE');
  });
  it.each(['checked_at', 'expires_at', 'cycle_started_at', 'started_at', 'last_scan'] as const)(
    'requires strict UTC at %s',
    (field) => {
      for (const invalid of [
        '2026-10-13T08:00:00',
        '2026-10-13T16:00:00+08:00',
        '2026-02-30T08:00:00Z',
        '2026-10-13T24:00:00Z',
        '2026-10-13T08:00:00.1234567Z',
      ]) {
        const value = page();
        if (field === 'started_at' || field === 'last_scan') value.items[0][field] = invalid;
        else value[field] = invalid;
        expect(() => parseScansResponse(value, 'real')).toThrow('INVALID_RESPONSE');
      }
    },
  );
  it.each(['fresh', 'late', 'running', 'pending', 'failed', 'disabled'] as const)(
    'rejects %s without a recorded profile',
    (state) => {
      const value = page('real', null);
      replace(value, 'market_collection', item('market_collection', state));
      expect(() => parseScansResponse(value, 'real')).toThrow('INVALID_RESPONSE');
    },
  );
  it('does not compare fixture to real configuration or import real heartbeat times', () => {
    const value = page('fixture');
    value.configuration_match = 'mismatch';
    expect(() => parseScansResponse(value, 'fixture')).toThrow('INVALID_RESPONSE');
    value.configuration_match = 'matched';
    value.items[0].started_at = '2026-10-13T07:59:00Z';
    expect(() => parseScansResponse(value, 'fixture')).toThrow('INVALID_RESPONSE');
  });
});
describe('scoped GET with monotonic validity and static refusals', () => {
  it('deducts request elapsed and keeps client timing outside the exact DTO', async () => {
    const time = vi.spyOn(performance, 'now').mockReturnValue(1000);
    const signal = new AbortController().signal;
    const fetch = vi.fn(async () => {
      time.mockReturnValue(4000);
      return new Response(JSON.stringify(page()));
    });
    vi.stubGlobal('fetch', fetch);
    const result = await getScans('real', signal);
    expect(result.expiresAtMonotonic - performance.now()).toBe(57000);
    expect(Object.keys(result.response)).toHaveLength(9);
    expect(fetch).toHaveBeenCalledWith('/api/v1/system/scans?scope=real', {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    });
  });
  it('never extends validity for a slow response', async () => {
    const time = vi.spyOn(performance, 'now').mockReturnValue(1000);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        time.mockReturnValue(62000);
        return new Response(JSON.stringify(page()));
      }),
    );
    expect((await getScans('real')).expiresAtMonotonic).toBeLessThan(performance.now());
  });
  it('preserves a sub-millisecond deadline', async () => {
    vi.spyOn(performance, 'now').mockReturnValue(1000);
    const value = page();
    value.items[0].started_at = '2026-10-13T07:56:59Z';
    value.items[0].last_scan = '2026-10-13T07:57:00.000101Z';
    value.expires_at = '2026-10-13T08:00:00.000101Z';
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(value))),
    );
    expect((await getScans('real')).expiresAtMonotonic).toBe(1000.001);
  });
  it.each([403, 404, 503])(
    'preserves malformed refusal %s without private body text',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('<private-token>', { status })),
      );
      await expect(getScans('fixture')).rejects.toMatchObject({
        code: 'SCANS_UNAVAILABLE',
        status,
      });
      expect(scansError(new ScansApiError('SCANS_UNAVAILABLE', status))).not.toContain(
        'private-token',
      );
    },
  );
  it('rejects cross-scope and malformed success rather than using zero or a partial list', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(new Response(JSON.stringify(page('fixture'))))
        .mockResolvedValueOnce(new Response('<private-token>')),
    );
    await expect(getScans('real')).rejects.toThrow('INVALID_RESPONSE');
    await expect(getScans('real')).rejects.toThrow('INVALID_RESPONSE');
  });
  it('rejects invalid scope without a request', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(getScans('personal' as AlertScope)).rejects.toThrow('INVALID_QUERY');
    expect(fetch).not.toHaveBeenCalled();
  });
  it('aborts late successful reads', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return new Response(JSON.stringify(page()));
      }),
    );
    await expect(getScans('real', controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  });
  it('uses only static explanations for malformed and network errors', () => {
    expect(scansError(new Error('private-token'))).not.toContain('private-token');
    expect(scansError(new ScansApiError('INVALID_RESPONSE'))).toContain('未通过核验');
  });
});
