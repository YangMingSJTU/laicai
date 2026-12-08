import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { publicMonitorConfig } from '../public-monitor/config';
import { parseOpportunities, parseOpportunityHistory, type Opportunities } from './contract';
import { getOpportunities } from './use-opportunities';
import { OpportunityHome } from './OpportunityHome';
import { getStockClassification } from '../stock-tags/catalog';

const storage = vi.hoisted(() => ({
  rows: [] as { instrument_id: string; name: string; added_at: string }[],
}));
vi.mock('../local-ai/storage', () => ({
  subscribeFavorites: () => () => {},
  listFavorites: vi.fn(async () => [...storage.rows]),
  saveFavorite: vi.fn(async (value: { instrument_id: string; name: string }) => {
    const row = { ...value, added_at: new Date().toISOString() };
    storage.rows.push(row);
    return row;
  }),
  removeFavorite: vi.fn(async (id: string) => {
    storage.rows = storage.rows.filter((v) => v.instrument_id !== id);
  }),
}));
const config = publicMonitorConfig({
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_BASE_PATH: '/laicai/',
});
// Daily-chart reads are independent; keep original recommendation-read assertions exact.
const recommendationReads = (fetcher: { mock: { calls: unknown[][] } }) =>
  fetcher.mock.calls.filter((args) => !String(args[0]).endsWith('/charts'));
const hash = (v: string) => v.repeat(64);
function fixture(now = Date.now()): Opportunities {
  const at = (delta: number) => new Date(now + delta).toISOString();
  return {
    contract: 'opportunities/v1',
    checked_at: at(0),
    status: 'ready',
    reason_code: null,
    analysis: {
      id: hash('a'),
      as_of: '2026-12-07',
      created_at: at(-60000),
      valid_until: at(3600000),
      universe_id: 'TEST-universe',
      universe_version: 'v1',
      strategy_id: 'trend-pullback/v1',
      input_hash: hash('b'),
      public_eligible: false,
      coverage: {
        universe_count: 2,
        evaluated_count: 1,
        eligible_count: 1,
        insufficient_count: 1,
        excluded_count: 0,
      },
    },
    candidates: [
      {
        id: hash('c'),
        instrument_id: 'TEST:SH.600001',
        name: 'TEST候选',
        rank: 1,
        reference_close: '10',
        entry_low: '9.8',
        entry_high: '10.2',
        invalidation_below: '9.1',
        metrics: {
          ma20: '9.7',
          ma60: '9.5',
          return20: '0.04',
          return60: '0.08',
          volatility20: '0.02',
          max_drawdown60: '-0.03',
          average_amount20: '100000000',
        },
        reasons: ['MA20_ABOVE_MA60'],
        risk_flags: ['RULE_BASED_NOT_PROBABILITY'],
        state: 'entry_condition_met',
        state_reason: 'ENTRY_BAND_REACHED',
        quote: {
          price: '10',
          quote_at: at(-1000),
          received_at: at(-1000),
          fresh_until: at(179000),
          snapshot_expires_at: at(329000),
          source_id: 'test-source',
          clock_policy: 'strict-source-clock/v1',
        },
        state_valid_until: at(179000),
      },
    ],
  };
}
const response = (value: unknown) =>
  new Response(JSON.stringify(value), {
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
  });
// Closed browser DTO only. This is never registered as real research/source evidence.
function publicFixture(now = Date.now()) {
  const value = fixture(now);
  value.analysis!.public_eligible = true;
  value.candidates[0].instrument_id = 'STOCK:SH.600001';
  return value;
}
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  storage.rows = [];
});

describe('closed opportunity contract', () => {
  it('rejects out-of-band current prices, duplicate candidate IDs and submillisecond clock overrun', () => {
    let value = fixture();
    value.candidates[0].quote!.price = '20';
    expect(() => parseOpportunities(value)).toThrow();
    value = fixture();
    value.analysis!.coverage = {
      universe_count: 2,
      evaluated_count: 2,
      eligible_count: 2,
      insufficient_count: 0,
      excluded_count: 0,
    };
    value.candidates.push({ ...value.candidates[0], instrument_id: 'TEST:SH.600002', rank: 2 });
    expect(() => parseOpportunities(value)).toThrow();
    value = fixture();
    const quote = value.candidates[0].quote!;
    quote.clock_policy = 'source-clock-skew-60s/v1';
    quote.quote_at = new Date(Date.parse(quote.received_at) + 60_000)
      .toISOString()
      .replace('Z', '001Z');
    expect(() => parseOpportunities(value)).toThrow();
    value = fixture();
    value.candidates[0].quote!.fresh_until = value.candidates[0].quote!.fresh_until.replace(
      'Z',
      '001Z',
    );
    expect(() => parseOpportunities(value)).toThrow();
  });
  it('admits explicit unavailable and independently counts insufficient inputs', () => {
    expect(parseOpportunities(fixture()).analysis?.coverage.insufficient_count).toBe(1);
    expect(
      parseOpportunities({
        contract: 'opportunities/v1',
        checked_at: new Date().toISOString(),
        status: 'not_ready',
        reason_code: 'UNCONFIGURED',
        analysis: null,
        candidates: [],
      }).candidates,
    ).toEqual([]);
  });
  it('rejects leaked fields, duplicates, fake numeric prices and incomplete current conditions', () => {
    for (const change of [
      (v: Opportunities) => Object.assign(v, { private_path: 'secret' }),
      (v: Opportunities) => v.candidates.push(v.candidates[0]),
      (v: Opportunities) => Object.assign(v.candidates[0], { reference_close: 10 }),
      (v: Opportunities) => {
        v.candidates[0].quote = null;
      },
      (v: Opportunities) => {
        v.candidates[0].state_valid_until = null;
      },
      (v: Opportunities) => {
        v.analysis!.coverage.excluded_count = 1;
      },
      (v: Opportunities) => {
        v.candidates[0].invalidation_below = '11';
      },
    ]) {
      const value = fixture();
      change(value);
      expect(() => parseOpportunities(value)).toThrow();
    }
  });
  it('keeps history bounded and refuses duplicate frozen identities', () => {
    const item = { ...fixture().analysis!, candidate_count: 1 };
    const value = {
      contract: 'opportunities-history/v1',
      checked_at: new Date().toISOString(),
      items: [item],
      has_more: false,
    };
    expect(parseOpportunityHistory(value).items).toHaveLength(1);
    expect(() => parseOpportunityHistory({ ...value, items: [item, item] })).toThrow();
  });
});
it('reads only the bound public GET without credentials and rejects cacheable data', async () => {
  const fetcher = vi.fn<typeof fetch>(async () => response(publicFixture()));
  vi.stubGlobal('fetch', fetcher);
  const signal = new AbortController().signal;
  await getOpportunities(config, signal);
  expect(fetcher).toHaveBeenCalledWith(
    `${config.public_api_origin}/api/v1/opportunities`,
    expect.objectContaining({
      method: 'GET',
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      signal,
    }),
  );
  fetcher.mockResolvedValueOnce(
    new Response(JSON.stringify(publicFixture()), {
      headers: { 'content-type': 'application/json' },
    }),
  );
  await expect(getOpportunities(config, signal)).rejects.toThrow();
  await expect(getOpportunities(config, signal, '../private')).rejects.toThrow();
  fetcher.mockResolvedValueOnce(response(fixture()));
  await expect(getOpportunities(config, signal)).rejects.toThrow('OPPORTUNITIES_NOT_PUBLIC');
  const testIdentity = publicFixture();
  testIdentity.candidates[0].instrument_id = 'TEST:SH.600001';
  fetcher.mockResolvedValueOnce(response(testIdentity));
  await expect(getOpportunities(config, signal)).rejects.toThrow('OPPORTUNITIES_NOT_PUBLIC');
});
it('has an honest missing-data homepage with optional AI, no demo candidates or auto AI request', async () => {
  const fetcher = vi.fn(async () =>
    response({
      contract: 'opportunities/v1',
      checked_at: new Date().toISOString(),
      status: 'not_ready',
      reason_code: 'UNCONFIGURED',
      analysis: null,
      candidates: [],
    }),
  );
  vi.stubGlobal('fetch', fetcher);
  render(<OpportunityHome config={config} />);
  expect(await screen.findByText('选股数据尚未齐备')).toBeInTheDocument();
  expect(screen.queryByText('本次没有符合条件的股票')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'AI 连接' }));
  expect(screen.getByRole('heading', { name: '连接自己的 AI 工具' })).toBeInTheDocument();
  expect(screen.getByRole('combobox', { name: '本机 AI 工具' })).toHaveValue('codex');
  expect(fetcher.mock.calls).toHaveLength(1);
});
it('saves favorites only locally and keeps personal selection independent of public monitoring', async () => {
  const fetcher = vi.fn<typeof fetch>(async () => response(publicFixture()));
  vi.stubGlobal('fetch', fetcher);
  render(<OpportunityHome config={config} />);
  fireEvent.click(await screen.findByRole('button', { name: '加入观察' }));
  expect(await screen.findByRole('button', { name: '已加入观察' })).toBeInTheDocument();
  expect(storage.rows[0].instrument_id).toBe('STOCK:SH.600001');
  expect(recommendationReads(fetcher)).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: /我的观察/ }));
  expect(screen.getByText(/收藏不会增加服务器采集/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'AI 连接' }));
  expect(screen.getByText('尚未连接本机')).toBeInTheDocument();
  expect(recommendationReads(fetcher)).toHaveLength(1);
});
it('classifies a saved noncandidate without granting a quote or sending it to the AI connector', async () => {
  // The API remains the closed synthetic candidate; only this isolated local favorite
  // looks up the packaged real classification. No real research or source is registered.
  storage.rows = [
    { instrument_id: 'STOCK:SH.600519', name: '贵州茅台', added_at: new Date().toISOString() },
  ];
  const originalFavorites = JSON.stringify(storage.rows);
  const classified = getStockClassification('STOCK:SH.600519', '贵州茅台');
  expect(classified?.industry).not.toBeNull();
  expect(classified).not.toBeNull();
  const fetcher = vi.fn<typeof fetch>(async () => response(publicFixture()));
  vi.stubGlobal('fetch', fetcher);
  render(<OpportunityHome config={config} />);
  await screen.findByRole('button', { name: '加入观察' });
  fireEvent.click(screen.getByRole('button', { name: 'AI 连接' }));
  expect(screen.getByText('尚未连接本机')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /我的观察/ }));
  const row = screen.getByText('贵州茅台').closest<HTMLElement>('.opp-watch-row')!;
  expect(row).toBeInTheDocument();
  expect(within(row).getByText(/当前没有可核对的推荐/)).toBeInTheDocument();
  const tags = within(row).getByLabelText('行业与概念摘要');
  expect(within(tags).getByText(classified!.industry!.name)).toBeInTheDocument();
  expect(row.querySelector('.opp-price')).toBeNull();
  expect(within(row).queryByText('入手条件已满足')).not.toBeInTheDocument();
  const summary = row.querySelector('summary')!;
  fireEvent.click(summary);
  expect(summary.parentElement).toHaveAttribute('open');
  expect(recommendationReads(fetcher)).toHaveLength(1);
  expect(JSON.stringify(storage.rows)).toBe(originalFavorites);
  expect(Object.keys(storage.rows[0]).sort()).toEqual(['added_at', 'instrument_id', 'name']);
  fireEvent.click(screen.getByRole('button', { name: 'AI 连接' }));
  expect(screen.queryByText('贵州茅台')).not.toBeInTheDocument();
  expect(fetcher.mock.calls.every((args) => !String(args[0]).startsWith('http://127.0.0.1'))).toBe(
    true,
  );
  expect(recommendationReads(fetcher)).toHaveLength(1);
});
it('switches the header theme without remounting AI content, changing favorites or rereading data', async () => {
  const fetcher = vi.fn<typeof fetch>(async () => response(publicFixture()));
  vi.stubGlobal('fetch', fetcher);
  render(<OpportunityHome config={config} />);
  fireEvent.click(await screen.findByRole('button', { name: '加入观察' }));
  fireEvent.click(screen.getByRole('button', { name: 'AI 连接' }));
  const content = screen.getByLabelText('本机配对码');
  fireEvent.change(content, { target: { value: 'TEST-unsubmitted-pair-code' } });
  const favorites = JSON.stringify(storage.rows);
  fireEvent.click(screen.getByRole('button', { name: /切换到.*色模式/ }));
  fireEvent.click(screen.getByRole('button', { name: /切换到.*色模式/ }));
  expect(screen.getByLabelText('本机配对码')).toBe(content);
  expect(content).toHaveValue('TEST-unsubmitted-pair-code');
  expect(JSON.stringify(storage.rows)).toBe(favorites);
  expect(recommendationReads(fetcher)).toHaveLength(1);
});
it('withdraws a current entry condition at its original cutoff even before the next poll', async () => {
  vi.useFakeTimers();
  const now = Date.now();
  const value = publicFixture(now);
  value.candidates[0].state_valid_until = new Date(now + 2000).toISOString();
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => response(value)),
  );
  render(<OpportunityHome config={config} />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10);
  });
  expect(screen.getByText('入手条件已满足')).toBeInTheDocument();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2100);
  });
  expect(screen.queryByText('入手条件已满足')).not.toBeInTheDocument();
  expect(screen.getByText('等待新报价')).toBeInTheDocument();
});

it.each([
  ['network', '无法连接公开数据接口', 'OPPORTUNITIES_NETWORK'],
  ['timeout', '读取超过10秒', 'OPPORTUNITIES_TIMEOUT'],
  ['http', '公开数据接口暂时未能提供结果', 'OPPORTUNITIES_HTTP'],
  ['rejected', '返回的数据未通过完整校验', 'OPPORTUNITIES_REJECTED'],
])('offers a safe explicit recovery and fixed health link for %s', async (kind, message, code) => {
  vi.useFakeTimers();
  const fetcher = vi.fn((_url: string, options: RequestInit) => {
    if (kind === 'timeout')
      return new Promise<Response>((_resolve, reject) =>
        options.signal!.addEventListener('abort', () => reject(new Error('private detail'))),
      );
    if (kind === 'network') return Promise.reject(new Error('private detail'));
    return Promise.resolve(
      kind === 'http'
        ? new Response('private detail', { status: 403 })
        : response({ private: 'private detail' }),
    );
  });
  vi.stubGlobal('fetch', fetcher);
  render(<OpportunityHome config={config} />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(kind === 'timeout' ? 10_000 : 0);
  });
  expect(screen.getByText(new RegExp(message))).toBeInTheDocument();
  expect(screen.queryByText(/private detail/)).not.toBeInTheDocument();
  expect(screen.getByText(code)).toBeInTheDocument();
  const health = screen.getByRole('link', { name: '检查公开接口' });
  expect(health).toHaveAttribute('href', `${config.public_api_origin}/health`);
  expect(health).toHaveAttribute('target', '_blank');
  expect(health).toHaveAttribute('rel', 'noopener noreferrer');
  expect(recommendationReads(fetcher)).toHaveLength(1);
  fetcher.mockImplementationOnce(async () => response(publicFixture()));
  fireEvent.click(screen.getByRole('button', { name: '重新读取' }));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(screen.queryByText('推荐结果暂时无法读取')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '加入观察' })).toBeInTheDocument();
  expect(recommendationReads(fetcher)).toHaveLength(2);
});
