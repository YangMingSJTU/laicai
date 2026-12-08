import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, TEST_SECTION } from './api.test-support';
import {
  getDistributions,
  validateDistributionPages,
  type DistributionPageRequest,
  type Distributions,
  type PublishedDistributions,
} from './distributions-api';
import { DISTRIBUTION_ID, distributionPage } from './distributions.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => vi.stubGlobal('fetch', originalFetch));

function request(): DistributionPageRequest {
  const snapshot = distributionPage({ total: 43 });
  return {
    cursor: 'page-20',
    snapshot,
    seenIds: snapshot.items.map((row) => row.id),
    lastItem: snapshot.items.at(-1)!,
  };
}

function respond(value: unknown) {
  const fetch = vi.fn().mockResolvedValue(jsonResponse(value));
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

describe('distribution getter reading safety', () => {
  it('reads first20, next20 and a terminal third page against the original snapshot', async () => {
    const first = distributionPage({ total: 43 });
    const second = distributionPage({ total: 43, offset: 20 });
    const third = distributionPage({ total: 43, offset: 40 });
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(first))
      .mockResolvedValueOnce(jsonResponse(second))
      .mockResolvedValueOnce(jsonResponse(third));
    vi.stubGlobal('fetch', fetch);
    expect(await getDistributions(DISTRIBUTION_ID)).toEqual(first);
    expect(await getDistributions(DISTRIBUTION_ID, request())).toEqual(second);
    expect(
      await getDistributions(DISTRIBUTION_ID, {
        cursor: second.next_cursor!,
        snapshot: first,
        seenIds: [...first.items, ...second.items].map((row) => row.id),
        lastItem: second.items.at(-1)!,
      }),
    ).toEqual(third);
    expect(
      fetch.mock.calls.map(([url]) => new URL(String(url), 'http://localhost').search),
    ).toEqual(['?limit=20', '?limit=20&cursor=page-20', '?limit=20&cursor=page-40']);
    expect(fetch.mock.calls.every(([, init]) => init.cache === 'no-store')).toBe(true);
  });

  const malformed: [string, (value: Record<string, unknown>) => unknown][] = [
    [
      'missing seenIds',
      (value) => {
        delete value.seenIds;
        return value;
      },
    ],
    [
      'missing lastItem',
      (value) => {
        delete value.lastItem;
        return value;
      },
    ],
    [
      'missing snapshot',
      (value) => {
        delete value.snapshot;
        return value;
      },
    ],
    ['empty cursor', (value) => ({ ...value, cursor: '' })],
    ['non-token cursor', (value) => ({ ...value, cursor: 'unsafe:cursor' })],
    ['oversized cursor', (value) => ({ ...value, cursor: 'x'.repeat(2050) })],
    ['non-string cursor', (value) => ({ ...value, cursor: 20 })],
    ['wrong first continuation', (value) => ({ ...value, cursor: 'other-page' })],
    [
      'duplicate prefix IDs',
      (value) => ({ ...value, seenIds: Array(20).fill(request().seenIds[0]) }),
    ],
    [
      'non-hash prefix ID',
      (value) => ({ ...value, seenIds: [...request().seenIds.slice(0, -1), 'bad'] }),
    ],
    [
      'missing original member',
      (value) => ({ ...value, seenIds: ['f'.repeat(64), ...request().seenIds.slice(1)] }),
    ],
    ['empty prefix', (value) => ({ ...value, seenIds: [] })],
    ['reversed original prefix', (value) => ({ ...value, seenIds: request().seenIds.reverse() })],
    [
      'foreign tail',
      (value) => ({ ...value, lastItem: { ...request().lastItem, id: 'e'.repeat(64) } }),
    ],
    [
      'invalid original snapshot',
      (value) => ({ ...value, snapshot: { ...request().snapshot, snapshot_id: 'not-a-hash' } }),
    ],
    [
      'terminal original snapshot',
      (value) => ({ ...value, snapshot: distributionPage({ total: 20 }) }),
    ],
    ['unavailable original snapshot', (value) => ({ ...value, snapshot: TEST_SECTION })],
    [
      'changed original tail metadata',
      (value) => ({ ...value, lastItem: { ...request().lastItem, cash_per_unit: '0.5000' } }),
    ],
    ['null tail', (value) => ({ ...value, lastItem: null })],
    ['array prefix', (value) => ({ ...value, seenIds: {} })],
    [
      'uppercase prefix ID',
      (value) => ({ ...value, seenIds: ['A'.repeat(64), ...request().seenIds.slice(1)] }),
    ],
    ['extra request facts', (value) => ({ ...value, financial_permission: true })],
    ['null request', () => null],
    ['array request', () => []],
  ];

  it.each(malformed)('rejects %s before HTTP with a static error', async (_name, mutate) => {
    const fetch = respond(distributionPage({ total: 43, offset: 20 }));
    const bad = mutate(request() as unknown as Record<string, unknown>);
    await expect(
      getDistributions(DISTRIBUTION_ID, bad as DistributionPageRequest),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    expect(fetch).not.toHaveBeenCalled();
  });

  it('does not send an already-cancelled read even if fetch would ignore the signal', async () => {
    const fetch = respond(distributionPage());
    const controller = new AbortController();
    controller.abort();
    await expect(
      getDistributions(DISTRIBUTION_ID, undefined, controller.signal),
    ).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch).not.toHaveBeenCalled();
  });

  it('rejects reusing the first continuation once its records are already in the prefix', async () => {
    const first = distributionPage({ total: 43 });
    const second = distributionPage({ total: 43, offset: 20 });
    const fetch = respond(distributionPage({ total: 43, offset: 40 }));
    await expect(
      getDistributions(DISTRIBUTION_ID, {
        cursor: first.next_cursor!,
        snapshot: first,
        seenIds: [...first.items, ...second.items].map((row) => row.id),
        lastItem: second.items.at(-1)!,
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    expect(fetch).not.toHaveBeenCalled();
  });

  it('preserves a native fetch AbortError without reclassifying it as connection failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('Aborted', 'AbortError')));
    await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('does not turn an aborted late403 into a live withdrawal error', async () => {
    let finish!: (response: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            finish = resolve;
          }),
      ),
    );
    const controller = new AbortController();
    const read = getDistributions(DISTRIBUTION_ID, undefined, controller.signal);
    controller.abort();
    finish(jsonResponse({ detail: { code: 'DISTRIBUTIONS_DISABLED' } }, 403));
    await expect(read).rejects.toMatchObject({ name: 'AbortError' });
  });

  it.each(['success', 'forbidden', 'invalid-json'])(
    'preserves abort while reading %s JSON',
    async (kind) => {
      const controller = new AbortController();
      const response = jsonResponse(distributionPage(), kind === 'forbidden' ? 403 : 200);
      Object.defineProperty(response, 'json', {
        value: async () => {
          controller.abort();
          if (kind === 'invalid-json') throw new Error('private response');
          return kind === 'forbidden'
            ? { detail: { code: 'DISTRIBUTIONS_DISABLED' } }
            : distributionPage();
        },
      });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(
        getDistributions(DISTRIBUTION_ID, undefined, controller.signal),
      ).rejects.toMatchObject({
        name: 'AbortError',
      });
    },
  );
});

describe('distribution frozen-prefix aggregation', () => {
  const pages = (total = 63) =>
    Array.from({ length: Math.ceil(total / 20) }, (_, index) =>
      distributionPage({ total, offset: index * 20 }),
    );
  const invalid = (values: unknown, id = DISTRIBUTION_ID) =>
    expect(() => validateDistributionPages(values as Distributions[], id)).toThrowError(
      expect.objectContaining({ code: 'INVALID_RESPONSE' }),
    );

  it('accepts a partial prefix and a completed batch without changing rows or making HTTP requests', () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const value = pages();
    const original = JSON.stringify(value);
    expect(() => validateDistributionPages(value.slice(0, 1), DISTRIBUTION_ID)).not.toThrow();
    expect(() => validateDistributionPages(value.slice(0, 3), DISTRIBUTION_ID)).not.toThrow();
    expect(() => validateDistributionPages(value, DISTRIBUTION_ID)).not.toThrow();
    expect(value.map((page) => page.items.length)).toEqual([20, 20, 20, 3]);
    expect(JSON.stringify(value)).toBe(original);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('accepts opaque tokens without inventing private page numbers', () => {
    const value = pages(43);
    value[0].next_cursor = 'opaque_alpha==';
    value[1].next_cursor = 'opaque_beta_-';
    expect(() => validateDistributionPages(value, DISTRIBUTION_ID)).not.toThrow();
  });

  it('finds a nonadjacent loop that one valid next-page request cannot infer from its four witnesses', async () => {
    const value = pages();
    value[2].next_cursor = value[0].next_cursor;
    respond(value[2]);
    expect(
      await getDistributions(DISTRIBUTION_ID, {
        cursor: value[1].next_cursor!,
        snapshot: value[0],
        seenIds: [...value[0].items, ...value[1].items].map((row) => row.id),
        lastItem: value[1].items.at(-1)!,
      }),
    ).toEqual(value[2]);
    invalid(value.slice(0, 3));
  });

  it('accepts one honest empty search or unavailable response, including a TEST unavailable identity', () => {
    expect(() =>
      validateDistributionPages([distributionPage({ total: 0 })], DISTRIBUTION_ID),
    ).not.toThrow();
    expect(() => validateDistributionPages([TEST_SECTION], DISTRIBUTION_ID)).not.toThrow();
    expect(() =>
      validateDistributionPages([{ ...TEST_SECTION, instrument_id: 'TEST:ETF' }], 'TEST:ETF'),
    ).not.toThrow();
  });

  it('keeps distinct same-announcement records in strict ID order rather than deduplicating their date', () => {
    const value = pages(23);
    const source = value[0].items[0];
    for (const page of value) page.items = page.items.map((row) => ({ ...source, id: row.id }));
    expect(() => validateDistributionPages(value, DISTRIBUTION_ID)).not.toThrow();
    expect(value.flatMap((page) => page.items)).toHaveLength(23);
  });

  const altered: [string, (value: PublishedDistributions[]) => unknown][] = [
    [
      'another instrument',
      (value) => {
        value[1].instrument_id = 'XSHG:510500';
        return value;
      },
    ],
    [
      'another snapshot',
      (value) => {
        value[1].snapshot_id = 'c'.repeat(64);
        return value;
      },
    ],
    [
      'another as_of',
      (value) => {
        value[1].as_of = '2026-10-11T10:02:00Z';
        return value;
      },
    ],
    [
      'rewritten equivalent clock',
      (value) => {
        value[1].as_of = '2026-10-11T10:01:00+00:00';
        return value;
      },
    ],
    [
      'another total',
      (value) => {
        value[1].summary.record_count++;
        return value;
      },
    ],
    [
      'another coverage start',
      (value) => {
        value[1].summary.coverage_start = '2026-01-06';
        return value;
      },
    ],
    [
      'another coverage end',
      (value) => {
        value[1].summary.coverage_end = '2026-10-09';
        return value;
      },
    ],
    [
      'false complete coverage',
      (value) => {
        Object.assign(value[1].summary, { history_complete: true });
        return value;
      },
    ],
    [
      'invented TTM cash',
      (value) => {
        Object.assign(value[1].summary, { ttm_cash_per_unit: '0' });
        return value;
      },
    ],
    [
      'invented TTM rate',
      (value) => {
        Object.assign(value[1].summary, { distribution_yield_ttm: '0' });
        return value;
      },
    ],
    [
      'cross-page duplicate ID',
      (value) => {
        value[1].items[0].id = value[0].items[0].id;
        return value;
      },
    ],
    [
      'nonadjacent duplicate ID',
      (value) => {
        value[2].items[0].id = value[0].items[0].id;
        return value;
      },
    ],
    [
      'within-page duplicate ID',
      (value) => {
        value[1].items[1].id = value[1].items[0].id;
        return value;
      },
    ],
    [
      'within-page reversed order',
      (value) => {
        value[1].items.reverse();
        return value;
      },
    ],
    [
      'cross-page reversed order',
      (value) => {
        value[1].items[0] = { ...value[0].items[0], id: 'f'.repeat(64) };
        return value;
      },
    ],
    [
      'empty continuation',
      (value) => {
        value[1].items = [];
        return value;
      },
    ],
    [
      'self cursor loop',
      (value) => {
        value[1].next_cursor = value[0].next_cursor;
        return value;
      },
    ],
    [
      'nonadjacent cursor loop',
      (value) => {
        value[2].next_cursor = value[0].next_cursor;
        return value;
      },
    ],
    [
      'early terminal',
      (value) => {
        value[1].next_cursor = null;
        return value;
      },
    ],
    [
      'false final continuation',
      (value) => {
        value.at(-1)!.next_cursor = 'never-ending';
        return value;
      },
    ],
    ['missing middle page before terminal', (value) => [value[0], value.at(-1)!]],
    ['page beyond terminal', (value) => [...value, value.at(-1)!]],
    ['unavailable after real prefix', (value) => [value[0], TEST_SECTION]],
    ['real page after unavailable', (value) => [TEST_SECTION, value[0]]],
    [
      'later extra field',
      (value) => {
        Object.assign(value[1], { permission: true });
        return value;
      },
    ],
    [
      'invalid row amount',
      (value) => {
        value[1].items[0].cash_per_unit = '1e-3';
        return value;
      },
    ],
    [
      'receipt newer than original as_of',
      (value) => {
        value[1].items[0].received_at = '2026-10-11T10:01:00.000001Z';
        return value;
      },
    ],
  ];

  it.each(altered)('rejects %s after reparsing the full prefix', (_name, mutate) => {
    invalid(mutate(pages()));
  });

  it.each([
    ['empty array', []],
    ['not an array', {}],
    ['null array', null],
    ['null page', [null]],
    ['array page', [[]]],
  ])('rejects malformed %s with a static error', (_name, value) => invalid(value));

  it('rejects changing the requested identity even when all stored pages remain internally valid', () => {
    invalid(pages(), 'XSHG:510500');
    invalid(pages(), 'TEST:ETF');
  });
});
