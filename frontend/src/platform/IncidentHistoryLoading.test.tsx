import * as React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AlertScope } from './alerts-api';

type Props = {
  scope: AlertScope;
  status: 'unacknowledged' | 'all';
  onStatusChange: (status: 'unacknowledged' | 'all') => void;
  requestIds: Map<string, string>;
};
type ContentModule = { IncidentHistoryContent: React.ComponentType<Props> };
const privateError = 'PRIVATE_MODULE_URL_AND_RENDER_DIAGNOSTIC';
const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];

beforeEach(() => {
  vi.resetModules();
  // resetModules isolates the top-level lazy payload, not the renderer's React
  // dispatcher. The real React instance is shared with Testing Library.
  vi.doMock('react', () => React);
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.doUnmock('./IncidentHistoryContent');
  vi.doUnmock('react');
  vi.restoreAllMocks();
});

async function controlledModule() {
  let resolve!: (value: ContentModule) => void;
  let reject!: (error: unknown) => void;
  const pending = new Promise<ContentModule>((accept, refuse) => {
    resolve = accept;
    reject = refuse;
  });
  const imported = vi.fn(() => pending);
  vi.doMock('./IncidentHistoryContent', imported);
  const { IncidentHistory } = await import('./IncidentHistory');
  const fetch = vi.fn((input: RequestInfo | URL) => {
    expect(String(input)).toMatch(/^\/api\/v1\/system\/incidents\?scope=(fixture|real)&/);
    return Promise.resolve(new Response('{}'));
  });
  vi.stubGlobal('fetch', fetch);
  const mounted = vi.fn();
  const maps: Map<string, string>[] = [];

  // A local loaded-content double tests only loader/lifetime/Map ownership.
  // The existing IncidentHistory/Timeline suites test real HTTP contracts.
  function Content(props: Props) {
    const [failed, fail] = React.useState(false);
    React.useEffect(() => {
      mounted(props.scope);
      void fetch(`/api/v1/system/incidents?scope=${props.scope}&status=${props.status}&limit=20`);
    }, [props.scope, props.status]);
    if (failed) throw new Error(privateError);
    maps.push(props.requestIds);
    return (
      <div data-testid="loaded-history-content">
        <p>loaded scope: {props.scope}</p>
        <p>loaded filter: {props.status}</p>
        <p>request: {props.requestIds.get('incident:event') ?? 'none'}</p>
        <button onClick={() => props.onStatusChange('all')}>切换测试历史筛选</button>
        <button
          onClick={() => {
            props.requestIds.set('incident:event', 'same-unknown-ack-request');
            fail(true);
          }}
        >
          测试已加载内容失败
        </button>
      </div>
    );
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (scope: AlertScope) => (
    <QueryClientProvider client={client}>
      <button>当前页面继续使用</button>
      <IncidentHistory scope={scope} />
    </QueryClientProvider>
  );
  const view = render(tree('fixture'));
  return {
    ...view,
    client,
    imported,
    fetch,
    mounted,
    maps,
    switchScope: (scope: AlertScope) => view.rerender(tree(scope)),
    async resolve() {
      await act(async () => {
        resolve({ IncidentHistoryContent: Content });
        await pending;
      });
    },
    async reject() {
      await act(async () => {
        reject(new Error(privateError));
        await pending.catch(() => undefined);
      });
    },
  };
}

function toggle() {
  fireEvent.click(screen.getByRole('button', { name: '异常记录与知悉' }));
}

describe('incident history module loading stays local and scope-safe', () => {
  it('does not import or read history while folded and keeps current content usable while pending', async () => {
    const view = await controlledModule();
    expect(view.imported).not.toHaveBeenCalled();
    expect(view.fetch).not.toHaveBeenCalled();
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('status')).toHaveTextContent(/加载/);
    expect(screen.getByRole('button', { name: '当前页面继续使用' })).toBeEnabled();
    expect(view.fetch).not.toHaveBeenCalled();
    await view.resolve();
    expect(await screen.findByTestId('loaded-history-content')).toHaveTextContent('fixture');
    expect(view.fetch).toHaveBeenCalledTimes(1);
  });

  it('does not mount a chunk that resolves after collapse and reuses loaded code only on reopening', async () => {
    const view = await controlledModule();
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    toggle();
    await view.resolve();
    expect(screen.queryByTestId('loaded-history-content')).not.toBeInTheDocument();
    expect(view.mounted).not.toHaveBeenCalled();
    expect(view.fetch).not.toHaveBeenCalled();
    toggle();
    await screen.findByTestId('loaded-history-content');
    expect(view.imported).toHaveBeenCalledTimes(1);
    expect(view.mounted).toHaveBeenCalledExactlyOnceWith('fixture');
  });

  it('does not mount a late TEST loader after the current scope changes', async () => {
    const view = await controlledModule();
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    view.switchScope('real');
    await view.resolve();
    expect(screen.getByRole('button', { name: '异常记录与知悉' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(view.mounted).not.toHaveBeenCalled();
    expect(view.fetch).not.toHaveBeenCalled();
    toggle();
    const content = await screen.findByTestId('loaded-history-content');
    expect(content).toHaveTextContent('loaded scope: real');
    expect(content).not.toHaveTextContent('fixture');
    expect(view.mounted).toHaveBeenCalledExactlyOnceWith('real');
  });

  it('does not reveal an old module failure in the folded replacement scope', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await controlledModule();
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    view.switchScope('real');
    await view.reject();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '异常记录与知悉' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(view.fetch).not.toHaveBeenCalled();
  });

  it('classifies module failure with a manual reload and preserves unrelated query caches', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await controlledModule();
    const keys = [
      ['service', 'system-alerts', 'summary', 'fixture'],
      ['service', 'scans', 'fixture'],
      ['service', 'incident-monitor', 'fixture'],
    ];
    const sentinel = { still: 'independent-current-reading' };
    keys.forEach((key) => view.client.setQueryData(key, sentinel));
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    await view.reject();
    const notice = await screen.findByRole('alert');
    expect(notice).not.toHaveTextContent(privateError);
    expect(notice).toHaveTextContent(/保存.*编辑|编辑.*保存/);
    expect(screen.getByRole('button', { name: '刷新页面重新载入' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: '重试显示异常历史' })).not.toBeInTheDocument();
    expect(view.imported).toHaveBeenCalledTimes(1);
    expect(view.fetch).not.toHaveBeenCalled();
    keys.forEach((key) => expect(view.client.getQueryData(key)).toEqual(sentinel));
    expect(screen.getByRole('button', { name: '当前页面继续使用' })).toBeEnabled();
  });

  it('remounts failed loaded content without losing the filter or unknown acknowledgement request', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await controlledModule();
    toggle();
    await view.resolve();
    await screen.findByTestId('loaded-history-content');
    fireEvent.click(screen.getByRole('button', { name: '切换测试历史筛选' }));
    await waitFor(() =>
      expect(screen.getByTestId('loaded-history-content')).toHaveTextContent('loaded filter: all'),
    );
    const originalMap = view.maps.at(-1)!;
    fireEvent.click(screen.getByRole('button', { name: '测试已加载内容失败' }));
    await screen.findByRole('alert');
    expect(screen.queryByText(privateError)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重试显示异常历史' }));
    const content = await screen.findByTestId('loaded-history-content');
    expect(content).toHaveTextContent('loaded filter: all');
    expect(content).toHaveTextContent('same-unknown-ack-request');
    expect(view.maps.at(-1)).toBe(originalMap);
    expect(view.imported).toHaveBeenCalledTimes(1);
  });

  it('preserves scoped request identities across collapse but never carries them into a new scope', async () => {
    const view = await controlledModule();
    toggle();
    await view.resolve();
    await screen.findByTestId('loaded-history-content');
    const originalMap = view.maps.at(-1)!;
    originalMap.set('incident:event', 'same-unknown-ack-request');
    toggle();
    toggle();
    expect(await screen.findByTestId('loaded-history-content')).toHaveTextContent(
      'same-unknown-ack-request',
    );
    expect(view.maps.at(-1)).toBe(originalMap);
    view.switchScope('real');
    toggle();
    const content = await screen.findByTestId('loaded-history-content');
    expect(content).toHaveTextContent('loaded scope: real');
    expect(content).toHaveTextContent('request: none');
    expect(view.maps.at(-1)).not.toBe(originalMap);
    expect(within(content).queryByText('fixture')).not.toBeInTheDocument();
  });
});
