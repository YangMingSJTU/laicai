import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { attachHostJournalRegistration } from '../platform/host-journal-export-registration';
import { exportLedger } from './accounts-api';
import { accountService } from './accounts.test-support';
import { SimulationWorkspace } from './SimulationWorkspace';

vi.mock('./accounts-api', async (original) => ({
  ...(await original<typeof import('./accounts-api')>()),
  exportLedger: vi.fn(),
}));
vi.mock('./SimulationReadiness', () => ({ SimulationReadiness: () => null }));
const clients: QueryClient[] = [];
let clicks: string[];
beforeEach(() => {
  clicks = [];
  window.history.replaceState({}, '', '/?page=simulation&simulation_scope=fixture');
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  vi.stubGlobal(
    'URL',
    Object.assign(class extends URL {}, {
      createObjectURL: vi.fn(() => 'blob:ledger'),
      revokeObjectURL: vi.fn(),
    }),
  );
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    clicks.push(this.download);
  });
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.mocked(exportLedger).mockReset();
  window.history.replaceState({}, '', '/');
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
    new Blob(['synthetic-only']),
    new Headers({
      'X-Laicai-Host-Journal-ID': 'a'.repeat(32),
      'X-Laicai-Host-Journal-Status': 'recorded',
    }),
  );
}
async function setup() {
  const service = accountService();
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  clients.push(client);
  const view = render(
    <QueryClientProvider client={client}>
      <SimulationWorkspace onBack={() => {}} />
    </QueryClientProvider>,
  );
  const controls = await screen.findByRole('group', { name: '导出账本' });
  return {
    ...view,
    service,
    controls,
    json: () => within(controls).getByRole('button', { name: '导出 JSON' }),
  };
}
describe('ledger export is owned by the admitted current account', () => {
  it('keeps filename/financial display and separately confirms preparation, never disk persistence', async () => {
    const blob = body();
    vi.mocked(exportLedger).mockResolvedValue(blob);
    const view = await setup();
    expect(exportLedger).not.toHaveBeenCalled();
    fireEvent.click(view.json());
    fireEvent.click(view.json());
    await waitFor(() => expect(clicks).toHaveLength(1));
    expect(clicks).toEqual(['account-ledger-fixture-CNY-r3.json']);
    expect(exportLedger).toHaveBeenCalledOnce();
    expect(URL.createObjectURL).toHaveBeenCalledExactlyOnceWith(blob);
    expect(within(view.controls).getByText(/服务端已准备本次导出正文/)).toHaveTextContent(
      '本机操作登记已确认（原件已核验）',
    );
    expect(within(view.controls).getByText(/这不证明文件已保存到磁盘/)).toBeVisible();
    expect(screen.getByText('89,990.00')).toBeVisible();
    expect(document.querySelector('a[download]')).toBeNull();
  });
  it.each(['unmount', 'refresh', 'hide'] as const)(
    'cancels on %s without admitting a late registered Blob',
    async (change) => {
      const gate = deferred();
      vi.mocked(exportLedger).mockReturnValue(gate.promise);
      const view = await setup();
      fireEvent.click(view.json());
      const signal = vi.mocked(exportLedger).mock.calls[0][3]!;
      if (change === 'unmount') view.unmount();
      if (change === 'refresh') fireEvent.click(screen.getByRole('button', { name: '刷新账户' }));
      if (change === 'hide') {
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
        fireEvent(document, new Event('visibilitychange'));
      }
      await waitFor(() => expect(signal.aborted).toBe(true));
      await act(async () => gate.resolve(body()));
      expect(clicks).toHaveLength(0);
      expect(URL.createObjectURL).not.toHaveBeenCalled();
      expect(screen.queryByText(/本机操作登记已确认/)).toBeNull();
    },
  );
  it('clears an admitted receipt and revokes its URL on document hiding', async () => {
    vi.mocked(exportLedger).mockResolvedValue(body());
    const view = await setup();
    fireEvent.click(view.json());
    await waitFor(() => expect(clicks).toHaveLength(1));
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.queryByText(/本机操作登记已确认/)).toBeNull();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:ledger');
  });
});
