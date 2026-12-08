import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  checkCreation,
  createExperiment,
  getCreationCommand,
  parseCreationCheck,
  parseCreatedExperiment,
  parseCreationCommand,
  validCreationRequest,
  exactCashEqual,
  creationError,
  CreationApiError,
} from './creation-api';
import { creationFixture, creationResponse } from './creation.test-support';
afterEach(() => vi.unstubAllGlobals());
describe('normal experiment creation wire', () => {
  it('admits the explicit absent per-order quantity cap from the normal API', () => {
    const f = creationFixture();
    Object.assign(f.check.execution!.rules, { max_order_quantity: null });
    expect(parseCreationCheck(f.check, f.request, f.release)).toEqual(f.check);
    expect(f.check.execution!.rules.max_order_quantity).toBeNull();
  });
  it.each([undefined, false, 0, '0', '-100', '100.5', '1e6', ''])(
    'rejects an invalid per-order quantity cap %s',
    (max_order_quantity) => {
      const f = creationFixture();
      Object.assign(f.check.execution!.rules, { max_order_quantity });
      expect(() => parseCreationCheck(f.check, f.request, f.release)).toThrow();
    },
  );
  it.each(['real', 'fixture'] as const)(
    'admits a correctly bound %s blocked/ready response',
    (scope) => {
      const f = creationFixture(scope);
      expect(validCreationRequest(f.request)).toBe(true);
      expect(parseCreationCheck(f.check, f.request, f.release)).toEqual(f.check);
    },
  );
  it.each([
    '0',
    '-1',
    '1e5',
    '+1',
    '01',
    '1.',
    '1.0000000000001',
    '1000000000000000000.1',
    '10000000000000000000',
  ])('rejects invalid exact capital %s', (initial_cash) => {
    expect(validCreationRequest({ ...creationFixture().request, initial_cash })).toBe(false);
  });
  it.each(['1', '0.01', '1000000000000000000', '0.000000000001'])(
    'preserves a supported exact capital %s',
    (initial_cash) =>
      expect(validCreationRequest({ ...creationFixture().request, initial_cash })).toBe(true),
  );
  it.each(['', ' leading', 'trailing ', 'bad\nname', 'bad\u007fname', 'x'.repeat(81)])(
    'rejects invalid visible name %s',
    (name) => expect(validCreationRequest({ ...creationFixture().request, name })).toBe(false),
  );
  it('rejects an extra input and never silently narrows real to fixture', () => {
    const f = creationFixture();
    expect(validCreationRequest({ ...f.request, approved: true })).toBe(false);
    expect(() =>
      parseCreationCheck(
        { ...f.check, request: { ...f.request, scope: 'real' } },
        f.request,
        f.release,
      ),
    ).toThrow();
    expect(() =>
      parseCreationCheck(
        { ...f.check, instrument: { ...f.check.instrument, id: 'XSHG:510300' } },
        f.request,
        f.release,
      ),
    ).toThrow();
  });
  it.each(['config_hash', 'code_hash', 'id', 'published_at'] as const)(
    'rejects changed frozen release %s',
    (field) => {
      const f = creationFixture();
      const value = structuredClone(f.check);
      value.release[field] =
        field === 'published_at'
          ? '2026-09-01T00:00:00Z'
          : field === 'id'
            ? 'other'
            : 'd'.repeat(64);
      expect(() => parseCreationCheck(value, f.request, f.release)).toThrow();
    },
  );
  it.each([
    'ready-with-reason',
    'blocked-green',
    'missing-rule',
    'extra-rule',
    'bad-window',
    'extra-top',
  ])('rejects contradictory preview %s', (change) => {
    const f = creationFixture();
    const v = structuredClone(f.check);
    if (change === 'ready-with-reason') v.reasons = [{ category: 'source', code: 'NOT_APPROVED' }];
    else if (change === 'blocked-green') v.status = 'blocked';
    else if (change === 'missing-rule')
      delete (v.execution!.rules as Partial<Record<string, string | number>>).currency;
    else if (change === 'extra-rule') Object.assign(v.execution!.rules, { secret: 'private' });
    else if (change === 'bad-window')
      v.execution!.first_decision.opens_at = v.execution!.first_decision.closes_at;
    else Object.assign(v, { private_path: 'C:/private' });
    expect(() => parseCreationCheck(v, f.request, f.release)).toThrow();
  });
  it('accepts created only with zero revision and the original request tuple', () => {
    const f = creationFixture();
    expect(exactCashEqual('100000.00', '100000')).toBe(true);
    expect(parseCreatedExperiment(f.created, f.request, f.check)).toEqual(f.created);
    for (const change of [
      { name: 'foreign' },
      { data_mode: 'real' },
      { id: f.created.benchmark_account_id },
      { state: 'running' },
      { revision: 1 },
      { initial_cash: '100001' },
      { release_id: 'foreign' },
      { extra: true },
    ])
      expect(() =>
        parseCreatedExperiment({ ...f.created, ...change }, f.request, f.check),
      ).toThrow();
  });
  it('binds a command lookup to the key, release, scope and complete original input', () => {
    const f = creationFixture();
    const result = {
      contract: 'simulation-creation-command/v1',
      idempotency_key: f.command.idempotency_key,
      scope: f.request.scope,
      release_id: f.request.release_id,
      status: 'created',
      request: f.request,
      result: f.created,
    };
    expect(parseCreationCommand(result, f.command, f.check)).toEqual(result);
    for (const change of [
      { idempotency_key: 'foreign-key' },
      { scope: 'real' },
      { request: { ...f.request, name: 'other' } },
      { request: { ...f.request, initial_cash: '100000' } },
      { result: { ...f.created, revision: 1 } },
    ])
      expect(() => parseCreationCommand({ ...result, ...change }, f.command, f.check)).toThrow();
    const none = { ...result, status: 'not_found', request: null, result: null };
    expect(parseCreationCommand(none, f.command, f.check).status).toBe('not_found');
    expect(() =>
      parseCreationCommand({ ...none, result: f.created }, f.command, f.check),
    ).toThrow();
  });
  it('uses one readonly POST for checking and a nonabortable create POST', async () => {
    const f = creationFixture();
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(creationResponse(f.check))
      .mockResolvedValueOnce(creationResponse(f.created, 201));
    vi.stubGlobal('fetch', fetch);
    const signal = new AbortController().signal;
    await expect(checkCreation(f.request, f.release, signal)).resolves.toEqual(f.check);
    await expect(createExperiment(f.command, f.check)).resolves.toEqual(f.created);
    expect(fetch.mock.calls[0][0]).toBe('/api/v1/simulations/creation-check');
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: 'POST', cache: 'no-store', signal });
    expect(fetch.mock.calls[1][0]).toBe('/api/v1/simulations');
    expect(fetch.mock.calls[1][1]).not.toHaveProperty('signal');
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(f.command);
  });
  it.each([
    'network',
    '500',
    'bad-success',
    'missing-header',
    'bad-utf8',
    'duplicate-key',
    'oversized',
    'unexpected-202',
  ])('keeps a create %s result unknown', async (kind) => {
    const f = creationFixture();
    const fetch = vi.fn();
    if (kind === 'network') fetch.mockRejectedValue(new Error('postgres://private'));
    else if (kind === '500')
      fetch.mockResolvedValue(
        creationResponse({ detail: { code: 'INTERNAL', message: 'private' } }, 503),
      );
    else if (kind === 'bad-success')
      fetch.mockResolvedValue(creationResponse({ ...f.created, release_id: 'foreign' }, 201));
    else if (kind === 'unexpected-202') fetch.mockResolvedValue(creationResponse(f.created, 202));
    else if (kind === 'missing-header')
      fetch.mockResolvedValue(
        new Response(JSON.stringify(f.created), {
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    else if (kind === 'bad-utf8')
      fetch.mockResolvedValue(
        new Response(new Uint8Array([255]), {
          headers: {
            'Content-Type': 'application/json',
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
          },
        }),
      );
    else {
      const text =
        kind === 'oversized'
          ? ' '.repeat(65537)
          : JSON.stringify(f.created).replace('"revision":0', '"revision":0,"revision":0');
      fetch.mockResolvedValue(
        new Response(text, {
          headers: {
            'Content-Type': 'application/json',
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
          },
        }),
      );
    }
    vi.stubGlobal('fetch', fetch);
    const error = await createExperiment(f.command, f.check).catch((e) => e);
    expect(error).toBeInstanceOf(CreationApiError);
    expect(error.outcome).toBe('unknown');
    expect(creationError(error)).not.toContain('private');
  });
  it('looks up an exact original command without reading accounts or changing key', async () => {
    const f = creationFixture();
    const result = {
      contract: 'simulation-creation-command/v1',
      idempotency_key: f.command.idempotency_key,
      scope: f.request.scope,
      release_id: f.request.release_id,
      status: 'not_found',
      request: null,
      result: null,
    };
    const fetch = vi.fn().mockResolvedValue(creationResponse(result));
    vi.stubGlobal('fetch', fetch);
    await expect(getCreationCommand(f.command, f.check)).resolves.toEqual(result);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][0]).toBe(
      `/api/v1/simulations/creation-commands/${f.command.idempotency_key}?scope=fixture&release_id=${f.request.release_id}`,
    );
  });
  it.each(['extra', 'key', 'check', 'scope'])(
    'rejects an invalid original %s command before submitting or querying',
    async (kind) => {
      const f = creationFixture();
      const command = structuredClone(f.command);
      if (kind === 'extra') Object.assign(command, { permission: true });
      else if (kind === 'key') command.idempotency_key = '../foreign';
      else if (kind === 'check') command.check_id = 'd'.repeat(64);
      else command.scope = 'real';
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      await expect(createExperiment(command, f.check)).rejects.toMatchObject({
        code: 'INVALID_INPUT',
      });
      await expect(getCreationCommand(command, f.check)).rejects.toMatchObject({
        code: 'INVALID_INPUT',
      });
      expect(fetch).not.toHaveBeenCalled();
    },
  );
});
