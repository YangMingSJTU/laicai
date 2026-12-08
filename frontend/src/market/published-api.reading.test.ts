import { afterEach, describe, expect, it, vi } from 'vitest';
import * as marketApi from './api';
import type { PublishedMode, PublishedObservations, ViewContext } from './api';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';

type PageValidator = (
  pages: readonly PublishedObservations[],
  expectedContext: ViewContext,
  mode: PublishedMode,
) => void;

function validatePages(...args: Parameters<PageValidator>) {
  // Keep an absent new export an explicit test failure, not a suite import failure.
  const validate: unknown = Reflect.get(marketApi, 'validatePublishedObservationPages');
  expect(validate).toBeTypeOf('function');
  (validate as PageValidator)(...args);
}

function readingFixture() {
  const fixture = publishedFixture();
  const page = (start: number, end: number, next_cursor: string | null): PublishedObservations => ({
    instrument_id: fixture.instrument.id,
    data_mode: 'fixture',
    view_context: { ...fixture.context },
    as_of: fixture.context.quote_cutoff,
    items: structuredClone(fixture.observations.slice(start, end)),
    next_cursor,
  });
  return {
    ...fixture,
    page,
    pages: [page(0, 3, 'after-three'), page(3, 23, 'after-twenty-three'), page(23, 24, null)],
  };
}

function invalid(
  pages: readonly PublishedObservations[],
  context: ViewContext,
  mode: PublishedMode = 'fixture',
) {
  expect(() => validatePages(pages, context, mode)).toThrowError(
    expect.objectContaining({ code: 'INVALID_RESPONSE' }),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('fixed published observation reading boundary', () => {
  it('keeps the first-three then twenty request limits and original opaque context', async () => {
    const f = readingFixture();
    const service = createPublishedTestService([f]);
    const controller = new AbortController();
    const fetch = vi.fn<typeof globalThis.fetch>((input) => service.fetch(input));
    vi.stubGlobal('fetch', fetch);
    const first = await marketApi.getPublishedObservations(
      f.instrument.id,
      'fixture',
      f.context.id,
      undefined,
      controller.signal,
      3,
    );
    const second = await marketApi.getPublishedObservations(
      f.instrument.id,
      'fixture',
      f.context.id,
      first.next_cursor!,
      controller.signal,
      20,
    );
    expect(first.items).toHaveLength(3);
    expect(second.items).toHaveLength(20);
    expect(service.calls.map((url) => url.searchParams.get('limit'))).toEqual(['3', '20']);
    expect(service.calls[0].searchParams.has('cursor')).toBe(false);
    expect(service.calls[1].searchParams.get('cursor')).toBe(first.next_cursor);
    expect(
      service.calls.every((url) => url.searchParams.get('view_context') === f.context.id),
    ).toBe(true);
    expect(fetch.mock.calls[0][1]).toMatchObject({ cache: 'no-store', signal: controller.signal });
  });

  it.each([3, 20] as const)(
    'rejects a response larger than the requested limit %s',
    async (limit) => {
      const f = readingFixture();
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(f.page(0, limit + 1, null))));
      await expect(
        marketApi.getPublishedObservations(
          f.instrument.id,
          'fixture',
          f.context.id,
          undefined,
          undefined,
          limit,
        ),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );

  it('retains the default twenty limit and admits its exact-size page', async () => {
    const f = readingFixture();
    const fetch = vi.fn().mockResolvedValue(jsonResponse(f.page(0, 20, 'next')));
    vi.stubGlobal('fetch', fetch);
    expect(
      (
        await marketApi.getPublishedObservations(
          f.instrument.id,
          'fixture',
          f.context.id,
          undefined,
        )
      ).items,
    ).toHaveLength(20);
    expect(
      new URL(String(fetch.mock.calls[0][0]), 'http://localhost').searchParams.get('limit'),
    ).toBe('20');
  });

  it('rejects an empty response that claims another page', async () => {
    const f = readingFixture();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(f.page(0, 0, 'next'))));
    await expect(
      marketApi.getPublishedObservations(
        f.instrument.id,
        'fixture',
        f.context.id,
        undefined,
        undefined,
        3,
      ),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
});

describe('fixed published observation page aggregation', () => {
  it('admits original three/twenty/final pages with legitimate historical snapshots', () => {
    const f = readingFixture();
    expect(f.pages[0].items.some((item) => item.snapshot_id !== f.context.snapshot_id)).toBe(true);
    expect(f.pages[1].items.every((item) => item.snapshot_id !== f.context.snapshot_id)).toBe(true);
    expect(() => validatePages(f.pages, f.context, 'fixture')).not.toThrow();
  });

  it('does not invent a total, sequence or full-page requirement', () => {
    const f = readingFixture();
    const pages = [f.page(0, 1, 'opaque-next'), f.page(1, 2, null)];
    expect(pages.every((page) => !('total' in page) && !('sequence' in page))).toBe(true);
    expect(() => validatePages(pages, f.context, 'fixture')).not.toThrow();
    expect(() => validatePages([], f.context, 'fixture')).not.toThrow();
    expect(() => validatePages([f.page(0, 0, null)], f.context, 'fixture')).not.toThrow();
  });

  it('rejects an empty aggregate page that claims another page', () => {
    const f = readingFixture();
    invalid([f.page(0, 0, 'next')], f.context);
  });

  it('retains all original observation kinds and unavailable evidence', () => {
    const f = readingFixture();
    const page = f.page(0, 4, null);
    const kinds = ['formal', 'initialization', 'backfill', 'revision'] as const;
    page.items.forEach((item, index) => {
      item.kind = kinds[index];
    });
    page.items[1] = {
      ...page.items[1],
      status: 'unavailable',
      reason_code: 'INSUFFICIENT_SAMPLES',
      ma5: null,
      ma20: null,
    };
    expect(() => validatePages([page], f.context, 'fixture')).not.toThrow();
  });

  it('does not mutate frozen pages or their expected context', () => {
    const f = readingFixture();
    const before = JSON.stringify(f.pages);
    f.pages.forEach((page) => {
      Object.freeze(page.items);
      Object.freeze(page.view_context);
      Object.freeze(page);
    });
    Object.freeze(f.pages);
    Object.freeze(f.context);
    validatePages(f.pages, f.context, 'fixture');
    expect(JSON.stringify(f.pages)).toBe(before);
  });

  it.each([
    ['id', 'different-context'],
    ['instrument_id', 'TEST:OTHER'],
    ['snapshot_id', 'different-snapshot'],
    ['quote_cutoff', '2026-07-30T07:31:00Z'],
    ['strategy_result_id', 'different-observation'],
    ['strategy_result_id', null],
  ] as const)(
    'rejects a changed context field %s=%s even when the opaque id otherwise matches',
    (field, value) => {
      const f = readingFixture();
      f.pages[1].view_context = { ...f.pages[1].view_context, [field]: value };
      if (field === 'quote_cutoff') f.pages[1].as_of = value!;
      invalid(f.pages, f.context);
    },
  );

  it('compares the first page to the expected context, not just subsequent pages', () => {
    const f = readingFixture();
    f.pages.forEach((page) => {
      page.view_context.snapshot_id = 'same-wrong-snapshot';
    });
    invalid(f.pages, f.context);
  });

  it.each([0, 1])('rejects page %s with a different as_of clock', (index) => {
    const f = readingFixture();
    f.pages[index].as_of = '2026-07-30T07:31:00Z';
    invalid(f.pages, f.context);
  });

  it.each(['instrument_id', 'data_mode'] as const)('rejects a different page %s', (field) => {
    const f = readingFixture();
    if (field === 'instrument_id') f.pages[1].instrument_id = 'TEST:OTHER';
    else f.pages[1].data_mode = 'real';
    invalid(f.pages, f.context);
  });

  it('rejects a TEST identity passed as real and accepts the same contract for a real identity', () => {
    const f = readingFixture();
    invalid(f.pages, f.context, 'real');
    const context = { ...f.context, instrument_id: 'XSHG:510300' };
    const pages = f.pages.map((page) => ({
      ...page,
      instrument_id: context.instrument_id,
      data_mode: 'real' as const,
      view_context: { ...context },
    }));
    expect(() => validatePages(pages, context, 'real')).not.toThrow();
  });

  it.each(['within', 'across'] as const)('rejects duplicate observation IDs %s pages', (where) => {
    const f = readingFixture();
    if (where === 'within') f.pages[0].items[1].id = f.pages[0].items[0].id;
    else f.pages[1].items[0].id = f.pages[0].items[0].id;
    invalid(f.pages, f.context);
  });

  it.each(['adjacent', 'loop'] as const)('rejects a repeated next cursor (%s)', (where) => {
    const f = readingFixture();
    if (where === 'adjacent') f.pages[1].next_cursor = f.pages[0].next_cursor;
    else f.pages[2].next_cursor = f.pages[0].next_cursor;
    invalid(f.pages, f.context);
  });

  it('rejects appending another page after a terminal page', () => {
    const f = readingFixture();
    f.pages[1].next_cursor = null;
    invalid(f.pages, f.context);
  });

  it.each(['item', 'limit', 'cursor', 'clock'] as const)(
    'rejects a malformed %s in an aggregate',
    (field) => {
      const f = readingFixture();
      if (field === 'item') f.pages[1].items[0].ma5 = 'Infinity';
      if (field === 'limit') f.pages[1].items.push(structuredClone(f.observations[23]));
      if (field === 'cursor') f.pages[1].next_cursor = '';
      if (field === 'clock') f.pages[1].as_of = 'not-a-clock';
      invalid(f.pages, f.context);
    },
  );
});
