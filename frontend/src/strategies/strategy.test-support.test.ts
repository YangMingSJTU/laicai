import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  normalizeOverviewOptions,
  parseStrategyOverview,
  type OverviewOptions,
} from './overview-api';
import { createStrategyTestService, draftFixture, releaseFixture } from './strategy.test-support';

afterEach(() => vi.restoreAllMocks());

describe('shared strategy service overview fixture', () => {
  it('returns a lawful empty overview with current UTC clocks and no-store headers', async () => {
    const now = Date.parse('2026-10-21T03:30:00.123Z');
    vi.spyOn(Date, 'now').mockReturnValue(now);
    const draft = draftFixture();
    const service = createStrategyTestService([draft], [releaseFixture(draft)]);
    const response = await service.fetch('/api/v1/strategies/overview');
    const raw: unknown = await response.json();
    const overview = parseStrategyOverview(raw);
    expect(response.status).toBe(200);
    expect(response.headers.get('cache-control')).toBe('no-store');
    expect(response.headers.get('content-type')).toBe('application/json');
    expect(overview).toEqual({
      contract: 'strategy-overview/v1',
      ...normalizeOverviewOptions(),
      checked_at: new Date(now).toISOString(),
      expires_at: new Date(now + 60_000).toISOString(),
      categories: [],
      capacity: 200,
      total: 0,
      items: [],
    });
    expect(service.state.writes).toBe(0);
    expect(service.state.releases).toHaveLength(1);
  });

  it('normalizes all eight filters while keeping fixture scope only at the top level', async () => {
    const service = createStrategyTestService();
    const query = new URLSearchParams({
      scope: 'fixture',
      q: '  双均线  ',
      category_id: 'a-shares',
      asset_type: 'stock',
      algorithm_id: 'price-momentum',
      desired_state: 'running',
      actual_state: 'blocked',
      include_archived: 'true',
      sort: 'name',
    });
    const options: OverviewOptions = {
      ...Object.fromEntries(query),
      scope: 'fixture',
      asset_type: 'stock',
      algorithm_id: 'price-momentum',
      desired_state: 'running',
      actual_state: 'blocked',
      include_archived: true,
      sort: 'name',
    };
    const response = await service.fetch(`/api/v1/strategies/overview?${query}`);
    const overview = parseStrategyOverview(await response.json(), options);
    expect(overview.scope).toBe('fixture');
    expect(overview.filters).toEqual(normalizeOverviewOptions(options).filters);
    expect(Object.keys(overview.filters)).toHaveLength(8);
    expect(overview.filters).not.toHaveProperty('scope');
    expect(overview.filters.q).toBe('双均线');
  });

  it.each([
    'unexpected=true',
    'scope=real&scope=fixture',
    'q=one&q=two',
    'include_archived=1',
    'actual_state=healthy',
    'q=bad%01query',
  ])('rejects unsupported or ambiguous query %s rather than returning success', async (query) => {
    const service = createStrategyTestService();
    const response = await service.fetch(`/api/v1/strategies/overview?${query}`);
    expect(response.status).toBe(422);
    expect(await response.json()).toEqual({ detail: { code: 'INVALID_QUERY' } });
    expect(service.state.writes).toBe(0);
  });

  it.each([
    ['/api/v1/strategies/overview-other', 'GET'],
    ['/api/v1/strategies/overview', 'POST'],
  ])('does not absorb an unknown strategy request %s %s', async (path, method) => {
    const service = createStrategyTestService();
    const response = await service.fetch(path, { method });
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({
      detail: { code: method === 'GET' ? 'DRAFT_NOT_FOUND' : 'NOT_FOUND' },
    });
    expect(service.state.writes).toBe(0);
  });
});
