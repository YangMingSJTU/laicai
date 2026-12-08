/** Explicit saved owned-PG HTTP replay only; default skips without artifact IO. */
import { createHash } from 'node:crypto';
import { lstatSync, readFileSync, realpathSync } from 'node:fs';
import { basename, dirname, isAbsolute, relative, resolve } from 'node:path';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { getOverview, getPublishedBars, type PublishedOverview } from './api';
import { validateEtfCoverageContext } from './market-coverage-api';
import { getStockDaily, STOCK_DAILY_ID } from './stock-daily-api';

type Kind = 'etf' | 'stock';
type CaptureKind = Kind | 'etf_overview';
type Entry = { file: string; sha256: string; instrument_id: string; http_index: number };
type HttpRecord = {
  path: string;
  query: Record<string, string>;
  status: number;
  body_file: string;
  body_sha256: string;
  bytes: number;
  headers: Record<string, string>;
};
type Receipt = {
  contract: string;
  status: string;
  cleanup_confirmed: boolean;
  database_removed: boolean;
  public_dtos: Record<CaptureKind, Entry>;
  requests: HttpRecord[];
};
type Wire = {
  instrument_id: string;
  view_context: { id: string };
  snapshot: { id: string };
  receipt: { id: string };
  coverage: {
    anchor: Record<string, unknown>;
    range: { expected_count: number; observed_count: number };
    checked_at: string;
    expires_at: string;
  };
};
const captures = {} as Record<CaptureKind, { raw: string; entry: Entry; record: HttpRecord }>;
const sha = (raw: string | Buffer) => createHash('sha256').update(raw).digest('hex');

describe.skipIf(process.env.LAICAI_MARKET_COVERAGE_CROSSSTACK !== '1')(
  'actual owned-PG coverage DTOs through the production public getters',
  () => {
    beforeAll(() => {
      expect(process.env.LAICAI_E2E_DATABASE_ISOLATED).toBe('1');
      const supplied = process.env.LAICAI_MARKET_COVERAGE_PG_OUTPUT;
      expect(typeof supplied).toBe('string');
      expect(isAbsolute(supplied!)).toBe(true);
      const root = realpathSync(resolve(process.cwd(), '../artifacts'));
      const output = realpathSync(supplied!);
      expect(isAbsolute(relative(root, output))).toBe(false);
      expect(relative(root, output)).not.toMatch(/^(?:\.\.(?:[\\/]|$)|$)/);
      let cursor = resolve(supplied!);
      while (cursor !== root) {
        expect(lstatSync(cursor).isSymbolicLink()).toBe(false);
        const parent = dirname(cursor);
        expect(parent).not.toBe(cursor);
        cursor = parent;
      }
      const receipt = JSON.parse(readFileSync(resolve(output, 'receipt.json'), 'utf8')) as Receipt;
      expect(receipt.contract).toBe('market-coverage-pg/v1');
      expect(receipt.status).toBe('passed');
      expect(receipt.cleanup_confirmed).toBe(true);
      expect(receipt.database_removed).toBe(true);
      expect(Object.keys(receipt.public_dtos).sort()).toEqual(['etf', 'etf_overview', 'stock']);
      for (const kind of ['etf', 'stock', 'etf_overview'] as const) {
        const entry = receipt.public_dtos[kind];
        expect(entry.file).toBe(
          kind === 'etf_overview' ? 'public-etf-overview.json' : `public-${kind}-coverage.json`,
        );
        expect(entry.sha256).toMatch(/^[a-f0-9]{64}$/);
        expect(Number.isSafeInteger(entry.http_index)).toBe(true);
        expect(entry.http_index).toBeGreaterThan(0);
        const record = receipt.requests[entry.http_index - 1];
        expect(record.status).toBe(200);
        expect(record.headers['cache-control']).toBe('no-store');
        expect(record.path).toBe(
          `/api/v1/instruments/${entry.instrument_id}/${kind === 'etf' ? 'bars' : kind === 'stock' ? 'stock-daily' : 'overview'}`,
        );
        expect(basename(record.body_file)).toBe(record.body_file);
        const file = resolve(output, entry.file);
        const original = resolve(output, record.body_file);
        expect(lstatSync(file).isSymbolicLink()).toBe(false);
        expect(lstatSync(original).isSymbolicLink()).toBe(false);
        const raw = readFileSync(file);
        expect(raw.byteLength).toBeLessThanOrEqual(4 * 1024 * 1024);
        expect(raw.byteLength).toBe(record.bytes);
        expect(sha(raw)).toBe(entry.sha256);
        expect(sha(raw)).toBe(record.body_sha256);
        expect(raw.equals(readFileSync(original))).toBe(true);
        captures[kind] = { raw: raw.toString('utf8'), entry, record };
      }
      expect(captures.etf.entry.instrument_id).toMatch(/^TEST:[A-Z0-9_]+$/);
      expect(captures.stock.entry.instrument_id).toBe(STOCK_DAILY_ID);
    });

    afterEach(() => vi.unstubAllGlobals());

    async function read(kind: Kind, mutate?: (value: Wire) => void) {
      const capture = captures[kind];
      const body = JSON.parse(capture.raw) as Wire;
      const responseBody = JSON.parse(capture.raw) as Wire;
      mutate?.(responseBody);
      const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input), 'http://127.0.0.1');
        expect(decodeURIComponent(url.pathname)).toBe(capture.record.path);
        expect(init?.method ?? 'GET').toBe('GET');
        expect(init?.cache).toBe('no-store');
        expect(init?.redirect).toBe(kind === 'stock' ? 'error' : undefined);
        const expected =
          kind === 'etf'
            ? { view_context: body.view_context.id, interval: 'all' }
            : { snapshot_id: body.snapshot.id, receipt_id: body.receipt.id };
        expect(Object.fromEntries(url.searchParams)).toEqual(expected);
        return new Response(mutate ? JSON.stringify(responseBody) : capture.raw, {
          status: 200,
          headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
        });
      });
      vi.stubGlobal('fetch', fetch);
      const pending =
        kind === 'etf'
          ? getPublishedBars(capture.entry.instrument_id, 'fixture', body.view_context.id, 'all')
          : getStockDaily(capture.entry.instrument_id, undefined, {
              snapshot_id: body.snapshot.id,
              receipt_id: body.receipt.id,
            });
      try {
        return await pending;
      } finally {
        expect(fetch).toHaveBeenCalledTimes(1);
      }
    }

    it.each(['etf', 'stock'] as const)(
      'admits the original %s HTTP bytes without another IO',
      async (kind) => {
        expect(await read(kind)).toEqual(JSON.parse(captures[kind].raw));
      },
    );

    it.each(['etf', 'stock'] as const)(
      'rejects missing or substituted %s session projection in actual captured bytes',
      async (kind) => {
        for (const invalid of [
          undefined,
          null,
          { contract: 'market-session-projection/v1', missing_completed_dates: ['2026-10-23'] },
        ])
          await expect(
            read(kind, (value) => Object.assign(value, { session_projection: invalid })),
          ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
      },
    );

    it('binds actual overview calendar provenance to the sealed hash, not the source label', async () => {
      const bars = await read('etf');
      const capture = captures.etf_overview;
      const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input), 'http://127.0.0.1');
        expect(decodeURIComponent(url.pathname)).toBe(capture.record.path);
        expect(url.search).toBe('');
        expect(init?.method ?? 'GET').toBe('GET');
        return new Response(capture.raw, {
          status: 200,
          headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
        });
      });
      vi.stubGlobal('fetch', fetch);
      const overview = await getOverview(capture.entry.instrument_id);
      expect(overview).toEqual(JSON.parse(capture.raw));
      expect(overview.data_mode).toBe('fixture');
      if (overview.data_mode === 'unavailable' || !('coverage' in bars) || !bars.coverage)
        throw new Error('CAPTURE_NOT_READY');
      const published = overview as PublishedOverview;
      expect(published.provenance?.calendar_id).toBe(bars.coverage.calendar.sealed_hash);
      expect(published.provenance?.calendar_id).not.toBe(bars.coverage.calendar.calendar_id);
      expect(() =>
        validateEtfCoverageContext(
          bars.coverage,
          published.view_context,
          published.instrument.timezone,
          published.provenance,
        ),
      ).not.toThrow();
      expect(fetch).toHaveBeenCalledTimes(1);
    });

    it('rejects a source calendar label substituted for the actual overview sealed hash', async () => {
      const bars = await read('etf');
      if (!('coverage' in bars) || !bars.coverage) throw new Error('CAPTURE_NOT_READY');
      const overview = JSON.parse(captures.etf_overview.raw) as PublishedOverview;
      const provenance = {
        ...overview.provenance!,
        calendar_id: bars.coverage.calendar.calendar_id,
      };
      expect(() =>
        validateEtfCoverageContext(
          bars.coverage,
          overview.view_context,
          overview.instrument.timezone,
          provenance,
        ),
      ).toThrow();
    });

    it.each(['etf', 'stock'] as const)('rejects a substituted %s coverage anchor', async (kind) => {
      await expect(
        read(kind, (value) => {
          if (kind === 'etf') {
            const context = value.coverage.anchor.view_context as Record<string, unknown>;
            context.snapshot_id = 'f'.repeat(64);
          } else value.coverage.anchor.receipt_id = 'f'.repeat(64);
        }),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    });

    it.each(['etf', 'stock'] as const)(
      'rejects incomplete %s snapshot membership claims',
      async (kind) => {
        await expect(
          read(kind, (value) => {
            value.coverage.range.expected_count++;
          }),
        ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
      },
    );

    it.each(['etf', 'stock'] as const)(
      'rejects a nonpositive %s coverage lifetime',
      async (kind) => {
        await expect(
          read(kind, (value) => {
            value.coverage.expires_at = value.coverage.checked_at;
          }),
        ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
      },
    );
  },
);
