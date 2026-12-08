import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  AccountApiError,
  accountError,
  changeAccount,
  getAccount,
  getResumeCheck,
  parseAccount,
} from './accounts-api';
import { accountFixture, registeredAccountFixture } from './accounts.test-support';

afterEach(() => vi.unstubAllGlobals());
const genericConflict = '账户状态已变化或操作窗口已结束。请刷新账户后重新确认。';
const privateMessage = 'postgres://secret@private-host C:/internal/private-file.py';
function conflict(detail: unknown, status = 409) {
  return new Response(JSON.stringify({ detail }), { status });
}

describe('account request error trust boundary', () => {
  it.each([
    ['FROZEN_BINDING_MISMATCH', '账户冻结绑定校验未通过'],
    ['LOADED_ARTIFACT_MISMATCH', '当前服务已加载的代码与本地文件不一致'],
    ['FROZEN_RELEASE_MISMATCH', '账户冻结策略发布版本校验未通过'],
    ['ACCOUNT_REGISTERED_OBSERVATION_MISMATCH', '订单冻结的注册观察来源校验未通过'],
  ])('preserves known %s without referring to a retired diagnostic', async (code, explanation) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(conflict({ code, message: privateMessage, path: privateMessage })),
    );
    const error: unknown = await getAccount('fixture-account-1', 'fixture').catch(
      (error: unknown) => error,
    );
    expect(error).toBeInstanceOf(AccountApiError);
    expect(error).toMatchObject({ code, status: 409 });
    expect(accountError(error)).toContain(explanation);
    expect(accountError(error)).not.toContain('账户运行版本');
    expect(accountError(error)).toContain('请');
    expect(accountError(error)).not.toMatch(/secret|private-host|private-file|状态已变化/);
  });
  it.each([
    'REVISION_CONFLICT',
    'ORDER_OR_STATE_REJECTED',
    'UNKNOWN_CONFLICT',
    '__proto__',
    'FROZEN_BINDING_MISMATCH ',
    'frozen_binding_mismatch',
    null,
    1,
    { code: 'FROZEN_BINDING_MISMATCH' },
  ])('retains generic conflict guidance for an untrusted code %j', async (code) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(conflict({ code, message: privateMessage })));
    const error: unknown = await getAccount('fixture-account-1', 'fixture').catch(
      (error: unknown) => error,
    );
    expect(error).toMatchObject({ code: 'ACCOUNT_REQUEST_FAILED', status: 409 });
    expect(accountError(error)).toBe(genericConflict);
  });
  it.each([null, ['FROZEN_BINDING_MISMATCH'], 'FROZEN_BINDING_MISMATCH'])(
    'ignores malformed detail %j',
    async (detail) => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(conflict(detail)));
      const error: unknown = await getAccount('fixture-account-1', 'fixture').catch(
        (error: unknown) => error,
      );
      expect(accountError(error)).toBe(genericConflict);
    },
  );
  it('does not show a non-JSON proxy response or fail while reading an error body', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(privateMessage, { status: 409 })),
    );
    const error: unknown = await getAccount('fixture-account-1', 'fixture').catch(
      (error: unknown) => error,
    );
    expect(accountError(error)).toBe(genericConflict);
    expect((error as Error).message).toBe('ACCOUNT_REQUEST_FAILED');
  });
  it.each([403, 404, 503])(
    'does not interpret a version code outside HTTP 409: %i',
    async (status) => {
      const json = vi.fn().mockResolvedValue({
        detail: { code: 'FROZEN_BINDING_MISMATCH', message: privateMessage },
      });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status, json }));
      const error: unknown = await getAccount('fixture-account-1', 'fixture').catch(
        (error: unknown) => error,
      );
      expect(error).toMatchObject({ code: 'ACCOUNT_REQUEST_FAILED', status });
      expect(accountError(error)).not.toContain('账户运行版本');
      expect(json).not.toHaveBeenCalled();
    },
  );
  it('keeps the safe mapping on resume checks and lifecycle writes without changing request semantics', async () => {
    const account = accountFixture();
    const fetch = vi
      .fn()
      .mockImplementation(async () =>
        conflict({ code: 'FROZEN_RELEASE_MISMATCH', message: privateMessage }),
      );
    vi.stubGlobal('fetch', fetch);
    const resumeError: unknown = await getResumeCheck(account, 'fixture').catch(
      (error: unknown) => error,
    );
    const writeError: unknown = await changeAccount(
      account,
      'fixture',
      { kind: 'state', state: 'paused' },
      'fixed-key',
    ).catch((error: unknown) => error);
    expect(accountError(resumeError)).toContain('请核对已发布策略与账户冻结配置');
    expect(accountError(writeError)).toContain('请核对已发布策略与账户冻结配置');
    expect(fetch.mock.calls[0][0]).toContain('/resume-check?scope=fixture');
    expect(fetch.mock.calls[1][1].method).toBe('POST');
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({
      state: 'paused',
      expected_revision: account.revision,
      idempotency_key: 'fixed-key',
      confirmed: true,
    });
  });
});

describe('frozen registered account observation source', () => {
  it('preserves exact recorded source independently of account revision or current observation', () => {
    const value = registeredAccountFixture();
    const before = structuredClone(value);
    expect(parseAccount(value, 'fixture', value.id)).toBe(value);
    expect(value).toEqual(before);
    expect(value.source_context[0].registered_observation?.instance_revision).toBe(17);
    expect(value.revision).toBe(3);
  });
  it('requires explicit null for an unregistered manual source, without inventing an id', () => {
    const value = accountFixture();
    expect(
      parseAccount(value, 'fixture', value.id).source_context[0].registered_observation,
    ).toBeNull();
    const source = value.source_context[0] as unknown as Record<string, unknown>;
    delete source.registered_observation;
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
  });
  it.each([
    ['id', ''],
    ['id', 'not-a-registered-fact-hash'],
    ['id', 'A'.repeat(64)],
    ['run_id', ' private/run'],
    ['run_id', '00000000-0000-4000-8000-0000000000AA'],
    ['attempt', 0],
    ['attempt', true],
    ['instance_revision', -1],
    ['instance_revision', Number.MAX_SAFE_INTEGER + 1],
    ['input_hash', 'A'.repeat(64)],
    ['result_hash', '4'.repeat(63)],
    ['contract_hash', null],
    ['generated_at', '2026-09-20T07:59:00Z'],
    ['generated_at', '2026-09-20T07:59:59.123458Z'],
    ['recorded_at', '2026-09-20T07:59:59.123455Z'],
    ['recorded_at', '2026-09-20T08:00:00.000001Z'],
    ['valid_until', '2026-09-20T08:00:00Z'],
    ['valid_until', '2026-09-20T16:05:00+08:00'],
    ['valid_until', '2026-02-30T08:05:00Z'],
    ['publication', { private_proof: 'NEVER_RENDER' }],
  ])('rejects invalid or unreviewed registered %s', (field, invalid) => {
    const value = registeredAccountFixture();
    Object.assign(value.source_context[0].registered_observation!, { [field]: invalid });
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
  });
  it('rejects missing market identity, duplicated source orders and leaked source proof', () => {
    for (const kind of ['missing-market', 'duplicate', 'private-proof']) {
      const value = registeredAccountFixture();
      if (kind === 'missing-market') value.source_context[0].observation_id = '';
      else if (kind === 'duplicate')
        value.source_context.push(structuredClone(value.source_context[0]));
      else
        Object.assign(value.source_context[0], { publication: { private_proof: 'NEVER_RENDER' } });
      expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
    }
  });
});

describe('optional frozen order-quantity limit', () => {
  it.each([undefined, null, '1000000', '1000000.00'])(
    'reads %s without modifying historical rules, ledger or hashes',
    (quantity) => {
      const value = accountFixture();
      if (quantity !== undefined) value.rules.max_order_quantity = quantity;
      const frozen = structuredClone(value);
      const parsed = parseAccount(value, 'fixture', value.id);
      expect(parsed).toBe(value);
      expect(parsed).toEqual(frozen);
      if (quantity === undefined) expect(parsed.rules).not.toHaveProperty('max_order_quantity');
      else expect(parsed.rules.max_order_quantity).toBe(quantity);
    },
  );
  it.each([
    '0',
    '-100',
    '100.01',
    '1000000.00000000000001',
    'NaN',
    'Infinity',
    '',
    1000000,
    [],
    { value: '1000000' },
    true,
  ])('rejects a nonpositive, nondecimal or partial-lot limit %j', (quantity) => {
    const value = accountFixture();
    Object.assign(value.rules, { max_order_quantity: quantity });
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
  });
  it('checks fractional whole lots exactly without binary rounding', () => {
    const value = accountFixture();
    value.rules.lot_size = '0.1';
    value.rules.max_order_quantity = '0.3';
    expect(parseAccount(value, 'fixture', value.id).rules.max_order_quantity).toBe('0.3');
    value.rules.max_order_quantity = '0.30000000000000000001';
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
  });
  it('requires a positive lot size when an explicit quantity limit exists', () => {
    const value = accountFixture();
    value.rules.lot_size = '0';
    value.rules.max_order_quantity = '100';
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
  });
});

describe('required frozen strategy publication', () => {
  it('reads both supported algorithms without conflating publication and account revisions', () => {
    for (const algorithm_id of ['dual-ma', 'price-momentum'] as const) {
      const value = accountFixture();
      value.strategy_release.algorithm_id = algorithm_id;
      value.strategy_release.version = 7;
      const before = structuredClone(value);
      expect(parseAccount(value, 'fixture', value.id)).toBe(value);
      expect(value).toEqual(before);
      expect(value.revision).toBe(3);
      expect(value.strategy_release.version).toBe(7);
    }
  });

  it('requires the exact nested allowlist and matching outer release identity', () => {
    const base = accountFixture();
    const invalid = [
      undefined,
      null,
      [],
      { ...base.strategy_release, id: 'foreign-release' },
      { ...base.strategy_release, extra: 'raw-provider-private-data' },
      Object.fromEntries(Object.entries(base.strategy_release).filter(([key]) => key !== 'id')),
    ];
    for (const strategy_release of invalid) {
      const value = { ...base, strategy_release };
      expect(() => parseAccount(value, 'fixture', base.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
    }
  });

  it('requires a positive safe integer version and a supported literal algorithm', () => {
    for (const version of [0, -1, 1.5, '1', true, [], Number.MAX_SAFE_INTEGER + 1]) {
      const value = accountFixture();
      Object.assign(value.strategy_release, { version });
      expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
    }
    for (const algorithm_id of ['unknown', ['dual-ma'], {}, true, null]) {
      const value = accountFixture();
      Object.assign(value.strategy_release, { algorithm_id });
      expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
    }
  });

  it('requires UTC publication no later than account creation, including microseconds', () => {
    const value = accountFixture();
    value.created_at = '2026-09-20T08:00:00.123456+00:00';
    value.strategy_release.published_at = '2026-09-20T08:00:00.123456Z';
    expect(parseAccount(value, 'fixture', value.id)).toBe(value);
    value.strategy_release.published_at = '2026-09-20T08:00:00.1234560+00:00';
    expect(parseAccount(value, 'fixture', value.id)).toBe(value);
    for (const published_at of [
      '2026-09-20T08:00:00.123457Z',
      '2026-09-21T08:00:00Z',
      '2026-02-30T08:00:00Z',
      '2026-09-19T24:00:00Z',
      '2026-09-19T16:00:00+08:00',
      '2026-09-19T08:00:00',
      null,
    ]) {
      Object.assign(value.strategy_release, { published_at });
      expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
    }
  });

  it('requires independent lowercase 64-hex configuration and code fingerprints', () => {
    for (const field of ['config_hash', 'code_hash'] as const)
      for (const invalid of ['', 'a'.repeat(63), 'A'.repeat(64), 'g'.repeat(64), 0, null, []]) {
        const value = accountFixture();
        Object.assign(value.strategy_release, { [field]: invalid });
        expect(() => parseAccount(value, 'fixture', value.id)).toThrow('ACCOUNT_RESPONSE_INVALID');
      }
  });
});
