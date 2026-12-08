import { describe, expect, it } from 'vitest';
import { creationScenario, CAPITAL_INPUT } from '../../e2e/simulation-creation-fixtures';
import {
  bodyHash,
  verifyCreationBody,
  type CreationResponseEvidence,
} from '../../e2e/simulation-creation-evidence';
import { parseAccount } from './accounts-api';
import { parseBenchmark } from './benchmark-api';
import { parseDecisions } from './decisions-api';
import { parseCreationCheck, parseCreatedExperiment } from './creation-api';

describe('closed browser fixture boundaries', () => {
  it('provides admitted creation and unstarted account DTOs while preserving raw capital', async () => {
    const f = creationScenario('created');
    expect(parseCreationCheck(f.check, f.request, f.release)).toEqual(f.check);
    expect(parseCreatedExperiment(f.created, f.request, f.check)).toEqual(f.created);
    expect(parseAccount(f.account, 'fixture', f.account.id)).toBe(f.account);
    expect(parseBenchmark(f.benchmark, f.account, 'fixture')).toBe(f.benchmark);
    const response = await f.handle(
      new URL('http://127.0.0.1:24186/api/v1/simulations'),
      'POST',
      JSON.stringify(f.command),
    );
    expect(response?.status).toBe(201);
    expect(f.commands[0].initial_cash).toBe(CAPITAL_INPUT);
    expect((await response!.json()).initial_cash).toBe('999999999999.99');
    const decision = await f.handle(
      new URL(
        `http://127.0.0.1:24186/api/v1/simulations/accounts/${f.account.id}/decisions?scope=fixture&limit=10`,
      ),
      'GET',
      null,
    );
    expect(parseDecisions(await decision!.json(), f.account, 'fixture').items).toEqual([]);
    expect(f.account.desired_state).toBe('created');
    expect(f.account.orders).toEqual([]);
    expect(f.benchmark.pair!.plan).toBeNull();
  });
  it('keeps one unknown command and returns not_found before the exact confirmed result', async () => {
    const f = creationScenario('unknown');
    const response = await f.handle(
      new URL('http://127.0.0.1:24186/api/v1/simulations'),
      'POST',
      JSON.stringify(f.command),
    );
    expect(response?.status).toBe(503);
    const url = new URL(
      `http://127.0.0.1:24186/api/v1/simulations/creation-commands/${f.command.idempotency_key}?scope=fixture&release_id=${f.release.id}`,
    );
    expect((await (await f.handle(url, 'GET', null))!.json()).status).toBe('not_found');
    expect((await (await f.handle(url, 'GET', null))!.json()).result).toEqual(f.created);
    expect(f.commands).toEqual([f.command]);
  });
  it('retains real blocking and refuses foreign queries, body fields and all lifecycle writes', async () => {
    const f = creationScenario('real-blocked');
    expect(parseCreationCheck(f.check, f.request, f.release).creation_allowed).toBe(false);
    expect(f.check.reasons).toContainEqual({ category: 'scope', code: 'REAL_SIMULATION_DISABLED' });
    for (const [url, method, body] of [
      ['/api/v1/simulations', 'POST', f.command],
      ['/api/v1/simulations/creation-check?scope=real', 'POST', f.request],
      ['/api/v1/simulations/creation-check', 'POST', { ...f.request, approved: true }],
      [`/api/v1/simulations/accounts/${f.account.id}/resume`, 'POST', {}],
      ['/api/v1/simulations/accounts?scope=fixture&include_archived=false&limit=50', 'GET', null],
    ] as const)
      expect(
        await f.handle(
          new URL(String(url), 'http://127.0.0.1:24186'),
          method,
          JSON.stringify(body),
        ),
      ).toBeNull();
  });
});

describe('actual-body evidence admission', () => {
  const bytes = Buffer.from('{"status":"fixture"}');
  const row = (): CreationResponseEvidence => ({
    id: 1,
    phase: 'creation',
    method: 'POST',
    url: 'http://127.0.0.1:24186/api/v1/simulations',
    resource_type: 'fetch',
    request_body: '{}',
    started_at: '2026-10-25T01:00:00.000Z',
    finished_at: '2026-10-25T01:00:00.001Z',
    status: 201,
    headers: [
      { name: 'content-type', value: 'application/json' },
      { name: 'cache-control', value: 'no-store' },
      { name: 'x-content-type-options', value: 'nosniff' },
    ],
    planned_status: 201,
    planned_sha256: bodyHash(bytes),
    capture: 'actual_body',
    body_file: 'bodies/1.bin',
    body_bytes: bytes.length,
    body_sha256: bodyHash(bytes),
  });
  it('accepts separately captured response bytes including an explicit unknown 503', () => {
    expect(() => verifyCreationBody(row(), bytes, {})).not.toThrow();
    expect(() =>
      verifyCreationBody({ ...row(), status: 503, planned_status: 503 }, bytes, {}),
    ).not.toThrow();
  });
  it.each([
    'pending',
    'failed',
    'missing-body',
    'size',
    'hash',
    'planned',
    'status',
    'header',
    'foreign',
    'clock',
    'path',
  ])('rejects %s rather than using the planned DTO as a body', (kind) => {
    const r = row();
    if (kind === 'pending' || kind === 'failed') r.capture = kind;
    else if (kind === 'missing-body') r.body_file = null;
    else if (kind === 'size') r.body_bytes! += 1;
    else if (kind === 'hash') r.body_sha256 = '0'.repeat(64);
    else if (kind === 'planned') r.planned_sha256 = '0'.repeat(64);
    else if (kind === 'status') r.status = 200;
    else if (kind === 'header') r.headers = [];
    else if (kind === 'foreign') r.url = 'http://127.0.0.1:4186/api/v1/simulations';
    else if (kind === 'clock') r.finished_at = '2026-10-24T01:00:00Z';
    else r.body_file = '../other.bin';
    expect(() => verifyCreationBody(r, bytes, {})).toThrow();
    if (kind === 'foreign')
      expect(() =>
        verifyCreationBody({ ...r, url: 'http://127.0.0.1:5173/api/v1/simulations' }, bytes, {}),
      ).toThrow();
  });
  it('requires the original built asset hash independently from a planned response', () => {
    const r = {
      ...row(),
      url: 'http://127.0.0.1:24186/assets/owned.js',
      method: 'GET',
      status: 200,
      planned_status: 200,
    };
    expect(() =>
      verifyCreationBody(r, bytes, { '/assets/owned.js': bodyHash(bytes) }),
    ).not.toThrow();
    expect(() => verifyCreationBody(r, bytes, { '/assets/owned.js': 'a'.repeat(64) })).toThrow();
  });
});
