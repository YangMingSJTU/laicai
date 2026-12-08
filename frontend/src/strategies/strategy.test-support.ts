// Synthetic lifecycle contracts for tests only; the running application never imports this file.
import { createTestService, jsonResponse } from '../market/api.test-support';
import type { Algorithm, Draft, Release, StrategyConfig, StrategyTemplate } from './api';
import type { ObservationRuntime, StrategyObservationPage } from './observation-api';
import { observationPageFixture, runtimeFixture } from './observation.test-support';
import { normalizeOverviewOptions, OVERVIEW_DEFAULTS, type OverviewOptions } from './overview-api';

const NOW = '2026-09-16T11:00:00Z';
export function configFixture(algorithm: Algorithm = 'dual-ma'): StrategyConfig {
  return {
    name: algorithm === 'dual-ma' ? '双均线趋势' : '价格动量',
    hypothesis:
      algorithm === 'dual-ma'
        ? '短均线高于长均线时保持受限多头，其余持有现金。'
        : '过去固定交易间隔的价格变化超过阈值时保持受限多头。',
    algorithm_id: algorithm,
    instrument_ids: ['XSHG:510300'],
    parameters:
      algorithm === 'dual-ma'
        ? { fast_period: 5, slow_period: 20 }
        : { lookback: 20, threshold_ratio: '0.01' },
    minimum_history: algorithm === 'dual-ma' ? 20 : 21,
    timing: {
      frequency: '1d',
      data_source_type: 'completed_daily_bars',
      required_fields: ['close'],
      calendar_rule: 'instrument_verified_calendar',
      trigger: 'after_session_close',
      completed_data_required: true,
      delay_minutes: 30,
      deadline_minutes: 360,
      max_data_delay_sessions: 0,
    },
    risk: { max_position_weight: '0.9', min_cash_weight: '0.1' },
    output_type: 'direction_and_target_weight',
    trade_mapping: 'bullish_long_otherwise_cash_next_open',
    note: '',
  };
}
export const TEMPLATE_FIXTURES: StrategyTemplate[] = (['dual-ma', 'price-momentum'] as const).map(
  (id) => {
    const config = configFixture(id);
    return {
      id,
      name: config.name,
      description: config.hypothesis,
      default_config: config,
      code_hash: 'a'.repeat(64),
      parameter_definitions:
        id === 'dual-ma'
          ? [
              {
                name: 'fast_period',
                label: '短均线',
                type: 'integer',
                min: 1,
                max: 251,
                default: 5,
                unit: '交易日',
              },
              {
                name: 'slow_period',
                label: '长均线',
                type: 'integer',
                min: 2,
                max: 252,
                default: 20,
                unit: '交易日',
              },
            ]
          : [
              {
                name: 'lookback',
                label: '观察间隔',
                type: 'integer',
                min: 1,
                max: 252,
                default: 20,
                unit: '交易间隔',
              },
              {
                name: 'threshold_ratio',
                label: '动量阈值',
                type: 'decimal',
                min: '0',
                max: '0.5',
                default: '0.01',
                unit: '比例小数',
              },
            ],
    };
  },
);
export function draftFixture(id = '00000000-0000-4000-8000-000000000001'): Draft {
  return {
    id,
    revision: 1,
    status: 'draft',
    config: configFixture(),
    validation: null,
    created_at: NOW,
    updated_at: NOW,
    origin_release_id: null,
  };
}
export function releaseFixture(draft: Draft): Release {
  const id = '10000000-0000-4000-8000-000000000001';
  return {
    id,
    draft_id: draft.id,
    draft_revision: draft.revision,
    version: 1,
    strategy_version_id: 'test-strategy-version-1',
    config: structuredClone(draft.config),
    code_hash: 'a'.repeat(64),
    config_hash: 'b'.repeat(64),
    published_at: NOW,
    instance: {
      release_id: id,
      revision: 1,
      desired_state: 'disabled',
      actual_state: 'disabled',
      reason_code: null,
      reason: '尚未启用调度。',
      updated_at: NOW,
    },
    archived: false,
    lifecycle: { release_id: id, revision: 1, archived: false, updated_at: NOW },
  };
}

export function createStrategyTestService(initial: Draft[] = [], initialReleases: Release[] = []) {
  const fallback = createTestService();
  const state = {
    drafts: structuredClone(initial),
    releases: structuredClone(initialReleases),
    failTemplates: false,
    failDrafts: false,
    failDetail: false,
    failRuntime: false,
    failObservations: false,
    runtimes: {} as Record<string, ObservationRuntime>,
    observations: {} as Record<string, StrategyObservationPage>,
    loseSaveResponse: false,
    conflictSave: false,
    writes: 0,
  };
  const calls: { path: string; method: string; body: Record<string, unknown> }[] = [];
  const receipts = new Map<string, { fingerprint: string; value: unknown }>();
  const failed = (code: string, status = 409, extra = {}) =>
    jsonResponse({ detail: { code, ...extra } }, status);
  let sequence = 100;
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = new URL(String(input), 'http://localhost');
    const path = decodeURIComponent(url.pathname);
    const method = init?.method ?? 'GET';
    if (path.startsWith('/api/v1/backtests/') && method === 'GET')
      return jsonResponse({ items: [] });
    if (path.startsWith('/api/v1/predictions/releases/') && method === 'GET') {
      const item = state.releases.find((release) => release.id === path.split('/')[5]);
      if (!item) return failed('RELEASE_NOT_FOUND', 404);
      const scope = url.searchParams.get('scope') ?? 'formal';
      return jsonResponse({
        release_id: item.id,
        instrument_id: item.config.instrument_ids[0],
        data_mode: item.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
        scope,
        target: item.config.prediction_target ?? null,
        context: `empty:${item.id}:${scope}`,
        as_of: NOW,
        reason_code: item.config.prediction_target
          ? 'NO_PREDICTIONS'
          : 'PREDICTION_TARGET_REQUIRED',
        summary: {
          total: 0,
          matured: 0,
          valid: 0,
          unassessable: 0,
          pending: 0,
          awaiting_evaluation: 0,
          missing: 0,
          anomalous: 0,
          hits: 0,
          hit_rate: null,
          small_sample: true,
          decision_date_groups: 0,
          overlapping_horizons: false,
        },
        items: [],
        next_cursor: null,
      });
    }
    if (!path.startsWith('/api/v1/strategies')) return fallback.fetch(input, init);
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
    calls.push({ path, method, body });
    if (path === '/api/v1/strategies/overview' && method === 'GET') {
      const entries = [...url.searchParams.entries()];
      if (
        entries.some(([key]) => !['scope', ...Object.keys(OVERVIEW_DEFAULTS)].includes(key)) ||
        new Set(entries.map(([key]) => key)).size !== entries.length ||
        (url.searchParams.has('include_archived') &&
          !['true', 'false'].includes(url.searchParams.get('include_archived')!))
      )
        return failed('INVALID_QUERY', 422);
      const options: Record<string, unknown> = Object.fromEntries(entries);
      if (url.searchParams.has('include_archived'))
        options.include_archived = url.searchParams.get('include_archived') === 'true';
      let normalized;
      try {
        normalized = normalizeOverviewOptions(options as OverviewOptions);
      } catch {
        return failed('INVALID_QUERY', 422);
      }
      const checkedAt = Date.now();
      return new Response(
        JSON.stringify({
          contract: 'strategy-overview/v1',
          ...normalized,
          checked_at: new Date(checkedAt).toISOString(),
          expires_at: new Date(checkedAt + 60_000).toISOString(),
          categories: [],
          capacity: 200,
          total: 0,
          items: [],
        }),
        { headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } },
      );
    }
    if (path.endsWith('/templates'))
      return state.failTemplates
        ? failed('DATABASE_UNAVAILABLE', 503)
        : jsonResponse({ items: TEMPLATE_FIXTURES });
    if (path === '/api/v1/strategies/drafts' && method === 'GET')
      return state.failDrafts
        ? failed('DATABASE_UNAVAILABLE', 503)
        : jsonResponse({ items: state.drafts });
    if (path === '/api/v1/strategies/releases' && method === 'GET')
      return jsonResponse({
        items: state.releases.filter((item) => item.draft_id === url.searchParams.get('draft_id')),
      });
    const targetId = path.split('/')[5];
    const draft = state.drafts.find((item) => item.id === targetId);
    const release = state.releases.find((item) => item.id === targetId);
    if (method === 'GET' && release && path.endsWith('/runtime'))
      return state.failRuntime
        ? failed('DATABASE_UNAVAILABLE', 503)
        : jsonResponse(state.runtimes[release.id] ?? runtimeFixture(release));
    if (method === 'GET' && release && path.endsWith('/observations'))
      return state.failObservations
        ? failed('DATABASE_UNAVAILABLE', 503)
        : jsonResponse(state.observations[release.id] ?? observationPageFixture(release));
    if (method === 'GET')
      return state.failDetail
        ? failed('DATABASE_UNAVAILABLE', 503)
        : draft
          ? jsonResponse(draft)
          : failed('DRAFT_NOT_FOUND', 404);
    const key = String(body.idempotency_key);
    const fingerprint = JSON.stringify({ path, method, body });
    const prior = receipts.get(key);
    if (prior)
      return prior.fingerprint === fingerprint
        ? jsonResponse(prior.value)
        : failed('IDEMPOTENCY_CONFLICT');
    if (state.conflictSave && method === 'PATCH')
      return failed('REVISION_CONFLICT', 409, { current_revision: draft ? draft.revision + 1 : 2 });
    if (draft && body.expected_revision !== draft.revision)
      return failed('REVISION_CONFLICT', 409, { current_revision: draft.revision });
    let result: unknown;
    if (
      (path === '/api/v1/strategies/drafts' && method === 'POST') ||
      (release && path.endsWith('/copy'))
    ) {
      const created = draftFixture(
        `00000000-0000-4000-8000-${String(++sequence).padStart(12, '0')}`,
      );
      created.config = structuredClone(release?.config ?? (body.config as StrategyConfig));
      created.origin_release_id = release?.id ?? null;
      state.drafts.unshift(created);
      result = created;
    } else if (draft && method === 'PATCH') {
      draft.config = structuredClone(body.config as StrategyConfig);
      draft.revision++;
      draft.status = 'draft';
      draft.validation = null;
      result = draft;
    } else if (draft && path.endsWith('/validate')) {
      const required = Number(
        draft.config.parameters.slow_period ?? Number(draft.config.parameters.lookback) + 1,
      );
      const errors =
        draft.config.minimum_history < required
          ? [
              {
                field: 'minimum_history',
                code: 'HISTORY_TOO_SHORT',
                message: `当前规则至少需要 ${required} 条日线。`,
              },
            ]
          : [];
      draft.validation = {
        passed: !errors.length,
        errors,
        warnings: [
          {
            field: 'source',
            code: 'SOURCE_NOT_VERIFIED',
            message: '配置校验不代表数据核验、盈利认证或模拟交易可用；发布不会自动运行。',
          },
        ],
        checked_revision: draft.revision,
        checked_at: NOW,
      };
      draft.status = errors.length ? 'draft' : 'validated';
      result = draft;
    } else if (draft && path.endsWith('/publish')) {
      if (!draft.validation?.passed) return failed('VALIDATION_REQUIRED');
      let published = state.releases.find(
        (item) => item.draft_id === draft.id && item.draft_revision === draft.revision,
      );
      if (!published) {
        published = releaseFixture(draft);
        published.id = `10000000-0000-4000-8000-${String(++sequence).padStart(12, '0')}`;
        published.instance.release_id = published.id;
        published.lifecycle.release_id = published.id;
        published.version = state.releases.filter((item) => item.draft_id === draft.id).length + 1;
        state.releases.unshift(published);
      }
      result = published;
    } else if (path.endsWith('/visibility') && release) {
      if (body.expected_revision !== release.lifecycle.revision) return failed('REVISION_CONFLICT');
      release.archived = Boolean(body.archived);
      release.lifecycle = {
        ...release.lifecycle,
        archived: release.archived,
        revision: release.lifecycle.revision + 1,
      };
      result = release.lifecycle;
    } else if (path.includes('/instances/') && release) {
      if (body.expected_revision !== release.instance.revision)
        return failed('REVISION_CONFLICT', 409, { current_revision: release.instance.revision });
      release.instance = {
        ...release.instance,
        revision: release.instance.revision + 1,
        desired_state: body.desired_state as Release['instance']['desired_state'],
        actual_state:
          body.desired_state === 'running'
            ? 'blocked'
            : (body.desired_state as Release['instance']['desired_state']),
        reason_code: body.desired_state === 'running' ? 'SOURCE_NOT_VERIFIED' : null,
        reason:
          body.desired_state === 'running'
            ? '数据源与交易日历未核验；已保存运行意图，未启动调度。'
            : '调度意图已保存。',
      };
      result = release.instance;
    } else return failed('NOT_FOUND', 404);
    state.writes++;
    receipts.set(key, { fingerprint, value: structuredClone(result) });
    if (state.loseSaveResponse && method === 'PATCH') {
      state.loseSaveResponse = false;
      throw new TypeError('simulated response lost after commit');
    }
    return jsonResponse(result);
  };
  return { state, calls, fetch };
}
