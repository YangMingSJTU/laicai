import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { parseAccountTarget } from '../execution/account-links';
import type { Release } from './api';
import { ReleaseAccounts } from './ReleaseAccounts';
import {
  directoryRelease,
  directoryResponse,
  installReleaseDirectoryCrypto,
  releaseAccountsFixture,
} from './release-directory.test-support';

beforeEach(() => installReleaseDirectoryCrypto(vi.stubGlobal));
const clients: QueryClient[] = [];
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
const release = directoryRelease();
const items = () => screen.queryAllByRole('article', { name: /^关联账户 / });
function deferred() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
function setup(
  handler: (url: URL, signal?: AbortSignal | null) => Response | Promise<Response> = (url) =>
    directoryResponse(releaseAccountsFixture(release, 21, url.searchParams.has('cursor') ? 20 : 0)),
  initial: Release = release,
) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    if (
      !/^\/api\/v1\/strategies\/releases\/[0-9a-f-]+\/accounts$/.test(url.pathname) ||
      options?.method !== 'GET'
    )
      throw new Error('Only the exact read-only account directory is allowed');
    return handler(url, options.signal);
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (value: Release) => (
    <QueryClientProvider client={client}>
      <ReleaseAccounts release={value} />
    </QueryClientProvider>
  );
  const view = render(tree(initial));
  return { ...view, client, fetcher, tree, change: (value: Release) => view.rerender(tree(value)) };
}
async function firstPage() {
  await screen.findByText('本发布登记账户 21 个');
  await waitFor(() => expect(items()).toHaveLength(20));
}
describe('exact release account metadata reader', () => {
  it('shows 20 then 1 exact members, including archive labels, without selecting or reading finances', async () => {
    const { fetcher } = setup();
    await firstPage();
    expect(
      screen.queryByText('本次已核对目录为空；没有登记的关联账户，不代表已启用模拟。'),
    ).toBeNull();
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.getAllByText(/账户已归档/)).toHaveLength(10);
    const first = items()[0];
    const link = within(first).getByRole('link', { name: '查看账户' });
    const target = parseAccountTarget(
      new URL(link.getAttribute('href')!, 'http://localhost').search,
    );
    expect(target).toMatchObject({
      kind: 'account',
      accountId: '30000000-0000-4000-8000-000000000021',
      releaseId: release.id,
      instrumentId: release.config.instrument_ids[0],
      scope: 'fixture',
      includeArchived: true,
    });
    fireEvent.click(within(first).getByText('查看账户与发布标识'));
    expect(
      within(first).getByText('30000000-0000-4000-8000-000000000021', { exact: true }),
    ).toBeVisible();
    const append = screen.getByRole('button', { name: '再读取 20 个账户' });
    fireEvent.click(append);
    await waitFor(() => expect(items()).toHaveLength(21));
    expect(screen.getByRole('button', { name: '已读取全部 21 个账户' })).toBe(append);
    expect(fetcher).toHaveBeenCalledTimes(2);
    const paths = fetcher.mock.calls.map(([url]) => new URL(String(url), 'http://localhost'));
    expect(
      paths.every((url) => url.pathname === `/api/v1/strategies/releases/${release.id}/accounts`),
    ).toBe(true);
    expect(paths[1].searchParams.get('cursor')).toBe(releaseAccountsFixture().next_cursor);
    expect(paths[1].searchParams.get('context')).toBe(releaseAccountsFixture().context);
    expect(fetcher.mock.calls.every(([, options]) => options?.method === 'GET')).toBe(true);
  });
  it('shows unknown while pending, and only calls an admitted empty directory zero', async () => {
    const gate = deferred();
    const { fetcher } = setup(() => gate.promise);
    await screen.findByRole('heading', { name: '正在读取本发布的账户目录' });
    expect(screen.queryByText(/本发布登记账户 0 个/)).toBeNull();
    expect(items()).toHaveLength(0);
    await act(async () => gate.resolve(directoryResponse(releaseAccountsFixture(release, 0))));
    await screen.findByText('本发布登记账户 0 个');
    expect(screen.getByText(/本次已核对目录为空/)).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it.each([403, 404, 503])(
    'does not turn first-read HTTP %s into an empty directory or leak messages',
    async (status) => {
      setup(() => directoryResponse({ detail: { message: 'PRIVATE_SECRET' } }, status));
      await screen.findByRole('heading', { name: '账户目录读取未完成' });
      expect(screen.queryByText(/本发布登记账户 0 个/)).toBeNull();
      expect(screen.queryByText('PRIVATE_SECRET')).toBeNull();
      expect(items()).toHaveLength(0);
    },
  );
  it('retains only a clearly unconfirmed prefix after ordinary 503 and retries the original cursor', async () => {
    let failed = true;
    const { fetcher } = setup((url) => {
      if (url.searchParams.has('cursor') && failed) return directoryResponse({}, 503);
      return directoryResponse(
        releaseAccountsFixture(release, 21, url.searchParams.has('cursor') ? 20 : 0),
      );
    });
    await firstPage();
    const append = screen.getByRole('button', { name: '再读取 20 个账户' });
    fireEvent.click(append);
    await screen.findByRole('heading', { name: '账户目录读取未完成' });
    expect(items()).toHaveLength(20);
    expect(screen.getByText(/上次核对（本次未确认）/)).toBeVisible();
    failed = false;
    fireEvent.click(screen.getByRole('button', { name: '重试读取后续账户' }));
    await waitFor(() => expect(items()).toHaveLength(21));
    expect(fetcher.mock.calls[1][0]).toBe(fetcher.mock.calls[2][0]);
    expect(screen.getByRole('button', { name: '已读取全部 21 个账户' })).toBe(append);
  });
  it.each([403, 404, 'invalid'] as const)(
    'withdraws all old members after append refusal %s',
    async (failure) => {
      const { client } = setup((url) => {
        if (!url.searchParams.has('cursor')) return directoryResponse(releaseAccountsFixture());
        return failure === 'invalid'
          ? directoryResponse({ ...releaseAccountsFixture(release, 21, 20), extra: true })
          : directoryResponse({}, failure);
      });
      await firstPage();
      fireEvent.click(screen.getByRole('button', { name: '再读取 20 个账户' }));
      await screen.findByRole('heading', { name: '账户目录读取未完成' });
      await waitFor(() => expect(items()).toHaveLength(0));
      expect(screen.queryByText('本发布登记账户 21 个')).toBeNull();
      expect(
        client
          .getQueryCache()
          .findAll({ queryKey: ['release-directory', 'accounts'] })
          .every((query) => query.state.data === undefined),
      ).toBe(true);
    },
  );
  it('stops after context 409, then explicitly reads a fresh first page without the old cursor', async () => {
    const { fetcher } = setup((url) =>
      url.searchParams.has('cursor')
        ? directoryResponse({}, 409)
        : directoryResponse(releaseAccountsFixture()),
    );
    await firstPage();
    fireEvent.click(screen.getByRole('button', { name: '再读取 20 个账户' }));
    await screen.findByText(/原目录上下文已不能继续/);
    expect(items()).toHaveLength(0);
    expect(screen.queryByRole('button', { name: '再读取 20 个账户' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '重新读取目录' }));
    await firstPage();
    expect(
      new URL(String(fetcher.mock.calls[2][0]), 'http://localhost').searchParams.has('context'),
    ).toBe(false);
    expect(
      new URL(String(fetcher.mock.calls[2][0]), 'http://localhost').searchParams.has('cursor'),
    ).toBe(false);
  });
  it('rejects a valid individual page that repeats a previous member across the boundary', async () => {
    setup((url) => {
      const body = releaseAccountsFixture(release, 21, url.searchParams.has('cursor') ? 20 : 0);
      if (url.searchParams.has('cursor')) body.items[0] = releaseAccountsFixture().items[0];
      return directoryResponse(body);
    });
    await firstPage();
    fireEvent.click(screen.getByRole('button', { name: '再读取 20 个账户' }));
    await screen.findByText(/目录响应未通过核验/);
    expect(items()).toHaveLength(0);
  });
  it('true remount reads a new first prefix, never stored pages or cursors', async () => {
    const { client, fetcher, unmount, tree } = setup();
    await firstPage();
    fireEvent.click(screen.getByRole('button', { name: '再读取 20 个账户' }));
    await waitFor(() => expect(items()).toHaveLength(21));
    unmount();
    render(tree(release));
    await firstPage();
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(
      new URL(String(fetcher.mock.calls[2][0]), 'http://localhost').searchParams.has('cursor'),
    ).toBe(false);
    expect(
      client.getQueryCache().findAll({ queryKey: ['release-directory', 'accounts'] }),
    ).toHaveLength(2);
  });
  it('manual refresh replaces a full reader with a new 20-row prefix rather than replaying 2 pages', async () => {
    let total = 21;
    const { fetcher } = setup((url) =>
      directoryResponse(
        releaseAccountsFixture(release, total, url.searchParams.has('cursor') ? 20 : 0),
      ),
    );
    await firstPage();
    fireEvent.click(screen.getByRole('button', { name: '再读取 20 个账户' }));
    await waitFor(() => expect(items()).toHaveLength(21));
    total = 22;
    fireEvent.click(screen.getByRole('button', { name: '重新读取目录' }));
    await screen.findByText('本发布登记账户 22 个');
    expect(items()).toHaveLength(20);
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(
      new URL(String(fetcher.mock.calls[2][0]), 'http://localhost').searchParams.has('context'),
    ).toBe(false);
  });
  it.each([200, 403])(
    'cancelled old release HTTP %s cannot revive or withdraw its replacement',
    async (status) => {
      const gate = deferred();
      let oldSignal: AbortSignal | null | undefined;
      const other = directoryRelease('20000000-0000-4000-8000-000000000002', 'TEST:OTHER');
      const { change } = setup((url, signal) => {
        if (url.pathname.includes(release.id)) {
          oldSignal = signal;
          return gate.promise;
        }
        return directoryResponse(releaseAccountsFixture(other, 1));
      });
      await waitFor(() => expect(oldSignal).toBeDefined());
      change(other);
      await screen.findByText('本发布登记账户 1 个');
      expect(oldSignal?.aborted).toBe(true);
      await act(async () =>
        gate.resolve(directoryResponse(releaseAccountsFixture(release, 1), status)),
      );
      expect(items()).toHaveLength(1);
      const link = within(items()[0]).getByRole('link', { name: '查看账户' });
      expect(link.getAttribute('href')).toContain(other.id);
      expect(screen.queryByRole('heading', { name: '账户目录读取未完成' })).toBeNull();
    },
  );
  it('unmount cancels only its own read and a late 403 cannot clear another same-family observer', async () => {
    const gate = deferred();
    let call = 0;
    let firstSignal: AbortSignal | null | undefined;
    const { client, rerender } = setup((_url, signal) => {
      call++;
      if (call === 1) {
        firstSignal = signal;
        return gate.promise;
      }
      return directoryResponse(releaseAccountsFixture(release, 1));
    });
    await waitFor(() => expect(call).toBe(1));
    rerender(
      <QueryClientProvider client={client}>
        <ReleaseAccounts key="first" release={release} />
        <ReleaseAccounts key="second" release={release} />
      </QueryClientProvider>,
    );
    await screen.findByText('本发布登记账户 1 个');
    rerender(
      <QueryClientProvider client={client}>
        <ReleaseAccounts key="second" release={release} />
      </QueryClientProvider>,
    );
    expect(firstSignal?.aborted).toBe(true);
    await act(async () => gate.resolve(directoryResponse({}, 403)));
    expect(items()).toHaveLength(1);
    expect(screen.queryByRole('heading', { name: '账户目录读取未完成' })).toBeNull();
  });
});
