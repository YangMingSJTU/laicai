import * as React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

type ContentModule = { SecurityAuditHistoryContent: React.ComponentType };
const privateError = 'PRIVATE_AUDIT_MODULE_URL_OR_RUNTIME_DETAIL';
beforeEach(() => {
  vi.resetModules();
  vi.doMock('react', () => React);
});
afterEach(() => {
  cleanup();
  vi.doUnmock('./SecurityAuditHistoryContent');
  vi.doUnmock('react');
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function controlledModule() {
  let resolve!: (module: ContentModule) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<ContentModule>((accept, refuse) => {
    resolve = accept;
    reject = refuse;
  });
  const imported = vi.fn(() => promise);
  vi.doMock('./SecurityAuditHistoryContent', imported);
  const { SecurityAuditHistory } = await import('./SecurityAuditHistory');
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const mounted = vi.fn();
  const unmounted = vi.fn();
  function Content() {
    const [failed, setFailed] = React.useState(false);
    React.useEffect(() => {
      mounted();
      return () => {
        unmounted();
      };
    }, []);
    if (failed) throw new Error(privateError);
    return <button onClick={() => setFailed(true)}>测试安全记录内容</button>;
  }
  const view = render(
    <>
      <button>其他设置继续使用</button>
      <SecurityAuditHistory />
    </>,
  );
  return {
    ...view,
    imported,
    mounted,
    unmounted,
    fetcher,
    async resolve() {
      await act(async () => {
        resolve({ SecurityAuditHistoryContent: Content });
        await promise;
      });
    },
    async reject() {
      await act(async () => {
        reject(new Error(privateError));
        await promise.catch(() => undefined);
      });
    },
  };
}
const toggle = () => fireEvent.click(screen.getByRole('button', { name: '本机安全记录' }));

describe('settings security audit lazy shell', () => {
  it('loads neither history code nor data while folded; keeps other settings usable while loading', async () => {
    const view = await controlledModule();
    expect(screen.getByRole('button', { name: '本机安全记录' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(view.imported).not.toHaveBeenCalled();
    expect(view.fetcher).not.toHaveBeenCalled();
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('status')).toHaveTextContent('正在载入安全记录组件');
    expect(screen.getByRole('button', { name: '其他设置继续使用' })).toBeEnabled();
    expect(view.mounted).not.toHaveBeenCalled();
    await view.resolve();
    expect(await screen.findByRole('button', { name: '测试安全记录内容' })).toBeVisible();
    toggle();
    expect(view.unmounted).toHaveBeenCalledTimes(1);
    toggle();
    await screen.findByRole('button', { name: '测试安全记录内容' });
    expect(view.mounted).toHaveBeenCalledTimes(2);
    expect(view.imported).toHaveBeenCalledTimes(1);
  });
  it('never mounts an import completing after collapse and only mounts after a new expansion', async () => {
    const view = await controlledModule();
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    toggle();
    await view.resolve();
    expect(view.mounted).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '测试安全记录内容' })).not.toBeInTheDocument();
    toggle();
    await screen.findByRole('button', { name: '测试安全记录内容' });
    expect(view.mounted).toHaveBeenCalledTimes(1);
  });
  it('offers explicit page reload with save-edits warning on module failure, not an automatic or false local retry', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await controlledModule();
    toggle();
    await waitFor(() => expect(view.imported).toHaveBeenCalledTimes(1));
    await view.reject();
    const notice = await screen.findByRole('alert');
    expect(notice).toHaveTextContent('请先保存其他编辑');
    expect(notice).not.toHaveTextContent(privateError);
    expect(screen.getByRole('button', { name: '刷新页面重新载入' })).toBeEnabled();
    expect(view.imported).toHaveBeenCalledTimes(1);
    expect(view.fetcher).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: '其他设置继续使用' })).toBeEnabled();
  });
  it('contains loaded render failure without presenting a fabricated successful or empty audit', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await controlledModule();
    toggle();
    await view.resolve();
    fireEvent.click(await screen.findByRole('button', { name: '测试安全记录内容' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('本机安全记录暂时无法载入');
    expect(screen.getByRole('alert')).not.toHaveTextContent(privateError);
    expect(screen.queryByText(/没有安全记录|已读取/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '刷新页面重新载入' })).toBeEnabled();
  });
});
