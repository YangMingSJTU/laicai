import { afterEach, describe, expect, it, vi } from 'vitest';
import { accountError, getAccounts, parseAccounts } from './accounts-api';
import { accountFixture, accountList } from './accounts.test-support';

afterEach(() => vi.unstubAllGlobals());

describe('fixed account-list pagination protocol', () => {
  it('preserves the opaque membership token and current balances', () => {
    const body = accountList();
    expect(parseAccounts(body, 'fixture', body.context)).toBe(body);
    expect(body.membership).toBe('fixed-current-balances');
  });
  it.each([
    ['context', null],
    ['context', ''],
    ['context', '?scope=real'],
    ['context', 'a'.repeat(2049)],
    ['context_id', null],
    ['context_id', 'bad-hash'],
    ['membership', 'fixed-balances'],
    ['next_cursor', 'cursor-without-more'],
    ['next_cursor', false],
  ])('rejects malformed %s=%j', (field, value) => {
    expect(() => parseAccounts({ ...accountList(), [field]: value }, 'fixture')).toThrow(
      'ACCOUNT_RESPONSE_INVALID',
    );
  });
  it.each([null, '', false, 'cursor?scope=real', 'a'.repeat(2049)])(
    'requires a safe nonempty next cursor when has_more: %j',
    (cursor) => {
      expect(() =>
        parseAccounts({ ...accountList(), has_more: true, next_cursor: cursor }, 'fixture'),
      ).toThrow('ACCOUNT_RESPONSE_INVALID');
    },
  );
  it('rejects duplicate members, an empty advancing page, and foreign context', () => {
    const item = accountFixture();
    expect(() => parseAccounts(accountList([item, item]), 'fixture')).toThrow();
    expect(() =>
      parseAccounts({ ...accountList([]), has_more: true, next_cursor: 'cursor' }, 'fixture'),
    ).toThrow();
    expect(() => parseAccounts(accountList(), 'fixture', 'another-context')).toThrow();
  });
  it('sends cursor and immutable context together, retaining filter and limit', async () => {
    const body = {
      ...accountList(),
      context: 'fixed-members',
      next_cursor: 'next-page',
      has_more: true,
    };
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(body)));
    vi.stubGlobal('fetch', fetch);
    await getAccounts('fixture', true, undefined, {
      context: body.context,
      cursor: 'previous-page',
    });
    const [path, options] = fetch.mock.calls[0];
    const url = new URL(path, 'http://localhost');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      scope: 'fixture',
      include_archived: 'true',
      limit: '50',
      context: body.context,
      cursor: 'previous-page',
    });
    expect(options.cache).toBe('no-store');
    expect(options.method ?? 'GET').toBe('GET');
  });
  it('restores the first page with only a context, not an invented cursor', async () => {
    const body = accountList();
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(body)));
    vi.stubGlobal('fetch', fetch);
    await getAccounts('fixture', false, undefined, { context: body.context });
    const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
    expect(url.searchParams.get('context')).toBe(body.context);
    expect(url.searchParams.has('cursor')).toBe(false);
  });
  it.each([
    ['ACCOUNT_LIST_CONTEXT_CHANGED', 409, '列表成员已变化'],
    ['INVALID_ACCOUNT_LIST_CONTEXT', 422, '上下文无效'],
    ['INVALID_ACCOUNT_LIST_CURSOR', 422, '分页位置无效'],
  ])('renders explicit safe refresh guidance for %s', async (code, status, text) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: { code, message: 'secret://private' } }), {
          status,
        }),
      ),
    );
    const error = await getAccounts('fixture', false).catch((reason: unknown) => reason);
    expect(accountError(error)).toContain(text);
    expect(accountError(error)).not.toContain('private');
  });
});
