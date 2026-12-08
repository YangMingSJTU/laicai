/** Explicit replay of original owned-run HTTP bytes, not a new HTTP/live check. */
import { createHash } from 'node:crypto';
import { lstatSync, readFileSync, realpathSync } from 'node:fs';
import { isAbsolute, relative, resolve } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import { getOverview } from './api';
import { FUND_CASH_YIELD_ID, fundCashTicks, parseFundCashYield } from './fund-cash-yield-api';

afterEach(() => vi.unstubAllGlobals());
it.skipIf(process.env.LAICAI_FUND_CASH_YIELD_CROSSSTACK !== '1')(
  'replays normal source-owned-PG original HTTP through public overview and strict yield parsing',
  async () => {
    const supplied = process.env.LAICAI_FUND_CASH_YIELD_OUTPUT;
    expect(typeof supplied).toBe('string');
    expect(isAbsolute(supplied!)).toBe(true);
    const root = realpathSync(resolve(process.cwd(), '../artifacts'));
    const output = realpathSync(supplied!);
    expect(isAbsolute(relative(root, output))).toBe(false);
    expect(relative(root, output)).not.toMatch(/^(?:\.\.(?:[\\/]|$)|$)/);
    expect(lstatSync(supplied!).isSymbolicLink()).toBe(false);
    const originals = ['overview.json', 'cash-yield-1.json', 'cash-yield-2.json'].map((file) => {
      const path = resolve(output, file);
      expect(lstatSync(path).isSymbolicLink()).toBe(false);
      const bytes = readFileSync(path);
      expect(bytes.length).toBeGreaterThan(0);
      expect(bytes.length).toBeLessThanOrEqual(128 * 1024);
      return { file, bytes, sha: createHash('sha256').update(bytes).digest('hex') };
    });
    const receipt = JSON.parse(readFileSync(resolve(output, 'receipt.json'), 'utf8')) as {
      status: string;
      read_fingerprint_unchanged: boolean;
      normal_tcp_or_browser: boolean;
      worker_run: boolean;
      http: { path: string; sha256: string; status: number }[];
    };
    expect(receipt.status).toBe('backend_verified');
    expect(receipt.read_fingerprint_unchanged).toBe(true);
    expect(receipt.normal_tcp_or_browser).toBe(false);
    expect(receipt.worker_run).toBe(false);
    originals.slice(1).forEach((original, index) => {
      expect(receipt.http[index]).toEqual({
        path: `/api/v1/instruments/${FUND_CASH_YIELD_ID}/cash-yield`,
        sha256: original.sha,
        status: 200,
      });
    });
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      expect(decodeURIComponent(new URL(String(input), 'http://localhost').pathname)).toBe(
        `/api/v1/instruments/${FUND_CASH_YIELD_ID}/overview`,
      );
      return new Response(originals[0].bytes.toString('utf8'), {
        headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
      });
    });
    vi.stubGlobal('fetch', fetcher);
    const overview = await getOverview(FUND_CASH_YIELD_ID);
    expect(overview.data_mode).toBe('real');
    if (overview.data_mode === 'unavailable') throw new Error('Original published price required');
    for (const original of originals.slice(1)) {
      const raw = JSON.parse(original.bytes.toString('utf8'));
      const result = parseFundCashYield(raw, overview);
      expect(result.status).toBe('ready');
      expect(result.view_context).toEqual(overview.view_context);
      expect(result.price.close).toBe('4.107');
      expect(result.price.cutoff).toBe(raw.price.cutoff);
      expect(fundCashTicks(result.price.cutoff)).toBe(
        fundCashTicks(overview.view_context.quote_cutoff),
      );
      expect(result.source!.started_at).toBe(raw.source.started_at);
      expect(result.source!.completed_at).toBe(raw.source.completed_at);
      expect(result.source!.reports.map((report) => report.received_at)).toEqual(
        raw.source.reports.map((report: { received_at: string }) => report.received_at),
      );
      expect(result.result!.cash_per_unit).toEqual({ numerator: '123', denominator: '1000' });
      expect(result.result!.yield_ratio).toEqual({ numerator: '41', denominator: '1369' });
      expect(result.result!.yield_percent).toBe('2.994887');
      expect(result.result!.knowledge_cutoff).toBe('2026-10-22T15:59:59.999999Z');
      expect(
        createHash('sha256')
          .update(readFileSync(resolve(output, original.file)))
          .digest('hex'),
      ).toBe(original.sha);
    }
    expect(fetcher).toHaveBeenCalledTimes(1);
  },
);
