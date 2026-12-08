import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHash } from 'node:crypto';
import { jsonResponse } from '../market/api.test-support';
import { StrategyApiError } from './api';
import {
  exportPrediction,
  getEvaluationPage,
  getPredictionPage,
  predictionError,
  type PredictionPage,
  type PredictionRow,
} from './prediction-api';
import {
  createPredictionTestService,
  predictionExportFixture,
  realPredictionFixture,
} from './prediction.test-support';
import { ORIGINAL_PREDICTION_USE_REVIEW } from './prediction-use-review';

afterEach(() => vi.unstubAllGlobals());
async function responseWith(change: (page: PredictionPage) => void) {
  const service = createPredictionTestService();
  vi.stubGlobal('fetch', service.fetch);
  const value = await getPredictionPage(service.release, 'formal');
  change(value);
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
  return getPredictionPage(service.release, 'formal');
}
describe('prediction view identity contract', () => {
  it('pins all continuation, revision and export requests to opaque context values', async () => {
    const service = createPredictionTestService(predictionExportFixture());
    vi.stubGlobal('fetch', service.fetch);
    const page = await getPredictionPage(service.release, 'formal');
    await getPredictionPage(service.release, 'formal', {
      context: page.context,
      cursor: page.next_cursor!,
    });
    await getEvaluationPage(service.rows[4].id, page.context);
    await exportPrediction(service.release, service.rows[4], page.context, page.as_of, 'json');
    expect(service.calls.slice(1).every((item) => item.context === page.context)).toBe(true);
  });
  it('rejects response context, release, scope, data mode and numeric-return substitution', async () => {
    const service = createPredictionTestService();
    vi.stubGlobal('fetch', service.fetch);
    const page = await getPredictionPage(service.release, 'formal');
    for (const change of [
      (value: typeof page) => {
        value.context = 'another-context';
      },
      (value: typeof page) => {
        value.release_id = 'foreign-release';
      },
      (value: typeof page) => {
        value.scope = 'backfill';
      },
      (value: typeof page) => {
        value.data_mode = 'real';
      },
      (value: typeof page) => {
        value.items[0].instrument_id = 'XSHG:510300';
      },
      (value: typeof page) => {
        Object.assign(value.items[4].evaluation!, { realized_return: 0.01 });
      },
      (value: typeof page) => {
        value.summary.valid = 0;
        value.summary.hit_rate = '0';
      },
    ]) {
      const invalid = structuredClone(page);
      change(invalid);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(invalid)));
      await expect(
        getPredictionPage(service.release, 'formal', { context: page.context, cursor: 'next' }),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
  it('rejects another prediction evaluation history and exposes export denial', async () => {
    const service = createPredictionTestService(predictionExportFixture());
    vi.stubGlobal('fetch', service.fetch);
    const page = await getPredictionPage(service.release, 'formal');
    service.state.exportAllowed = false;
    await expect(
      exportPrediction(service.release, service.rows[0], page.context, page.as_of, 'csv'),
    ).rejects.toMatchObject({
      status: 403,
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          prediction_id: 'another-id',
          context: page.context,
          items: [],
          next_cursor: null,
        }),
      ),
    );
    await expect(getEvaluationPage(service.rows[0].id, page.context)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([
    '2026-10-11',
    '2026-10-11T09:00:00',
    '2026-02-30T09:00:00Z',
    '2025-02-29T09:00:00Z',
    '2026-10-11T24:00:00Z',
    '2026-10-11T09:60:00Z',
    '2026-10-11T09:00:60Z',
    '2026-10-11T09:00:00+24:00',
    '2026-10-11T09:00:00+08:60',
    '2026-10-11T09:00:00+0800',
    '2026-10-11T09:00:00.1234567Z',
    '0000-01-01T09:00:00Z',
    'October 11 2026',
  ])('rejects ambiguous or impossible timestamp %s', async (value) => {
    await expect(
      responseWith((page) => {
        page.as_of = value;
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('accepts valid offset and Python microseconds while keeping issuance time separate from statistics', async () => {
    const result = await responseWith((page) => {
      page.as_of = '2026-09-16T16:00:00.123456+08:00';
      page.issuance.checked_at = '2026-09-17T01:00:00.654321-03:30';
      page.items[0].generated_at = '2026-09-01T15:30:00.123456+08:00';
    });
    expect(result.as_of).toBe('2026-09-16T16:00:00.123456+08:00');
    expect(result.issuance.checked_at).toBe('2026-09-17T01:00:00.654321-03:30');
  });
  it.each([
    'matures_at',
    'generated_at',
    'recorded_at',
    'start_close_at',
    'data_as_of',
    'information_available_at',
    'valid_until',
    'action_not_before',
  ])('requires aware ISO for row.%s', async (field) => {
    await expect(
      responseWith((page) => {
        Object.assign(page.items[0], { [field]: '2026-09-01T15:30:00' });
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('rejects impossible trading dates and invalid evaluation timestamps', async () => {
    await expect(
      responseWith((page) => {
        page.items[0].decision_date = '2026-02-30';
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    await expect(
      responseWith((page) => {
        page.items[4].evaluation!.evaluated_at = '2026-09-16';
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each(['direction', 'status'])('rejects array coercion for row.%s', async (field) => {
    await expect(
      responseWith((page) => {
        Object.assign(page.items[0], { [field]: [page.items[0][field as 'direction' | 'status']] });
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each(['status', 'actual_direction'])(
    'rejects array coercion for evaluation.%s',
    async (field) => {
      await expect(
        responseWith((page) => {
          Object.assign(page.items[4].evaluation!, {
            [field]: [page.items[4].evaluation![field as 'status' | 'actual_direction']],
          });
        }),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );
  it.each([
    ['-0.1', '1.1'],
    ['1.0000000001', '0'],
    ['0.9', '0.1000000001'],
    ['0.9', '0.0999999999'],
    ['0.12345678901', '0.87654321099'],
    ['1e-1', '0.9'],
    ['NaN', '1'],
    ['Infinity', '0'],
    [0.9, '0.1'],
    [['0.9'], '0.1'],
  ])('rejects non-exact or out-of-contract weights %j / %j', async (target, cash) => {
    await expect(
      responseWith((page) => {
        Object.assign(page.items[0], { target_weight: target, cash_weight: cash });
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('accepts exact ten-place weights without a floating-point sum', async () => {
    const result = await responseWith((page) => {
      page.items[0].target_weight = '0.1000000001';
      page.items[0].cash_weight = '0.8999999999';
    });
    expect(result.items[0].target_weight).toBe('0.1000000001');
  });
  it.each(['neutral', 'bearish'] as const)('requires zero risk weight for %s', async (value) => {
    await expect(
      responseWith((page) => {
        page.items[0].direction = value;
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    const result = await responseWith((page) => {
      Object.assign(page.items[0], {
        direction: value,
        target_weight: '0.0000000000',
        cash_weight: '1.0000000000',
      });
    });
    expect(result.items[0].direction).toBe(value);
  });
  it.each([
    ['config_hash', 'f'.repeat(64)],
    ['strategy_code_hash', 'f'.repeat(64)],
    ['schema_code_hash', 'bad-hash'],
    ['schema_code_hash', 'E'.repeat(64)],
    ['evaluation_code_hash', ['d'.repeat(64)]],
  ])('binds frozen hash field %s without coercion', async (field, value) => {
    await expect(
      responseWith((page) => {
        Object.assign(page.items[0], { [field as string]: value });
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each([
    { status: 'ready', reason_code: 'OK', checked_at: '2026-09-16T09:00:00Z' },
    { status: ['blocked'], reason_code: 'RESEARCH_DISABLED', checked_at: '2026-09-16T09:00:00Z' },
    { status: 'blocked', reason_code: '', checked_at: '2026-09-16T09:00:00Z' },
    { status: 'not_checked', reason_code: 'UNKNOWN', checked_at: '2026-09-16' },
    null,
  ])('requires an explicit readonly non-ready issuance contract %j', async (value) => {
    await expect(
      responseWith((page) => {
        Object.assign(page, { issuance: value });
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each([
    { evidence_hash: 'unknown' },
    { reviewed_at: '2026-09-01' },
    { covered_start: '2026-02-30' },
    { covered_start: '2026-10-01' },
    { evidence_refs: [] },
    { evidence_refs: [' '] },
    { evidence_refs: [' docs/review.md'] },
    { role: ['input'] },
  ])('rejects malformed source review metadata %j', async (change) => {
    await expect(
      responseWith((page) => {
        Object.assign(page.items[0].source_refs[0], change);
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('keeps input/maturity roles and multiple review versions of the same evidence', async () => {
    const result = await responseWith((page) => {
      const original = page.items[0].source_refs[0];
      page.items[0].source_refs.push(
        { ...original, role: 'maturity' },
        { ...original, reviewed_at: '2026-09-02T08:00:00Z' },
      );
    });
    expect(result.items[0].source_refs).toHaveLength(3);
  });
  it('accepts explicitly unknown sources only with export denied', async () => {
    const result = await responseWith((page) => {
      Object.assign(page.items[0], {
        source_refs: [],
        export_permission: { allowed: false, reason_code: 'DERIVED_EXPORT_NOT_ALLOWED' },
      });
    });
    expect(result.items[0].source_refs).toEqual([]);
    await expect(
      responseWith((page) => {
        page.items[0].source_refs = [];
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each([
    undefined,
    null,
    { allowed: 'true', reason_code: null },
    { allowed: true, reason_code: 'DERIVED_EXPORT_NOT_ALLOWED' },
    { allowed: false, reason_code: null },
  ])('requires explicit coherent export permission %j', async (permission) => {
    await expect(
      responseWith((page) => {
        Object.assign(page.items[0], { export_permission: permission });
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('distinguishes export denial from research, prediction and source permissions', () => {
    expect(predictionError(new StrategyApiError(403, 'DERIVED_EXPORT_NOT_ALLOWED'))).toContain(
      '衍生记录导出',
    );
    expect(predictionError(new StrategyApiError(403, 'RESEARCH_DISABLED'))).toContain('仅开放行情');
    expect(predictionError(new StrategyApiError(403, 'REAL_PREDICTION_NOT_APPROVED'))).toContain(
      '独立正式预测许可',
    );
    expect(predictionError(new StrategyApiError(403, 'SOURCE_NOT_VERIFIED'))).toContain(
      '来源或日历',
    );
    expect(predictionError(new StrategyApiError(403, 'UNKNOWN_PERMISSION'))).not.toContain(
      '衍生记录导出',
    );
  });
});

async function reviewedResponseWith(
  change: (row: PredictionRow) => void,
  scope: 'formal' | 'backfill' = 'formal',
) {
  const service = createPredictionTestService(realPredictionFixture());
  vi.stubGlobal('fetch', service.fetch);
  const value = await getPredictionPage(service.release, scope);
  change(value.items[0]);
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
  return getPredictionPage(service.release, scope);
}

describe('mandatory original prediction use review', () => {
  it('pins the complete independent original payload to its original SHA-256', () => {
    const canonical = (value: unknown): string => {
      if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
      if (typeof value === 'object' && value !== null) {
        const row = value as Record<string, unknown>;
        return `{${Object.keys(row)
          .sort()
          .map((key) => `${JSON.stringify(key)}:${canonical(row[key])}`)
          .join(',')}}`;
      }
      return JSON.stringify(value);
    };
    expect(Object.keys(ORIGINAL_PREDICTION_USE_REVIEW.payload)).toHaveLength(12);
    expect(Object.keys(ORIGINAL_PREDICTION_USE_REVIEW.payload.scope)).toHaveLength(8);
    expect(
      createHash('sha256')
        .update(canonical(ORIGINAL_PREDICTION_USE_REVIEW.payload), 'utf8')
        .digest('hex'),
    ).toBe('a578f1a17285842c2ef292c90b7c84da4386c3d682cd0e0cc87f9facf620cf9c');
  });

  it.each(['formal', 'backfill'] as const)(
    'retains the complete frozen %s review and original receipt strings',
    async (scope) => {
      const page = await reviewedResponseWith(() => {}, scope);
      expect(page.items[0].use_review).toEqual(ORIGINAL_PREDICTION_USE_REVIEW);
      expect(page.items[0].use_review!.payload.documents[0].received_at).toBe(
        '2026-10-25T05:59:17.012280+00:00',
      );
      expect(page.items[0].export_permission).toEqual({
        allowed: false,
        reason_code: 'DERIVED_EXPORT_NOT_ALLOWED',
      });
    },
  );

  it('requires explicit null on TEST fixtures and never inserts a review for old rows', async () => {
    const fixture = await responseWith(() => {});
    expect(fixture.items.every((row) => row.use_review === null)).toBe(true);
    await expect(
      responseWith((page) => {
        delete (page.items[0] as Partial<PredictionRow>).use_review;
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    await expect(
      responseWith((page) => {
        page.items[0].use_review = structuredClone(ORIGINAL_PREDICTION_USE_REVIEW);
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    await expect(
      reviewedResponseWith((row) => {
        delete (row as Partial<PredictionRow>).use_review;
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    await expect(reviewedResponseWith((row) => (row.use_review = null))).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it.each([
    [
      'review hash',
      (row: PredictionRow): unknown => (row.use_review!.review_hash = 'b'.repeat(64)),
    ],
    [
      'review hash type',
      (row: PredictionRow): unknown => Object.assign(row.use_review!, { review_hash: 1 }),
    ],
    [
      'contract',
      (row: PredictionRow): unknown => Object.assign(row.use_review!.payload, { contract: 'v0' }),
    ],
    [
      'subject',
      (row: PredictionRow): unknown => (row.use_review!.payload.instrument_id = 'XSHE:510300'),
    ],
    ['year', (row: PredictionRow): unknown => (row.use_review!.payload.calendar_year = 2025)],
    [
      'year type',
      (row: PredictionRow): unknown =>
        Object.assign(row.use_review!.payload, { calendar_year: '2026' }),
    ],
    [
      'source id',
      (row: PredictionRow): unknown => (row.use_review!.payload.source_id = 'other-source'),
    ],
    [
      'source hash',
      (row: PredictionRow): unknown =>
        (row.use_review!.payload.source_evidence_hash = 'b'.repeat(64)),
    ],
    [
      'purpose',
      (row: PredictionRow): unknown =>
        Object.assign(row.use_review!.payload, { purpose: 'simulation' }),
    ],
    ['basis', (row: PredictionRow): unknown => (row.use_review!.payload.basis += ' modified')],
    [
      'ambiguity',
      (row: PredictionRow): unknown => (row.use_review!.payload.remaining_ambiguity = 'resolved'),
    ],
    [
      'authorization letter',
      (row: PredictionRow): unknown =>
        (row.use_review!.payload.official_authorization_letter = true),
    ],
    [
      'normalized review clock',
      (row: PredictionRow): unknown =>
        (row.use_review!.payload.reviewed_at = '2026-10-25T06:01:02.601608Z'),
    ],
    [
      'receipt name',
      (row: PredictionRow): unknown => (row.use_review!.payload.documents[0].name = 'another.md'),
    ],
    [
      'receipt method',
      (row: PredictionRow): unknown => (row.use_review!.payload.documents[0].method = 'GET'),
    ],
    [
      'receipt URL',
      (row: PredictionRow): unknown => (row.use_review!.payload.documents[0].url += '&changed=1'),
    ],
    [
      'receipt length',
      (row: PredictionRow): unknown => (row.use_review!.payload.documents[0].byte_length += 1),
    ],
    [
      'receipt length type',
      (row: PredictionRow): unknown =>
        Object.assign(row.use_review!.payload.documents[0], { byte_length: '10167' }),
    ],
    [
      'receipt hash',
      (row: PredictionRow): unknown =>
        (row.use_review!.payload.documents[0].sha256 = 'b'.repeat(64)),
    ],
    [
      'receipt clock one microsecond',
      (row: PredictionRow): unknown =>
        (row.use_review!.payload.documents[0].received_at = '2026-10-25T05:59:17.012281+00:00'),
    ],
    [
      'normalized receipt clock',
      (row: PredictionRow): unknown =>
        (row.use_review!.payload.documents[0].received_at = '2026-10-25T05:59:17.012280Z'),
    ],
    ['missing document', (row: PredictionRow): unknown => row.use_review!.payload.documents.pop()],
    [
      'document order',
      (row: PredictionRow): unknown => row.use_review!.payload.documents.reverse(),
    ],
    [
      'unknown binding field',
      (row: PredictionRow): unknown => Object.assign(row.use_review!, { permission: true }),
    ],
    [
      'unknown payload field',
      (row: PredictionRow): unknown => Object.assign(row.use_review!.payload, { permission: true }),
    ],
    [
      'unknown document field',
      (row: PredictionRow): unknown =>
        Object.assign(row.use_review!.payload.documents[0], { permission: true }),
    ],
    [
      'unknown scope field',
      (row: PredictionRow): unknown =>
        Object.assign(row.use_review!.payload.scope, { permission: true }),
    ],
    ['start year mismatch', (row: PredictionRow): unknown => (row.start_date = '2025-10-26')],
    ['end year mismatch', (row: PredictionRow): unknown => (row.end_date = '2027-01-02')],
    [
      'source reference id',
      (row: PredictionRow): unknown => (row.source_refs[0].source_id = 'other-source'),
    ],
    [
      'source reference hash',
      (row: PredictionRow): unknown => (row.source_refs[0].evidence_hash = 'b'.repeat(64)),
    ],
  ] as const)(
    'rejects a tampered %s without upgrading or normalizing it',
    async (_label, change) => {
      await expect(reviewedResponseWith(change)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    },
  );

  it.each(Object.keys(ORIGINAL_PREDICTION_USE_REVIEW.payload.scope))(
    'requires the original explicit scope flag %s',
    async (flag) => {
      await expect(
        reviewedResponseWith((row) => {
          const scope = row.use_review!.payload.scope as Record<string, unknown>;
          scope[flag] = !scope[flag];
        }),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
      await expect(
        reviewedResponseWith((row) => {
          const scope = row.use_review!.payload.scope as Record<string, unknown>;
          delete scope[flag];
        }),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );

  it.each(Object.keys(ORIGINAL_PREDICTION_USE_REVIEW.payload))(
    'requires every original payload field including %s',
    async (field) => {
      await expect(
        reviewedResponseWith((row) => {
          delete (row.use_review!.payload as Record<string, unknown>)[field];
        }),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );

  it('compares generation to the review with exact microseconds and preserves valid offsets', async () => {
    await expect(
      reviewedResponseWith((row) => (row.generated_at = '2026-10-25T06:01:02.601607+00:00')),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    for (const clock of [
      '2026-10-25T06:01:02.601608+00:00',
      '2026-10-25T06:01:02.601609Z',
      '2026-10-25T14:01:02.601608+08:00',
    ]) {
      const page = await reviewedResponseWith((row) => (row.generated_at = clock));
      expect(page.items[0].generated_at).toBe(clock);
      expect(page.items[0].use_review!.payload.reviewed_at).toBe(
        '2026-10-25T06:01:02.601608+00:00',
      );
    }
  });

  it('permits reviewed backfill generation after the review over an earlier historical cutoff', async () => {
    const page = await reviewedResponseWith((row) => {
      row.start_date = '2026-09-01';
      row.end_date = '2026-09-08';
      row.start_close_at = row.data_as_of = '2026-09-01T07:00:00Z';
      row.information_available_at = '2026-09-01T09:20:00Z';
      row.matures_at = row.valid_until = '2026-09-08T07:00:00Z';
    }, 'backfill');
    expect(page.items[0].generated_at).toBe('2026-10-26T09:30:00.123456+00:00');
    expect(page.items[0].data_as_of).toBe('2026-09-01T07:00:00Z');
  });
});
