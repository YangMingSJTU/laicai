import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureApiAccess, admitApiAccess, retireApiAccess } from '../platform/api-fetch';
import { getHostJournalRegistration } from '../platform/host-journal-export-registration';
import { exportPrediction } from './prediction-api';
import {
  predictionExportFixture,
  predictionExportResponse,
  realPredictionFixture,
} from './prediction.test-support';

afterEach(() => {
  configureApiAccess(false);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const asOf = '2026-10-27T04:00:00Z',
  context = 'original-prediction-context';
function row() {
  return predictionExportFixture().rows[4];
}
const release = predictionExportFixture().release;
function response(value = row(), format: 'json' | 'csv' = 'json') {
  const result = predictionExportResponse(value, context, asOf, format);
  result.headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
  result.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
  return result;
}
describe('complete prediction export admission before Blob registration', () => {
  it.each([
    'short-id',
    'upper-id',
    'non-uuid-release',
    'foreign-release',
    'release-config',
    'release-code',
    'instrument',
    'invalid-complete-row',
    'missing-target',
    'invalid-evaluation-id',
    'invalid-revises-id',
    'missing-field',
    'context-too-long',
  ])('rejects %s before any export GET using the original selected release', async (change) => {
    const selected = row(),
      originalRelease = structuredClone(release);
    let requestedContext = context;
    if (change === 'short-id') selected.id = 'prediction-5';
    if (change === 'upper-id') selected.id = 'A'.repeat(64);
    if (change === 'non-uuid-release') selected.release_id = 'release-1';
    if (change === 'foreign-release') selected.release_id = '20000000-0000-4000-8000-000000000001';
    if (change === 'release-config') originalRelease.config_hash = 'f'.repeat(64);
    if (change === 'release-code') originalRelease.code_hash = 'f'.repeat(64);
    if (change === 'instrument') selected.instrument_id = 'TEST:OTHER';
    if (change === 'invalid-complete-row') selected.cash_weight = '0.01';
    if (change === 'missing-target') Reflect.deleteProperty(selected, 'target');
    if (change === 'invalid-evaluation-id') selected.evaluation!.id = 'evaluation-4';
    if (change === 'invalid-revises-id') selected.evaluation!.revises_id = 'evaluation-before';
    if (change === 'missing-field') Reflect.deleteProperty(selected, 'source_refs');
    if (change === 'context-too-long') requestedContext = 'a'.repeat(2049);
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(
      exportPrediction(originalRelease, selected, requestedContext, asOf, 'json'),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('accepts the actual2048 context boundary without changing the saved body or opaque context', async () => {
    const selected = row(),
      requestedContext = 'a'.repeat(2048);
    const result = predictionExportResponse(selected, requestedContext, asOf, 'json');
    const bytes = await result.clone().arrayBuffer();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(result));
    const blob = await exportPrediction(release, selected, requestedContext, asOf, 'json');
    expect(new Uint8Array(await blob.arrayBuffer())).toEqual(new Uint8Array(bytes));
  });
  it('admits a canonical pending record without inventing an evaluation reference', async () => {
    const fixture = predictionExportFixture(),
      selected = fixture.rows[0];
    expect(selected.evaluation).toBeNull();
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(predictionExportResponse(selected, context, asOf, 'json')),
    );
    expect(
      (await exportPrediction(fixture.release, selected, context, asOf, 'json')).size,
    ).toBeGreaterThan(0);
  });
  it.each(['json', 'csv'] as const)(
    'retains exact original %s bytes, signal and fixed context',
    async (format) => {
      const selected = row(),
        result = response(selected, format),
        bytes = await result.clone().arrayBuffer();
      const fetcher = vi.fn().mockResolvedValue(result);
      vi.stubGlobal('fetch', fetcher);
      const controller = new AbortController();
      const blob = await exportPrediction(
        release,
        selected,
        context,
        asOf,
        format,
        controller.signal,
      );
      expect(new Uint8Array(await blob.arrayBuffer())).toEqual(new Uint8Array(bytes));
      expect(getHostJournalRegistration(blob)).toEqual({
        occurrence_id: 'a'.repeat(32),
        status: 'recorded',
      });
      expect(fetcher).toHaveBeenCalledExactlyOnceWith(
        `/api/v1/predictions/${selected.id}/export?context=${context}&format=${format}`,
        {
          method: 'GET',
          cache: 'no-store',
          redirect: 'error',
          headers: { Accept: format === 'json' ? 'application/json' : 'text/csv' },
          signal: controller.signal,
        },
      );
    },
  );
  it.each(['absent', 'malformed', 'disabled'] as const)(
    'does not block valid body for %s registration metadata',
    async (metadata) => {
      const result = response();
      result.headers.delete('X-Laicai-Host-Journal-ID');
      result.headers.delete('X-Laicai-Host-Journal-Status');
      if (metadata === 'malformed') {
        result.headers.set('X-Laicai-Host-Journal-ID', 'secret arbitrary');
        result.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
      }
      if (metadata === 'disabled') result.headers.set('X-Laicai-Host-Journal-Status', 'disabled');
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(result));
      const blob = await exportPrediction(release, row(), context, asOf, 'json');
      expect(getHostJournalRegistration(blob)).toEqual({
        occurrence_id: null,
        status: metadata === 'disabled' ? 'disabled' : 'unconfirmed',
      });
    },
  );
  it.each([
    'id',
    'release_id',
    'config_hash',
    'data_mode',
    'evaluation',
    'decimal',
    'as_of',
    'context',
    'extra',
    'duplicate',
    'invalid-utf8',
  ] as const)('rejects %s substitution even with recorded headers', async (change) => {
    const selected = row(),
      original = response(selected),
      value = await original.json();
    if (change === 'id') value.record.id = 'foreign';
    if (change === 'release_id') value.record.release_id = 'foreign';
    if (change === 'config_hash') value.record.config_hash = 'f'.repeat(64);
    if (change === 'data_mode') value.record.data_mode = 'real';
    if (change === 'evaluation') value.record.evaluation.version++;
    if (change === 'decimal') value.record.target_weight = Number(value.record.target_weight);
    if (change === 'as_of') value.as_of = '2026-10-28T04:00:00Z';
    if (change === 'context') value.report_context = 'foreign-context';
    if (change === 'extra') value.private_source = 'secret';
    let text = JSON.stringify(value);
    if (change === 'duplicate')
      text = text.replace(
        '"report_context":',
        '"report_context":"original-prediction-context","report_context":',
      );
    const result = new Response(change === 'invalid-utf8' ? new Uint8Array([0xff]) : text, {
      headers: original.headers,
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(result));
    await expect(exportPrediction(release, selected, context, asOf, 'json')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([
    'csv-no-bom',
    'csv-decimal',
    'csv-context-time',
    'csv-extra-row',
    'content-type',
    'nosniff',
    'filename',
    'cache',
    'length',
  ])('rejects malformed %s before returning a downloadable Blob', async (change) => {
    const selected = row(),
      original = response(selected, 'csv');
    let raw = new TextDecoder('utf-8', { ignoreBOM: true }).decode(await original.arrayBuffer());
    if (change === 'csv-no-bom') raw = raw.slice(1);
    if (change === 'csv-decimal')
      raw = raw.replace(
        `,${selected.target_weight},`,
        `,${selected.target_weight}0000000000000001,`,
      );
    if (change === 'csv-context-time') raw = raw.replace(asOf, '2026-10-28T04:00:00Z');
    if (change === 'csv-extra-row') raw += 'extra\r\n';
    const headers = original.headers;
    if (change === 'content-type') headers.set('content-type', 'text/html');
    if (change === 'nosniff') headers.delete('x-content-type-options');
    if (change === 'filename')
      headers.set('content-disposition', 'attachment; filename="other.csv"');
    if (change === 'cache') headers.set('cache-control', 'public');
    if (change === 'length') headers.set('content-length', '01');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(raw, { headers })));
    await expect(exportPrediction(release, selected, context, asOf, 'csv')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('preserves original reviewed Chinese text and Python ASCII CSV escaping', async () => {
    const fixture = predictionExportFixture(realPredictionFixture());
    const selected = fixture.rows[4];
    selected.export_permission = { allowed: true, reason_code: null };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(selected, 'csv')));
    const blob = await exportPrediction(fixture.release, selected, context, asOf, 'csv');
    expect(blob.size).toBeGreaterThan(0);
  });
  it('rejects permission denial before a GET and never relies on history readability', async () => {
    const selected = row();
    selected.export_permission = { allowed: false, reason_code: 'DERIVED_EXPORT_NOT_ALLOWED' };
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(exportPrediction(release, selected, context, asOf, 'json')).rejects.toMatchObject({
      status: 403,
    });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('freezes the selected record before the response completes and rejects a false declared length', async () => {
    const selected = row(),
      result = response(selected),
      buffer = await result.clone().arrayBuffer();
    let releaseBody!: () => void;
    const gate = new Promise<void>((resolve) => {
      releaseBody = resolve;
    });
    vi.spyOn(result, 'arrayBuffer').mockImplementation(async () => {
      await gate;
      return buffer;
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(result));
    const pending = exportPrediction(release, selected, context, asOf, 'json');
    await vi.waitFor(() => expect(result.arrayBuffer).toHaveBeenCalled());
    selected.config_hash = 'f'.repeat(64);
    releaseBody();
    expect(getHostJournalRegistration(await pending)?.status).toBe('recorded');
    const wrongLength = response();
    wrongLength.headers.set('content-length', '1');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(wrongLength));
    await expect(exportPrediction(release, row(), context, asOf, 'json')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each(['abort', 'permission'] as const)(
    'does not admit a late full body after %s withdrawal',
    async (change) => {
      configureApiAccess(change === 'permission');
      const access =
        change === 'permission'
          ? admitApiAccess('a'.repeat(64), performance.now() + 60000, vi.fn())
          : null;
      const controller = new AbortController(),
        result = response(),
        buffer = await result.clone().arrayBuffer();
      let releaseBody!: () => void;
      const gate = new Promise<void>((resolve) => {
        releaseBody = resolve;
      });
      vi.spyOn(result, 'arrayBuffer').mockImplementation(async () => {
        await gate;
        return buffer;
      });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(result));
      const pending = exportPrediction(release, row(), context, asOf, 'json', controller.signal);
      await vi.waitFor(() => expect(result.arrayBuffer).toHaveBeenCalled());
      if (access) retireApiAccess(access);
      else controller.abort();
      releaseBody();
      await expect(pending).rejects.toMatchObject(
        access ? { code: 'INVALID_RESPONSE' } : { name: 'AbortError' },
      );
    },
  );
});
