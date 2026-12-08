import { afterEach, describe, expect, it, vi } from 'vitest';
import { createCategoryTestService } from './category.test-support';
import { publishedFixture } from './published.test-support';
import { getMarketRule, parseMarketRule } from '../strategies/market-rule-api';
import { parseStrategyTarget, strategyTargetUrl } from '../strategies/strategy-links';

afterEach(() => vi.unstubAllGlobals());

describe('synthetic category fixture exact strategy contracts, not live sources', () => {
  it.each(['XSHG:SAME', 'XHKG:SAME'])(
    'round-trips %s market link into its exact original observation',
    async (instrumentId) => {
      const service = createCategoryTestService();
      const fixture = service.fixtures.find((item) => item.instrument.id === instrumentId)!;
      const target = {
        kind: 'market-rule' as const,
        instrumentId,
        scope: 'real' as const,
        context: fixture.context.id,
      };
      const link = strategyTargetUrl(target, 'http://localhost/?page=market&account=latent');
      expect(parseStrategyTarget(new URL(link, 'http://localhost').search)).toEqual(target);
      expect(fixture.context.snapshot_id).toMatch(/^[a-f0-9]{64}$/);
      expect(fixture.context.strategy_result_id).toMatch(/^[a-f0-9]{64}$/);
      expect(fixture.context.id).toBe(
        `v1:${fixture.context.snapshot_id}:${fixture.context.strategy_result_id}:24`,
      );
      expect(fixture.overview.view_context).toBe(fixture.context);
      expect(fixture.barResponse.view_context).toBe(fixture.context);
      const fetch = vi.fn(service.fetch);
      vi.stubGlobal('fetch', fetch);
      const rule = await getMarketRule(target);
      const { inputs, ...expected } = fixture.observations[0];
      void inputs;
      expect(rule.observation).toEqual(expected);
      expect(rule.view_context).toEqual(fixture.context);
      expect(rule.observation!.ma5).toBe(fixture.overview.strategy!.ma5);
      expect(rule.observation!.ma20).toBe(fixture.overview.strategy!.ma20);
      expect(rule.observation!.snapshot_id).toBe(fixture.context.snapshot_id);
      expect(rule.view_context!.quote_cutoff).toBe(fixture.overview.provenance!.calendar_as_of);
      expect(rule.limitations).toContain('合成工程合同，不是真实市场或来源验收。');
      expect(parseMarketRule(rule, target)).toEqual(rule);
      expect(fetch.mock.calls[0][1]).toMatchObject({ cache: 'no-store' });
      expect(service.calls).toEqual([{ path: '/api/v1/strategies/ma-5-20', method: 'GET' }]);
    },
  );
  it('keeps the two same-code venues and their fixed observations distinct', async () => {
    const service = createCategoryTestService();
    const shanghai = service.fixtures[1],
      hongkong = service.fixtures[2];
    expect(shanghai.context.id).not.toBe(hongkong.context.id);
    expect(shanghai.context.snapshot_id).not.toBe(hongkong.context.snapshot_id);
    expect(shanghai.context.strategy_result_id).not.toBe(hongkong.context.strategy_result_id);
    const response = await service.fetch(
      `/api/v1/strategies/ma-5-20?${new URLSearchParams({
        instrument_id: hongkong.instrument.id,
        data_mode: 'real',
        context: shanghai.context.id,
      })}`,
    );
    expect(response.status).toBe(404);
  });
  it('provides static rules without inventing a current observation when context is absent', async () => {
    const service = createCategoryTestService();
    vi.stubGlobal('fetch', service.fetch);
    const rule = await getMarketRule({ instrumentId: 'XHKG:SAME', scope: 'real' });
    expect(rule.state).toBe('rules_only');
    expect(rule.observation).toBeNull();
    expect(rule.view_context).toBeNull();
  });
  it.each([
    'instrument_id=XHKG%3ASAME&data_mode=real&extra=ignored',
    'instrument_id=XHKG%3ASAME&data_mode=real&data_mode=fixture',
  ])('does not accept duplicate or unknown fixed-rule query fields: %s', async (query) => {
    const response = await createCategoryTestService().fetch(`/api/v1/strategies/ma-5-20?${query}`);
    expect(response.status).toBe(422);
  });
  it('refuses stale exact contexts, wrong mode, quote-only targets and non-GET calls', async () => {
    const service = createCategoryTestService();
    vi.stubGlobal('fetch', service.fetch);
    await expect(
      getMarketRule({
        instrumentId: 'XHKG:SAME',
        scope: 'real',
        context: `v1:${'f'.repeat(64)}:${'e'.repeat(64)}:25`,
      }),
    ).rejects.toMatchObject({ status: 404, code: 'REQUEST_FAILED' });
    expect(
      (
        await service.fetch(
          '/api/v1/strategies/ma-5-20?instrument_id=XHKG%3ASAME&data_mode=fixture',
        )
      ).status,
    ).toBe(404);
    expect(
      (
        await service.fetch(
          '/api/v1/strategies/ma-5-20?instrument_id=TEST%3AGOLD&data_mode=fixture',
        )
      ).status,
    ).toBe(404);
    expect((await service.fetch('/api/v1/strategies/ma-5-20', { method: 'POST' })).status).toBe(
      405,
    );
  });
  it('does not alter the general published fixture default or add a quote-only strategy', () => {
    const unchanged = publishedFixture();
    expect(unchanged.context.id).toBe('opaque:TEST:SNAPSHOT:snapshot-v1');
    expect(unchanged.context.snapshot_id).toBe('snapshot-v1');
    const gold = createCategoryTestService().fixtures[0];
    expect(gold.overview.strategy).toBeNull();
    expect(gold.instrument.capabilities.research.status).toBe('disabled');
  });
});
