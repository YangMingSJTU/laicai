import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { attachHostJournalRegistration } from '../platform/host-journal-export-registration';
import { ReleasePredictions } from './PredictionPanel';
import { exportPrediction } from './prediction-api';
import { createPredictionTestService, predictionExportFixture } from './prediction.test-support';

vi.mock('./prediction-api', async (original) => ({
  ...(await original<typeof import('./prediction-api')>()),
  exportPrediction: vi.fn(),
}));
const clients: QueryClient[] = [];
let clicks: { name: string; connected: boolean }[];
beforeEach(() => {
  clicks = [];
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  vi.stubGlobal(
    'URL',
    Object.assign(class extends URL {}, {
      createObjectURL: vi.fn(() => 'blob:prediction'),
      revokeObjectURL: vi.fn(),
    }),
  );
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    clicks.push({ name: this.download, connected: this.isConnected });
  });
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.mocked(exportPrediction).mockReset();
});
function deferred() {
  let resolve!: (body: Blob) => void;
  const promise = new Promise<Blob>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
function body() {
  return attachHostJournalRegistration(
    new Blob(['unit-only-body']),
    new Headers({
      'X-Laicai-Host-Journal-ID': 'a'.repeat(32),
      'X-Laicai-Host-Journal-Status': 'recorded',
    }),
  );
}
async function setup() {
  const service = createPredictionTestService(predictionExportFixture());
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const view = render(
    <QueryClientProvider client={client}>
      <ReleasePredictions release={service.release} />
    </QueryClientProvider>,
  );
  const article = (await screen.findAllByRole('article'))[0];
  fireEvent.click(within(article).getByText('展开解释、时点与来源'));
  return {
    ...view,
    service,
    article,
    json: () => within(article).getByRole('button', { name: '下载本条 JSON' }),
  };
}
describe('prediction file side effects belong to the current visible record', () => {
  it('accepts only explicit clicks, preserves filename and reports registration separately from a disk save', async () => {
    const blob = body();
    vi.mocked(exportPrediction).mockResolvedValue(blob);
    const { article, json, service } = await setup();
    expect(exportPrediction).not.toHaveBeenCalled();
    fireEvent.click(json());
    fireEvent.click(json());
    await waitFor(() => expect(clicks).toHaveLength(1));
    expect(exportPrediction).toHaveBeenCalledOnce();
    expect(vi.mocked(exportPrediction).mock.calls[0][0]).toEqual(service.release);
    expect(vi.mocked(exportPrediction).mock.calls[0][5]).toBeInstanceOf(AbortSignal);
    expect(clicks[0]).toEqual({ name: `prediction-${service.rows[0].id}.json`, connected: true });
    expect(URL.createObjectURL).toHaveBeenCalledExactlyOnceWith(blob);
    const feedback = within(article).getByText(/服务端已准备本次导出正文/);
    expect(feedback).toHaveTextContent('本机操作登记已确认（原件已核验）');
    expect(feedback).toHaveTextContent('这不证明文件已保存到磁盘');
    expect(document.querySelector('a[download]')).toBeNull();
  });
  it.each(['unmount', 'context', 'hide'] as const)(
    'aborts on %s and ignores an already-registered late Blob',
    async (change) => {
      const gate = deferred();
      vi.mocked(exportPrediction).mockReturnValue(gate.promise);
      const view = await setup();
      fireEvent.click(view.json());
      const signal = vi.mocked(exportPrediction).mock.calls[0][5]!;
      if (change === 'unmount') view.unmount();
      if (change === 'context')
        fireEvent.click(screen.getByRole('button', { name: '刷新整个预测记录区' }));
      if (change === 'hide') {
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
        fireEvent(document, new Event('visibilitychange'));
      }
      expect(signal.aborted).toBe(true);
      await act(async () => gate.resolve(body()));
      expect(clicks).toHaveLength(0);
      expect(URL.createObjectURL).not.toHaveBeenCalled();
      expect(screen.queryByText(/本机操作登记已确认/)).toBeNull();
    },
  );
  it('an old completion cannot clear a new reader after hiding and returning', async () => {
    const old = deferred(),
      next = deferred();
    vi.mocked(exportPrediction).mockReturnValueOnce(old.promise).mockReturnValueOnce(next.promise);
    const view = await setup();
    fireEvent.click(view.json());
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    fireEvent(document, new Event('visibilitychange'));
    fireEvent.click(view.json());
    await act(async () => old.resolve(body()));
    expect(clicks).toHaveLength(0);
    expect(view.json()).toBeDisabled();
    expect(within(view.article).getByText('正在核验并准备导出正文…')).toBeVisible();
    await act(async () => next.resolve(body()));
    expect(clicks).toHaveLength(1);
    expect(view.json()).toBeEnabled();
  });
  it('clears admitted receipt and revokes its original URL when hidden', async () => {
    vi.mocked(exportPrediction).mockResolvedValue(body());
    const view = await setup();
    fireEvent.click(view.json());
    await waitFor(() => expect(clicks).toHaveLength(1));
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.queryByText(/本机操作登记已确认/)).toBeNull();
    expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:prediction');
  });
});
