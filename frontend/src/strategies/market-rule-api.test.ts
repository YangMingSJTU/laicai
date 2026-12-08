import { afterEach, describe, expect, it, vi } from 'vitest';
import { getMarketRule, MarketRuleError, parseMarketRule } from './market-rule-api';
import { MARKET_RULE_TARGET, marketRuleFixture } from './market-rule.test-support';
afterEach(() => vi.unstubAllGlobals());
describe('fixed market rule contract', () => {
  it('retains an older observation input snapshot instead of borrowing the quote snapshot', () => {
    const value = marketRuleFixture();
    expect(parseMarketRule(value, MARKET_RULE_TARGET)).toEqual(value);
    expect(value.observation?.snapshot_id).not.toBe(value.view_context?.snapshot_id);
  });
  it('rules only and an explicitly pinned context with no effective judgment both retain null', () => {
    for (const context of [undefined, `v1:${'a'.repeat(64)}:none:7`]) {
      const target = { ...MARKET_RULE_TARGET, context };
      const value = parseMarketRule(marketRuleFixture(target), target);
      expect(value.observation).toBeNull();
      expect(value.state).toBe(context ? 'observed' : 'rules_only');
    }
  });
  it.each([
    (v: Record<string, unknown>) => {
      v.extra = 'PRIVATE';
    },
    (v: Record<string, unknown>) => {
      v.contract = 'old';
    },
    (v: Record<string, unknown>) => {
      v.instrument_id = 'TEST:OTHER';
    },
    (v: Record<string, unknown>) => {
      v.data_mode = 'real';
    },
    (v: Record<string, unknown>) => {
      v.state = 'rules_only';
    },
    (v: Record<string, unknown>) => {
      v.view_context = null;
    },
    (v: Record<string, unknown>) => {
      v.observation = null;
    },
    (v: Record<string, unknown>) => {
      v.parameters = { fast_period: 7, slow_period: 20 };
    },
    (v: Record<string, unknown>) => {
      v.price_basis = 'adjusted';
    },
    (v: Record<string, unknown>) => {
      v.limitations = [];
    },
  ])('rejects contradictory/expanded envelope %#', (change) => {
    const value = marketRuleFixture() as unknown as Record<string, unknown>;
    change(value);
    expect(() => parseMarketRule(value, MARKET_RULE_TARGET)).toThrow(MarketRuleError);
  });
  it.each([
    ['id', 'f'.repeat(64)],
    ['kind', 'revision'],
    ['status', 'unavailable'],
    ['run_id', '<private-input>'],
    ['attempt', 0],
    ['observed_at', '2026-10-09T09:00:00+08:00'],
    ['decision_date', '2026-02-30'],
    ['ma5', '0'],
    ['input_hash', 'bad'],
    ['strategy_version_id', 'strategy:other:v1'],
  ])('rejects invalid original observation %s', (key, bad) => {
    const value = marketRuleFixture();
    Object.assign(value.observation!, { [key]: bad });
    expect(() => parseMarketRule(value, MARKET_RULE_TARGET)).toThrow(MarketRuleError);
  });
  it('sends only exact GET query parameters with no-store', async () => {
    const fetcher = vi.fn(async () => Response.json(marketRuleFixture()));
    vi.stubGlobal('fetch', fetcher);
    await getMarketRule(MARKET_RULE_TARGET);
    const [path, options] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    const url = new URL(path, 'http://127.0.0.1:5173');
    expect([...url.searchParams.keys()]).toEqual(['instrument_id', 'data_mode', 'context']);
    expect(url.searchParams.get('context')).toBe(MARKET_RULE_TARGET.context);
    expect(options.cache).toBe('no-store');
    expect(options.body).toBeUndefined();
    expect(options.method).toBeUndefined();
  });
  it.each([403, 404, 409, 503])(
    'retains HTTP %s without reading arbitrary error body',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('PRIVATE_URL_OR_TOKEN', { status })),
      );
      await expect(getMarketRule(MARKET_RULE_TARGET)).rejects.toMatchObject({
        status,
        code: 'REQUEST_FAILED',
      });
    },
  );
  it('rejects invalid targets before network access', async () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getMarketRule({ ...MARKET_RULE_TARGET, context: '' })).rejects.toMatchObject({
      code: 'INVALID_TARGET',
    });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('does not accept a cancelled response even when fetch ignores abort', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return Response.json(marketRuleFixture());
      }),
    );
    await expect(getMarketRule(MARKET_RULE_TARGET, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
  it('does not accept cancellation during JSON parsing', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        json: async () => {
          controller.abort();
          return marketRuleFixture();
        },
      })),
    );
    await expect(getMarketRule(MARKET_RULE_TARGET, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
