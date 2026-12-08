import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { StrategyApiError } from './api';
import { getPredictionInputPreview, parsePredictionInputPreview } from './prediction-input-api';
import { predictionInputFixture } from './prediction-input.test-support';

type MutableWire = Record<string, unknown> & {
  checks: Record<string, unknown>[];
  market: Record<string, unknown>;
  calendar: Record<string, unknown>;
  target: Record<string, unknown>;
  observation: Record<string, unknown>;
};
afterEach(() => vi.unstubAllGlobals());
describe('precise readonly prediction input contract', () => {
  it('accepts the selected observation, independent context hash and original receipt time', () => {
    const { preview, release, observation } = predictionInputFixture();
    const parsed = parsePredictionInputPreview(preview, release, observation);
    expect(parsed).toEqual(preview);
    expect(parsed.input_context_hash).not.toBe(observation.inputs.input_hash);
    expect(parsed.market.received_at).not.toBe(parsed.checked_at);
  });
  it('accepts no target while keeping verified sealed facts and null target fields', () => {
    const { release } = predictionInputFixture();
    delete release.config.prediction_target;
    const { preview, observation } = predictionInputFixture(release);
    expect(
      parsePredictionInputPreview(preview, release, observation).target.horizon_sessions,
    ).toBeNull();
  });
  it('never promotes all verified facts to issuance-ready', () => {
    const { preview, release, observation } = predictionInputFixture();
    preview.checks[6] = { category: 'strategy_intent', status: 'verified', reason_code: null };
    preview.status = 'not_checked';
    preview.reason_code = 'ISSUANCE_TRANSACTION_NOT_RUN';
    expect(parsePredictionInputPreview(preview, release, observation).status).toBe('not_checked');
  });
  it('accepts real source denial without promoting research permission to prediction permission', () => {
    const { release } = predictionInputFixture();
    release.config.instrument_ids = ['XSHG:510300'];
    const { preview, observation } = predictionInputFixture(release);
    preview.checks[5] = {
      category: 'prediction_use',
      status: 'blocked',
      reason_code: 'REAL_PREDICTION_NOT_APPROVED',
    };
    expect(parsePredictionInputPreview(preview, release, observation).data_mode).toBe('real');
  });
  it('keeps independently verified historical facts when current source coverage is blocked', () => {
    const { release } = predictionInputFixture();
    release.config.instrument_ids = ['XSHG:510300'];
    const { preview, observation } = predictionInputFixture(release);
    preview.checks[1] = {
      category: 'sealed_input',
      status: 'blocked',
      reason_code: 'SOURCE_COVERAGE_INCOMPLETE',
    };
    preview.checks[5] = {
      category: 'prediction_use',
      status: 'blocked',
      reason_code: 'REAL_PREDICTION_NOT_APPROVED',
    };
    expect(parsePredictionInputPreview(preview, release, observation).checks[2].status).toBe(
      'verified',
    );
  });
  it('retains configured horizon but no dates if target calendar is incomplete', () => {
    const { preview, release, observation } = predictionInputFixture();
    preview.target = {
      ...preview.target,
      status: 'unavailable',
      start_date: null,
      end_date: null,
      start_close_at: null,
      end_close_at: null,
    };
    preview.checks[3] = {
      category: 'calendar_target',
      status: 'blocked',
      reason_code: 'FUTURE_CALENDAR_INCOMPLETE',
    };
    expect(parsePredictionInputPreview(preview, release, observation).target.horizon_sessions).toBe(
      5,
    );
  });
  it('accepts invalid sealed facts with null diagnostics, not fabricated zero samples', () => {
    const { preview, release, observation } = predictionInputFixture();
    preview.market = {
      record_status: 'invalid',
      sample_count: null,
      coverage_start: null,
      coverage_end: null,
      received_at: null,
    };
    preview.calendar = {
      record_status: 'not_checked',
      calendar_id: null,
      evidence_hash: null,
      coverage_start: null,
      coverage_end: null,
      session_count: null,
      as_of: null,
    };
    preview.target = {
      ...preview.target,
      status: 'unavailable',
      start_date: null,
      end_date: null,
      start_close_at: null,
      end_close_at: null,
    };
    preview.checks[1] = {
      category: 'sealed_input',
      status: 'blocked',
      reason_code: 'SEALED_INPUT_INVALID',
    };
    preview.checks[3] = {
      category: 'calendar_target',
      status: 'not_checked',
      reason_code: 'CALENDAR_INPUT_NOT_CHECKED',
    };
    preview.checks[2] = {
      category: 'registered_observation',
      status: 'not_checked',
      reason_code: 'REGISTERED_INPUT_NOT_CHECKED',
    };
    expect(
      parsePredictionInputPreview(preview, release, observation).market.sample_count,
    ).toBeNull();
    (preview.market as unknown as Record<string, unknown>).sample_count = 0;
    expect(() => parsePredictionInputPreview(preview, release, observation)).toThrow(
      StrategyApiError,
    );
  });
  it.each([
    [
      'mismatched sealed sample count',
      (v: MutableWire) => {
        v.market.sample_count = 21;
      },
    ],
    [
      'mismatched sealed coverage end',
      (v: MutableWire) => {
        v.market.coverage_end = '2026-09-15';
      },
    ],
    [
      'receipt after original cutoff',
      (v: MutableWire) => {
        v.market.received_at = '2026-09-16T07:30:00.000001+00:00';
      },
    ],
    [
      'target starts on another observation day',
      (v: MutableWire) => {
        v.target.start_date = '2026-09-17';
      },
    ],
    [
      'target start close after original cutoff',
      (v: MutableWire) => {
        v.target.start_close_at = '2026-09-16T07:30:00.000001+00:00';
      },
    ],
    [
      'resolved target with unverified calendar target check',
      (v: MutableWire) => {
        v.checks[3] = {
          category: 'calendar_target',
          status: 'blocked',
          reason_code: 'FUTURE_CALENDAR_INCOMPLETE',
        };
      },
    ],
    [
      'unavailable target with verified calendar target check',
      (v: MutableWire) => {
        v.target = {
          ...v.target,
          status: 'unavailable',
          start_date: null,
          end_date: null,
          start_close_at: null,
          end_close_at: null,
        };
      },
    ],
    [
      'verified registered observation without verified market',
      (v: MutableWire) => {
        v.market = {
          record_status: 'invalid',
          sample_count: null,
          coverage_start: null,
          coverage_end: null,
          received_at: null,
        };
        v.checks[1] = {
          category: 'sealed_input',
          status: 'blocked',
          reason_code: 'SEALED_INPUT_INVALID',
        };
      },
    ],
    [
      'extra top-level data',
      (v: MutableWire) => {
        v.direction = 'bullish';
      },
    ],
    [
      'wrong contract',
      (v: MutableWire) => {
        v.contract = 'prediction-input-preview/v2';
      },
    ],
    [
      'wrong release',
      (v: MutableWire) => {
        v.release_id = 'other';
      },
    ],
    [
      'wrong observation',
      (v: MutableWire) => {
        v.strategy_observation_id = 'f'.repeat(64);
      },
    ],
    [
      'wrong instrument',
      (v: MutableWire) => {
        v.instrument_id = 'TEST:OTHER';
      },
    ],
    [
      'wrong config',
      (v: MutableWire) => {
        v.config_hash = 'f'.repeat(64);
      },
    ],
    [
      'wrong code',
      (v: MutableWire) => {
        v.code_hash = 'f'.repeat(64);
      },
    ],
    [
      'fixture disguised real',
      (v: MutableWire) => {
        v.data_mode = 'real';
      },
    ],
    [
      'fake ready',
      (v: MutableWire) => {
        v.status = 'ready';
      },
    ],
    [
      'wrong top reason',
      (v: MutableWire) => {
        v.reason_code = 'ISSUANCE_TRANSACTION_NOT_RUN';
      },
    ],
    [
      'unknown reason',
      (v: MutableWire) => {
        v.checks[6].reason_code = 'APPROVED';
      },
    ],
    [
      'wrong category reason',
      (v: MutableWire) => {
        v.checks[0].status = 'blocked';
        v.checks[0].reason_code = 'STRATEGY_NOT_RUNNING';
      },
    ],
    [
      'null blocked reason',
      (v: MutableWire) => {
        v.checks[6].reason_code = null;
      },
    ],
    [
      'reason on verified',
      (v: MutableWire) => {
        v.checks[0].reason_code = 'PREDICTION_TARGET_REQUIRED';
      },
    ],
    [
      'reordered checks',
      (v: MutableWire) => {
        v.checks.reverse();
      },
    ],
    [
      'missing check',
      (v: MutableWire) => {
        v.checks.pop();
      },
    ],
    [
      'extra check fields',
      (v: MutableWire) => {
        v.checks[0].approved = true;
      },
    ],
    [
      'extra market field',
      (v: MutableWire) => {
        v.market.close = '123';
      },
    ],
    [
      'zero samples',
      (v: MutableWire) => {
        v.market.sample_count = 0;
      },
    ],
    [
      'fractional samples',
      (v: MutableWire) => {
        v.market.sample_count = 1.5;
      },
    ],
    [
      'reverse market coverage',
      (v: MutableWire) => {
        v.market.coverage_end = '2026-01-01';
      },
    ],
    [
      'impossible calendar date',
      (v: MutableWire) => {
        v.calendar.coverage_start = '2026-02-30';
      },
    ],
    [
      'bad evidence hash',
      (v: MutableWire) => {
        v.calendar.evidence_hash = 'short';
      },
    ],
    [
      'wrong selected snapshot',
      (v: MutableWire) => {
        v.snapshot_id = 'other-snapshot';
      },
    ],
    [
      'wrong selected source',
      (v: MutableWire) => {
        v.source_observation_id = 'f'.repeat(64);
      },
    ],
    [
      'wrong selected calendar',
      (v: MutableWire) => {
        v.calendar_snapshot_id = 'f'.repeat(64);
      },
    ],
    [
      'wrong original metadata',
      (v: MutableWire) => {
        v.observation.recorded_at = '2026-09-16T10:32:00Z';
      },
    ],
    [
      'wrong original revision',
      (v: MutableWire) => {
        v.observation_instance_revision = 999;
      },
    ],
    [
      'zero current revision',
      (v: MutableWire) => {
        v.instance_revision = 0;
      },
    ],
    [
      'bad context hash',
      (v: MutableWire) => {
        v.input_context_hash = 'Z'.repeat(64);
      },
    ],
    [
      'same expiry',
      (v: MutableWire) => {
        v.expires_at = v.checked_at;
      },
    ],
    [
      'too long TTL',
      (v: MutableWire) => {
        v.expires_at = '2026-09-16T11:01:00.000001+00:00';
      },
    ],
    [
      'local timestamp',
      (v: MutableWire) => {
        v.checked_at = '2026-09-16T19:00:00+08:00';
      },
    ],
    [
      'future receipt',
      (v: MutableWire) => {
        v.market.received_at = '2026-09-16T11:00:01Z';
      },
    ],
    [
      'future calendar seal',
      (v: MutableWire) => {
        v.calendar.as_of = '2026-09-16T11:00:00.000001+00:00';
      },
    ],
    [
      'wrong configured horizon',
      (v: MutableWire) => {
        v.target.horizon_sessions = 6;
      },
    ],
    [
      'partial target dates',
      (v: MutableWire) => {
        v.target.end_date = null;
      },
    ],
    [
      'reverse target dates',
      (v: MutableWire) => {
        v.target.end_date = '2026-09-15';
      },
    ],
    [
      'fixture approval',
      (v: MutableWire) => {
        v.checks[5] = { category: 'prediction_use', status: 'verified', reason_code: null };
      },
    ],
  ])('rejects %s', (_name, mutate) => {
    const { preview, release, observation } = predictionInputFixture();
    mutate(preview as unknown as MutableWire);
    expect(() => parsePredictionInputPreview(preview, release, observation)).toThrow(
      StrategyApiError,
    );
  });
  it('sends only an explicit GET with the fresh runtime-selected id and no cache', async () => {
    const { preview, release, observation } = predictionInputFixture();
    const fetcher = vi.fn().mockResolvedValue(jsonResponse(preview));
    vi.stubGlobal('fetch', fetcher);
    await expect(getPredictionInputPreview(release, observation)).resolves.toEqual(preview);
    const [input, init] = fetcher.mock.calls[0];
    const url = new URL(input, 'http://localhost');
    expect(url.pathname).toBe(`/api/v1/predictions/releases/${release.id}/input-preview`);
    expect([...url.searchParams]).toEqual([['strategy_observation_id', observation.id]]);
    expect(init).toMatchObject({ method: 'GET', cache: 'no-store' });
    expect(init.body).toBeUndefined();
  });
  it('does not send a malformed observation id', async () => {
    const { release, observation } = predictionInputFixture();
    observation.id = 'latest';
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getPredictionInputPreview(release, observation)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it.each([403, 404, 409, 503])('retains only static failure code for HTTP %s', async (status) => {
    const { release, observation } = predictionInputFixture();
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          jsonResponse({ detail: { code: 'INPUT_SELECTION_CHANGED', message: 'PRIVATE' } }, status),
        ),
    );
    await expect(getPredictionInputPreview(release, observation)).rejects.toMatchObject({
      status,
      code: 'INPUT_SELECTION_CHANGED',
    });
  });
  it('preserves cancellation and rejects a malformed successful body', async () => {
    const { release, observation } = predictionInputFixture();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('cancelled', 'AbortError')));
    await expect(getPredictionInputPreview(release, observation)).rejects.toMatchObject({
      name: 'AbortError',
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('PRIVATE')));
    await expect(getPredictionInputPreview(release, observation)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
});
