import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DatasetPreparation } from './DatasetPreparation';
import {
  admittedPreparationFixture,
  datasetPreparationFixture,
  preparationResponse,
} from './dataset-preparation.test-support';
import {
  HISTORICAL_BACKTEST_WRITE_KEY,
  hasUnconfirmedDatasetRegistration,
} from './dataset-preparation-command';

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function setup(fetch: ReturnType<typeof vi.fn>, release = datasetPreparationFixture().release) {
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  clients.push(client);
  const selected = vi.fn();
  const tree = (owner = release, visible = true) => (
    <QueryClientProvider client={client}>
      <Activity mode={visible ? 'visible' : 'hidden'}>
        <DatasetPreparation release={owner} onRegistered={selected} />
      </Activity>
    </QueryClientProvider>
  );
  const view = render(tree());
  return {
    ...view,
    client,
    selected,
    show: (visible: boolean) => view.rerender(tree(release, visible)),
    owner: (owner: typeof release) => view.rerender(tree(owner)),
    tree,
  };
}
async function preview() {
  fireEvent.click(screen.getByRole('button', { name: '预览本地封存数据' }));
  await screen.findByRole('button', { name: '登记这份数据集' });
}
function submit() {
  fireEvent.click(screen.getByLabelText('我确认仅按这份固定范围登记，不会开始回测。'));
  fireEvent.click(screen.getByRole('button', { name: '登记这份数据集' }));
}

describe('explicit same-page reviewed dataset preparation', () => {
  it('does not read on mount and shows core amounts, dates, clocks and inline evidence after an explicit GET', async () => {
    const f = datasetPreparationFixture(),
      fetch = vi.fn().mockResolvedValue(preparationResponse(f.ready));
    const push = vi.spyOn(history, 'pushState'),
      replace = vi.spyOn(history, 'replaceState');
    setup(fetch);
    expect(fetch).not.toHaveBeenCalled();
    await preview();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.getByText('2026-02-02 — 2026-06-30')).toBeVisible();
    expect(screen.getByText('3 条')).toBeVisible();
    expect(screen.getByText('不可导出 · 不开放前瞻模拟')).toBeVisible();
    expect(screen.getAllByText(f.ready.candidate.basis.captured_from)[0]).toBeVisible();
    expect(screen.getByRole('button', { name: '登记这份数据集' })).toBeDisabled();
    await userEvent
      .setup()
      .click(screen.getByText('费用、覆盖与完整依据', { selector: 'summary' }));
    expect(screen.getByText(f.ready.review_hash)).toBeVisible();
    expect(screen.getByText(f.ready.view_context_id)).toBeVisible();
    expect(push).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
  });
  it('requires its own confirmation and only acknowledges registration, never creates a run', async () => {
    const f = datasetPreparationFixture(),
      fetch = vi
        .fn()
        .mockResolvedValueOnce(preparationResponse(f.ready))
        .mockResolvedValueOnce(preparationResponse(f.registration));
    const view = setup(fetch);
    await preview();
    submit();
    await waitFor(() => expect(view.selected).toHaveBeenCalledWith(f.registration.dataset));
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls[1][0]).toBe('/api/v1/backtests/datasets/reviewed-registration');
    expect(fetch.mock.calls[1][1]).not.toHaveProperty('signal');
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(f.request);
    expect(screen.getByText(/下一步仍需单独核对初始资金与执行假设/)).toBeVisible();
    expect(screen.queryByRole('button', { name: '创建历史回测' })).not.toBeInTheDocument();
  });
  it('honestly describes missing input without a pretend candidate or a POST', async () => {
    const f = datasetPreparationFixture(),
      fetch = vi.fn().mockResolvedValue(preparationResponse(f.noInput));
    setup(fetch);
    fireEvent.click(screen.getByRole('button', { name: '预览本地封存数据' }));
    expect(await screen.findByText(/本机尚无可用的完整封存行情/)).toBeVisible();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.queryByText('3 条')).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it('shows the actual frozen 30-minute release mismatch and never edits it', async () => {
    const f = datasetPreparationFixture();
    f.release.config.timing.delay_minutes = 30;
    const fetch = vi.fn().mockResolvedValue(
      preparationResponse({
        ...f.ready,
        state: 'blocked',
        reason_code: 'DATASET_TIMING_MISMATCH',
      }),
    );
    setup(fetch, f.release);
    fireEvent.click(screen.getByRole('button', { name: '预览本地封存数据' }));
    expect(await screen.findByText(/当前发布延迟为30分钟；不会修改原发布/)).toBeVisible();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(f.release.config.timing.delay_minutes).toBe(30);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it('pending cannot double-submit, change input, cancel its submitted POST or become a fresh preview', async () => {
    const f = datasetPreparationFixture(),
      gate = deferred<Response>();
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(preparationResponse(f.ready))
      .mockImplementationOnce(() => gate.promise);
    const view = setup(fetch);
    await preview();
    submit();
    expect(await screen.findByText(/请求已提交，离开页面不会取消/)).toBeVisible();
    expect(view.client.isMutating({ mutationKey: HISTORICAL_BACKTEST_WRITE_KEY })).toBe(1);
    const read = screen.getByRole('button', { name: '重新预览封存数据' });
    expect(read).toBeDisabled();
    fireEvent.click(read);
    expect(screen.queryByRole('button', { name: '取消登记' })).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
    view.unmount();
    await act(async () => {
      gate.resolve(preparationResponse(f.registration));
    });
    expect(view.selected).not.toHaveBeenCalled();
    expect(view.client.getMutationCache().getAll()[0].state.status).toBe('success');
    render(view.tree());
    await waitFor(() => expect(view.selected).toHaveBeenCalledTimes(1));
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it('keeps a lost acknowledgement over unmount and retries exactly the original tuple without another GET or duplicate storage write', async () => {
    const f = datasetPreparationFixture();
    let writes = 0,
      posts = 0;
    const bodies: unknown[] = [];
    const fetch = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === 'GET') return preparationResponse(f.ready);
      bodies.push(JSON.parse(String(init?.body)));
      posts++;
      if (posts === 1) {
        writes++;
        throw new TypeError('PRIVATE_LOST_RESPONSE');
      }
      return preparationResponse(f.registration);
    });
    const view = setup(fetch);
    await preview();
    submit();
    expect(await screen.findByRole('button', { name: '重试同一登记请求' })).toBeVisible();
    expect(hasUnconfirmedDatasetRegistration(view.client)).toBe(true);
    view.unmount();
    render(view.tree());
    fireEvent.click(await screen.findByRole('button', { name: '重试同一登记请求' }));
    await waitFor(() => expect(view.selected).toHaveBeenCalledTimes(1));
    expect(bodies).toEqual([f.request, f.request]);
    expect(writes).toBe(1);
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(hasUnconfirmedDatasetRegistration(view.client)).toBe(false);
    expect(screen.queryByText(/PRIVATE/)).not.toBeInTheDocument();
  });
  it('a later 403 does not erase an earlier unknown result or allow replacement by a new target', async () => {
    const f = datasetPreparationFixture(),
      fetch = vi
        .fn()
        .mockResolvedValueOnce(preparationResponse(f.ready))
        .mockRejectedValueOnce(new TypeError('LOST'))
        .mockResolvedValueOnce(
          preparationResponse({ detail: { code: 'RESEARCH_DISABLED', message: 'PRIVATE' } }, 403),
        );
    const view = setup(fetch);
    await preview();
    submit();
    fireEvent.click(await screen.findByRole('button', { name: '重试同一登记请求' }));
    expect(await screen.findByText(/该品种已停用新研究/)).toBeVisible();
    expect(hasUnconfirmedDatasetRegistration(view.client)).toBe(true);
    expect(screen.getByText('原登记结果仍未确认。')).toBeVisible();
    expect(screen.getByRole('button', { name: '重新预览封存数据' })).toBeDisabled();
    expect(screen.queryByText('3 条')).not.toBeInTheDocument();
    expect(view.selected).not.toHaveBeenCalled();
  });
  it('a confirmed ordinary rejection allows only explicit fresh preview and never displays private body text', async () => {
    const f = datasetPreparationFixture(),
      fetch = vi
        .fn()
        .mockResolvedValueOnce(preparationResponse(f.ready))
        .mockResolvedValueOnce(
          preparationResponse(
            { detail: { code: 'DATASET_PREPARATION_CHANGED', message: 'PRIVATE' } },
            409,
          ),
        );
    const view = setup(fetch);
    await preview();
    submit();
    expect(await screen.findByText(/原封存输入已不匹配/)).toBeVisible();
    expect(screen.queryByRole('button', { name: '重试同一登记请求' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重新预览封存数据' })).toBeEnabled();
    expect(hasUnconfirmedDatasetRegistration(view.client)).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('PRIVATE')).not.toBeInTheDocument();
  });
  it('late A acknowledgement cannot select or read B; returning to A recovers only its exact acknowledged dataset', async () => {
    const f = datasetPreparationFixture(),
      gate = deferred<Response>();
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(preparationResponse(f.ready))
      .mockImplementationOnce(() => gate.promise);
    const view = setup(fetch);
    await preview();
    submit();
    const other = structuredClone(f.release);
    other.id = '00000000-0000-4000-8000-000000000002';
    view.owner(other);
    expect(screen.getByText(/另一个发布版本有未确认/)).toBeVisible();
    expect(screen.getByRole('button', { name: '预览本地封存数据' })).toBeDisabled();
    await act(async () => {
      gate.resolve(preparationResponse(f.registration));
    });
    expect(view.selected).not.toHaveBeenCalled();
    expect(fetch).toHaveBeenCalledTimes(2);
    view.owner(f.release);
    await waitFor(() => expect(view.selected).toHaveBeenCalledWith(f.registration.dataset));
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it('cleared authorization cache is never recreated by a late acknowledgement', async () => {
    const f = datasetPreparationFixture(),
      gate = deferred<Response>();
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(preparationResponse(f.ready))
      .mockImplementationOnce(() => gate.promise);
    const view = setup(fetch);
    await preview();
    submit();
    view.unmount();
    view.client.clear();
    await act(async () => {
      gate.resolve(preparationResponse(f.registration));
    });
    expect(view.client.getMutationCache().getAll()).toHaveLength(0);
    render(view.tree());
    expect(view.selected).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: '预览本地封存数据' })).toBeEnabled();
    expect(screen.queryByText('3 条')).not.toBeInTheDocument();
  });
  it('Activity cancels only an unfinished explicit GET and retries it when restored', async () => {
    const f = datasetPreparationFixture(),
      first = deferred<Response>();
    const fetch = vi
      .fn()
      .mockImplementationOnce(() => first.promise)
      .mockResolvedValueOnce(preparationResponse(f.ready));
    const view = setup(fetch);
    fireEvent.click(screen.getByRole('button', { name: '预览本地封存数据' }));
    const signal = fetch.mock.calls[0][1].signal as AbortSignal;
    view.show(false);
    expect(signal.aborted).toBe(true);
    view.show(true);
    await screen.findByRole('button', { name: '登记这份数据集' });
    await act(async () => {
      first.resolve(preparationResponse({ ...f.ready, private: true }));
    });
    expect(screen.getByText('3 条')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it('Activity retains an admitted preview and never replays an ordinary failed GET', async () => {
    const f = datasetPreparationFixture(),
      fetch = vi.fn().mockResolvedValue(preparationResponse(f.ready));
    const view = setup(fetch);
    await preview();
    view.show(false);
    view.show(true);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.getByText('3 条')).toBeVisible();
    fetch.mockResolvedValueOnce(preparationResponse({ private: true }));
    fireEvent.click(screen.getByRole('button', { name: '重新预览封存数据' }));
    await screen.findByRole('alert');
    view.show(false);
    view.show(true);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('3 条')).not.toBeInTheDocument();
  });
  it('Activity does not abort a submitted POST and notifies only its restored live owner', async () => {
    const f = datasetPreparationFixture(),
      gate = deferred<Response>();
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(preparationResponse(f.ready))
      .mockImplementationOnce(() => gate.promise);
    const view = setup(fetch);
    await preview();
    submit();
    view.show(false);
    await act(async () => {
      gate.resolve(preparationResponse(f.registration));
    });
    expect(view.selected).not.toHaveBeenCalled();
    expect(fetch.mock.calls[1][1]).not.toHaveProperty('signal');
    view.show(true);
    await waitFor(() => expect(view.selected).toHaveBeenCalledTimes(1));
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it('another active write with the original prefix blocks registration before any POST', async () => {
    const f = admittedPreparationFixture(),
      fetch = vi.fn().mockResolvedValue(preparationResponse(f.preview));
    const view = setup(fetch);
    await preview();
    const gate = deferred<void>();
    const write = view.client.getMutationCache().build(view.client, {
      mutationKey: HISTORICAL_BACKTEST_WRITE_KEY,
      mutationFn: () => gate.promise,
    });
    await act(async () => {
      void write.execute(undefined);
    });
    expect(screen.getByRole('button', { name: '登记这份数据集' })).toBeDisabled();
    fireEvent.click(screen.getByLabelText('我确认仅按这份固定范围登记，不会开始回测。'));
    fireEvent.click(screen.getByRole('button', { name: '登记这份数据集' }));
    expect(fetch).toHaveBeenCalledTimes(1);
    await act(async () => {
      gate.resolve();
    });
    expect(
      within(screen.getByRole('region', { name: '准备历史执行数据' })).getByRole('checkbox'),
    ).toBeEnabled();
  });
});
