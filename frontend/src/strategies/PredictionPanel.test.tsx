import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PredictionPanel, ReleasePredictions } from './PredictionPanel';
import { jsonResponse } from '../market/api.test-support';
import { createPredictionTestService, realPredictionFixture } from './prediction.test-support';
import type { PredictionPage } from './prediction-api';
import { ORIGINAL_PREDICTION_USE_REVIEW } from './prediction-use-review';

afterEach(() => vi.unstubAllGlobals());
function setup(service = createPredictionTestService()) {
  vi.stubGlobal('fetch', service.fetch);
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <PredictionPanel releases={service.state.releases} />
    </QueryClientProvider>,
  );
  return service;
}
describe('pinned prediction cohorts', () => {
  it.each(['formal', 'backfill'] as const)(
    'supports a fixed readonly %s scope without selector or other-scope reads',
    async (fixedScope) => {
      const service = createPredictionTestService();
      vi.stubGlobal('fetch', service.fetch);
      render(
        <QueryClientProvider
          client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
        >
          <ReleasePredictions release={service.release} fixedScope={fixedScope} />
        </QueryClientProvider>,
      );
      await screen.findByLabelText('完整预测快照统计');
      expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
      expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
      expect(service.calls.every((call) => call.scope === fixedScope)).toBe(true);
      expect(screen.getByText(/固定记录类型/)).toHaveTextContent(
        fixedScope === 'formal' ? '正式预测' : '历史回填',
      );
      await userEvent.click(screen.getByRole('button', { name: '刷新整个预测记录区' }));
      await waitFor(() => expect(service.calls).toHaveLength(2));
      expect(
        service.calls.every(
          (call) => call.scope === fixedScope && call.releaseId === service.release.id,
        ),
      ).toBe(true);
    },
  );
  it.each([403, 404, 'invalid'] as const)(
    'withdraws cached prediction rows and statistics if continuation is %s',
    async (status) => {
      const service = createPredictionTestService();
      const original = service.fetch;
      service.fetch = async (input, init) =>
        new URL(String(input), 'http://localhost').searchParams.has('cursor')
          ? status === 'invalid'
            ? new Response('not-json')
            : new Response('<html>PRIVATE</html>', { status })
          : original(input, init);
      setup(service);
      await screen.findByText('52.38%');
      await userEvent.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
      expect(await screen.findByRole('heading', { name: '预测记录读取失败' })).toBeVisible();
      expect(screen.queryByRole('article')).not.toBeInTheDocument();
      expect(screen.queryByLabelText('完整预测快照统计')).not.toBeInTheDocument();
      expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
      expect(screen.queryByText('PRIVATE')).not.toBeInTheDocument();
    },
  );
  it('also withdraws a successful malformed continuation DTO instead of retaining old scoring', async () => {
    const service = createPredictionTestService();
    const original = service.fetch;
    service.fetch = async (input, init) =>
      new URL(String(input), 'http://localhost').searchParams.has('cursor')
        ? jsonResponse({})
        : original(input, init);
    setup(service);
    await screen.findByText('52.38%');
    await userEvent.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
    await screen.findByRole('heading', { name: '预测记录读取失败' });
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('完整预测快照统计')).not.toBeInTheDocument();
  });
  it('does not request or score old observation-only releases', async () => {
    const service = createPredictionTestService();
    delete service.release.config.prediction_target;
    setup(service);
    expect(screen.getByRole('heading', { name: '此版本仅做趋势观察' })).toBeVisible();
    expect(service.calls).toHaveLength(0);
    expect(screen.queryByText('命中率')).not.toBeInTheDocument();
  });
  it('keeps full-cohort totals while appending deduplicated rows with the same opaque context', async () => {
    const service = setup();
    const user = userEvent.setup();
    await screen.findByText('52.38%');
    expect(screen.getByLabelText('完整预测快照统计')).toHaveTextContent('总记录25');
    expect(screen.getAllByRole('article')).toHaveLength(20);
    expect(screen.getByText(/尚未成熟 1 · 到期待评估 1 · 缺失 1 · 异常 1/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(25));
    expect(service.calls[1]).toMatchObject({
      context: `opaque:${service.release.id}:formal:1`,
      cursor: 'opaque-next',
    });
    expect(screen.getByText('52.38%')).toBeVisible();
  });
  it('distinguishes zero hit rate from unavailable evaluation', async () => {
    const service = createPredictionTestService();
    service.state.summary = { ...service.summary, hits: 0, hit_rate: '0' };
    setup(service);
    expect(await screen.findByText('0.00%')).toBeVisible();
    const row = within(screen.getByRole('article', { name: '预测记录 prediction-3' }));
    expect(row.getByText('未计分')).toBeVisible();
    expect(row.getAllByText('—')).toHaveLength(2);
  });
  it('shows no score when there are zero valid samples, rather than zero percent', async () => {
    const service = createPredictionTestService();
    service.state.rows = service.rows.slice(0, 4);
    service.state.summary = {
      ...service.summary,
      total: 4,
      matured: 3,
      valid: 0,
      hits: 0,
      hit_rate: null,
    };
    setup(service);
    await screen.findByText('0 / 0 有效样本');
    expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
    expect(screen.getByText(/有效样本不足 30/)).toBeVisible();
  });
  it('always identifies date groups without inferring independence or significance for larger non-overlapping cohorts', async () => {
    const service = createPredictionTestService();
    service.state.summary = {
      ...service.summary,
      total: 40,
      matured: 40,
      valid: 40,
      unassessable: 0,
      pending: 0,
      awaiting_evaluation: 0,
      missing: 0,
      anomalous: 0,
      hits: 20,
      hit_rate: '0.5',
      small_sample: false,
      decision_date_groups: 40,
      overlapping_horizons: false,
    };
    setup(service);
    expect(await screen.findByText(/40 个决策日期组/)).toBeVisible();
    expect(screen.getByText(/日期分组不等同独立样本数量/)).toBeVisible();
    expect(screen.getByText(/不自动推断统计显著性/)).toBeVisible();
    expect(screen.queryByText(/有效样本不足 30|观察样本较少/)).not.toBeInTheDocument();
  });
  it('discards a delayed formal response when switching scope', async () => {
    const service = createPredictionTestService();
    let resolve: (() => void) | undefined;
    const gate = new Promise<void>((done) => {
      resolve = done;
    });
    const original = service.fetch;
    service.fetch = async (input, init) => {
      if (String(input).includes('scope=formal')) await gate;
      return original(input, init);
    };
    setup(service);
    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: '历史回填' }));
    expect(await screen.findByText('100.00%')).toBeVisible();
    await act(async () => resolve!());
    expect(screen.getByRole('article', { name: '预测记录 backfill-prediction-5' })).toBeVisible();
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
    expect(service.calls.find((item) => item.scope === 'formal')?.signal?.aborted).toBe(true);
  });
  it('clears the previous version statistics while another release request is delayed', async () => {
    const service = createPredictionTestService();
    const second = { ...structuredClone(service.release), id: 'release-second', version: 2 };
    service.state.releases.push(second);
    let resolve: (() => void) | undefined;
    const gate = new Promise<void>((done) => {
      resolve = done;
    });
    const original = service.fetch;
    service.fetch = async (input, init) => {
      if (String(input).includes('release-second')) await gate;
      return original(input, init);
    };
    setup(service);
    await screen.findByText('52.38%');
    await userEvent.selectOptions(screen.getByLabelText('预测发布版本'), second.id);
    expect(screen.getByRole('heading', { name: '正在读取预测记录' })).toBeVisible();
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    await act(async () => resolve!());
    expect(await screen.findByText('52.38%')).toBeVisible();
    expect(service.calls.at(-1)?.releaseId).toBe(second.id);
  });
  it('refreshes the entire context and reads historical evaluation revisions in place', async () => {
    const service = setup();
    const user = userEvent.setup();
    await screen.findByText('52.38%');
    const row = within(screen.getByRole('article', { name: '预测记录 prediction-5' }));
    await user.click(row.getByText('展开解释、时点与来源'));
    await user.click(row.getByText('查看评估修订记录'));
    expect(await row.findByText('评估 v2 · 已评估 · 命中')).toBeVisible();
    await user.click(row.getByRole('button', { name: '再读取 20 条评估修订' }));
    expect(await row.findByText('评估 v1 · 已评估 · 未命中')).toBeVisible();
    expect(
      service.calls
        .filter((item) => item.path.endsWith('/evaluations'))
        .every((item) => item.context === `opaque:${service.release.id}:formal:1`),
    ).toBe(true);
    service.state.generation = 2;
    service.state.rows = [];
    service.state.summary = Object.fromEntries(
      Object.entries(service.summary).map(([key, value]) => [
        key,
        typeof value === 'number' ? 0 : key === 'hit_rate' ? null : false,
      ]),
    ) as PredictionPage['summary'];
    await user.click(screen.getByRole('button', { name: '刷新整个预测记录区' }));
    expect(await screen.findByRole('heading', { name: '暂无此类预测记录' })).toBeVisible();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
  });
  it('retries a failed page without replacing existing records or inventing scores', async () => {
    const service = setup();
    const user = userEvent.setup();
    await screen.findByText('52.38%');
    service.state.failMore = true;
    await user.click(screen.getByRole('button', { name: '再读取 20 条预测记录' }));
    expect(await screen.findByRole('heading', { name: '更多预测记录读取失败' })).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(20);
    service.state.failMore = false;
    await user.click(screen.getByRole('button', { name: '重试此区块' }));
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(25));
  });
  it('labels real formal and backfill scopes without claiming an empty cohort has issued predictions', async () => {
    // Metadata-only synthetic UI contract: no real price or prediction is fabricated.
    const service = createPredictionTestService();
    service.release.config.instrument_ids = ['XSHG:510300'];
    service.state.rows = [];
    service.state.summary = {
      total: 0,
      matured: 0,
      valid: 0,
      unassessable: 0,
      pending: 0,
      awaiting_evaluation: 0,
      missing: 0,
      anomalous: 0,
      hits: 0,
      hit_rate: null,
      small_sample: true,
      decision_date_groups: 0,
      overlapping_horizons: false,
    };
    service.state.issuance = {
      status: 'blocked',
      reason_code: 'REAL_PREDICTION_NOT_APPROVED',
      checked_at: '2026-09-16T17:00:00+08:00',
    };
    setup(service);
    expect(await screen.findByText('真实行情 · 正式预测范围')).toBeVisible();
    expect(screen.getByRole('heading', { name: '暂无此类预测记录' })).toBeVisible();
    expect(screen.getByText(/空列表不表示已获发行许可/)).toBeVisible();
    const gate = within(screen.getByLabelText('当前发行门禁快照'));
    expect(gate.getByText('新发行受限')).toBeVisible();
    expect(gate.getByText(/真实来源尚未取得独立正式预测许可/)).toBeVisible();
    await userEvent.click(gate.getByText('发行门禁检查时点与原因'));
    expect(gate.getByText(/2026-09-16 09:00 UTC/)).toBeVisible();
    expect(gate.getByText(/独立于统计截止/)).toBeVisible();
    expect(screen.getByText(/统计快照 2026-09-16 08:00 UTC/)).toBeVisible();
    expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: '历史回填' }));
    expect(await screen.findByText('真实行情 · 历史补算范围')).toBeVisible();
    expect(screen.getByText(/真实价格不等于当时已发出预测/)).toBeVisible();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
  });
  it('shows not-checked issuance as a separate read snapshot, not a ready or online assertion', async () => {
    setup();
    const gate = within(await screen.findByLabelText('当前发行门禁快照'));
    expect(gate.getByText('发行资格未核验')).toBeVisible();
    expect(gate.getByText(/本次读取未确认正式发行所需的窗口与封存输入/)).toBeVisible();
    await userEvent.click(gate.getByText('发行门禁检查时点与原因'));
    expect(gate.getByText(/不证明后台在线、已发行或已成交/)).toBeVisible();
    expect(screen.getByText('52.38%')).toBeVisible();
  });
  it('expands source roles and review evidence in place with only safe HTTPS links', async () => {
    const service = createPredictionTestService();
    const source = service.rows[0].source_refs[0];
    source.evidence_refs = [
      'https://www.baostock.com/mainContent?file=stockKData.md',
      'docs/acceptance-predictions.md',
      'javascript:alert(1)',
      'https://user:secret@example.com/review',
      'http://example.com/review',
    ];
    service.rows[0].source_refs.push({
      ...structuredClone(source),
      role: 'maturity',
      reviewed_at: '2026-09-02T16:00:00+08:00',
    });
    setup(service);
    const row = within(await screen.findByRole('article', { name: '预测记录 prediction-1' }));
    await userEvent.click(row.getByText('展开解释、时点与来源'));
    const sources = within(row.getByLabelText('预测来源审核引用'));
    expect(sources.getByText('发行输入 · synthetic-prediction-source')).toBeVisible();
    expect(sources.getByText('到期评价 · synthetic-prediction-source')).toBeVisible();
    expect(sources.getByText(/2026-09-02 08:00 UTC/)).toBeVisible();
    expect(sources.getAllByRole('link')).toHaveLength(2);
    expect(sources.getAllByRole('link')[0]).toHaveAttribute('rel', 'noopener noreferrer');
    expect(sources.queryByRole('link', { name: 'javascript:alert(1)' })).not.toBeInTheDocument();
    expect(
      sources.queryByRole('link', { name: 'docs/acceptance-predictions.md' }),
    ).not.toBeInTheDocument();
    expect(sources.getAllByText('javascript:alert(1)')).toHaveLength(2);
    expect(sources.getAllByText('https://user:secret@example.com/review')).toHaveLength(2);
    expect(service.calls.filter((call) => !call.path.includes('/releases/'))).toEqual([]);
  });
  it('disables denied exports before any download probe and keeps missing sources explicitly unknown', async () => {
    const service = createPredictionTestService();
    service.rows[0].source_refs = [];
    service.rows[0].export_permission = {
      allowed: false,
      reason_code: 'DERIVED_EXPORT_NOT_ALLOWED',
    };
    setup(service);
    const row = within(await screen.findByRole('article', { name: '预测记录 prediction-1' }));
    await userEvent.click(row.getByText('展开解释、时点与来源'));
    const json = row.getByRole('button', { name: '下载本条 JSON' });
    const csv = row.getByRole('button', { name: '下载本条 CSV' });
    expect(json).toBeDisabled();
    expect(csv).toBeDisabled();
    expect(row.getByText(/不会通过下载试探权限/)).toBeVisible();
    expect(row.getByText(/来源审核信息尚未记录/)).toBeVisible();
    await userEvent.click(json);
    await userEvent.click(csv);
    expect(service.calls.some((call) => call.path.endsWith('/export'))).toBe(false);
  });
  it('labels explicit fixture null in the original expansion without claiming a real review', async () => {
    const service = setup();
    const row = within(await screen.findByRole('article', { name: '预测记录 prediction-1' }));
    expect(row.getByText('合成夹具：未绑定真实用途复核')).not.toBeVisible();
    await userEvent.click(row.getByText('展开解释、时点与来源'));
    expect(row.getByText('合成夹具：未绑定真实用途复核')).toBeVisible();
    expect(row.queryByLabelText('本条用途复核')).not.toBeInTheDocument();
    expect(row.queryByText('查看完整用途复核与原文回执')).not.toBeInTheDocument();
    expect(service.calls).toHaveLength(1);
  });
  it('keeps the frozen review summary and complete original receipts on the same page without new reads', async () => {
    const service = setup(createPredictionTestService(realPredictionFixture()));
    const record = await screen.findByRole('article', {
      name: '预测记录 current-reviewed-prediction-1',
    });
    const row = within(record);
    expect(row.getByText('本条已冻结用途复核 · 个人本地方向研究')).not.toBeVisible();
    await userEvent.click(row.getByText('展开解释、时点与来源'));
    const review = within(row.getByLabelText('本条用途复核'));
    expect(review.getByText('本条已冻结用途复核 · 个人本地方向研究')).toBeVisible();
    expect(review.getByText('XSHG:510300 · 2026 年 · 4 份官方原文回执')).toBeVisible();
    expect(review.getByText(/此复核不是官方授权函/)).toBeVisible();
    expect(
      review.getByText(/不包含公开托管、再分发、衍生导出、商业使用、下单或模拟执行/),
    ).toBeVisible();
    expect(review.getByText(ORIGINAL_PREDICTION_USE_REVIEW.review_hash)).not.toBeVisible();
    await userEvent.click(review.getByText('查看完整用途复核与原文回执'));
    const payload = ORIGINAL_PREDICTION_USE_REVIEW.payload;
    for (const original of [
      ORIGINAL_PREDICTION_USE_REVIEW.review_hash,
      payload.contract,
      payload.reviewed_at,
      payload.source_id,
      payload.source_evidence_hash,
      payload.purpose,
      payload.basis,
      payload.remaining_ambiguity,
      '2026-10-26T09:30:00.123456+00:00',
    ]) {
      expect(review.getByText(original)).toBeVisible();
    }
    expect(review.getByText('无')).toBeVisible();
    expect(review.getByText(/personal_local_only: true/)).toHaveTextContent(
      Object.entries(payload.scope)
        .map(([name, allowed]) => `${name}: ${String(allowed)}`)
        .join(' · '),
    );
    const receipts = within(review.getByRole('list', { name: '用途复核原文回执' }));
    expect(receipts.getAllByRole('listitem')).toHaveLength(4);
    for (const document of payload.documents) {
      expect(receipts.getByText(document.name)).toBeVisible();
      expect(receipts.getByText(`${document.method} · ${document.byte_length} 字节`)).toBeVisible();
      expect(receipts.getByText(document.received_at)).toBeVisible();
      expect(receipts.getByText(document.sha256)).toBeVisible();
      expect(receipts.getByRole('link', { name: document.url })).toHaveAttribute(
        'href',
        document.url,
      );
    }
    expect(row.getByRole('button', { name: '下载本条 JSON' })).toBeDisabled();
    expect(row.getByRole('button', { name: '下载本条 CSV' })).toBeDisabled();
    expect(service.calls).toHaveLength(1);
    expect(window.location.pathname).toBe('/');
    await userEvent.click(review.getByText('查看完整用途复核与原文回执'));
    await userEvent.click(review.getByText('查看完整用途复核与原文回执'));
    expect(service.calls).toHaveLength(1);
  });
});
