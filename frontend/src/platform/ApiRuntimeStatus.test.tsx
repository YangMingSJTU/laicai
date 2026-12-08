import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiRuntimeStatus } from './ApiRuntimeStatus';
import { EXPECTED_API_SCHEMA } from './api-runtime';

const originalFetch = globalThis.fetch;
const fixture = (schema = EXPECTED_API_SCHEMA) => ({
  contract: 'local-runtime/v2',
  schema_revision: schema,
  source_fingerprint: 'a'.repeat(64),
  database_target_fingerprint: 'b'.repeat(64),
  access_policy_fingerprint: 'c'.repeat(64),
  api_instance_id: '12345678-1234-4234-8234-123456789abc',
  started_at: '2026-10-21T01:02:03.123456Z',
  scope: 'api_process',
});
const response = (value: unknown = fixture()) =>
  new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
function pending() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
const check = () => fireEvent.click(screen.getByRole('button', { name: '核对API版本' }));

afterEach(() => {
  cleanup();
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});

describe('settings-only explicit API structure diagnostic', () => {
  it('does no IO on mount and makes the limited authority clear', () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    render(<ApiRuntimeStatus />);
    expect(screen.getByRole('status')).toHaveTextContent('尚未核对');
    expect(
      screen.getByText(
        '源文件、配置目标和访问策略由启动脚本比较；这里只比较结构版本，不证明实际数据库身份、Worker版本、登录状态或权限。',
      ),
    ).toBeVisible();
    expect(screen.queryByText('查看API进程依据')).not.toBeInTheDocument();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it.each([
    ['0052_intraday_clock_skew', 'API结构版本一致'],
    ['0050_sensitive_access', 'API结构版本不一致'],
    ['0049_operation_audit', 'API结构版本不一致'],
    ['0045_stock_cash_evidence', 'API结构版本不一致'],
    ['0044_exchange_schedule', 'API结构版本不一致'],
    ['0043_security_audit', 'API结构版本不一致'],
    ['0039_decision_source_events', 'API结构版本不一致'],
    ['0033_stock_profiles', 'API结构版本不一致'],
  ])(
    'only compares declared schema %s and retains full original evidence',
    async (schema, label) => {
      const fetcher = vi.fn().mockResolvedValue(response(fixture(schema)));
      vi.stubGlobal('fetch', fetcher);
      render(<ApiRuntimeStatus />);
      check();
      expect(await screen.findByText(label, { exact: true })).toBeVisible();
      const details = screen.getByText('查看API进程依据').closest('details')!;
      fireEvent.click(within(details).getByText('查看API进程依据'));
      for (const value of [
        'a'.repeat(64),
        'b'.repeat(64),
        'c'.repeat(64),
        fixture().api_instance_id,
        fixture().started_at,
      ])
        expect(within(details).getByText(value, { exact: true })).toBeVisible();
      expect(screen.getByText(/不代表整体服务健康/)).toBeVisible();
      expect(within(details).getByText('启动访问策略指纹', { exact: true })).toBeVisible();
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );

  it('compares only the schema when the returned opaque access-policy fingerprint changes', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(response())
      .mockResolvedValueOnce(response({ ...fixture(), access_policy_fingerprint: 'd'.repeat(64) }));
    vi.stubGlobal('fetch', fetcher);
    render(<ApiRuntimeStatus />);
    check();
    await screen.findByText('API结构版本一致');
    check();
    await screen.findByText('API结构版本一致');
    const details = screen.getByText('查看API进程依据').closest('details')!;
    fireEvent.click(within(details).getByText('查看API进程依据'));
    expect(within(details).getByText('d'.repeat(64), { exact: true })).toBeVisible();
    expect(within(details).queryByText('c'.repeat(64), { exact: true })).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls.every(([url]) => url === '/api/v1/runtime')).toBe(true);
  });

  it('withdraws a prior match immediately while pending, disables duplicate checks, then stays unverified on failure', async () => {
    const later = pending();
    const fetcher = vi.fn().mockResolvedValueOnce(response()).mockReturnValueOnce(later.promise);
    vi.stubGlobal('fetch', fetcher);
    render(<ApiRuntimeStatus />);
    check();
    await screen.findByText('API结构版本一致');
    check();
    expect(screen.getByRole('status')).toHaveTextContent('尚未核对');
    expect(screen.queryByText('查看API进程依据')).not.toBeInTheDocument();
    expect(screen.getByText(/旧结果已撤下/)).toBeVisible();
    expect(screen.getByRole('button', { name: '核对API版本' })).toBeDisabled();
    check();
    expect(fetcher).toHaveBeenCalledTimes(2);
    await act(async () => later.resolve(new Response('old API', { status: 404 })));
    expect(screen.getByRole('status')).toHaveTextContent('尚未核对');
    expect(screen.getByRole('button', { name: '核对API版本' })).toBeEnabled();
    expect(screen.queryByText('a'.repeat(64))).not.toBeInTheDocument();
  });

  it.each(['404', 'network', 'invalid'])(
    'keeps %s unverified, static and independently retryable with GET only',
    async (failure) => {
      const fetcher = vi.fn();
      if (failure === 'network')
        fetcher.mockRejectedValueOnce(new Error('private-host:5432/password'));
      else
        fetcher.mockResolvedValueOnce(
          failure === '404'
            ? new Response('private server details', { status: 404 })
            : response({ ...fixture(), scope: 'worker_process' }),
        );
      fetcher.mockResolvedValueOnce(response());
      vi.stubGlobal('fetch', fetcher);
      render(<ApiRuntimeStatus />);
      check();
      expect(await screen.findByText(/未取得符合协议/)).toBeVisible();
      expect(screen.getByRole('status')).toHaveTextContent('尚未核对');
      expect(screen.queryByText(/private/)).not.toBeInTheDocument();
      check();
      await screen.findByText('API结构版本一致');
      expect(
        fetcher.mock.calls.every(
          ([url, init]) => url === '/api/v1/runtime' && init.method === 'GET',
        ),
      ).toBe(true);
      expect(fetcher).toHaveBeenCalledTimes(2);
    },
  );

  it('aborts on settings closure, ignores a noncooperative late response, and remounts unverified', async () => {
    const later = pending();
    const fetcher = vi.fn().mockReturnValueOnce(later.promise).mockResolvedValueOnce(response());
    vi.stubGlobal('fetch', fetcher);
    const view = render(<ApiRuntimeStatus />);
    check();
    const signal = fetcher.mock.calls[0][1].signal as AbortSignal;
    expect(signal.aborted).toBe(false);
    view.unmount();
    expect(signal.aborted).toBe(true);
    render(<ApiRuntimeStatus />);
    await act(async () => later.resolve(response()));
    expect(screen.getByRole('status')).toHaveTextContent('尚未核对');
    expect(screen.queryByText('查看API进程依据')).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(1);
    check();
    await screen.findByText('API结构版本一致');
  });
});
