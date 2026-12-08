import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { accountFixture } from './accounts.test-support';
import { changeAccount } from './accounts-api';
import { getResumeCommand, type ResumeCommandReceipt } from './resume-command-api';
import { useResumeOperation } from './use-resume-operation';

vi.mock('./accounts-api', async (original) => ({
  ...(await original<object>()),
  changeAccount: vi.fn(),
}));
vi.mock('./resume-command-api', async (original) => ({
  ...(await original<object>()),
  getResumeCommand: vi.fn(),
}));
const post = vi.mocked(changeAccount),
  get = vi.mocked(getResumeCommand);
const account = () => ({
  ...accountFixture('11111111-1111-4111-8111-111111111111'),
  desired_state: 'created' as const,
});
function receipt(key: string, found = true): ResumeCommandReceipt {
  const origin = account();
  return {
    contract: 'simulation-resume-command/v1',
    account_id: origin.id,
    instrument_id: origin.instrument_id,
    data_mode: 'fixture',
    expected_revision: origin.revision!,
    check_id: '1'.repeat(64),
    idempotency_key: key,
    status: found ? 'found' : 'not_found',
    result: found
      ? {
          fact_id: '2'.repeat(64),
          revision: origin.revision! + 1,
          state_hash: '3'.repeat(64),
          binding_hash: origin.binding_hash,
          processed_at: '2026-09-20T08:01:00.000000+00:00',
        }
      : null,
  };
}
function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { ...renderHook(() => useResumeOperation(), { wrapper }), client };
}
beforeEach(() => {
  post.mockReset();
  get.mockReset();
});
afterEach(() => vi.restoreAllMocks());
describe('stable original resume operation owner', () => {
  it('copies the original account and prevents a second request while submitting', async () => {
    let finish!: (value: ReturnType<typeof account>) => void;
    post.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const { result } = setup();
    const origin = account();
    act(() => {
      result.current.submit(origin, 'fixture', '1'.repeat(64));
      result.current.submit(origin, 'fixture', '1'.repeat(64));
    });
    origin.rules.lot_size = '999';
    origin.name = 'later viewer edit';
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0][0].rules.lot_size).toBe('100');
    expect(post.mock.calls[0][0].name).not.toBe(origin.name);
    expect(post.mock.calls[0]).toHaveLength(4); // no cancellation signal on the write
    expect(result.current.busy).toBe(true);
    await act(async () => finish(account()));
    expect(result.current.intent?.status).toBe('confirmed');
  });
  it('retains a failed submission and never automatically queries or retries', async () => {
    post.mockRejectedValue(new TypeError('private network diagnostics'));
    const { result } = setup();
    await act(async () => result.current.submit(account(), 'fixture', '1'.repeat(64)));
    const key = result.current.intent!.key;
    expect(result.current.intent?.status).toBe('unknown');
    expect(result.current.holds('fixture', account().id)).toBe(true);
    expect(result.current.holds('real', account().id)).toBe(false);
    expect(post).toHaveBeenCalledTimes(1);
    expect(get).not.toHaveBeenCalled();
    act(() => result.current.submit(account(), 'real', '4'.repeat(64)));
    expect(result.current.intent?.key).toBe(key);
    expect(post).toHaveBeenCalledTimes(1);
    const unload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);
  });
  it('not_found preserves unknown and explicit retry uses every original argument', async () => {
    post.mockRejectedValue(new Error());
    const { result } = setup();
    await act(async () => result.current.submit(account(), 'fixture', '1'.repeat(64)));
    const key = result.current.intent!.key;
    get.mockResolvedValue(receipt(key, false));
    await act(async () => result.current.check());
    expect(result.current.intent?.status).toBe('unknown');
    expect(result.current.busy).toBe(true);
    expect(post).toHaveBeenCalledTimes(1);
    act(() => result.current.retry());
    expect(post).toHaveBeenCalledTimes(1);
    act(() => result.current.setRetryConfirmed(true));
    await act(async () => result.current.retry());
    expect(post).toHaveBeenCalledTimes(2);
    expect(post.mock.calls[1]).toEqual(post.mock.calls[0]);
    expect(result.current.intent?.key).toBe(key);
    expect(result.current.busy).toBe(true);
  });
  it('acknowledges an original receipt without publishing it as current account facts', async () => {
    post.mockRejectedValue(new Error());
    const { result, client } = setup();
    const current = account();
    const queryKey = ['service', 'simulation-account', 'fixture', current.id];
    client.setQueryData(queryKey, { account: current, readEpoch: 3 });
    const after = vi.fn();
    await act(async () => result.current.submit(current, 'fixture', '1'.repeat(64), after));
    get.mockResolvedValue(receipt(result.current.intent!.key));
    await act(async () => result.current.check());
    expect(result.current.intent?.status).toBe('confirmed');
    expect(result.current.busy).toBe(false);
    expect(after).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledTimes(1);
    expect(client.getQueryData(queryKey)).toEqual({ account: current, readEpoch: 3 });
    expect(client.getQueryState(queryKey)?.isInvalidated).toBe(true);
    const unload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(false);
  });
  it('keeps the lease after a failed or invalid manual read', async () => {
    post.mockRejectedValue(new Error());
    get.mockRejectedValue(new Error());
    const { result } = setup();
    await act(async () => result.current.submit(account(), 'fixture', '1'.repeat(64)));
    const original = result.current.intent;
    await act(async () => result.current.check());
    expect(result.current.intent).toBe(original);
    expect(result.current.busy).toBe(true);
    expect(result.current.checking).toBe(false);
    expect(post).toHaveBeenCalledTimes(1);
  });
  it('cancels only the manual reader when unmounted, not the submitted operation', async () => {
    post.mockRejectedValue(new Error());
    let finish!: (value: ResumeCommandReceipt) => void;
    get.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const { result, unmount } = setup();
    const after = vi.fn();
    await act(async () => result.current.submit(account(), 'fixture', '1'.repeat(64), after));
    const key = result.current.intent!.key;
    act(() => void result.current.check());
    const signal = get.mock.calls[0][1];
    expect(signal.aborted).toBe(false);
    unmount();
    expect(signal.aborted).toBe(true);
    await act(async () => finish(receipt(key)));
    expect(after).not.toHaveBeenCalled();
    expect(post).toHaveBeenCalledTimes(1);
  });
});
