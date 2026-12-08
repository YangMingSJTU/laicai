import type { ComponentProps } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PublishedMarket } from './PublishedMarket';
import { createPublishedTestService, publishedFixture } from './published.test-support';

vi.mock('./PriceChart', () => ({
  default: () => <div role="img" aria-label="原主图" />,
}));
vi.mock('./PriceComparisonChart', () => ({
  default: () => <div role="img" aria-label="已准入比较图" data-comparison-test-chart="true" />,
}));

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function setup(initial: Partial<ComponentProps<typeof PublishedMarket>> = {}) {
  const primary = publishedFixture('TEST:PRIMARY_COMPARISON', 'primary-snapshot');
  const secondary = publishedFixture('TEST:SECONDARY_COMPARISON', 'secondary-snapshot');
  const service = createPublishedTestService([primary, secondary]);
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const tree = (overrides: Partial<ComponentProps<typeof PublishedMarket>> = {}) => (
    <QueryClientProvider client={client}>
      <PublishedMarket
        overview={primary.overview}
        onRefresh={vi.fn()}
        refreshing={false}
        onStrategy={vi.fn()}
        profileDisabled
        researchDisabled
        comparisonInstruments={[primary.instrument, secondary.instrument]}
        {...initial}
        {...overrides}
      />
    </QueryClientProvider>
  );
  const view = render(tree());
  const secondaryCalls = () =>
    service.calls.filter((url) =>
      decodeURIComponent(url.pathname).includes(`/instruments/${secondary.instrument.id}/`),
    );
  const select = () =>
    fireEvent.change(screen.getByRole('combobox', { name: '对比品种' }), {
      target: { value: secondary.instrument.id },
    });
  return { view, tree, primary, secondary, secondaryCalls, select };
}

describe('published primary admission for same-page price comparison', () => {
  it('does not read a selected secondary while the parent overview is revalidating', async () => {
    const source = setup({ refreshing: true });
    await screen.findByRole('img', { name: '原主图' });
    source.select();
    expect(screen.getByText('正在重新核验主图；旧比较暂不展示。')).toBeVisible();
    expect(screen.getByRole('button', { name: '重新读取对比品种' })).toBeDisabled();
    expect(source.secondaryCalls()).toHaveLength(0);
    source.view.rerender(source.tree({ refreshing: false }));
    await screen.findByRole('img', { name: '已准入比较图' });
    expect(source.secondaryCalls().map((url) => url.pathname.split('/').at(-1))).toEqual([
      'overview',
      'bars',
    ]);
    expect(source.secondaryCalls()[1].searchParams.get('view_context')).toBe(
      source.secondary.context.id,
    );
    expect(source.secondaryCalls()[1].searchParams.get('interval')).toBe('all');
  });

  it('hides an existing comparison during parent revalidation without unmounting its plot', async () => {
    const source = setup();
    const original = await screen.findByRole('img', { name: '原主图' });
    source.select();
    const plot = await screen.findByRole('img', { name: '已准入比较图' });
    const comparison = screen.getByRole('region', { name: '跨品种价格比较' });
    expect(comparison).toHaveClass('pc-standalone');
    expect(screen.getByRole('region', { name: '日线走势' })).not.toContainElement(comparison);
    const reads = source.secondaryCalls().length;
    source.view.rerender(source.tree({ refreshing: true }));
    expect(screen.queryByRole('img', { name: '已准入比较图' })).not.toBeInTheDocument();
    expect(plot).toBeInTheDocument();
    expect(plot).not.toBeVisible();
    expect(source.view.container.querySelector('[data-comparison-test-chart]')).toBe(plot);
    expect(screen.getByRole('img', { name: '原主图' })).toBe(original);
    expect(screen.getByRole('button', { name: '重新读取对比品种' })).toBeDisabled();
    expect(source.secondaryCalls()).toHaveLength(reads);
    source.view.rerender(source.tree({ refreshing: false }));
    await waitFor(() => expect(plot).toBeVisible());
    expect(screen.getByRole('img', { name: '已准入比较图' })).toBe(plot);
    expect(source.secondaryCalls()).toHaveLength(reads);
  });

  it.each([
    'HTTP 403 · 当前服务不允许此操作，请检查访问配置。',
    'INVALID_RESPONSE · 服务响应与当前页面不兼容，请刷新后重试。',
  ])(
    'withdraws comparison permission on overview error and permits a later valid read: %s',
    async (refreshError) => {
      const source = setup();
      const original = await screen.findByRole('img', { name: '原主图' });
      source.select();
      const oldPlot = await screen.findByRole('img', { name: '已准入比较图' });
      source.view.rerender(source.tree({ refreshError }));
      expect(oldPlot).not.toBeInTheDocument();
      expect(screen.queryByRole('img', { name: '已准入比较图' })).not.toBeInTheDocument();
      expect(screen.getByText('等待主图已核验日线；不使用旧主图数据拼接。')).toBeVisible();
      const read = screen.getByRole('button', { name: '重新读取对比品种' });
      expect(read).toBeDisabled();
      const previousReads = source.secondaryCalls().length;
      fireEvent.click(read);
      expect(source.secondaryCalls()).toHaveLength(previousReads);
      expect(screen.getByRole('img', { name: '原主图' })).toBe(original);

      source.view.rerender(source.tree({ refreshError: undefined }));
      await screen.findByRole('img', { name: '已准入比较图' });
      expect(screen.getByRole('button', { name: '重新读取对比品种' })).toBeEnabled();
      fireEvent.click(screen.getByRole('button', { name: '重新读取对比品种' }));
      await waitFor(() => expect(source.secondaryCalls()).toHaveLength(previousReads + 2));
      await waitFor(() =>
        expect(screen.getByRole('button', { name: '重新读取对比品种' })).toBeEnabled(),
      );
      expect(screen.getByRole('img', { name: '已准入比较图' })).toBeVisible();
      expect(
        source
          .secondaryCalls()
          .slice(-2)
          .map((url) => url.pathname.split('/').at(-1)),
      ).toEqual(['overview', 'bars']);
    },
  );
});
