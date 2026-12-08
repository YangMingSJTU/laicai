import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { OpportunityDetails } from './OpportunityDetails';
import { OpportunitySparkline } from './OpportunitySparkline';
import { chartBinding, chartFixture } from './charts.test-support';

vi.mock('./OpportunityPriceChart', () => ({
  default: ({
    range,
    showMa20,
    showAmount,
  }: {
    range: number;
    showMa20: boolean;
    showAmount: boolean;
  }) => <div role="img" aria-label={`TEST图${range}/${showMa20}/${showAmount}`} />,
}));
const dialogPrototype = HTMLDialogElement.prototype;
const originalShow = Object.getOwnPropertyDescriptor(dialogPrototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(dialogPrototype, 'close');
beforeEach(() => {
  Object.defineProperty(dialogPrototype, 'showModal', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    },
  });
  Object.defineProperty(dialogPrototype, 'close', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.removeAttribute('open');
    },
  });
});
afterEach(() => {
  if (originalShow) Object.defineProperty(dialogPrototype, 'showModal', originalShow);
  else Reflect.deleteProperty(dialogPrototype, 'showModal');
  if (originalClose) Object.defineProperty(dialogPrototype, 'close', originalClose);
  else Reflect.deleteProperty(dialogPrototype, 'close');
  vi.restoreAllMocks();
});
it('renders the exact small historical series and leaves unavailable data empty', () => {
  const charts = chartFixture();
  const { rerender } = render(
    <OpportunitySparkline chart={charts.items[0]} asOf={charts.as_of} pending={false} />,
  );
  expect(
    screen
      .getByRole('img', { name: /最近60交易日收盘走势/ })
      .querySelector('polyline')
      ?.getAttribute('points')
      ?.split(' '),
  ).toHaveLength(60);
  rerender(<OpportunitySparkline asOf={charts.as_of} pending={false} />);
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('日线走势暂不可用');
});
it('keeps the original stock, full-window means and source while the latest analysis changes', async () => {
  const charts = chartFixture();
  const binding = chartBinding();
  const trigger = document.createElement('button');
  document.body.append(trigger);
  const close = vi.fn();
  const selection = { analysis: binding.analysis, item: binding.candidates[0], charts, trigger };
  const { rerender, unmount } = render(
    <OpportunityDetails
      selection={selection}
      latestAnalysisId={binding.analysis.id}
      onClose={close}
    />,
  );
  expect(await screen.findByRole('img', { name: 'TEST图60/true/false' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '近20日' }));
  expect(screen.getByRole('img', { name: 'TEST图20/true/false' })).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText('显示成交额'));
  fireEvent.click(screen.getByText('查看 20 日明细与来源'));
  expect(screen.getByText(/来源：TEST-closed-chart-source/)).toBeInTheDocument();
  expect(within(screen.getByRole('table')).getAllByRole('row')).toHaveLength(21);
  expect(screen.queryByText('窗口不足')).not.toBeInTheDocument();
  rerender(
    <OpportunityDetails selection={selection} latestAnalysisId={'f'.repeat(64)} onClose={close} />,
  );
  expect(screen.getByText(/首页资料已更新或暂不可用/)).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /TEST候选甲/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '关闭股票详情' }));
  expect(close).toHaveBeenCalledTimes(1);
  unmount();
  expect(document.activeElement).toBe(trigger);
  expect(document.body.style.overflow).toBe('');
  trigger.remove();
});
