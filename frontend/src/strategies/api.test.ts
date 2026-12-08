import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { defaultPredictionTarget } from './prediction-target';
import { executeCommand, getDraft, getDrafts, getRelease, getReleases, getTemplates } from './api';
import {
  createStrategyTestService,
  draftFixture,
  releaseFixture,
  TEMPLATE_FIXTURES,
} from './strategy.test-support';

afterEach(() => vi.unstubAllGlobals());
describe('strategy lifecycle wire contract', () => {
  it('binds exact decimal values while accepting server fixed-point normalization', async () => {
    const original = draftFixture();
    original.config.risk.max_position_weight = '9e-1';
    original.config.risk.min_cash_weight = '-0';
    original.config.prediction_target = { ...defaultPredictionTarget(), up_threshold: '00.0100' };
    const result = structuredClone(original);
    result.revision = 2;
    result.config.risk = { max_position_weight: '0.9', min_cash_weight: '0' };
    result.config.prediction_target!.up_threshold = '0.0100';
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(result)));
    const command = {
      kind: 'save' as const,
      id: original.id,
      revision: 1,
      config: original.config,
    };
    await expect(executeCommand(command, 'decimal-binding-test')).resolves.toMatchObject({
      kind: 'draft',
    });
    result.config.risk.max_position_weight = '0.9000000001';
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(result)));
    await expect(executeCommand(command, 'decimal-different-test')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each(['old revision', 'skipped revision', 'different input'])(
    'does not admit a save acknowledgement for %s',
    async (change) => {
      const original = draftFixture();
      const result = structuredClone(original);
      result.revision = change === 'old revision' ? 1 : change === 'skipped revision' ? 3 : 2;
      if (change === 'different input') result.config.hypothesis = '另一份输入';
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(result)));
      await expect(
        executeCommand(
          { kind: 'save', id: original.id, revision: 1, config: original.config },
          'save-binding-test',
        ),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );
  it('admits reordered save fields, canonical trimmed text and an omitted null target', async () => {
    const original = draftFixture();
    original.config.name = '  明确保存的草稿  ';
    const result = structuredClone(original);
    result.revision = 2;
    result.config = Object.fromEntries(
      Object.entries(result.config).reverse(),
    ) as typeof result.config;
    result.config.name = original.config.name.trim();
    result.config.prediction_target = null;
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(result)));
    await expect(
      executeCommand(
        { kind: 'save', id: original.id, revision: 1, config: original.config },
        'save-canonical-test',
      ),
    ).resolves.toMatchObject({ kind: 'draft', data: result });
  });
  it('reads exactly one archived release with GET, no-store and abort signal', async () => {
    const release = releaseFixture(draftFixture());
    release.archived = true;
    release.lifecycle.archived = true;
    const fetch = vi.fn().mockResolvedValue(jsonResponse(release));
    vi.stubGlobal('fetch', fetch);
    const signal = new AbortController().signal;
    expect(await getRelease(release.id, signal)).toEqual(release);
    expect(fetch).toHaveBeenCalledWith(`/api/v1/strategies/releases/${release.id}`, {
      method: 'GET',
      cache: 'no-store',
      signal,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  it.each(['bad-id', '10000000-0000-4000-8000-00000000000A', '../templates', ''])(
    'rejects noncanonical exact release query %s without fetching',
    async (id) => {
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      await expect(getRelease(id)).rejects.toMatchObject({
        code: 'INVALID_RELEASE_ID',
        status: 422,
      });
      expect(fetch).not.toHaveBeenCalled();
    },
  );
  it('does not substitute a release list, foreign release or malformed JSON for exact detail', async () => {
    const release = releaseFixture(draftFixture());
    for (const body of [
      { items: [release] },
      { ...release, id: '20000000-0000-4000-8000-000000000001' },
      {},
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(getRelease(release.id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>PRIVATE</html>')));
    await expect(getRelease(release.id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each([403, 404])('preserves non-JSON exact release denial status %s', async (status) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('<html>PRIVATE</html>', { status })),
    );
    await expect(getRelease(releaseFixture(draftFixture()).id)).rejects.toMatchObject({ status });
  });
  it('loads registered templates and carries revision plus idempotency key on writes', async () => {
    const initial = draftFixture();
    const service = createStrategyTestService([initial]);
    vi.stubGlobal('fetch', service.fetch);
    expect((await getTemplates()).items).toHaveLength(2);
    const result = await executeCommand(
      {
        kind: 'save',
        id: initial.id,
        revision: 1,
        config: { ...initial.config, name: '已保存研究' },
      },
      'test-save-key',
    );
    expect(result.kind).toBe('draft');
    expect(service.calls.at(-1)?.body).toMatchObject({
      expected_revision: 1,
      idempotency_key: 'test-save-key',
    });
    expect((await getDraft(initial.id)).revision).toBe(2);
  });
  it('rejects another draft identity and numeric risk ratios', async () => {
    const initial = draftFixture();
    for (const value of [
      { ...initial, id: 'another-id' },
      {
        ...initial,
        config: { ...initial.config, risk: { max_position_weight: 0.9, min_cash_weight: '0.1' } },
      },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(getDraft(initial.id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
  it('rejects release and runtime records from another strategy', async () => {
    const draft = draftFixture();
    const release = releaseFixture(draft);
    for (const value of [
      { ...release, draft_id: 'foreign-draft' },
      { ...release, instance: { ...release.instance, release_id: 'foreign-release' } },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [value] })));
      await expect(getReleases(draft.id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
  it.each(['desired_state', 'actual_state'] as const)(
    'requires a real string for instance %s in both release reads and command acknowledgements',
    async (field) => {
      const draft = draftFixture();
      const release = releaseFixture(draft);
      for (const value of [['running'], { value: 'running' }, null, true, 1, 'unknown']) {
        const instance = { ...release.instance, [field]: value };
        vi.stubGlobal(
          'fetch',
          vi.fn().mockResolvedValue(jsonResponse({ items: [{ ...release, instance }] })),
        );
        await expect(getReleases(draft.id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(instance)));
        await expect(
          executeCommand(
            { kind: 'instance', id: release.id, revision: 1, desired: 'running' },
            'test-instance-key',
          ),
        ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
      }
    },
  );
  it('does not coerce draft status, algorithm identity or template parameter types', async () => {
    const initial = draftFixture();
    for (const value of [
      { ...initial, status: ['draft'] },
      { ...initial, status: { value: 'draft' } },
      { ...initial, config: { ...initial.config, algorithm_id: ['dual-ma'] } },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [value] })));
      await expect(getDrafts()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
    for (const field of ['id', 'parameter_type'] as const) {
      const template = structuredClone(TEMPLATE_FIXTURES[0]);
      if (field === 'id') Object.assign(template, { id: ['dual-ma'] });
      else Object.assign(template.parameter_definitions[0], { type: ['integer'] });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [template] })));
      await expect(getTemplates()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
  it.each([
    '2026-10-11',
    '2026-10-11T07:00:00',
    '2026-10-11 07:00:00Z',
    '2026-10-11T07:00Z',
    '2026-10-11T07:00:00+08:00',
    '2026-10-11T07:00:00-00:00',
    '2026-02-30T07:00:00Z',
    '2026-10-11T24:00:00Z',
    '2026-10-11T07:00:00.1234567Z',
    'Sun, 11 Oct 2026 07:00:00 GMT',
    ['2026-10-11T07:00:00Z'],
  ])('rejects non-contract timestamp %j at every strategy lifecycle boundary', async (invalid) => {
    const initial = draftFixture();
    const validation = { passed: true, errors: [], checked_revision: 1, checked_at: invalid };
    for (const value of [
      { ...initial, created_at: invalid },
      { ...initial, updated_at: invalid },
      { ...initial, status: 'validated', validation },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(getDraft(initial.id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
    const release = releaseFixture(initial);
    for (const value of [
      { ...release, published_at: invalid },
      { ...release, instance: { ...release.instance, updated_at: invalid } },
      { ...release, lifecycle: { ...release.lifecycle, updated_at: invalid } },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [value] })));
      await expect(getReleases(initial.id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ ...release.instance, updated_at: invalid })),
    );
    await expect(
      executeCommand(
        { kind: 'instance', id: release.id, revision: 1, desired: 'running' },
        'test-time-key',
      ),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ ...release.lifecycle, updated_at: invalid })),
    );
    await expect(
      executeCommand(
        { kind: 'visibility', id: release.id, revision: 1, archived: false },
        'test-time-key',
      ),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each([
    '2026-10-11T07:00:00Z',
    '2026-10-11T07:00:00+00:00',
    '2026-10-11T07:00:00.1Z',
    '2026-10-11T07:00:00.123456+00:00',
    '2028-02-29T07:00:00Z',
  ])(
    'preserves current UTC response format %s and existing actual-state semantics',
    async (timestamp) => {
      const initial = draftFixture();
      initial.created_at = timestamp;
      initial.updated_at = timestamp;
      initial.status = 'validated';
      initial.validation = { passed: true, errors: [], checked_revision: 1, checked_at: timestamp };
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(initial)));
      expect((await getDraft(initial.id)).created_at).toBe(timestamp);
      const release = releaseFixture(initial);
      release.published_at = timestamp;
      release.lifecycle.updated_at = timestamp;
      release.instance.updated_at = timestamp;
      for (const actual of ['disabled', 'running', 'paused', 'stopped', 'blocked'] as const) {
        release.instance.actual_state = actual;
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [release] })));
        expect((await getReleases(initial.id)).items[0].instance.actual_state).toBe(actual);
      }
    },
  );
  it('exposes optimistic conflict metadata without replacing it with a network error', async () => {
    const draft = draftFixture();
    const service = createStrategyTestService([draft]);
    service.state.conflictSave = true;
    vi.stubGlobal('fetch', service.fetch);
    await expect(
      executeCommand(
        { kind: 'save', id: draft.id, revision: 1, config: draft.config },
        'test-conflict-key',
      ),
    ).rejects.toMatchObject({ code: 'REVISION_CONFLICT', status: 409, currentRevision: 2 });
  });
});
