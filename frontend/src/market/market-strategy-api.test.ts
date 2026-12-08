import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getMarketStrategyDirectory,
  getMarketStrategySummary,
  getMarketStrategyHistory,
  parseMarketStrategyDirectory,
  parseMarketStrategySummary,
  parseMarketStrategyHistory,
  validateMarketStrategyDirectoryPages,
  validateMarketStrategyHistoryPages,
} from './market-strategy-api';
import {
  marketStrategySummary,
  marketStrategyChoice,
  marketStrategyDirectory,
  marketStrategyHistory,
} from './market-strategy.test-support';

const options = { scope: 'fixture' as const, instrumentId: 'TEST:MKT05' };
const summaryOptions = () => ({ ...options, releaseId: marketStrategySummary().release.id });
afterEach(() => vi.unstubAllGlobals());
describe('closed market strategy readonly contracts', () => {
  it.each([
    'bad:token',
    'https://PRIVATE',
    'bad token',
    'x'.repeat(2049),
    ['next-page'],
    { toString: 'next-page' },
  ])('rejects nonopaque context/cursor %j at response and request boundaries', async (bad) => {
    const directory = { ...marketStrategyDirectory(), context: bad };
    expect(() => parseMarketStrategyDirectory(directory, options)).toThrow('INVALID_RESPONSE');
    const next = { ...marketStrategyDirectory(), total_count: 2, next_cursor: bad };
    expect(() => parseMarketStrategyDirectory(next, options)).toThrow('INVALID_RESPONSE');
    const history = { ...marketStrategyHistory(), context: bad };
    expect(() =>
      parseMarketStrategyHistory(history, summaryOptions(), marketStrategySummary().release),
    ).toThrow('INVALID_RESPONSE');
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(
      getMarketStrategyDirectory({ ...options, context: bad as string, cursor: 'next-page' }),
    ).rejects.toMatchObject({ code: 'INVALID_OPTIONS' });
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each([
    'id',
    'run_id',
    'contract_hash',
    'snapshot_id',
    'input_hash',
    'source_observation_id',
  ] as const)('rejects malformed captured identifier %s', (key) => {
    const value = marketStrategySummary(),
      row = value.runtime.latest_observation!;
    Object.assign(
      ['snapshot_id', 'input_hash', 'source_observation_id'].includes(key) ? row.inputs : row,
      { [key]: 'not-a-captured-identity' },
    );
    expect(() => parseMarketStrategySummary(value, summaryOptions())).toThrow('INVALID_RESPONSE');
  });
  it.each(['bearish', 'neutral'] as const)(
    'rejects %s with a nonzero target and keeps exact weight arithmetic',
    (value) => {
      const summary = marketStrategySummary();
      summary.runtime.latest_observation!.direction = value;
      expect(() => parseMarketStrategySummary(summary, summaryOptions())).toThrow(
        'INVALID_RESPONSE',
      );
      const row = marketStrategySummary();
      row.runtime.latest_observation!.target_weight = '0.90000000001';
      expect(() => parseMarketStrategySummary(row, summaryOptions())).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['scan', 'last-run', 'retry', 'window-start', 'window-end'] as const)(
    'rejects year-zero %s clocks without a render-time bigint failure',
    (kind) => {
      const value = marketStrategySummary();
      value.release.instance.actual_state = value.runtime.instance.actual_state = 'blocked';
      value.runtime.worker_status = 'unknown';
      if (kind === 'scan') value.runtime.worker_last_scan = '0000-01-01T00:00:00Z';
      if (kind === 'last-run') value.runtime.last_run!.updated_at = '0000-01-01T00:00:00Z';
      if (kind === 'retry') value.runtime.next_retry_at = '0000-01-01T00:00:00Z';
      if (kind === 'window-start') value.runtime.next_window!.window_start = '0000-01-01T00:00:00Z';
      if (kind === 'window-end') value.runtime.next_window!.window_end = '0000-01-01T00:00:00Z';
      expect(() => parseMarketStrategySummary(value, summaryOptions())).toThrow('INVALID_RESPONSE');
    },
  );
  it('accepts exact directory, summary and fixed history with the same captured release', () => {
    const summary = marketStrategySummary(),
      directory = marketStrategyDirectory(),
      history = marketStrategyHistory(summary);
    expect(parseMarketStrategyDirectory(directory, options)).toBe(directory);
    expect(parseMarketStrategySummary(summary, summaryOptions())).toBe(summary);
    expect(parseMarketStrategyHistory(history, summaryOptions(), summary.release)).toBe(history);
  });
  it('enforces frozen risk limits exactly without floating point tolerance', () => {
    const value = marketStrategySummary();
    value.runtime.latest_observation!.target_weight = '0.9000000001';
    value.runtime.latest_observation!.cash_weight = '0.0999999999';
    expect(() => parseMarketStrategySummary(value, summaryOptions())).toThrow('INVALID_RESPONSE');
  });
  it.each(['summary', 'history'] as const)(
    'rejects a valid %s observation below the frozen minimum history',
    (kind) => {
      const value = marketStrategySummary();
      value.runtime.latest_observation!.inputs.sample_count =
        value.release.config.minimum_history - 1;
      expect(() =>
        kind === 'summary'
          ? parseMarketStrategySummary(value, summaryOptions())
          : parseMarketStrategyHistory(
              marketStrategyHistory(value),
              summaryOptions(),
              value.release,
            ),
      ).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['summary', 'history'] as const)(
    'keeps an insufficient %s observation below the frozen minimum history without targets',
    (kind) => {
      const value = marketStrategySummary(),
        row = value.runtime.latest_observation!;
      Object.assign(row, {
        status: 'insufficient',
        direction: null,
        target_weight: null,
        cash_weight: null,
        reason_code: 'INSUFFICIENT_SAMPLES',
        metrics: [],
      });
      row.inputs.sample_count = value.release.config.minimum_history - 1;
      const history = marketStrategyHistory(value);
      expect(
        kind === 'summary'
          ? parseMarketStrategySummary(value, summaryOptions())
          : parseMarketStrategyHistory(history, summaryOptions(), value.release),
      ).toBe(kind === 'summary' ? value : history);
    },
  );
  it.each(['scope', 'instrument_id', 'include_archived', 'contract', 'as_of'] as const)(
    'rejects wrong top-level %s',
    (key) => {
      const value = marketStrategySummary();
      Object.assign(value, {
        [key]: {
          scope: 'real',
          instrument_id: 'TEST:OTHER',
          include_archived: true,
          contract: 'v2',
          as_of: '2026-02-30T00:00:00Z',
        }[key],
      });
      expect(() => parseMarketStrategySummary(value, summaryOptions())).toThrow('INVALID_RESPONSE');
    },
  );
  it.each([
    'release',
    'config',
    'instance',
    'runtime',
    'observation',
    'input',
    'metric',
    'source',
  ] as const)('rejects an extra private field inside %s', (where) => {
    const value = marketStrategySummary(),
      row = value.runtime.latest_observation!;
    Object.assign(
      {
        release: value.release,
        config: value.release.config,
        instance: value.release.instance,
        runtime: value.runtime,
        observation: row,
        input: row.inputs,
        metric: row.metrics[0],
        source: row.inputs.sources[0],
      }[where],
      { private_url: 'PRIVATE' },
    );
    expect(() => parseMarketStrategySummary(value, summaryOptions())).toThrow('INVALID_RESPONSE');
  });
  it.each([
    'release',
    'instrument',
    'hash',
    'clock',
    'instance',
    'future-revision',
    'micro-clock',
  ] as const)('rejects inconsistent summary %s', (kind) => {
    const value = marketStrategySummary();
    if (kind === 'release') value.release.id = '20000000-0000-4000-8000-000000000002';
    if (kind === 'instrument') value.runtime.instrument_id = 'TEST:OTHER';
    if (kind === 'hash') value.runtime.config_hash = 'f'.repeat(64);
    if (kind === 'clock') value.runtime.checked_at = '2026-09-16T11:00:00.000001Z';
    if (kind === 'instance') value.runtime.instance.revision++;
    if (kind === 'future-revision') value.runtime.latest_observation!.instance_revision = 3;
    if (kind === 'micro-clock') {
      value.runtime.latest_observation!.generated_at = '2026-09-16T10:31:01.000001Z';
    }
    expect(() => parseMarketStrategySummary(value, summaryOptions())).toThrow('INVALID_RESPONSE');
  });
  it('accepts old instance observations, insufficient and future plan clocks without activating them', () => {
    const value = marketStrategySummary();
    value.release.instance.revision = value.runtime.instance.revision = 2;
    value.runtime.next_retry_at = '2027-01-01T00:00:00Z';
    expect(parseMarketStrategySummary(value, summaryOptions())).toBe(value);
    const row = value.runtime.latest_observation!;
    Object.assign(row, {
      status: 'insufficient',
      direction: null,
      target_weight: null,
      cash_weight: null,
      reason_code: 'INSUFFICIENT_SAMPLES',
      metrics: [],
    });
    expect(parseMarketStrategySummary(value, summaryOptions())).toBe(value);
  });
  it('requires explicit archived permission and rejects coerced enums and booleans', () => {
    const value = marketStrategySummary();
    value.release.archived = value.release.lifecycle.archived = true;
    expect(() => parseMarketStrategySummary(value, summaryOptions())).toThrow('INVALID_RESPONSE');
    value.include_archived = true;
    expect(parseMarketStrategySummary(value, { ...summaryOptions(), includeArchived: true })).toBe(
      value,
    );
    for (const bad of [['running'], { toString: 'running' }, true]) {
      const copy = structuredClone(value);
      Object.assign(copy.runtime.instance, { desired_state: bad });
      expect(() =>
        parseMarketStrategySummary(copy, { ...summaryOptions(), includeArchived: true }),
      ).toThrow('INVALID_RESPONSE');
    }
  });
  it.each(['duplicate', 'total', 'context', 'date', 'order', 'terminal', 'cursor'] as const)(
    'rejects broken aggregate directory %s',
    (kind) => {
      const one = marketStrategySummary('10000000-0000-4000-8000-000000000002'),
        two = marketStrategySummary();
      const first = {
        ...marketStrategyDirectory([marketStrategyChoice(one)]),
        total_count: 2,
        next_cursor: 'next-page' as string | null,
      };
      const last = { ...marketStrategyDirectory([marketStrategyChoice(two)]), total_count: 2 };
      if (kind === 'duplicate') last.items = first.items;
      if (kind === 'total') last.total_count = 3;
      if (kind === 'context') last.context = 'other';
      if (kind === 'date') last.as_of = '2026-09-16T11:01:00Z';
      if (kind === 'order') {
        first.items = [marketStrategyChoice(two)];
        last.items = [marketStrategyChoice(one)];
      }
      if (kind === 'terminal') first.next_cursor = null;
      if (kind === 'cursor') last.next_cursor = first.next_cursor;
      expect(() => validateMarketStrategyDirectoryPages([first, last])).toThrow('INVALID_RESPONSE');
    },
  );
  it('accepts legal cross-page history, but never silently de-duplicates or merges identities', () => {
    const summary = marketStrategySummary(),
      one = summary.runtime.latest_observation!,
      two = structuredClone(one);
    two.id = '8'.repeat(64);
    const first = {
      ...marketStrategyHistory(summary, [one]),
      total_count: 2,
      next_cursor: 'next-page',
    };
    const last = { ...marketStrategyHistory(summary, [two]), total_count: 2 };
    expect(() => validateMarketStrategyHistoryPages([first, last])).not.toThrow();
    last.items[0].id = one.id;
    expect(() => validateMarketStrategyHistoryPages([first, last])).toThrow('INVALID_RESPONSE');
  });
  it.each(['missing-pair', 'limit', 'scope', 'extra'] as const)(
    'refuses invalid request options %s before fetch',
    async (kind) => {
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      const opt = {
        ...options,
        ...(kind === 'missing-pair'
          ? { cursor: 'next' }
          : kind === 'limit'
            ? { limit: 21 }
            : kind === 'scope'
              ? { instrumentId: 'XSHG:510300' }
              : { private: 'raw' }),
      };
      await expect(getMarketStrategyDirectory(opt)).rejects.toMatchObject({
        code: 'INVALID_OPTIONS',
      });
      expect(fetch).not.toHaveBeenCalled();
    },
  );
  it('uses only explicit GET/no-store and verifies all three responses', async () => {
    const summary = marketStrategySummary(),
      replies = [marketStrategyDirectory(), summary, marketStrategyHistory(summary)],
      fetch = vi.fn(async () => new Response(JSON.stringify(replies.shift())));
    vi.stubGlobal('fetch', fetch);
    await getMarketStrategyDirectory(options);
    await getMarketStrategySummary(summaryOptions());
    await getMarketStrategyHistory(summaryOptions(), summary.release);
    expect(fetch.mock.calls).toHaveLength(3);
    for (const call of fetch.mock.calls as unknown as [string, RequestInit][]) {
      expect(call[0]).toContain('/api/v1/market-strategies');
      expect(call[1]).toMatchObject({ method: 'GET', cache: 'no-store' });
      expect(call[1].body).toBeUndefined();
    }
  });
  it.each([403, 404, 409, 503])(
    'preserves %s without parsing/echoing private HTML',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('<html>PRIVATE</html>', { status })),
      );
      await expect(getMarketStrategySummary(summaryOptions())).rejects.toMatchObject({
        code: 'UNAVAILABLE',
        status,
      });
    },
  );
  it('rejects malformed 200 and ignores aborted late refusal or decoded success', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('<html>PRIVATE</html>')),
    );
    await expect(getMarketStrategySummary(summaryOptions())).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return new Response('', { status: 403 });
      }),
    );
    await expect(
      getMarketStrategySummary(summaryOptions(), controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });
});
