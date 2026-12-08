import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureApiAccess, admitApiAccess, retireApiAccess } from '../platform/api-fetch';
import { getHostJournalRegistration } from '../platform/host-journal-export-registration';
import { exportLedger } from './accounts-api';
import { accountFixture, ledgerResponse } from './accounts.test-support';
import { getComparisonExport } from './comparison-api';
import {
  comparisonExportDocument,
  comparisonExportHeaders,
  comparisonReport,
} from './comparison.test-support';

afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const account = accountFixture(),
  report = comparisonReport(account);
function fixture(kind: 'ledger' | 'comparison', format: 'json' | 'csv' = 'json') {
  const response =
    kind === 'ledger'
      ? ledgerResponse(account, format)
      : new Response(
          format === 'json'
            ? JSON.stringify(comparisonExportDocument(report))
            : '\ufeffreport_id,point_as_of\r\n',
          { headers: comparisonExportHeaders(report, format) },
        );
  const run = (signal?: AbortSignal) =>
    kind === 'ledger'
      ? exportLedger(account, 'fixture', format, signal)
      : getComparisonExport(account, 'fixture', report.pair_id, report, format, undefined, signal);
  return { response, run };
}
describe.each(['ledger', 'comparison'] as const)(
  '%s Blob registration never bypasses financial or read ownership admission',
  (kind) => {
    it.each(['json', 'csv'] as const)(
      'attaches recorded feedback only to exact unchanged %s bytes',
      async (format) => {
        const { response, run } = fixture(kind, format),
          bytes = await response.clone().arrayBuffer();
        response.headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
        response.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
        const body = await run();
        expect(new Uint8Array(await body.arrayBuffer())).toEqual(new Uint8Array(bytes));
        expect(getHostJournalRegistration(body)).toEqual({
          occurrence_id: 'a'.repeat(32),
          status: 'recorded',
        });
        expect(fetch).toHaveBeenCalledOnce();
      },
    );
    it.each(['missing', 'invalid-id', 'unknown-status', 'disabled'] as const)(
      'keeps original body available with %s metadata',
      async (metadata) => {
        const { response, run } = fixture(kind);
        if (metadata === 'invalid-id') {
          response.headers.set('X-Laicai-Host-Journal-ID', 'private path');
          response.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
        }
        if (metadata === 'unknown-status')
          response.headers.set('X-Laicai-Host-Journal-Status', 'private-status');
        if (metadata === 'disabled')
          response.headers.set('X-Laicai-Host-Journal-Status', 'disabled');
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
        const body = await run();
        expect(body.size).toBeGreaterThan(0);
        expect(getHostJournalRegistration(body)).toEqual({
          occurrence_id: null,
          status: metadata === 'disabled' ? 'disabled' : 'unconfirmed',
        });
      },
    );
    it('does not let recorded headers admit a substituted original identity', async () => {
      const { response, run } = fixture(kind);
      response.headers.set(
        kind === 'ledger' ? 'X-Laicai-Binding-Hash' : 'X-Laicai-Pair-Id',
        'f'.repeat(64),
      );
      response.headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
      response.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(run()).rejects.toThrow();
    });
    it.each(['abort', 'session'] as const)(
      'refuses an already-read body after %s withdrawal without another GET',
      async (change) => {
        configureApiAccess(change === 'session');
        const access =
          change === 'session'
            ? admitApiAccess('a'.repeat(64), performance.now() + 60000, vi.fn())
            : null;
        const { response, run } = fixture(kind),
          original = await response.clone().arrayBuffer(),
          controller = new AbortController();
        let release!: () => void;
        const gate = new Promise<void>((resolve) => {
          release = resolve;
        });
        vi.spyOn(response, 'arrayBuffer').mockImplementation(async () => {
          await gate;
          return original;
        });
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
        const pending = run(controller.signal);
        await vi.waitFor(() => expect(response.arrayBuffer).toHaveBeenCalled());
        if (access) retireApiAccess(access);
        else controller.abort();
        release();
        await expect(pending).rejects.toMatchObject(
          access ? { code: 'SESSION_CHANGED' } : { name: 'AbortError' },
        );
        expect(fetch).toHaveBeenCalledOnce();
      },
    );
  },
);
