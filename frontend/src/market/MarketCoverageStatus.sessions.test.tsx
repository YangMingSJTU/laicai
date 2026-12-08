import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MarketCoverageStatus } from './MarketCoverageStatus';
import { stockCoverageFixture } from './market-coverage.test-support';
import { stockDailyFixture } from './stock-daily.test-support';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function late(dates = ['2026-10-21', '2026-10-23']) {
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-23T12:00:00Z'));
  const coverage = stockCoverageFixture(stockDailyFixture(), '2026-10-23T12:00:00Z');
  coverage.status = 'later_completed_sessions';
  coverage.later_completed_count = dates.length;
  coverage.latest_completed_date = dates.at(-1)!;
  return {
    coverage,
    sessionProjection: {
      contract: 'market-session-projection/v1' as const,
      missing_completed_dates: dates,
    },
    onRecheck: vi.fn(),
  };
}
describe('same-response unrecorded session disclosure', () => {
  it('puts snapshot end and missing count in sight, dates in the existing same-page disclosure', () => {
    const props = late();
    render(<MarketCoverageStatus {...props} />);
    expect(screen.getByText(/价格记录至/)).toHaveTextContent('2026-10-20');
    expect(screen.getByText(/本快照之后另有/)).toHaveTextContent('2 个已完成交易日未收录');
    const list = screen.getByRole('list', { name: '本快照未收录的已完成交易日', hidden: true });
    expect(list).not.toBeVisible();
    fireEvent.click(screen.getByText('覆盖依据'));
    expect(list).toBeVisible();
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['2026-10-21', '2026-10-23']);
    expect(within(list).queryByText('2026-10-22')).not.toBeInTheDocument();
    expect(screen.getByText(/不代表其他快照尚未采集/)).toBeVisible();
    expect(props.onRecheck).not.toHaveBeenCalled();
  });
  it.each(['checking', 'failed', 'expired'] as const)(
    'labels retained dates as historical for %s',
    (state) => {
      const props = late();
      if (state === 'expired')
        vi.mocked(Date.now).mockReturnValue(Date.parse(props.coverage.expires_at));
      render(
        <MarketCoverageStatus
          {...props}
          checking={state === 'checking'}
          failed={state === 'failed'}
        />,
      );
      expect(screen.queryByText(/本快照之后另有/)).not.toBeInTheDocument();
      fireEvent.click(screen.getByText('覆盖依据'));
      expect(screen.getByText('原检查记录的日期，不作当前缺数判断')).toBeVisible();
      expect(screen.getByRole('list', { name: '本快照未收录的已完成交易日' })).toHaveAttribute(
        'data-current',
        'false',
      );
    },
  );
  it('keeps unknown dates unknown and does not derive a list from the count', () => {
    const props = late();
    props.coverage.status = 'calendar_unknown';
    props.coverage.later_completed_count = null;
    props.coverage.latest_completed_date = null;
    render(<MarketCoverageStatus {...props} sessionProjection={null} />);
    fireEvent.click(screen.getByText('覆盖依据'));
    expect(screen.queryByRole('list')).not.toBeInTheDocument();
    expect(screen.getByText(/日历范围外不能判断未收录日期/)).toBeVisible();
  });
  it('renders a finite first batch and expands locally without a request or nested scroll', () => {
    const dates = Array.from({ length: 95 }, (_, i) =>
      new Date(Date.UTC(2026, 0, 6 + i)).toISOString().slice(0, 10),
    );
    const props = late(dates);
    props.coverage.range.last_date = '2026-01-05';
    props.coverage.completion.last_bar_completed_at = '2026-01-05T09:30:00Z';
    render(<MarketCoverageStatus {...props} />);
    fireEvent.click(screen.getByText('覆盖依据'));
    const list = screen.getByRole('list', { name: '本快照未收录的已完成交易日' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(30);
    fireEvent.click(screen.getByRole('button', { name: /再显示30日/ }));
    expect(within(list).getAllByRole('listitem')).toHaveLength(60);
    fireEvent.click(screen.getByRole('button', { name: /再显示30日/ }));
    fireEvent.click(screen.getByRole('button', { name: /再显示5日/ }));
    expect(within(list).getAllByRole('listitem')).toHaveLength(95);
    expect(screen.queryByRole('button', { name: /再显示/ })).not.toBeInTheDocument();
    expect(props.onRecheck).not.toHaveBeenCalled();
  });
  it('does not renew the coverage deadline when dates are revealed', async () => {
    let monotonic = 1_000;
    vi.spyOn(performance, 'now').mockImplementation(() => monotonic);
    const props = late();
    const view = render(<MarketCoverageStatus {...props} />);
    fireEvent.click(screen.getByText('覆盖依据'));
    monotonic += 60_001;
    vi.mocked(Date.now).mockReturnValue(Date.parse(props.coverage.expires_at));
    await act(async () => view.rerender(<MarketCoverageStatus {...props} />));
    expect(screen.getByRole('status')).toHaveTextContent('已过期');
    expect(screen.getByText('原检查记录的日期，不作当前缺数判断')).toBeVisible();
  });
});
