import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AccessAuditHistory } from './AccessAuditHistory';
import { configureApiAccess } from './api-fetch';
import {
  accessAuditCrypto,
  accessPage,
  accessRecord,
  accessResponse,
  pendingAccessResponse,
} from './sensitive-access.test-support';
beforeEach(() => {
  configureApiAccess(false);
  vi.stubGlobal('crypto', accessAuditCrypto);
});
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const first20 = () => screen.findByText('已读取 20 条，尚有更早访问记录');
const more = () => screen.getByRole('button', { name: '再读取 20 条访问记录' });
const reread = () => screen.getByRole('button', { name: '重新读取访问记录' });
describe('explicit same-page application access records', () => {
  it('does not mount or fetch until explicit opening; compact summaries and details preserve source clocks and limits', async () => {
    const fetcher = vi.fn().mockResolvedValue(accessResponse());
    vi.stubGlobal('fetch', fetcher);
    const view = render(<AccessAuditHistory explicitOpen={false} />);
    expect(fetcher).not.toHaveBeenCalled();
    view.rerender(<AccessAuditHistory explicitOpen />);
    await first20();
    expect(screen.getByText(/不包含全部用户行为或其他系统操作/)).toBeVisible();
    const row = screen.getAllByRole('listitem')[0];
    expect(within(row).getByText('服务端已建立会话')).toBeVisible();
    expect(within(row).getByText('已认证单用户 · HTTP 请求')).toBeVisible();
    fireEvent.click(within(row).getByText('查看登记依据'));
    expect(within(row).getByText(accessPage().items[0].id)).toBeVisible();
    expect(within(row).getByText(accessPage().items[0].recorded_at)).toBeVisible();
    expect(within(row).getByText(/不证明浏览器已收到响应/)).toBeVisible();
    fireEvent(window, new Event('focus'));
    fireEvent(document, new Event('visibilitychange'));
    expect(fetcher).toHaveBeenCalledOnce();
    expect(fetcher.mock.calls[0][0]).toBe('/api/v1/system/access-audit?action=all&limit=20');
  });
  it('labels failed decisions separately from authentication success without arbitrary error text', async () => {
    const row = accessRecord(1000, {
      outcome: 'rejected',
      reason: 'ACCESS_LOGIN_REJECTED',
      actor: { kind: 'unauthenticated_request', channel: 'http' },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(accessResponse(accessPage(1, 0, 'all', [row]))),
    );
    render(<AccessAuditHistory explicitOpen />);
    await screen.findByText('已读取 1 条，已到本次筛选结果起点');
    expect(screen.getByText('访问请求未通过')).toBeVisible();
    expect(screen.queryByText('服务端已建立会话')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('查看登记依据'));
    expect(screen.getByText('登录验证未通过')).toBeVisible();
    expect(screen.queryByText(/password|Cookie|csrf_token|原请求正文/)).not.toBeInTheDocument();
  });
  it('keeps one focused44-control identity through20+2, pending and completion without repeat reads', async () => {
    const pending = pendingAccessResponse();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(accessResponse())
      .mockReturnValueOnce(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    render(<AccessAuditHistory explicitOpen />);
    await first20();
    const button = more();
    button.focus();
    fireEvent.click(button);
    expect(screen.getByRole('button', { name: '正在读取更早访问…' })).toBe(button);
    expect(button).toHaveFocus();
    await act(async () => pending.resolve(accessResponse(accessPage(22, 20))));
    await screen.findByText('已读取 22 条，已到本次筛选结果起点');
    expect(screen.getByRole('button', { name: '已读完本批访问记录' })).toBe(button);
    expect(button).toHaveFocus();
    fireEvent.click(button);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it('retains dated records after503 and retries only the original continuation on another click', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(accessResponse())
      .mockResolvedValueOnce(new Response('PRIVATE', { status: 503 }))
      .mockResolvedValueOnce(accessResponse(accessPage(22, 20)));
    vi.stubGlobal('fetch', fetcher);
    render(<AccessAuditHistory explicitOpen />);
    await first20();
    const button = more();
    button.focus();
    fireEvent.click(button);
    await screen.findByText(/本次读取未获确认；下方仅保留/);
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    expect(screen.getByRole('alert')).not.toHaveTextContent('PRIVATE');
    expect(screen.getByRole('button', { name: '重试读取更早访问' })).toBe(button);
    fireEvent.click(button);
    await screen.findByText('已读取 22 条，已到本次筛选结果起点');
    expect(fetcher.mock.calls[2][0]).toBe(fetcher.mock.calls[1][0]);
  });
  it.each([401, 403, 404, 409, 'bad-dto'] as const)(
    'withdraws the entire family on%s and moves removed-control focus without reviving facts',
    async (failure) => {
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(accessResponse())
        .mockResolvedValueOnce(
          typeof failure === 'number'
            ? new Response('PRIVATE', { status: failure })
            : accessResponse({ private: 'PRIVATE' }),
        )
        .mockResolvedValueOnce(new Response('PRIVATE', { status: 503 }));
      vi.stubGlobal('fetch', fetcher);
      render(<AccessAuditHistory explicitOpen />);
      await first20();
      const button = more();
      button.focus();
      fireEvent.click(button);
      await screen.findByRole('alert');
      expect(screen.queryAllByRole('listitem')).toHaveLength(0);
      expect(reread()).toHaveFocus();
      expect(screen.queryByText('本次读取依据')).not.toBeInTheDocument();
      fireEvent.click(reread());
      await screen.findByRole('alert');
      expect(screen.queryAllByRole('listitem')).toHaveLength(0);
      expect(screen.queryByText('PRIVATE')).not.toBeInTheDocument();
    },
  );
  it('changes only the action filter with a fresh prefix and cannot accept a cancelled old append', async () => {
    const pending = pendingAccessResponse(),
      fetcher = vi
        .fn()
        .mockResolvedValueOnce(accessResponse())
        .mockReturnValueOnce(pending.promise)
        .mockResolvedValueOnce(accessResponse(accessPage(22, 0, 'logout')));
    vi.stubGlobal('fetch', fetcher);
    render(<AccessAuditHistory explicitOpen />);
    await first20();
    fireEvent.click(more());
    const signal = fetcher.mock.calls[1][1].signal as AbortSignal;
    fireEvent.change(screen.getByLabelText('访问动作'), { target: { value: 'logout' } });
    await screen.findByText('已读取 11 条，已到本次筛选结果起点');
    expect(signal.aborted).toBe(true);
    await act(async () => pending.resolve(accessResponse(accessPage(22, 20))));
    expect(screen.getAllByRole('listitem')).toHaveLength(11);
    expect(fetcher.mock.calls[2][0]).toBe('/api/v1/system/access-audit?action=logout&limit=20');
  });
  it('cancels only its own reader and reopens with a new first page rather than old cursors', async () => {
    const a = pendingAccessResponse(),
      b = pendingAccessResponse();
    const fetcher = vi
      .fn()
      .mockReturnValueOnce(a.promise)
      .mockReturnValueOnce(b.promise)
      .mockResolvedValueOnce(accessResponse(accessPage(0)));
    vi.stubGlobal('fetch', fetcher);
    const first = render(<AccessAuditHistory explicitOpen />),
      second = render(<AccessAuditHistory explicitOpen />);
    const own = fetcher.mock.calls[0][1].signal as AbortSignal,
      other = fetcher.mock.calls[1][1].signal as AbortSignal;
    first.rerender(<AccessAuditHistory explicitOpen={false} />);
    expect(own.aborted).toBe(true);
    expect(other.aborted).toBe(false);
    await act(async () => {
      a.resolve(accessResponse());
      b.resolve(accessResponse(accessPage(0)));
    });
    second.unmount();
    first.rerender(<AccessAuditHistory explicitOpen />);
    await screen.findByText(/本次快照在所选动作下没有已登记记录/);
    expect(fetcher.mock.calls[2][0]).not.toContain('cursor');
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
  });
  it('keeps the original monotonic lease across append, withdraws on expiry and never polls or renews automatically', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(0);
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(accessResponse())
      .mockResolvedValueOnce(accessResponse(accessPage(22, 20)))
      .mockResolvedValueOnce(accessResponse(accessPage(0)));
    vi.stubGlobal('fetch', fetcher);
    render(<AccessAuditHistory explicitOpen />);
    await first20();
    clock.mockReturnValue(100000);
    fireEvent.click(more());
    await screen.findByText('已读取 22 条，已到本次筛选结果起点');
    clock.mockReturnValue(900001);
    fireEvent(window, new Event('pageshow'));
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    expect(screen.getByRole('alert')).toHaveTextContent('本次读取已过期');
    expect(fetcher).toHaveBeenCalledTimes(2);
    fireEvent.click(reread());
    await screen.findByText(/本次快照在所选动作下没有已登记记录/);
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
  it('never turns a503 first read into empty history or shows arbitrary failure text', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('PRIVATE_ACCESS_COOKIE', { status: 503 })),
    );
    render(<AccessAuditHistory explicitOpen />);
    expect(await screen.findByRole('alert')).toHaveTextContent('读取尚未确认');
    expect(screen.queryByText(/没有已登记记录/)).not.toBeInTheDocument();
    expect(screen.queryByText('PRIVATE_ACCESS_COOKIE')).not.toBeInTheDocument();
  });
});
