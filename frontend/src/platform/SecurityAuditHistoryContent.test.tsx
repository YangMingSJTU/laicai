import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SecurityAuditHistoryContent } from './SecurityAuditHistoryContent';
import {
  auditId,
  auditPage,
  auditResponse,
  pendingAuditResponse,
} from './security-audit.test-support';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
const more = () => fireEvent.click(screen.getByRole('button', { name: '加载更早记录' }));
const reread = () => fireEvent.click(screen.getByRole('button', { name: '重新读取' }));

describe('private same-page security audit reader', () => {
  it('reads one fresh first20 on real mount, makes no polling reads, and keeps complete evidence on page', async () => {
    const fetcher = vi.fn().mockResolvedValue(auditResponse());
    vi.stubGlobal('fetch', fetcher);
    render(<SecurityAuditHistoryContent />);
    expect(await screen.findByText('已读取 20 条，尚有更早记录')).toBeVisible();
    expect(screen.getAllByText('写入已拒绝', { exact: true })).toHaveLength(20);
    const row = screen.getAllByText('写入已拒绝', { exact: true })[0].closest('li')!;
    fireEvent.click(within(row).getByText('查看记录依据'));
    expect(within(row).getByText(auditId(23))).toBeVisible();
    expect(within(row).getByText(auditId(22))).toBeVisible();
    expect(within(row).getByText('未识别的请求（未认证身份）')).toBeVisible();
    expect(within(row).getByText('未读取业务对象，版本不适用')).toBeVisible();
    const evidence = screen.getByText('本次读取依据').closest('details')!;
    fireEvent.click(within(evidence).getByText('本次读取依据'));
    expect(within(evidence).getByText(/不代表全历史独立认证/)).toBeVisible();
    expect(screen.getByText(/不等同于判定攻击/)).toBeVisible();
    fireEvent(window, new Event('focus'));
    fireEvent(document, new Event('visibilitychange'));
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('appends 20+3 at one fixed snapshot, preserves full IDs, and does not fabricate further pages', async () => {
    const next = auditPage(23, 3);
    next.checked_at = '2026-10-24T01:00:01.123456Z';
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(auditResponse())
      .mockResolvedValueOnce(auditResponse(next));
    vi.stubGlobal('fetch', fetcher);
    render(<SecurityAuditHistoryContent />);
    await screen.findByText('已读取 20 条，尚有更早记录');
    more();
    expect(await screen.findByText('已读取 23 条，已到本次快照起点')).toBeVisible();
    expect(screen.getAllByText('写入已拒绝', { exact: true })).toHaveLength(23);
    expect(screen.queryByRole('button', { name: '加载更早记录' })).not.toBeInTheDocument();
    expect(fetcher.mock.calls[1][0]).toBe('/api/v1/system/security-audit?limit=20&cursor=opaque_3');
    const row = screen.getAllByText('写入已拒绝', { exact: true }).at(-1)!.closest('li')!;
    fireEvent.click(within(row).getByText('查看记录依据'));
    expect(within(row).getByText('无（首条记录）')).toBeVisible();
    expect(within(row).getByText(auditId(1))).toBeVisible();
  });

  it('labels a genuinely admitted empty snapshot without calling it risk-free', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(auditResponse(auditPage(0))));
    render(<SecurityAuditHistoryContent />);
    expect(await screen.findByText(/本次快照内没有安全记录；不代表没有风险/)).toBeVisible();
    expect(screen.queryByText('写入已拒绝', { exact: true })).not.toBeInTheDocument();
  });

  it.each([403, 503, 'invalid', 'network'] as const)(
    'never converts first-read %s into an empty or zero result',
    async (failure) => {
      const fetcher = vi.fn();
      if (failure === 'network') fetcher.mockRejectedValue(new Error('PRIVATE_PASSWORD'));
      else
        fetcher.mockResolvedValue(
          failure === 'invalid'
            ? auditResponse({ private: 'PRIVATE_PASSWORD' })
            : new Response('PRIVATE_PASSWORD', { status: failure }),
        );
      vi.stubGlobal('fetch', fetcher);
      render(<SecurityAuditHistoryContent />);
      const notice = await screen.findByRole('alert');
      expect(notice).not.toHaveTextContent('PRIVATE_PASSWORD');
      expect(screen.queryByText(/没有安全记录/)).not.toBeInTheDocument();
      expect(screen.queryByText(/已读取 0/)).not.toBeInTheDocument();
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );

  it('retains only admitted earlier pages after append503, labels them unconfirmed, and retries explicitly', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(auditResponse())
      .mockResolvedValueOnce(new Response('PRIVATE', { status: 503 }))
      .mockResolvedValueOnce(auditResponse(auditPage(23, 3)));
    vi.stubGlobal('fetch', fetcher);
    render(<SecurityAuditHistoryContent />);
    await screen.findByText('已读取 20 条，尚有更早记录');
    more();
    expect(await screen.findByText('后续记录尚未确认；下方仅保留此前已读快照。')).toBeVisible();
    expect(screen.getAllByText('写入已拒绝', { exact: true })).toHaveLength(20);
    expect(screen.getByRole('alert')).not.toHaveTextContent('PRIVATE');
    expect(fetcher).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: '重试加载更早记录' }));
    await screen.findByText('已读取 23 条，已到本次快照起点');
    expect(fetcher.mock.calls[2][0]).toBe(fetcher.mock.calls[1][0]);
  });

  it.each([403, 'invalid', 'drift', 409] as const)(
    'withdraws the entire private prefix after append%s',
    async (failure) => {
      const bad = auditPage(23, 3);
      if (failure === 'drift') bad.watermark.ordinal++;
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(auditResponse())
        .mockResolvedValueOnce(
          typeof failure === 'number'
            ? new Response('PRIVATE', { status: failure })
            : auditResponse(failure === 'invalid' ? { secret: true } : bad),
        );
      vi.stubGlobal('fetch', fetcher);
      render(<SecurityAuditHistoryContent />);
      await screen.findByText('已读取 20 条，尚有更早记录');
      more();
      await screen.findByRole('alert');
      expect(screen.queryByText('写入已拒绝', { exact: true })).not.toBeInTheDocument();
      expect(screen.queryByText('本次读取依据')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '加载更早记录' })).not.toBeInTheDocument();
      expect(fetcher).toHaveBeenCalledTimes(2);
    },
  );

  it('replaces the prefix on explicit reread and hides old records while pending or failed', async () => {
    const later = pendingAuditResponse();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(auditResponse())
      .mockReturnValueOnce(later.promise)
      .mockResolvedValueOnce(auditResponse(auditPage(1)));
    vi.stubGlobal('fetch', fetcher);
    render(<SecurityAuditHistoryContent />);
    await screen.findByText('已读取 20 条，尚有更早记录');
    reread();
    expect(screen.queryByText('写入已拒绝', { exact: true })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重新读取' })).toBeDisabled();
    await act(async () => later.resolve(new Response('PRIVATE', { status: 503 })));
    await screen.findByRole('alert');
    reread();
    await screen.findByText('已读取 1 条，已到本次快照起点');
    expect(screen.getAllByText('写入已拒绝', { exact: true })).toHaveLength(1);
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual(
      Array(3).fill('/api/v1/system/security-audit?limit=20'),
    );
  });

  it('aborts private first/append readers on unmount, rejects late noncooperative responses and remounts first20', async () => {
    const pending = pendingAuditResponse();
    const fetcher = vi
      .fn()
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(auditResponse())
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(auditResponse(auditPage(0)));
    vi.stubGlobal('fetch', fetcher);
    const first = render(<SecurityAuditHistoryContent />);
    const firstSignal = fetcher.mock.calls[0][1].signal as AbortSignal;
    first.unmount();
    expect(firstSignal.aborted).toBe(true);
    const second = render(<SecurityAuditHistoryContent />);
    await screen.findByText('已读取 20 条，尚有更早记录');
    more();
    const appendSignal = fetcher.mock.calls[2][1].signal as AbortSignal;
    second.unmount();
    expect(appendSignal.aborted).toBe(true);
    render(<SecurityAuditHistoryContent />);
    await act(async () => pending.resolve(auditResponse(auditPage(23, 3))));
    expect(await screen.findByText(/本次快照内没有安全记录/)).toBeVisible();
    expect(fetcher.mock.calls[3][0]).toBe('/api/v1/system/security-audit?limit=20');
  });

  it('uses the original monotonic expiry, withdraws rather than renewing, and rereads only on intent', async () => {
    const now = vi.spyOn(performance, 'now').mockReturnValue(100);
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(auditResponse())
      .mockResolvedValueOnce(auditResponse(auditPage(0)));
    vi.stubGlobal('fetch', fetcher);
    render(<SecurityAuditHistoryContent />);
    await screen.findByText('已读取 20 条，尚有更早记录');
    now.mockReturnValue(900101);
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.getByRole('alert')).toHaveTextContent('本次读取已过期');
    expect(screen.queryByText('写入已拒绝', { exact: true })).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(1);
    reread();
    await screen.findByText(/本次快照内没有安全记录/);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('does not renew the first deadline when continuation checks later', async () => {
    const now = vi.spyOn(performance, 'now').mockReturnValue(0);
    const next = auditPage(23, 3);
    next.checked_at = '2026-10-24T01:01:00.123456Z';
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(auditResponse())
      .mockResolvedValueOnce(auditResponse(next));
    vi.stubGlobal('fetch', fetcher);
    render(<SecurityAuditHistoryContent />);
    await screen.findByText('已读取 20 条，尚有更早记录');
    now.mockReturnValue(100000);
    more();
    await screen.findByText('已读取 23 条，已到本次快照起点');
    now.mockReturnValue(900001);
    fireEvent(window, new Event('pageshow'));
    expect(screen.getByRole('alert')).toHaveTextContent('本次读取已过期');
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('does not send an append after the retained deadline already elapsed', async () => {
    const now = vi.spyOn(performance, 'now').mockReturnValue(0);
    const fetcher = vi.fn().mockResolvedValueOnce(auditResponse());
    vi.stubGlobal('fetch', fetcher);
    render(<SecurityAuditHistoryContent />);
    await screen.findByText('已读取 20 条，尚有更早记录');
    now.mockReturnValue(900001);
    more();
    expect(screen.getByRole('alert')).toHaveTextContent('本次读取已过期');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});
