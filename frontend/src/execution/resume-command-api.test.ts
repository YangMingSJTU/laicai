import { afterEach, describe, expect, it, vi } from 'vitest';
import { accountFixture } from './accounts.test-support';
import {
  getResumeCommand,
  parseResumeCommand,
  type ResumeCommandIdentity,
} from './resume-command-api';

const identity = (): ResumeCommandIdentity => ({
  account: accountFixture('11111111-1111-4111-8111-111111111111'),
  scope: 'fixture',
  checkId: '1'.repeat(64),
  key: 'original-resume-key',
});
const response = (origin = identity()) => ({
  contract: 'simulation-resume-command/v1',
  account_id: origin.account.id,
  instrument_id: origin.account.instrument_id,
  data_mode: origin.scope,
  expected_revision: origin.account.revision,
  check_id: origin.checkId,
  idempotency_key: origin.key,
  status: 'found',
  result: {
    fact_id: '2'.repeat(64),
    revision: origin.account.revision! + 1,
    state_hash: '3'.repeat(64),
    binding_hash: origin.account.binding_hash,
    processed_at: '2026-09-20T08:01:00.000000+00:00',
  },
});
afterEach(() => vi.unstubAllGlobals());
describe('original resume receipt trust boundary', () => {
  it('admits an original thin receipt without current money or state', () => {
    const original = identity();
    const raw = response(original);
    expect(parseResumeCommand(raw, original)).toEqual(raw);
    expect(parseResumeCommand({ ...raw, status: 'not_found', result: null }, original).status).toBe(
      'not_found',
    );
  });
  it.each([
    ['account_id', '22222222-2222-4222-8222-222222222222'],
    ['instrument_id', 'TEST:OTHER'],
    ['data_mode', 'real'],
    ['expected_revision', 0],
    ['expected_revision', '3'],
    ['check_id', '4'.repeat(64)],
    ['idempotency_key', 'replacement-key'],
    ['status', 'unknown'],
    ['contract', 'simulation-resume-command/v2'],
    ['cash', '100000'],
  ])('rejects mismatched/expanded top-level %s', (key, value) => {
    expect(() => parseResumeCommand({ ...response(), [key]: value }, identity())).toThrow(
      'RESUME_COMMAND_UNCONFIRMED',
    );
  });
  it.each(Object.keys(response()))('rejects missing top-level %s', (key) => {
    const raw: Record<string, unknown> = response();
    delete raw[key];
    expect(() => parseResumeCommand(raw, identity())).toThrow();
  });
  it.each([
    ['fact_id', '11111111-1111-4111-8111-111111111111'],
    ['fact_id', 'F'.repeat(64)],
    ['revision', 3],
    ['revision', 5],
    ['revision', '4'],
    ['state_hash', null],
    ['binding_hash', '9'.repeat(64)],
    ['processed_at', '2026-02-30T08:01:00.000000+00:00'],
    ['processed_at', '0000-01-01T08:01:00.000000+00:00'],
    ['processed_at', '2026-09-20T08:01:00Z'],
    ['processed_at', '2026-09-20T08:01:00.000000+08:00'],
    ['processed_at', '2026-09-19T08:01:00.000000+00:00'],
    ['cash', '1'],
  ])('rejects original result mismatch %s', (key, value) => {
    const raw = response();
    expect(() =>
      parseResumeCommand({ ...raw, result: { ...raw.result, [key]: value } }, identity()),
    ).toThrow();
  });
  it.each(Object.keys(response().result))('rejects missing result %s', (key) => {
    const raw = response();
    const result: Record<string, unknown> = raw.result;
    delete result[key];
    expect(() => parseResumeCommand(raw, identity())).toThrow();
  });
  it('does not accept a found payload as not_found or a null found result', () => {
    expect(() => parseResumeCommand({ ...response(), status: 'not_found' }, identity())).toThrow();
    expect(() => parseResumeCommand({ ...response(), result: null }, identity())).toThrow();
  });
  it.each([null, -1, 2_147_483_647, 1.5])(
    'rejects unavailable/unrepresentable original revision %s before GET',
    async (revision) => {
      const original = identity();
      original.account.revision = revision;
      const fetcher = vi.fn();
      vi.stubGlobal('fetch', fetcher);
      await expect(getResumeCommand(original, new AbortController().signal)).rejects.toThrow();
      expect(fetcher).not.toHaveBeenCalled();
    },
  );
  it('compares original submillisecond creation time without rounding', () => {
    const original = identity();
    original.account.created_at = '2026-09-20T08:01:00.000001+00:00';
    expect(() => parseResumeCommand(response(original), original)).toThrow();
  });
  it('sends one manual no-store GET containing only the retained original identity', async () => {
    const original = identity();
    const controller = new AbortController();
    const fetcher = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(response(original)), {
        headers: {
          'Content-Type': 'application/json',
          'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff',
        },
      }),
    );
    vi.stubGlobal('fetch', fetcher);
    expect((await getResumeCommand(original, controller.signal)).status).toBe('found');
    expect(fetcher).toHaveBeenCalledTimes(1);
    const [path, options] = fetcher.mock.calls[0];
    const url = new URL(path, 'http://localhost');
    expect(url.pathname).toBe(
      `/api/v1/simulations/accounts/${original.account.id}/resume-commands/${original.key}`,
    );
    expect([...url.searchParams]).toEqual([
      ['scope', 'fixture'],
      ['expected_revision', '3'],
      ['check_id', original.checkId],
    ]);
    expect(options).toMatchObject({ cache: 'no-store', signal: controller.signal });
    expect(options.method).toBeUndefined();
    expect(options.body).toBeUndefined();
  });
  it.each(['Content-Type', 'Cache-Control', 'X-Content-Type-Options'])(
    'rejects a lost response header %s',
    async (header) => {
      const headers = new Headers({
        'Content-Type': 'application/json',
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      });
      headers.delete(header);
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(new Response(JSON.stringify(response()), { headers })),
      );
      await expect(getResumeCommand(identity(), new AbortController().signal)).rejects.toThrow();
    },
  );
});
