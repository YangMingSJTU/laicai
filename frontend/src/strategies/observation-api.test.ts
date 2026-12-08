import { afterEach, describe, expect, it, vi } from 'vitest';
import { getObservationRuntime, getStrategyObservationPage } from './observation-api';
import {
  observationFixture,
  observationPageFixture,
  runningFixture,
  runtimeFixture,
} from './observation.test-support';
import { configFixture, draftFixture, releaseFixture } from './strategy.test-support';

afterEach(() => vi.unstubAllGlobals());
const release = releaseFixture(draftFixture());
function reply(value: unknown, status = 200) {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(value), { status }));
  vi.stubGlobal('fetch', fetch);
  return fetch;
}
describe('version-bound strategy observation reads', () => {
  it.each(['dual-ma', 'price-momentum'] as const)(
    'accepts %s in real and isolated fixture modes',
    async (algorithm) => {
      for (const instrument of ['XSHG:510300', 'TEST:510300']) {
        const selected = structuredClone(release);
        selected.config = configFixture(algorithm);
        selected.config.instrument_ids = [instrument];
        const row = observationFixture(selected);
        reply(runningFixture(selected, row));
        expect((await getObservationRuntime(selected)).latest_observation).toEqual(row);
        reply(observationPageFixture(selected, [row]));
        expect((await getStrategyObservationPage(selected)).items).toEqual([row]);
      }
    },
  );
  it('accepts a genuinely registered queued run before its first attempt', async () => {
    const data = runningFixture(release);
    data.latest_observation = null;
    data.last_run = { ...data.last_run!, status: 'queued', attempt: 0 };
    reply(data);
    expect((await getObservationRuntime(release)).last_run?.attempt).toBe(0);
  });
  it.each(['1e-4', '1E-4', '+1e-4', '-2.5e-2', '1.25e+2'])(
    'accepts finite scientific indicator value %s without rewriting it',
    async (value) => {
      const selected = structuredClone(release);
      selected.config = configFixture('price-momentum');
      selected.config.parameters.threshold_ratio = '1e-4';
      const row = observationFixture(selected);
      row.metrics[1].value = value;
      reply(observationPageFixture(selected, [row]));
      expect((await getStrategyObservationPage(selected)).items[0].metrics[1].value).toBe(value);
      reply(runningFixture(selected, row));
      expect((await getObservationRuntime(selected)).latest_observation?.metrics[1].value).toBe(
        value,
      );
    },
  );
  it.each([
    'NaN',
    'sNaN',
    'Infinity',
    '-Infinity',
    '1e309',
    '-1e309',
    '1e',
    '1e--4',
    '0x10',
    '1_000',
    'not-a-number',
    '',
    ' 1e-4',
    ['1e-4'],
    0.0001,
    null,
  ])('rejects non-finite or malformed indicator value %j', async (value) => {
    const row = observationFixture(release);
    Object.assign(row.metrics[0], { value });
    reply(observationPageFixture(release, [row]));
    await expect(getStrategyObservationPage(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('does not allow scientific notation at the ordinary-decimal weight boundary', async () => {
    const row = observationFixture(release);
    row.target_weight = '9e-1';
    row.cash_weight = '1e-1';
    reply(observationPageFixture(release, [row]));
    await expect(getStrategyObservationPage(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('preserves insufficient history as nulls, not a fabricated neutral or empty position', async () => {
    const row = observationFixture(release);
    Object.assign(row, {
      status: 'insufficient',
      direction: null,
      target_weight: null,
      cash_weight: null,
      reason_code: 'INSUFFICIENT_HISTORY',
      metrics: [],
    });
    reply(observationPageFixture(release, [row]));
    expect((await getStrategyObservationPage(release)).items[0].target_weight).toBeNull();
    for (const change of [
      { direction: 'neutral' },
      { target_weight: '0', cash_weight: '1' },
      { reason_code: null },
      { metrics: [{ key: 'x', label: '指标', value: '1', unit: 'integer' }] },
    ]) {
      reply(observationPageFixture(release, [{ ...row, ...change }] as (typeof row)[]));
      await expect(getStrategyObservationPage(release)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it.each([
    'release_id',
    'instrument_id',
    'strategy_version_id',
    'algorithm_id',
    'data_mode',
    'config_hash',
    'code_hash',
  ])('rejects cross-%s rows and runtime summaries', async (key) => {
    const page = observationPageFixture(release, [observationFixture(release)]);
    Object.assign(page.items[0], { [key]: key.endsWith('hash') ? 'e'.repeat(64) : 'different' });
    reply(page);
    await expect(getStrategyObservationPage(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    reply({ ...runtimeFixture(release), [key]: 'different' });
    await expect(getObservationRuntime(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([
    { worker_status: 'unknown' },
    { worker_status: 'late' },
    { registered: false },
    { worker_last_scan: null },
    { worker_last_scan: '2026-09-16T10:55:00Z' },
    { worker_last_scan: '2026-09-16T11:01:00Z' },
    { last_run: null, latest_observation: null },
  ])('rejects running without current independent evidence: %j', async (change) => {
    reply({ ...runningFixture(release), ...change });
    await expect(getObservationRuntime(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([
    ['worker_status', ['online']],
    ['worker_status', {}],
    ['registered', 'true'],
    ['instance.actual_state', ['running']],
    ['instance.desired_state', ['running']],
    ['last_run.status', ['succeeded']],
    ['last_run.kind', ['formal']],
    ['latest_observation.status', ['valid']],
    ['latest_observation.kind', ['formal']],
    ['latest_observation.direction', ['bullish']],
  ])('rejects enum coercion at %s', async (path, invalid) => {
    const value = runningFixture(release) as unknown as Record<string, unknown>;
    const parts = (path as string).split('.');
    let target = value;
    for (const part of parts.slice(0, -1)) target = target[part] as Record<string, unknown>;
    target[parts.at(-1)!] = invalid;
    reply(value);
    await expect(getObservationRuntime(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([
    '2026-09-16',
    '2026-09-16T11:00:00',
    '2026-09-16 11:00:00Z',
    '2026-09-16T19:00:00+08:00',
    '2026-02-30T11:00:00Z',
    '2026-09-16T11:00:00.1234567Z',
  ])('rejects non-contract timestamp %s at every runtime boundary', async (invalid) => {
    for (const path of [
      'checked_at',
      'worker_last_scan',
      'next_retry_at',
      'instance.updated_at',
      'last_run.updated_at',
      'next_window.window_start',
      'latest_observation.generated_at',
      'latest_observation.recorded_at',
      'latest_observation.valid_until',
      'latest_observation.inputs.cutoff',
    ]) {
      const value = runningFixture(release) as unknown as Record<string, unknown>;
      const parts = path.split('.');
      let target = value;
      for (const part of parts.slice(0, -1)) target = target[part] as Record<string, unknown>;
      target[parts.at(-1)!] = invalid;
      reply(value);
      await expect(getObservationRuntime(release)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it.each([
    { generated_at: '2026-09-16T06:59:00Z' },
    { valid_until: '2026-09-16T10:31:00Z' },
    { recorded_at: '2026-09-16T10:30:00Z' },
    { recorded_at: '2026-09-17T07:00:00Z' },
    { decision_date: '2026-02-30' },
    { target_weight: '0.95', cash_weight: '0.05' },
    { target_weight: '0.8', cash_weight: '0.1' },
    { target_weight: 0.9 },
    { target_weight: 'NaN' },
    { contract_hash: 'unverified' },
    { attempt: 0 },
    { instance_revision: 0 },
    { reason_code: 'NOT_VALID' },
    { metrics: [{ key: 'x', label: '指标', value: 'NaN', unit: 'ratio' }] },
    { metrics: [{ key: 'x', label: '指标', value: '1', unit: ['ratio'] }] },
  ])('rejects malformed observation evidence: %j', async (change) => {
    const row = { ...observationFixture(release), ...change };
    reply(observationPageFixture(release, [row] as ReturnType<typeof observationFixture>[]));
    await expect(getStrategyObservationPage(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('fixes context and as_of for pagination and passes cancellation without writes', async () => {
    const data = observationPageFixture(release, [observationFixture(release)]);
    const cursor = { context: data.context, asOf: data.as_of, cursor: 'cursor:one' };
    const fetch = reply(data);
    const controller = new AbortController();
    await getStrategyObservationPage(release, cursor, controller.signal);
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('limit=20&context=context%3A'), {
      signal: controller.signal,
    });
    expect(fetch.mock.calls[0][0]).toContain('cursor=cursor%3Aone');
    for (const change of [{ context: 'another' }, { as_of: '2026-09-16T11:01:00Z' }]) {
      reply({ ...data, ...change });
      await expect(getStrategyObservationPage(release, cursor)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
    reply({ ...data, as_of: '2026-09-16T10:00:00Z' });
    await expect(getStrategyObservationPage(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([
    { source_observation_id: undefined },
    { source_observation_id: 'unknown' },
    { calendar_snapshot_id: null },
    { calendar_snapshot_id: ['a'.repeat(64)] },
    { calendar_evidence_hash: 'unverified' },
    { sources: [] },
    { sources: [{ source_id: 'source', evidence_hash: 'a'.repeat(64), evidence_refs: [] }] },
    {
      sources: [
        { source_id: ['source'], evidence_hash: 'a'.repeat(64), evidence_refs: ['docs/audit.md'] },
      ],
    },
    {
      sources: [
        { source_id: 'source', evidence_hash: 'unverified', evidence_refs: ['docs/audit.md'] },
      ],
    },
    { sources: [{ source_id: 'source', evidence_hash: 'a'.repeat(64), evidence_refs: [null] }] },
    { sample_count: 0 },
  ])('rejects missing or malformed source provenance: %j', async (change) => {
    const row = observationFixture(release);
    Object.assign(row.inputs, change);
    reply(observationPageFixture(release, [row]));
    await expect(getStrategyObservationPage(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('does not substitute fixtures on service failure or swallow cancellation', async () => {
    reply({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503);
    await expect(getObservationRuntime(release)).rejects.toMatchObject({
      status: 503,
      code: 'DATABASE_UNAVAILABLE',
    });
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('aborted', 'AbortError')));
    await expect(getStrategyObservationPage(release)).rejects.toMatchObject({ name: 'AbortError' });
  });
  it('accepts different evidence versions of one source, but rejects a repeated source/hash pair', async () => {
    const selected = structuredClone(release);
    selected.config.instrument_ids = ['TEST:510300'];
    const row = observationFixture(selected);
    const original = row.inputs.sources[0];
    row.inputs.sources.push({
      ...original,
      evidence_hash: 'b'.repeat(64),
      evidence_refs: ['docs/audit-v2.md'],
    });
    reply(observationPageFixture(selected, [row]));
    expect((await getStrategyObservationPage(selected)).items[0].inputs.sources).toHaveLength(2);
    reply(runningFixture(selected, row));
    expect((await getObservationRuntime(selected)).latest_observation?.inputs.sources).toHaveLength(
      2,
    );
    row.inputs.sources[1].evidence_hash = original.evidence_hash;
    reply(observationPageFixture(selected, [row]));
    await expect(getStrategyObservationPage(selected)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
});
