import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MarketRuleFocus } from './MarketRuleFocus';
import { MARKET_RULE_TARGET, marketRuleFixture } from './market-rule.test-support';
afterEach(() => vi.unstubAllGlobals());
function mount() {
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MarketRuleFocus {...MARKET_RULE_TARGET} />
    </QueryClientProvider>,
  );
}
describe('fixed market rule same-page focus', () => {
  it('shows the selected historical judgment and exposes original input only on expansion', async () => {
    const fetcher = vi.fn(async () => Response.json(marketRuleFixture()));
    vi.stubGlobal('fetch', fetcher);
    mount();
    expect(await screen.findByText('中性', { selector: 'strong' })).toBeVisible();
    expect(screen.getByText(/工程夹具 · 非真实行情/)).toBeVisible();
    expect(screen.getByText('4.4078', { selector: 'dd' })).toBeVisible();
    expect(screen.getByText('c'.repeat(64))).not.toBeVisible();
    fireEvent.click(screen.getByText('展开输入口径与完整标识'));
    expect(screen.getByText('c'.repeat(64))).toBeVisible();
    expect(screen.getByText('所选历史依据，不表示当前新鲜度。', { exact: false })).toBeVisible();
    expect(screen.queryByRole('button', { name: /保存|发布|开户|启用/ })).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it.each([403, 404, 503])('withdraws old judgment after refresh returns %s', async (status) => {
    let denied = false;
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        denied ? new Response('PRIVATE', { status }) : Response.json(marketRuleFixture()),
      ),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MarketRuleFocus {...MARKET_RULE_TARGET} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('中性', { selector: 'strong' })).toBeVisible();
    denied = true;
    await client.invalidateQueries({ queryKey: ['market-rule-focus'] });
    expect(await screen.findByText('指定规则或观察不可读取')).toBeVisible();
    expect(screen.queryByText('中性', { selector: 'strong' })).not.toBeInTheDocument();
    expect(screen.queryByText('PRIVATE')).not.toBeInTheDocument();
  });
  it('rules-only does not fabricate neutral, averages or a generation timestamp', async () => {
    const target = { ...MARKET_RULE_TARGET, context: undefined };
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json(marketRuleFixture(target))),
    );
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MarketRuleFocus {...target} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('尚无有效判断')).toBeVisible();
    expect(screen.queryByText('中性', { selector: 'strong' })).not.toBeInTheDocument();
    expect(screen.queryByText(/实际生成于/)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getAllByText('—', { selector: 'dd' }).length).toBeGreaterThanOrEqual(2),
    );
  });
});
