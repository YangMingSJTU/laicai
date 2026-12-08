import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StrategyWorkspace } from './StrategyWorkspace';
import {
  createStrategyTestService,
  draftFixture,
  releaseFixture,
  TEMPLATE_FIXTURES,
} from './strategy.test-support';
import type { StrategyTemplate } from './api';

afterEach(() => vi.unstubAllGlobals());

function setup(
  templates = structuredClone(TEMPLATE_FIXTURES),
  service = createStrategyTestService(),
) {
  const original = service.fetch;
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (new URL(String(input), window.location.href).pathname.endsWith('/strategies/templates'))
      return Promise.resolve(
        new Response(JSON.stringify({ items: templates }), {
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    return original(input, init);
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <StrategyWorkspace />
    </QueryClientProvider>,
  );
  return service;
}

describe('explicit reviewed historical research starting point', () => {
  it('keeps the ordinary template default at 30 minutes until the user chooses otherwise', async () => {
    const service = setup();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /双均线趋势/ }));
    expect(screen.getByRole('combobox', { name: '草稿起点' })).toHaveValue('template');
    expect(service.state.writes).toBe(0);
    await user.click(screen.getByRole('button', { name: '创建草稿' }));
    expect(await screen.findByLabelText('收盘后开始（分钟）')).toHaveValue(30);
    expect(service.state.drafts[0].config).toEqual(TEMPLATE_FIXTURES[0].default_config);
    expect(service.calls.filter((call) => call.method !== 'GET')).toHaveLength(1);
  });

  it.each([0, 1])('adapts only instrument and delay from registered template %i', async (index) => {
    const templates = structuredClone(TEMPLATE_FIXTURES);
    const template = templates[index];
    template.default_config.name = `服务端登记起点 ${index}`;
    template.default_config.instrument_ids = ['TEST:original-template'];
    template.default_config.timing.delay_minutes = 45;
    template.default_config.timing.deadline_minutes = 300;
    template.default_config.timing.max_data_delay_sessions = 1;
    template.default_config.note = '保留服务端说明';
    template.default_config.risk = { max_position_weight: '0.8', min_cash_weight: '0.2' };
    const original = structuredClone(templates);
    const service = setup(templates);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: new RegExp(template.name) }));
    await user.selectOptions(
      screen.getByRole('combobox', { name: '草稿起点' }),
      'reviewed-history',
    );
    const chooser = screen.getByRole('region', { name: '从已登记的规则开始' });
    expect(within(chooser).getByText('2026-02-02 — 2026-06-30')).toBeVisible();
    expect(within(chooser).getByText(/2026-01-05起预热/)).toBeVisible();
    expect(within(chooser).getByText(/不代表本地数据已封存或用途权限已就绪/)).toBeVisible();
    expect(service.state.writes).toBe(0);
    await user.click(within(chooser).getByRole('button', { name: '创建草稿' }));
    expect(await screen.findByLabelText('收盘后开始（分钟）')).toHaveValue(180);
    expect(service.state.drafts[0].config).toEqual({
      ...original[index].default_config,
      instrument_ids: ['XSHG:510300'],
      timing: { ...original[index].default_config.timing, delay_minutes: 180 },
    });
    expect(templates).toEqual(original);
    expect(service.state.drafts[0].status).toBe('draft');
    expect(service.state.drafts[0].validation).toBeNull();
    expect(service.state.releases).toHaveLength(0);
    expect(service.calls.filter((call) => call.method !== 'GET')).toEqual([
      expect.objectContaining({ path: '/api/v1/strategies/drafts', method: 'POST' }),
    ]);
    expect(screen.getByRole('button', { name: '发布此修订' })).toBeDisabled();
  });

  it('can switch back to the original defaults before creating', async () => {
    const service = setup();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /价格动量/ }));
    const start = screen.getByRole('combobox', { name: '草稿起点' });
    await user.selectOptions(start, 'reviewed-history');
    await user.selectOptions(start, 'template');
    await user.click(screen.getByRole('button', { name: '创建草稿' }));
    expect(await screen.findByLabelText('收盘后开始（分钟）')).toHaveValue(30);
    expect(service.state.drafts[0].config).toEqual(TEMPLATE_FIXTURES[1].default_config);
  });

  it.each([120, 180])(
    'does not invent a later deadline for a template ending at %i',
    async (deadline) => {
      const templates: StrategyTemplate[] = structuredClone(TEMPLATE_FIXTURES);
      templates[0].default_config.timing.deadline_minutes = deadline;
      const service = setup(templates);
      const user = userEvent.setup();
      await user.click(await screen.findByRole('button', { name: /双均线趋势/ }));
      await user.selectOptions(
        screen.getByRole('combobox', { name: '草稿起点' }),
        'reviewed-history',
      );
      expect(screen.getByText(/登记模板的截止时点不晚于180分钟/)).toBeVisible();
      expect(screen.getByRole('button', { name: '创建草稿' })).toBeDisabled();
      fireEvent.click(screen.getByRole('button', { name: '创建草稿' }));
      expect(service.state.writes).toBe(0);
      await user.selectOptions(screen.getByRole('combobox', { name: '草稿起点' }), 'template');
      expect(screen.getByRole('button', { name: '创建草稿' })).toBeEnabled();
    },
  );

  it('uses the normal save, validation and explicit publication flow without changing older objects', async () => {
    const oldDraft = draftFixture();
    const oldRelease = releaseFixture(oldDraft);
    const service = setup(undefined, createStrategyTestService([oldDraft], [oldRelease]));
    const originalDraft = structuredClone(oldDraft);
    const originalRelease = structuredClone(oldRelease);
    const user = userEvent.setup();
    await screen.findByLabelText('策略名称');
    await user.click(
      within(screen.getByRole('complementary', { name: '策略列表' })).getByRole('button', {
        name: '新建',
      }),
    );
    const chooser = await screen.findByRole('region', { name: '从已登记的规则开始' });
    await user.click(within(chooser).getByRole('button', { name: /双均线趋势/ }));
    await user.selectOptions(
      within(chooser).getByRole('combobox', { name: '草稿起点' }),
      'reviewed-history',
    );
    await user.click(screen.getByRole('button', { name: '创建草稿' }));
    fireEvent.change(await screen.findByLabelText('策略名称'), {
      target: { value: '上半年历史研究' },
    });
    expect(screen.getByRole('button', { name: '校验已保存草稿' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: '保存草稿' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '校验已保存草稿' })).toBeEnabled(),
    );
    await user.click(screen.getByRole('button', { name: '校验已保存草稿' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '发布此修订' })).toBeEnabled());
    expect(service.state.releases).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: '发布此修订' }));
    expect(screen.getByRole('button', { name: '确认发布版本' })).toBeDisabled();
    await user.click(screen.getByLabelText('我理解发布只冻结研究配置，不启动调度，也不执行交易。'));
    await user.click(screen.getByRole('button', { name: '确认发布版本' }));
    await waitFor(() => expect(service.state.releases).toHaveLength(2));
    expect(service.state.releases[0].config.timing.delay_minutes).toBe(180);
    expect(service.state.releases[0].instance.desired_state).toBe('disabled');
    expect(service.state.drafts.find((draft) => draft.id === oldDraft.id)).toEqual(originalDraft);
    expect(service.state.releases.find((release) => release.id === oldRelease.id)).toEqual(
      originalRelease,
    );
    expect(service.calls.filter((call) => call.method !== 'GET').map((call) => call.path)).toEqual([
      '/api/v1/strategies/drafts',
      expect.stringMatching(/\/drafts\/[^/]+$/),
      expect.stringMatching(/\/drafts\/[^/]+\/validate$/),
      expect.stringMatching(/\/drafts\/[^/]+\/publish$/),
    ]);
  });
});
