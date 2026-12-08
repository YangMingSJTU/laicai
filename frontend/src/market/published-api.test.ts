import { afterEach, describe, expect, it, vi } from 'vitest';
import { getOverview, getPublishedBars, getPublishedObservations } from './api';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { etfCoverageFixture } from './market-coverage.test-support';
import { sessionProjectionFixture } from './market-session-projection.test-support';

afterEach(() => vi.unstubAllGlobals());
describe('published snapshot wire boundary', () => {
  it.each([
    ['missing', undefined],
    ['null for complete coverage', null],
    ['wrong contract', { contract: 'market-session-projection/v2', missing_completed_dates: [] }],
    [
      'extra field',
      { contract: 'market-session-projection/v1', missing_completed_dates: [], checked_at: 'now' },
    ],
    [
      'invented dates for complete coverage',
      { contract: 'market-session-projection/v1', missing_completed_dates: ['2026-10-20'] },
    ],
  ])('rejects %s session projection without fallback', async (_label, session_projection) => {
    const f = publishedFixture();
    const value: Record<string, unknown> = { ...f.barResponse, session_projection };
    if (session_projection === undefined) delete value.session_projection;
    const fetcher = vi.fn().mockResolvedValue(jsonResponse(value));
    vi.stubGlobal('fetch', fetcher);
    await expect(
      getPublishedBars(f.instrument.id, 'fixture', f.context.id, '3m'),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it('carries exact completed sessions or explicit calendar-unknown in the original bars response', async () => {
    const f = publishedFixture();
    const originalItems = structuredClone(f.barResponse.items);
    const coverage = structuredClone(f.barResponse.coverage);
    Object.assign(coverage, {
      status: 'later_completed_sessions',
      checked_at: '2026-08-03T10:00:00Z',
      expires_at: '2026-08-03T10:01:00Z',
      later_completed_count: 2,
      latest_completed_date: '2026-08-03',
    });
    coverage.calendar.covered_end = '2026-08-03';
    const late = {
      ...f.barResponse,
      coverage,
      session_projection: sessionProjectionFixture(coverage, ['2026-08-02', '2026-08-03']),
    };
    const unknownCoverage = etfCoverageFixture(
      f.barResponse,
      f.overview.provenance,
      '2026-08-03T10:00:00Z',
    );
    const unknown = { ...f.barResponse, coverage: unknownCoverage, session_projection: null };
    for (const body of [late, unknown]) {
      const fetcher = vi.fn().mockResolvedValue(jsonResponse(body));
      vi.stubGlobal('fetch', fetcher);
      const admitted = await getPublishedBars(f.instrument.id, 'fixture', f.context.id, '3m');
      expect(admitted).toEqual(body);
      expect(admitted.items).toEqual(originalItems);
      expect(admitted.view_context).toEqual(f.context);
      expect(fetcher).toHaveBeenCalledTimes(1);
    }
    for (const body of [
      { ...late, session_projection: sessionProjectionFixture(coverage, ['2026-08-03']) },
      { ...unknown, session_projection: late.session_projection },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(
        getPublishedBars(f.instrument.id, 'fixture', f.context.id, '3m'),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
  it('cannot use a valid projection to admit coverage from another snapshot', async () => {
    const f = publishedFixture();
    const coverage = structuredClone(f.barResponse.coverage);
    if (coverage.anchor.kind !== 'etf') throw new Error('ETF_FIXTURE_REQUIRED');
    coverage.anchor.view_context.snapshot_id = 'foreign-snapshot';
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          ...f.barResponse,
          coverage,
          session_projection: sessionProjectionFixture(coverage),
        }),
      ),
    );
    await expect(
      getPublishedBars(f.instrument.id, 'fixture', f.context.id, '3m'),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('carries opaque context, server range and cursor on every version-bound request', async () => {
    const f = publishedFixture();
    const service = createPublishedTestService([f]);
    vi.stubGlobal('fetch', service.fetch);
    expect((await getOverview(f.instrument.id)).data_mode).toBe('fixture');
    const bars = await getPublishedBars(f.instrument.id, 'fixture', f.context.id, '3m');
    expect(bars.items.at(-1)?.ma20).not.toBeNull();
    const page = await getPublishedObservations(
      f.instrument.id,
      'fixture',
      f.context.id,
      undefined,
    );
    const next = await getPublishedObservations(
      f.instrument.id,
      'fixture',
      f.context.id,
      page.next_cursor!,
    );
    expect(page.items).toHaveLength(20);
    expect(next.items).toHaveLength(4);
    expect(service.calls.at(-1)?.searchParams.get('cursor')).toBe(page.next_cursor);
    expect(
      service.calls
        .filter((url) => /\/(bars|observations)$/.test(url.pathname))
        .every((url) => url.searchParams.get('view_context') === f.context.id),
    ).toBe(true);
  });
  it('rejects numeric money, impossible dates and fixture identity mislabeled real', async () => {
    const f = publishedFixture();
    for (const value of [
      { ...f.overview, quote: { ...f.overview.quote, close: 2.43 } },
      { ...f.overview, quote: { ...f.overview.quote, trading_date: '2026-99-01' } },
      { ...f.overview, data_mode: 'real' },
      {
        ...f.overview,
        provenance: { ...f.overview.provenance, source_evidence: { evidence_refs: ['valid', 1] } },
      },
      {
        ...f.overview,
        provenance: {
          ...f.overview.provenance,
          calendar_evidence: { evidence_refs: 'not-an-array' },
        },
      },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(getOverview(f.instrument.id)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it('rejects bars from another snapshot and malformed financial values', async () => {
    const f = publishedFixture();
    for (const value of [
      { ...f.barResponse, view_context: { ...f.context, id: 'foreign-context' } },
      { ...f.barResponse, items: [{ ...f.barResponse.items[0], close: 'Infinity' }] },
      { ...f.barResponse, data_mode: 'real' },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(
        getPublishedBars(f.instrument.id, 'fixture', f.context.id, '1m'),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
  it('rejects observation context mismatch and a looping page cursor', async () => {
    const f = publishedFixture();
    for (const value of [
      {
        instrument_id: f.instrument.id,
        data_mode: 'fixture',
        items: f.observations.slice(0, 1),
        view_context: { ...f.context, id: 'stale' },
        next_cursor: null,
        as_of: f.context.quote_cutoff,
      },
      {
        instrument_id: f.instrument.id,
        data_mode: 'fixture',
        items: [],
        view_context: f.context,
        next_cursor: 'same',
        as_of: f.context.quote_cutoff,
      },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(
        getPublishedObservations(f.instrument.id, 'fixture', f.context.id, 'same'),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
});
