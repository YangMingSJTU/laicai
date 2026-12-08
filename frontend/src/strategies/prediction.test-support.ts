// Synthetic prediction wire contracts used only by tests.
import { jsonResponse } from '../market/api.test-support';
import type { Release } from './api';
import type {
  PredictionEvaluation,
  PredictionIssuance,
  PredictionPage,
  PredictionRow,
  PredictionScope,
} from './prediction-api';
import { defaultPredictionTarget } from './prediction-target';
import { ORIGINAL_PREDICTION_USE_REVIEW } from './prediction-use-review';
import { createStrategyTestService, draftFixture, releaseFixture } from './strategy.test-support';

/** Normal export wire projection from the backend's existing JSON/CSV formats. */
export function predictionExportResponse(
  row: PredictionRow,
  context: string,
  asOf: string,
  format: 'json' | 'csv',
) {
  const unit = 'price_return=ratio;weights=ratio';
  const sorted = (value: unknown): unknown =>
    Array.isArray(value)
      ? value.map(sorted)
      : value !== null && typeof value === 'object'
        ? Object.fromEntries(
            Object.entries(value)
              .sort(([a], [b]) => a.localeCompare(b))
              .map(([k, v]) => [k, sorted(v)]),
          )
        : value;
  const review = JSON.stringify(sorted(row.use_review)).replace(
    /[\u007f-\uffff]/g,
    (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'),
  );
  const e = row.evaluation,
    columns = [
      'prediction_id',
      'release_id',
      'instrument_id',
      'kind',
      'data_mode',
      'as_of',
      'start_date',
      'end_date',
      'direction',
      'target_weight',
      'cash_weight',
      'status',
      'evaluation_id',
      'evaluation_version',
      'realized_return',
      'matched',
      'use_review',
      'unit',
    ];
  const values = [
    row.id,
    row.release_id,
    row.instrument_id,
    row.kind,
    row.data_mode,
    asOf,
    row.start_date,
    row.end_date,
    row.direction,
    row.target_weight,
    row.cash_weight,
    row.status,
    e?.id,
    e?.version,
    e?.realized_return,
    e?.hit,
    review,
    unit,
  ];
  const cell = (v: unknown) => {
    const text = v == null ? '' : typeof v === 'boolean' ? (v ? 'True' : 'False') : String(v);
    return /[",\r\n]/.test(text) ? '"' + text.replaceAll('"', '""') + '"' : text;
  };
  const body =
    format === 'json'
      ? JSON.stringify({ report_context: context, as_of: asOf, unit, record: row })
      : '\ufeff' + columns.join(',') + '\r\n' + values.map(cell).join(',') + '\r\n';
  return new Response(body, {
    headers: {
      'Content-Type': format === 'json' ? 'application/json' : 'text/csv; charset=utf-8',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Content-Disposition': `attachment; filename="prediction-${row.id}.${format}"`,
    },
  });
}

export function predictionFixture() {
  const draft = draftFixture();
  draft.config.name = '方向判断研究';
  draft.config.instrument_ids = ['TEST:PREDICTION'];
  draft.config.prediction_target = defaultPredictionTarget();
  const release = releaseFixture(draft);
  const evaluation: PredictionEvaluation = {
    id: 'evaluation-latest',
    version: 2,
    evaluated_at: '2026-09-16T07:30:00Z',
    status: 'evaluated',
    actual_direction: 'bullish',
    realized_return: '0.01',
    hit: true,
    reason_code: null,
    revises_id: 'evaluation-old',
    revision_reason: '到期证据修订，保留原预测和旧评估。',
  };
  const rows: PredictionRow[] = Array.from({ length: 25 }, (_, index) => {
    const evaluated = index >= 4;
    const status =
      (['pending', 'awaiting_evaluation', 'missing', 'anomalous'] as const)[index] ?? 'evaluated';
    return {
      id: `prediction-${index + 1}`,
      release_id: release.id,
      instrument_id: 'TEST:PREDICTION',
      data_mode: 'fixture',
      use_review: null,
      kind: 'formal',
      decision_date: '2026-09-01',
      start_date: '2026-09-01',
      end_date: '2026-09-08',
      start_close_at: '2026-09-01T15:00:00+08:00',
      matures_at: '2026-09-08T15:00:00+08:00',
      generated_at: '2026-09-01T15:30:00+08:00',
      recorded_at: '2026-09-01T15:30:01+08:00',
      data_as_of: '2026-09-01T15:00:00+08:00',
      information_available_at: '2026-09-01T15:20:00+08:00',
      valid_until: '2026-09-08T15:00:00+08:00',
      action_not_before: '2026-09-01T15:30:00+08:00',
      action_condition: 'next_legal_open_after_generation',
      direction: 'bullish',
      target_weight: '0.9',
      cash_weight: '0.1',
      input_hash: 'c'.repeat(64),
      snapshot_id: 'snapshot-fixture',
      calendar_id: 'calendar-fixture',
      strategy_code_hash: release.code_hash,
      evaluation_code_hash: 'd'.repeat(64),
      schema_code_hash: 'e'.repeat(64),
      config_hash: release.config_hash,
      source_refs: [
        {
          source_id: 'synthetic-prediction-source',
          evidence_hash: 'f'.repeat(64),
          reviewed_at: '2026-08-31T08:00:00Z',
          covered_start: '2026-09-01',
          covered_end: '2026-09-30',
          evidence_refs: ['SYNTHETIC_TEST', 'docs/acceptance-predictions.md'],
          role: 'input',
        },
      ],
      export_permission: { allowed: true, reason_code: null },
      target: defaultPredictionTarget(),
      explanation: `研究记录 ${index + 1}：仅合成方向判断，不是真实投资信号。`,
      limitations: ['SYNTHETIC_TEST', 'OVERLAPPING_HORIZONS'],
      status,
      evaluation: evaluated
        ? {
            ...evaluation,
            id: `evaluation-${index}`,
            actual_direction: index % 2 ? 'bearish' : 'bullish',
            realized_return: index % 2 ? '-0.01' : '0.01',
            hit: index % 2 === 0,
          }
        : status === 'missing' || status === 'anomalous'
          ? {
              ...evaluation,
              id: `evaluation-${index}`,
              status,
              actual_direction: null,
              realized_return: null,
              hit: null,
              reason_code: status === 'missing' ? 'END_PRICE_MISSING' : 'PRICE_EVIDENCE_INVALID',
            }
          : null,
    };
  });
  const summary: PredictionPage['summary'] = {
    total: 25,
    matured: 24,
    valid: 21,
    unassessable: 3,
    pending: 1,
    awaiting_evaluation: 1,
    missing: 1,
    anomalous: 1,
    hits: 11,
    hit_rate: '0.5238095238095238095238095238',
    small_sample: true,
    decision_date_groups: 1,
    overlapping_horizons: true,
  };
  return { draft, release, rows, summary, evaluation, asOf: '2026-09-16T08:00:00Z' };
}

// A separate current reviewed wire fixture; this is not live issuance evidence.
// The original September synthetic fixture above remains unchanged.
export function realPredictionFixture() {
  const fixture = predictionFixture();
  fixture.draft.config.instrument_ids = ['XSHG:510300'];
  fixture.release.config.instrument_ids = ['XSHG:510300'];
  fixture.asOf = '2026-11-02T10:00:00+00:00';
  fixture.evaluation.evaluated_at = '2026-11-02T09:30:00+00:00';
  const review = ORIGINAL_PREDICTION_USE_REVIEW.payload;
  fixture.rows = fixture.rows.map((row) => ({
    ...row,
    id: `current-reviewed-${row.id}`,
    instrument_id: review.instrument_id,
    data_mode: 'real',
    use_review: structuredClone(ORIGINAL_PREDICTION_USE_REVIEW),
    decision_date: '2026-10-26',
    start_date: '2026-10-26',
    end_date: '2026-11-02',
    start_close_at: '2026-10-26T07:00:00+00:00',
    matures_at: '2026-11-02T07:00:00+00:00',
    generated_at: '2026-10-26T09:30:00.123456+00:00',
    recorded_at: '2026-10-26T09:30:01.123456+00:00',
    data_as_of: '2026-10-26T07:00:00+00:00',
    information_available_at: '2026-10-26T09:20:00+00:00',
    valid_until: '2026-11-02T07:00:00+00:00',
    action_not_before: '2026-10-26T09:30:00.123456+00:00',
    source_refs: [
      {
        source_id: review.source_id,
        evidence_hash: review.source_evidence_hash,
        reviewed_at: '2026-10-11T06:20:42+00:00',
        covered_start: '2026-01-05',
        covered_end: '2026-12-31',
        evidence_refs: ['docs/baostock-source-review.md'],
        role: 'input',
      },
    ],
    explanation: '当前已复核用途的独立界面夹具；不代表真实发行或到期结果。',
    limitations: ['OVERLAPPING_HORIZONS'],
    export_permission: { allowed: false, reason_code: 'DERIVED_EXPORT_NOT_ALLOWED' },
    ...(row.evaluation
      ? { evaluation: { ...row.evaluation, evaluated_at: '2026-11-02T09:30:00+00:00' } }
      : {}),
  }));
  return fixture;
}
/** Export-only wire identities. Keep historical short-ID reading fixtures unchanged. */
export function predictionExportFixture(fixture = predictionFixture()) {
  const value = structuredClone(fixture);
  const identity = (number: number) => number.toString(16).padStart(64, '0');
  value.rows = value.rows.map((row, index) => ({
    ...row,
    id: identity(index + 1),
    evaluation:
      row.evaluation === null
        ? null
        : {
            ...row.evaluation,
            id: identity(1000 + index),
            revises_id: row.evaluation.revises_id === null ? null : identity(2000 + index),
          },
  }));
  value.evaluation.id = identity(3000);
  value.evaluation.revises_id = value.evaluation.revises_id === null ? null : identity(4000);
  return value;
}
export function createPredictionTestService(fixture = predictionFixture()) {
  const strategies = createStrategyTestService([fixture.draft], [fixture.release]);
  const state = {
    releases: [fixture.release],
    rows: fixture.rows,
    summary: fixture.summary,
    generation: 1,
    failFirst: false,
    failMore: false,
    exportAllowed: true,
    asOf: fixture.asOf,
    issuance: {
      status: 'not_checked',
      reason_code: 'FORMAL_READINESS_NOT_CHECKED',
      checked_at: fixture.rows[0]?.data_mode === 'real' ? fixture.asOf : '2026-09-16T09:00:00Z',
    } as PredictionIssuance,
  };
  const contexts = new Map<string, { rows: PredictionRow[]; summary: PredictionPage['summary'] }>();
  const calls: {
    path: string;
    context: string | null;
    cursor: string | null;
    scope: string | null;
    releaseId?: string;
    signal?: AbortSignal | null;
  }[] = [];
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = new URL(String(input), 'http://localhost');
    if (!url.pathname.startsWith('/api/v1/predictions')) return strategies.fetch(input, init);
    const context = url.searchParams.get('context'),
      cursor = url.searchParams.get('cursor'),
      scope = (url.searchParams.get('scope') ?? 'formal') as PredictionScope;
    const path = url.pathname;
    calls.push({
      path,
      context,
      cursor,
      scope: url.searchParams.get('scope'),
      signal: init?.signal,
    });
    if (path.includes('/releases/')) {
      const releaseId = path.split('/')[5];
      calls.at(-1)!.releaseId = releaseId;
      const release = state.releases.find((item) => item.id === releaseId) as Release;
      if (!release) return jsonResponse({ detail: { code: 'NOT_FOUND' } }, 404);
      if ((!context && state.failFirst) || (cursor && state.failMore))
        return jsonResponse({ detail: { code: 'STORAGE_UNAVAILABLE' } }, 503);
      const token = context ?? `opaque:${releaseId}:${scope}:${state.generation}`;
      if (!contexts.has(token))
        contexts.set(token, {
          rows: structuredClone(scope === 'formal' ? state.rows : state.rows.slice(4, 5)).map(
            (row) => ({
              ...row,
              id: scope === 'backfill' ? `backfill-${row.id}` : row.id,
              release_id: release.id,
              kind: scope,
            }),
          ),
          summary: structuredClone(
            scope === 'formal' || !state.rows.length
              ? state.summary
              : {
                  ...state.summary,
                  total: 1,
                  matured: 1,
                  valid: 1,
                  unassessable: 0,
                  pending: 0,
                  awaiting_evaluation: 0,
                  missing: 0,
                  anomalous: 0,
                  hits: 1,
                  hit_rate: '1',
                  overlapping_horizons: false,
                },
          ),
        });
      const frozen = contexts.get(token)!;
      return jsonResponse({
        release_id: release.id,
        instrument_id: release.config.instrument_ids[0],
        data_mode: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
        scope,
        target: release.config.prediction_target,
        context: token,
        as_of: state.asOf,
        issuance: structuredClone(state.issuance),
        reason_code: frozen.rows.length ? null : 'NO_PREDICTIONS',
        summary: frozen.summary,
        items: cursor
          ? [frozen.rows[0], ...frozen.rows.slice(20)].filter(Boolean)
          : frozen.rows.slice(0, 20),
        next_cursor: !cursor && frozen.rows.length > 20 ? 'opaque-next' : null,
      });
    }
    if (path.endsWith('/evaluations'))
      return jsonResponse({
        prediction_id: path.split('/')[4],
        context,
        items: cursor
          ? [
              {
                ...fixture.evaluation,
                id: 'evaluation-old',
                version: 1,
                realized_return: '-0.01',
                actual_direction: 'bearish',
                hit: false,
                revises_id: null,
                revision_reason: null,
              },
            ]
          : [fixture.evaluation],
        next_cursor: cursor ? null : 'evaluation-next',
      });
    if (path.endsWith('/export')) {
      if (!state.exportAllowed)
        return jsonResponse({ detail: { code: 'DERIVED_EXPORT_NOT_ALLOWED' } }, 403);
      const selected = contexts
        .get(context ?? '')
        ?.rows.find((row) => row.id === path.split('/')[4]);
      if (!selected) return jsonResponse({ detail: { code: 'PREDICTION_NOT_IN_CONTEXT' } }, 422);
      return predictionExportResponse(
        selected,
        context!,
        state.asOf,
        url.searchParams.get('format') as 'json' | 'csv',
      );
    }
    return jsonResponse({ detail: { code: 'NOT_FOUND' } }, 404);
  };
  return { ...fixture, state, strategies, calls, fetch };
}
