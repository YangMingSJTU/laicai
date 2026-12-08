import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StrategyWorkspace } from './StrategyWorkspace';
import { createStrategyTestService, draftFixture, releaseFixture } from './strategy.test-support';
import { defaultPredictionTarget } from './prediction-target';

afterEach(() => vi.unstubAllGlobals());
function setup(service = createStrategyTestService([draftFixture()])) {
  vi.stubGlobal('fetch', service.fetch);
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <StrategyWorkspace />
    </QueryClientProvider>,
  );
  return service;
}
describe('explicit target configuration lifecycle', () => {
  it('keeps a historical strategy observation-only and clean until explicitly enabled', async () => {
    const service = setup();
    const target = await screen.findByLabelText('启用明确预测目标');
    expect(target).not.toBeChecked();
    expect(screen.getByText('仅趋势观察 · 未设置明确预测目标，不计命中率。')).toBeVisible();
    expect(screen.getByRole('button', { name: '保存草稿' })).toBeDisabled();
    expect(service.state.drafts[0].config).not.toHaveProperty('prediction_target');
    await userEvent.click(target);
    expect(screen.getByLabelText('预测跨度（交易日）')).toHaveValue(5);
    expect(screen.getByLabelText('上涨阈值（比例）')).toHaveValue('0.01');
    expect(screen.getByLabelText('下跌阈值（比例）')).toHaveValue('-0.01');
    expect(screen.getByRole('button', { name: '发布此修订' })).toBeDisabled();
  });
  it('blocks malformed targets and persists explicit decimal strings only after saving', async () => {
    const service = setup();
    const user = userEvent.setup();
    await user.click(await screen.findByLabelText('启用明确预测目标'));
    fireEvent.change(screen.getByLabelText('上涨阈值（比例）'), { target: { value: '1e-2' } });
    expect(screen.getByRole('alert')).toHaveTextContent('上涨阈值需大于 0');
    expect(screen.getByRole('button', { name: '保存草稿' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('上涨阈值（比例）'), { target: { value: '0.0100' } });
    fireEvent.change(screen.getByLabelText('下跌阈值（比例）'), { target: { value: '-0.0250' } });
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    await waitFor(() => expect(service.state.drafts[0].revision).toBe(2));
    expect(service.state.drafts[0].config.prediction_target).toEqual({
      ...defaultPredictionTarget(),
      up_threshold: '0.0100',
      down_threshold: '-0.0250',
    });
  });
  it('keeps frozen target thresholds unchanged when a copied draft disables scoring', async () => {
    const draft = draftFixture();
    draft.config.prediction_target = defaultPredictionTarget();
    const released = releaseFixture(draft);
    const service = setup(createStrategyTestService([draft], [released]));
    const user = userEvent.setup();
    const versions = within(await screen.findByRole('region', { name: '已发布版本' }));
    await user.click(versions.getByText('查看此版本的完整配置与标识'));
    expect(versions.getByText('价格变化比例 ≥ 0.01')).toBeVisible();
    expect(versions.getByText('价格变化比例 ≤ -0.01')).toBeVisible();
    await user.click(versions.getByRole('button', { name: '复制为新草稿' }));
    await waitFor(() => expect(service.state.drafts).toHaveLength(2));
    await user.click(screen.getByLabelText('启用明确预测目标'));
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    await waitFor(() => expect(service.state.drafts[0].config.prediction_target).toBeNull());
    expect(service.state.releases[0]).toEqual(released);
  });
});
