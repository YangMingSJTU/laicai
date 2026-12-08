import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  DatasetPreparationApiError,
  datasetPreparationError,
  getDatasetPreparation,
  parseDatasetPreparation,
  parseDatasetRegistration,
  preparationMicros,
  registerPreparedDataset,
  registrationBody,
} from './dataset-preparation-api';
import { datasetPreparationFixture, preparationResponse } from './dataset-preparation.test-support';

afterEach(() => vi.unstubAllGlobals());
function replace(value: object, path: string, replacement: unknown) {
  const copy = structuredClone(value) as Record<string, unknown>;
  const keys = path.split('.');
  let current = copy;
  for (const key of keys.slice(0, -1)) current = current[key] as Record<string, unknown>;
  current[keys.at(-1)!] = replacement;
  return copy;
}
describe('closed reviewed dataset preparation protocol', () => {
  it('accepts original Python synthetic public formatter output without claiming live approval', () => {
    const f = datasetPreparationFixture();
    expect(f.purpose).toContain('synthetic');
    const preview = parseDatasetPreparation(f.ready, f.release);
    expect(preview.candidate?.label).toBe('沪深300ETF · 2026上半年 · 真实价格受限研究');
    expect(preview.candidate?.basis.bar_count).toBe(3);
    expect(registrationBody(f.release, preview)).toEqual(f.request);
    expect(parseDatasetRegistration(f.registration, f.release, preview)).toEqual(f.registration);
    expect(parseDatasetPreparation(f.noInput, f.release).candidate).toBeNull();
  });
  it.each([
    ['contract', 'other/v1'],
    ['release_id', '00000000-0000-4000-8000-000000000000'],
    ['instrument_id', 'XSHG:600519'],
    ['review_hash', 'f'.repeat(64)],
    ['review_id', 'arbitrary-range/v1'],
    ['dataset_id', 'a'.repeat(64) + '\n'],
    ['view_context_id', 'v1:' + 'c'.repeat(64) + ':none:07'],
    ['view_context_id', 'v1:' + 'c'.repeat(64) + ':none:9223372036854775808'],
    ['view_context_id', 'v1:' + 'b'.repeat(64) + ':none:7'],
    ['view_context_id', 'v1:' + 'c'.repeat(64) + ':none:7\n'],
    ['checked_at', '2026-10-24T08:00:00+08:00'],
    ['checked_at', '2026-02-30T00:00:00Z'],
    ['candidate.start_at', '2026-03-02T10:00:00Z'],
    ['candidate.end_at', '2026-07-01T10:00:00Z'],
    ['candidate.warmup_start', '2026-01-01'],
    ['candidate.decision_delay_minutes', 30],
    ['candidate.derived_export_allowed', true],
    ['candidate.derived_export_allowed', 0],
    ['candidate.rules.minimum_fee', '0'],
    ['candidate.rules.cutoff_minutes', '15'],
    ['candidate.corporate_action_coverage.evidence_hash', 'a'.repeat(64)],
    ['candidate.corporate_action_coverage.starts_at', '2026-02-02T00:00:00Z'],
    ['candidate.basis.bar_count', 0],
    ['candidate.basis.bar_count', 5001],
    ['candidate.basis.unknown_publication_count', 2],
    ['candidate.basis.captured_through', '2026-10-25T00:00:00Z'],
    ['candidate.basis.source_refs', ['javascript:alert(1)']],
    ['candidate.basis.source_refs', ['https://example.com/changed-review']],
  ])('rejects changed closed fields %s', (path, value) => {
    const f = datasetPreparationFixture();
    expect(() => parseDatasetPreparation(replace(f.ready, path, value), f.release)).toThrow(
      DatasetPreparationApiError,
    );
  });
  it('rejects extra, missing and partial candidate envelopes', () => {
    const f = datasetPreparationFixture();
    for (const value of [
      { ...f.ready, raw: [] },
      { ...f.ready, candidate: { ...f.ready.candidate, raw: [] } },
      { ...f.ready, candidate: null },
      { ...f.ready, dataset_id: null },
      { ...f.noInput, dataset_id: f.ready.dataset_id },
      { ...f.noInput, reason_code: null },
      { ...f.ready, state: 'blocked', reason_code: 'PRIVATE_REASON' },
    ])
      expect(() => parseDatasetPreparation(value, f.release)).toThrow(DatasetPreparationApiError);
  });
  it('keeps a valid blocked candidate distinct from unavailable source and reads actual delay', () => {
    const f = datasetPreparationFixture();
    f.release.config.timing.delay_minutes = 30;
    const value = { ...f.ready, state: 'blocked', reason_code: 'DATASET_TIMING_MISMATCH' };
    expect(parseDatasetPreparation(value, f.release).candidate).not.toBeNull();
    expect(() => parseDatasetPreparation(f.ready, f.release)).toThrow(DatasetPreparationApiError);
    expect(
      parseDatasetPreparation(
        { ...value, candidate: null, dataset_id: null, reason_code: 'REVIEWED_SOURCE_MISMATCH' },
        f.release,
      ).candidate,
    ).toBeNull();
  });
  it('compares UTC microseconds without truncation and preserves input strings', () => {
    expect(
      preparationMicros('2026-10-24T00:00:00.000002Z') -
        preparationMicros('2026-10-24T00:00:00.000001+00:00'),
    ).toBe(1n);
    const f = datasetPreparationFixture();
    const before = structuredClone(f.ready);
    parseDatasetPreparation(f.ready, f.release);
    expect(f.ready).toEqual(before);
  });
  it.each([
    ['dataset.id', 'a'.repeat(64)],
    ['dataset.instrument_id', 'TEST:OTHER'],
    ['dataset.derived_export_allowed', true],
    ['dataset.label', 'another range'],
    ['dataset.basis.bar_count', 4],
    ['dataset.created_at', '2026-01-01T00:00:00Z'],
    ['view_context_id', 'v1:' + 'c'.repeat(64) + ':none:8'],
  ])('binds registration acknowledgement to the exact original preview: %s', (path, value) => {
    const f = datasetPreparationFixture();
    const preview = parseDatasetPreparation(f.ready, f.release);
    expect(() =>
      parseDatasetRegistration(replace(f.registration, path, value), f.release, preview),
    ).toThrow(DatasetPreparationApiError);
  });
});
describe('explicit bounded transport', () => {
  it('uses one GET and a signal, and only the exact four-field POST without a signal', async () => {
    const f = datasetPreparationFixture(),
      fetch = vi
        .fn()
        .mockResolvedValueOnce(preparationResponse(f.ready))
        .mockResolvedValueOnce(preparationResponse(f.registration));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    const preview = await getDatasetPreparation(f.release, controller.signal);
    await registerPreparedDataset(f.release, preview);
    expect(fetch.mock.calls[0][0]).toBe(
      '/api/v1/backtests/dataset-preparation?release_id=' + f.release.id,
    );
    expect(fetch.mock.calls[0][1].signal).toBe(controller.signal);
    expect(fetch.mock.calls[1][0]).toBe('/api/v1/backtests/datasets/reviewed-registration');
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(f.request);
    expect(fetch.mock.calls[1][1]).not.toHaveProperty('signal');
    expect(
      fetch.mock.calls.every(([, init]) => init.redirect === 'error' && init.cache === 'no-store'),
    ).toBe(true);
  });
  it.each(['Cache-Control', 'X-Content-Type-Options', 'Content-Type'])(
    'rejects missing %s',
    async (name) => {
      const f = datasetPreparationFixture(),
        response = preparationResponse(f.ready);
      response.headers.delete(name);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getDatasetPreparation(f.release)).rejects.toBeInstanceOf(
        DatasetPreparationApiError,
      );
    },
  );
  it.each(['duplicate', 'nested-duplicate', 'number', 'length', 'large', 'utf8'])(
    'rejects raw body corruption: %s',
    async (kind) => {
      const f = datasetPreparationFixture();
      let text = JSON.stringify(f.ready);
      if (kind === 'duplicate')
        text = text.replace('"reason_code":null', '"reason_code":null,"\\u0072eason_code":null');
      if (kind === 'nested-duplicate')
        text = text.replace('"cutoff_minutes":15', '"cutoff_minutes":15,"cutoff_minutes":15');
      if (kind === 'number') text = text.replace('"cutoff_minutes":15', '"cutoff_minutes":15.0');
      if (kind === 'large') text = JSON.stringify({ value: 'x'.repeat(65537) });
      const response = new Response(kind === 'utf8' ? new Uint8Array([255]) : text, {
        headers: {
          'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff',
          'Content-Type': 'application/json',
          ...(kind === 'length' ? { 'Content-Length': '1' } : {}),
        },
      });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getDatasetPreparation(f.release)).rejects.toBeInstanceOf(
        DatasetPreparationApiError,
      );
    },
  );
  it('keeps a lost or malformed POST acknowledgement unknown and renders no private errors', async () => {
    const f = datasetPreparationFixture(),
      preview = parseDatasetPreparation(f.ready, f.release);
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('PRIVATE_DSN')));
    let error: unknown;
    try {
      await registerPreparedDataset(f.release, preview);
    } catch (value) {
      error = value;
    }
    expect(error).toMatchObject({ outcome: 'unknown' });
    expect(datasetPreparationError(error)).toContain('尚未确认');
    expect(datasetPreparationError(error)).not.toContain('PRIVATE');
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(preparationResponse({ ...f.registration, private: 'PRIVATE' })),
    );
    await expect(registerPreparedDataset(f.release, preview)).rejects.toMatchObject({
      outcome: 'unknown',
    });
  });
  it('admits only a closed known rejection with matching status', async () => {
    const f = datasetPreparationFixture(),
      preview = parseDatasetPreparation(f.ready, f.release);
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          preparationResponse(
            { detail: { code: 'RESEARCH_DISABLED', message: 'PRIVATE_DSN' } },
            403,
          ),
        ),
    );
    await expect(registerPreparedDataset(f.release, preview)).rejects.toMatchObject({
      code: 'RESEARCH_DISABLED',
      status: 403,
      outcome: 'rejected',
    });
    expect(
      datasetPreparationError(new DatasetPreparationApiError('RESEARCH_DISABLED', 403)),
    ).not.toContain('PRIVATE');
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          preparationResponse({ detail: { code: 'PRIVATE_CODE', message: 'PRIVATE_DSN' } }, 403),
        ),
    );
    await expect(registerPreparedDataset(f.release, preview)).rejects.toMatchObject({
      outcome: 'unknown',
    });
  });
  it('rejects a late cancelled GET and cannot POST a blocked candidate', async () => {
    const f = datasetPreparationFixture(),
      controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return preparationResponse(f.ready);
      }),
    );
    await expect(getDatasetPreparation(f.release, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(
      registerPreparedDataset(f.release, parseDatasetPreparation(f.noInput, f.release)),
    ).rejects.toBeInstanceOf(DatasetPreparationApiError);
    expect(fetch).not.toHaveBeenCalled();
  });
});
