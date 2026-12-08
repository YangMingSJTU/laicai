import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BacktestReportView } from './BacktestReportView';
import { backtestFixture } from './backtest.test-support';
import {
  emptyReportReading,
  readReportReading,
  REPORT_READING_STORAGE,
  saveReportReading,
  type ReportReadingIdentity,
} from './strategy-report-reading';
import type { BacktestReport } from './backtest-api';

vi.mock('./BacktestChart', () => ({ default: () => <canvas aria-label="合成净值图探针" /> }));
function fixture(): BacktestReport {
  const { report } = backtestFixture();
  // Synthetic presentation rows exercise local batches only; no receipt,
  // calculation, source or financial acceptance is inferred from this fixture.
  report.result.strategy_trades = Array.from({ length: 45 }, (_, index) => ({
    ...report.result.strategy_trades[index % 25],
    order_id: `synthetic-ui-order-${index}`,
  }));
  report.result.strategy_positions = Array.from({ length: 45 }, () => ({
    ...report.result.strategy_positions[0],
  }));
  report.result.strategy_account.events = Array.from({ length: 45 }, (_, index) => ({
    ...report.result.strategy_account.events[index % 25],
    event_id: `synthetic-ui-event-${index}`,
  }));
  report.result.benchmark_trades = report.result.strategy_trades.map((trade) => ({ ...trade }));
  return report;
}
function identity(report: BacktestReport): ReportReadingIdentity {
  return {
    scope: report.data_mode,
    instrumentId: report.result.manifest.input.instrument_id,
    releaseId: report.release_id,
    reportHash: report.id,
  };
}
function disclosure(title: string): HTMLDetailsElement {
  const summaries = screen.getAllByText((_, element) => element?.tagName === 'SUMMARY');
  const summary = summaries.find((element) => element.textContent?.startsWith(title));
  if (!summary || !(summary.parentElement instanceof HTMLDetailsElement))
    throw new Error('MISSING_TEST_DISCLOSURE');
  return summary.parentElement;
}
function toggle(title: string, open = true) {
  const element = disclosure(title);
  element.open = open;
  fireEvent(element, new Event('toggle', { bubbles: false }));
  expect(element.open).toBe(open);
}
const rowTitles = ['策略成交与成本', '期末策略持仓', '策略记账事件', '基准成交与成本'];
const titles = ['数据、成本与可复现清单', '展开冻结运行环境', ...rowTitles];
const bodyRows = (title: string) =>
  within(screen.getByRole('table', { name: title })).getAllByRole('row').length - 1;
beforeEach(() => {
  sessionStorage.clear();
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('UNDECLARED_TEST_READ'))),
  );
  vi.stubGlobal('scrollTo', vi.fn());
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('opt-in immutable report reading preferences', () => {
  it('restores all six native details and four45-row prefixes synchronously on a real remount', () => {
    const report = fixture();
    const first = render(<BacktestReportView report={report} rememberDetails />);
    for (const title of titles) toggle(title);
    for (const title of rowTitles) {
      expect(bodyRows(title)).toBe(20);
      fireEvent.click(screen.getByRole('button', { name: `再展开 20 条${title}` }));
      expect(bodyRows(title)).toBe(40);
      fireEvent.click(screen.getByRole('button', { name: `再展开 20 条${title}` }));
      expect(bodyRows(title)).toBe(45);
      expect(screen.queryByRole('button', { name: `再展开 20 条${title}` })).toBeNull();
    }
    const saved = readReportReading(identity(report));
    expect(Object.values(saved.details)).toEqual([true, true, true, true, true, true]);
    expect(Object.values(saved.counts)).toEqual([60, 60, 60, 60]);
    first.unmount();
    render(<BacktestReportView report={structuredClone(report)} rememberDetails />);
    // These are immediate assertions, before effects or an App ready poll.
    for (const title of titles) expect(disclosure(title).open).toBe(true);
    for (const title of rowTitles) expect(bodyRows(title)).toBe(45);
  });

  it('keeps default workspace details and row batches unremembered even when an exact report preference exists', () => {
    const report = fixture();
    const stored = emptyReportReading();
    stored.details.strategyTrades = true;
    stored.counts.strategyTrades = 60;
    saveReportReading(identity(report), stored);
    const original = sessionStorage.getItem(REPORT_READING_STORAGE);
    const first = render(<BacktestReportView report={report} />);
    expect(disclosure('策略成交与成本').open).toBe(false);
    toggle('策略成交与成本');
    expect(bodyRows('策略成交与成本')).toBe(20);
    fireEvent.click(screen.getByRole('button', { name: '再展开 20 条策略成交与成本' }));
    expect(bodyRows('策略成交与成本')).toBe(40);
    expect(sessionStorage.getItem(REPORT_READING_STORAGE)).toBe(original);
    first.unmount();
    render(<BacktestReportView report={report} />);
    expect(disclosure('策略成交与成本').open).toBe(false);
    toggle('策略成交与成本');
    expect(bodyRows('策略成交与成本')).toBe(20);
  });

  it('resets on another immutable report hash and restores A after switching back from B', () => {
    const a = fixture();
    const b = structuredClone(a);
    b.id = 'b'.repeat(64);
    const view = render(<BacktestReportView report={a} rememberDetails />);
    toggle('策略记账事件');
    fireEvent.click(screen.getByRole('button', { name: '再展开 20 条策略记账事件' }));
    view.rerender(<BacktestReportView report={b} rememberDetails />);
    expect(disclosure('策略记账事件').open).toBe(false);
    toggle('策略记账事件');
    expect(bodyRows('策略记账事件')).toBe(20);
    view.rerender(<BacktestReportView report={a} rememberDetails />);
    expect(disclosure('策略记账事件').open).toBe(true);
    expect(bodyRows('策略记账事件')).toBe(40);
  });

  it('clamps restored batches to actual immutable rows without filling or fetching rows', () => {
    const report = fixture();
    report.result.strategy_trades = report.result.strategy_trades.slice(0, 25);
    const saved = emptyReportReading();
    saved.details.strategyTrades = true;
    saved.counts.strategyTrades = 10_000;
    saveReportReading(identity(report), saved);
    render(<BacktestReportView report={report} rememberDetails />);
    expect(bodyRows('策略成交与成本')).toBe(25);
    expect(screen.queryByRole('button', { name: '再展开 20 条策略成交与成本' })).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('persists explicit closing as false and keeps nested environment independent', () => {
    const report = fixture();
    const view = render(<BacktestReportView report={report} rememberDetails />);
    toggle('数据、成本与可复现清单');
    toggle('展开冻结运行环境');
    toggle('数据、成本与可复现清单', false);
    view.unmount();
    render(<BacktestReportView report={report} rememberDetails />);
    expect(disclosure('数据、成本与可复现清单').open).toBe(false);
    expect(disclosure('展开冻结运行环境').open).toBe(true);
    toggle('数据、成本与可复现清单');
    expect(disclosure('展开冻结运行环境').open).toBe(true);
  });

  it('keeps mounted native details and expanded rows usable when storage writes fail', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('private failure', 'QuotaExceededError');
    });
    render(<BacktestReportView report={fixture()} rememberDetails />);
    toggle('策略成交与成本');
    fireEvent.click(screen.getByRole('button', { name: '再展开 20 条策略成交与成本' }));
    expect(bodyRows('策略成交与成本')).toBe(40);
    toggle('策略成交与成本', false);
    toggle('策略成交与成本');
    expect(bodyRows('策略成交与成本')).toBe(40);
    expect(sessionStorage.getItem(REPORT_READING_STORAGE)).toBeNull();
  });

  it('cannot revive withdrawn report content from saved preferences', () => {
    const report = fixture();
    const view = render(<BacktestReportView report={report} rememberDetails />);
    toggle('数据、成本与可复现清单');
    view.rerender(<p role="alert">指定报告不可读取</p>);
    expect(screen.queryByRole('region', { name: '历史回测报告' })).toBeNull();
    expect(screen.queryByText('数据、成本与可复现清单')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('指定报告不可读取');
    expect(fetch).not.toHaveBeenCalled();
  });

  it('performs only passive UI storage: no HTTP, URL, history, scroll or market-family changes', () => {
    const push = vi.spyOn(history, 'pushState');
    const replace = vi.spyOn(history, 'replaceState');
    const href = window.location.href;
    sessionStorage.setItem('laicai.market-disclosures.v1', 'market-family-untouched');
    sessionStorage.setItem('laicai.market-query-intents.v1', 'query-family-untouched');
    render(<BacktestReportView report={fixture()} rememberDetails />);
    toggle('策略成交与成本');
    fireEvent.click(screen.getByRole('button', { name: '再展开 20 条策略成交与成本' }));
    toggle('数据、成本与可复现清单');
    expect(fetch).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(scrollTo).not.toHaveBeenCalled();
    expect(window.location.href).toBe(href);
    expect(sessionStorage.getItem('laicai.market-disclosures.v1')).toBe('market-family-untouched');
    expect(sessionStorage.getItem('laicai.market-query-intents.v1')).toBe('query-family-untouched');
    const raw = sessionStorage.getItem(REPORT_READING_STORAGE)!;
    expect(raw).not.toContain('"initial_cash"');
    expect(raw).not.toContain('"amount"');
    expect(Object.keys(JSON.parse(raw).items[0]).sort()).toEqual(['identity', 'reading']);
    expect(raw).not.toContain('cursor');
    expect(raw).not.toContain('token');
    expect(raw).not.toContain('selected');
    expect(screen.getByRole('button', { name: '导出衍生报告 JSON' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '导出净值 CSV' })).toBeDisabled();
  });
});
