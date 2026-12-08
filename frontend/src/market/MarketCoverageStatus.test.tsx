import { Activity } from 'react';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MarketCoverageStatus } from './MarketCoverageStatus';
import { useMarketCoverage } from './use-market-coverage';
import { markMarketCoverageReceived } from './market-coverage-api';
import { stockCoverageFixture } from './market-coverage.test-support';
import { stockDailyFixture } from './stock-daily.test-support';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
const current = () => {
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-20T12:00:00Z'));
  return stockCoverageFixture(stockDailyFixture(), '2026-10-20T12:00:00Z');
};
describe('inline same-anchor coverage disclosure', () => {
  it('shows short current status, keeps complete anchors in native details and rechecks only on explicit click', () => {
    const value = current(),
      recheck = vi.fn();
    render(<MarketCoverageStatus coverage={value} onRecheck={recheck} />);
    const group = screen.getByRole('group', { name: '行情覆盖状态' });
    expect(within(group).getByRole('status')).toHaveTextContent('所列封存区间完整');
    const summary = within(group).getByText('覆盖依据');
    expect(summary.closest('details')).not.toHaveAttribute('open');
    expect(recheck).not.toHaveBeenCalled();
    fireEvent.click(summary);
    expect(summary.closest('details')).toHaveAttribute('open');
    expect(within(group).getByText(value.calendar.sealed_hash)).toBeVisible();
    expect(within(group).getByText(value.calendar.as_of)).toBeVisible();
    fireEvent.click(within(group).getByRole('button', { name: '重新核对覆盖状态' }));
    expect(recheck).toHaveBeenCalledTimes(1);
  });
  it('describes stock re-read as latest and potentially obtaining a new receipt, not fixed old-anchor verification', () => {
    render(<MarketCoverageStatus stock coverage={current()} onRecheck={vi.fn()} />);
    fireEvent.click(screen.getByText('覆盖依据'));
    expect(screen.getByRole('button', { name: '重新读取日线及覆盖状态' })).toBeVisible();
    expect(screen.getByText(/可能取得新收据/)).toBeVisible();
    expect(screen.queryByText(/不切换到其他快照/)).not.toBeInTheDocument();
  });
  it.each(['checking', 'failed', 'expired', 'missing'] as const)(
    'withdraws current status for %s without relabeling the original check',
    (state) => {
      const value = current();
      if (state === 'expired') vi.mocked(Date.now).mockReturnValue(Date.parse(value.expires_at));
      render(
        <MarketCoverageStatus
          coverage={state === 'missing' ? undefined : value}
          checking={state === 'checking'}
          failed={state === 'failed'}
          onRecheck={vi.fn()}
        />,
      );
      expect(screen.getByRole('status')).not.toHaveTextContent('所列封存区间完整');
      if (state !== 'missing') expect(screen.getByText(/原结果，不作当前依据/)).toBeInTheDocument();
    },
  );
  it('does not turn unknown calendar counts or next completion into zero', () => {
    const value = current();
    value.status = 'calendar_unknown';
    value.later_completed_count = null;
    value.latest_completed_date = null;
    render(<MarketCoverageStatus coverage={value} onRecheck={vi.fn()} />);
    expect(screen.getByRole('status')).toHaveTextContent('日历覆盖外日期未知');
    fireEvent.click(screen.getByText('覆盖依据'));
    expect(screen.getByText('未知 · 已核完成至 未知')).toBeVisible();
    expect(screen.getByText('已核日历未提供后续完成点')).toBeVisible();
  });
  it('rechecks the original monotonic deadline before the very first Activity reveal render', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout'] });
    vi.setSystemTime(new Date('2026-10-20T12:00:00Z'));
    const value = stockCoverageFixture(stockDailyFixture(), '2026-10-20T12:00:00Z');
    markMarketCoverageReceived(value, performance.now());
    const seen: boolean[] = [];
    function Probe({ capture = false }) {
      const { expired } = useMarketCoverage(value);
      if (capture) seen.push(expired);
      return <output>{expired ? '过期' : '当前'}</output>;
    }
    const tree = (mode: 'visible' | 'hidden', capture = false) => (
      <Activity mode={mode}>
        <Probe capture={capture} />
      </Activity>
    );
    const view = render(tree('visible'));
    expect(screen.getByText('当前')).toBeVisible();
    await act(async () => view.rerender(tree('hidden')));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_001);
    });
    await act(async () => view.rerender(tree('visible', true)));
    expect(seen[0]).toBe(true);
    expect(screen.getByText('过期')).toBeVisible();
  });
  it('does not renew a received deadline after a wall clock moves backwards', () => {
    let now = 1_000;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const value = current();
    markMarketCoverageReceived(value, now);
    const view = render(<MarketCoverageStatus coverage={value} onRecheck={vi.fn()} />);
    now += 60_001;
    vi.mocked(Date.now).mockReturnValue(Date.parse('2000-01-01T00:00:00Z'));
    view.rerender(<MarketCoverageStatus coverage={value} onRecheck={vi.fn()} />);
    expect(screen.getByRole('status')).toHaveTextContent('覆盖状态已过期');
  });
});
