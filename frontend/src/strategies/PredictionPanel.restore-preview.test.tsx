import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ReadonlyReleasePredictions } from './PredictionPanel';
import { createPredictionTestService, predictionExportFixture } from './prediction.test-support';

const preview = vi.hoisted(() => ({ active: false }));
vi.mock('../platform/restore-preview-mode', async (original) => ({
  ...(await original<typeof import('../platform/restore-preview-mode')>()),
  get restorePreviewMode() {
    return preview.active;
  },
}));
const createDescriptor = Object.getOwnPropertyDescriptor(URL, 'createObjectURL');
const revokeDescriptor = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL');
const create = vi.fn(() => 'blob:prediction-test');
const revoke = vi.fn();
const clients: QueryClient[] = [];
beforeEach(() => {
  create.mockClear();
  revoke.mockClear();
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: create });
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revoke });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});
afterEach(async () => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  // Allow the unchanged one-second object-URL cleanup to finish before
  // restoring browser methods; no production timer or test deadline changes.
  if (create.mock.calls.length) await new Promise((resolve) => window.setTimeout(resolve, 1100));
  if (createDescriptor) Object.defineProperty(URL, 'createObjectURL', createDescriptor);
  else Reflect.deleteProperty(URL, 'createObjectURL');
  if (revokeDescriptor) Object.defineProperty(URL, 'revokeObjectURL', revokeDescriptor);
  else Reflect.deleteProperty(URL, 'revokeObjectURL');
  preview.active = false;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([true, false])(
  'keeps a licensed ordinary readonly prediction export gated only by restore mode=%s',
  async (restoreMode) => {
    preview.active = restoreMode;
    const service = createPredictionTestService(predictionExportFixture());
    expect(service.rows[0].export_permission.allowed).toBe(true);
    const fetch = vi.fn(service.fetch);
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <ReadonlyReleasePredictions release={service.release} />
      </QueryClientProvider>,
    );
    const row = within(
      await screen.findByRole('article', { name: `预测记录 ${service.rows[0].id}` }),
    );
    await userEvent.click(row.getByText('展开解释、时点与来源'));
    const json = row.getByRole('button', { name: '下载本条 JSON' });
    const csv = row.getByRole('button', { name: '下载本条 CSV' });
    if (restoreMode) {
      expect(json).toBeDisabled();
      expect(csv).toBeDisabled();
      expect(row.getByText('恢复副本中的报告仅供阅读，导出已关闭。')).toBeVisible();
      await userEvent.click(json);
      await userEvent.click(csv);
      expect(fetch.mock.calls.filter(([input]) => String(input).includes('/export?'))).toHaveLength(
        0,
      );
      expect(create).not.toHaveBeenCalled();
    } else {
      expect(json).toBeEnabled();
      expect(csv).toBeEnabled();
      await userEvent.click(json);
      await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
      await userEvent.click(csv);
      await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
      const exports = fetch.mock.calls
        .filter(([input]) => String(input).includes('/export?'))
        .map(([input]) => new URL(String(input), 'http://localhost'));
      expect(exports).toHaveLength(2);
      expect(exports.map((url) => url.searchParams.get('format'))).toEqual(['json', 'csv']);
      expect(
        exports.every((url) => url.pathname === `/api/v1/predictions/${service.rows[0].id}/export`),
      ).toBe(true);
    }
  },
);
