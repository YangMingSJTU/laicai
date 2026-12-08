import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { PredictionFocus } from './PredictionFocus';
import { createPredictionTestService, realPredictionFixture } from './prediction.test-support';
import type { PredictionScope } from './prediction-api';

const clients: QueryClient[] = [];
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
function setup(
  scope: PredictionScope = 'formal',
  mode: 'fixture' | 'real' = 'fixture',
  service = createPredictionTestService(),
  detail?: () => Response | Promise<Response>,
) {
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    return url.pathname === `/api/v1/strategies/releases/${service.release.id}`
      ? (detail?.() ?? jsonResponse(service.release))
      : service.fetch(input, init);
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (releaseId = service.release.id, nextScope = scope) => (
    <QueryClientProvider client={client}>
      <PredictionFocus
        key={`${releaseId}:${nextScope}:${mode}`}
        releaseId={releaseId}
        scope={nextScope}
        mode={mode}
      />
    </QueryClientProvider>
  );
  const view = render(tree());
  return {
    ...view,
    fetch,
    client,
    service,
    rerenderTarget: (id: string, nextScope = scope) => view.rerender(tree(id, nextScope)),
  };
}
describe('exact readonly prediction focus', () => {
  it('reads an archived exact release and formal records, never a list or draft editor', async () => {
    const service = createPredictionTestService();
    service.release.archived = true;
    service.release.lifecycle.archived = true;
    window.history.replaceState(
      null,
      '',
      `/?page=strategies&prediction_release=${service.release.id}&prediction_scope=formal&prediction_mode=fixture`,
    );
    const { fetch } = setup('formal', 'fixture', service);
    await screen.findByText('52.38%');
    expect(screen.getByText(/已归档（只读）/)).toBeVisible();
    expect(screen.getByRole('link', { name: '返回策略工作区' })).toHaveAttribute(
      'href',
      '/?page=strategies',
    );
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /发布|保存|运行策略|复制/ }),
    ).not.toBeInTheDocument();
    expect(
      fetch.mock.calls.every(
        ([input, init]) =>
          (!init?.method || init.method === 'GET') &&
          !String(input).includes('/drafts') &&
          !String(input).includes('/releases?'),
      ),
    ).toBe(true);
    expect(screen.getByText(/提醒所列预测不一定在首屏/)).not.toBeVisible();
    const callsBeforeExpansion = fetch.mock.calls.length;
    fireEvent.click(screen.getByText('版本、范围与发行门禁', { exact: true }));
    expect(screen.getByText(/提醒所列预测不一定在首屏/)).toBeVisible();
    expect(screen.getByText(service.release.id, { exact: true })).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(callsBeforeExpansion);
  });
  it('keeps an exact backfill context after refresh, without reading formal records', async () => {
    const { service } = setup('backfill');
    await screen.findByText('100.00%');
    service.state.generation = 2;
    fireEvent.click(screen.getByRole('button', { name: '刷新整个预测记录区' }));
    await waitFor(() => expect(service.calls).toHaveLength(2));
    expect(
      service.calls.every(
        (call) => call.scope === 'backfill' && call.releaseId === service.release.id,
      ),
    ).toBe(true);
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
  });
  it('does not issue or score predictions for a release with no configured target', async () => {
    const service = createPredictionTestService();
    delete service.release.config.prediction_target;
    const { fetch } = setup('formal', 'fixture', service);
    await screen.findByRole('heading', { name: '此版本仅做趋势观察' });
    expect(fetch.mock.calls).toHaveLength(1);
    expect(service.calls).toHaveLength(0);
  });
  it.each([
    { mode: 'fixture', identity: 'XSHG:510300' },
    { mode: 'real', identity: 'TEST:PREDICTION' },
    { mode: 'fixture', identity: 'invalid identity' },
  ] as const)('rejects $mode/$identity before any prediction GET', async ({ mode, identity }) => {
    const service = createPredictionTestService();
    service.release.config.instrument_ids = [identity];
    const { fetch } = setup('formal', mode, service);
    await screen.findByRole('heading', { name: '策略版本范围不匹配' });
    expect(fetch.mock.calls).toHaveLength(1);
    expect(service.calls).toHaveLength(0);
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
  });
  it('reads the independent current reviewed wire fixture only for an explicit real request', async () => {
    const service = createPredictionTestService(realPredictionFixture());
    setup('formal', 'real', service);
    await screen.findByText('52.38%');
    expect(screen.getByText('真实行情 · 正式预测范围')).toBeVisible();
    expect(screen.queryByText('合成夹具预测 · 非真实市场结果')).not.toBeInTheDocument();
  });
  it('keeps only compact identity and gate verdict visible while complete original context expands in place', async () => {
    const service = createPredictionTestService(realPredictionFixture());
    const { fetch, container } = setup('formal', 'real', service);
    await screen.findByText('52.38%');
    const identity = within(container.querySelector('.pr-focused-identity') as HTMLElement);
    expect(identity.getByText('真实行情 · 正式预测范围')).toBeVisible();
    expect(identity.getByText('发行资格未核验')).toBeVisible();
    expect(identity.getByText('XSHG:510300')).toBeVisible();
    const summary = screen.getByText('版本、范围与发行门禁', { exact: true });
    const disclosure = summary.closest('details')!;
    expect(disclosure).not.toHaveAttribute('open');
    expect(screen.getByText(service.release.id, { exact: true })).not.toBeVisible();
    expect(screen.getByText(/空列表不表示已获发行许可/)).not.toBeVisible();
    const before = fetch.mock.calls.length;
    fireEvent.click(summary);
    expect(disclosure).toHaveAttribute('open');
    expect(screen.getByText(service.release.id, { exact: true })).toBeVisible();
    expect(screen.getByText(/空列表不表示已获发行许可/)).toBeVisible();
    expect(screen.getByText(/真实记录范围 · 不代表已获新预测发行许可/)).toBeVisible();
    const gate = within(screen.getByLabelText('当前发行门禁快照'));
    expect(gate.getByText(/本次读取未确认正式发行所需的窗口与封存输入/)).toBeVisible();
    fireEvent.click(gate.getByText('发行门禁检查时点与原因'));
    expect(gate.getByText(/不证明后台在线、已发行或已成交/)).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(before);
    expect(service.calls).toHaveLength(1);
    const record = screen.getAllByRole('article')[0];
    const preview = screen.getByRole('region', { name: '当前封存输入核对' });
    expect(record.compareDocumentPosition(preview) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
  });
  it('does not supply a current review when a real record has no frozen binding', async () => {
    const service = createPredictionTestService(realPredictionFixture());
    service.state.rows = service.state.rows.map((row) => ({ ...row, use_review: null }));
    setup('formal', 'real', service);
    await screen.findByRole('heading', { name: '预测记录读取失败' });
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
    expect(service.calls).toHaveLength(1);
  });
  it.each([403, 404, 'invalid'] as const)(
    'rejects exact release %s without guessing a successful target',
    async (status) => {
      const { service, fetch } = setup(
        'formal',
        'fixture',
        createPredictionTestService(),
        () =>
          new Response('<html>PRIVATE_TOKEN</html>', {
            status: status === 'invalid' ? 200 : status,
          }),
      );
      await screen.findByRole('heading', { name: '指定策略版本不可读取' });
      expect(service.calls).toHaveLength(0);
      expect(fetch.mock.calls).toHaveLength(1);
      expect(screen.queryByText(/PRIVATE_TOKEN/)).not.toBeInTheDocument();
    },
  );
  it('withdraws old records on a denied release refresh including malformed body', async () => {
    let denied = false;
    const service = createPredictionTestService();
    const { client } = setup('formal', 'fixture', service, () =>
      denied ? new Response('', { status: 403 }) : jsonResponse(service.release),
    );
    await screen.findByText('52.38%');
    denied = true;
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['prediction-focus', service.release.id] });
    });
    await screen.findByRole('heading', { name: '指定策略版本不可读取' });
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
  });
  it('rejects a foreign release acknowledgement before predictions', async () => {
    const service = createPredictionTestService();
    const foreign = structuredClone(service.release);
    foreign.id = '20000000-0000-4000-8000-000000000001';
    foreign.instance.release_id = foreign.id;
    foreign.lifecycle.release_id = foreign.id;
    setup('formal', 'fixture', service, () => jsonResponse(foreign));
    await screen.findByRole('heading', { name: '指定策略版本不可读取' });
    expect(service.calls).toHaveLength(0);
  });
  it('aborts delayed exact-release reads when switching target and ignores their late result', async () => {
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>((done) => {
      resolve = done;
    });
    const { service, fetch, rerenderTarget } = setup(
      'formal',
      'fixture',
      createPredictionTestService(),
      () => pending,
    );
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    const signal = fetch.mock.calls[0][1]?.signal;
    rerenderTarget('20000000-0000-4000-8000-000000000001');
    await screen.findByRole('heading', { name: '指定策略版本不可读取' });
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      resolve(jsonResponse(service.release));
    });
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(service.calls).toHaveLength(0);
  });
  it('aborts delayed prediction reads on fixed-scope navigation without keeping old scoring', async () => {
    const service = createPredictionTestService();
    const original = service.fetch;
    let resolve!: () => void;
    const gate = new Promise<void>((done) => {
      resolve = done;
    });
    let signal: AbortSignal | null | undefined;
    service.fetch = async (input, init) => {
      if (String(input).includes('scope=formal')) {
        signal = init?.signal;
        await gate;
      }
      return original(input, init);
    };
    const view = setup('formal', 'fixture', service);
    await waitFor(() => expect(signal).toBeDefined());
    view.rerenderTarget(service.release.id, 'backfill');
    await screen.findByText('100.00%');
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      resolve();
    });
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
    expect(screen.getAllByRole('article')).toHaveLength(1);
  });
});
