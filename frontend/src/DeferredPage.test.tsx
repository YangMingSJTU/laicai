import { Component, useEffect, useState, type ComponentType, type ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DeferredPage } from './DeferredPage';
import { deferredModule, PageModuleUnavailable } from './deferred-module';

const privateDiagnostic = 'PRIVATE_ASSET_URL_SECRET_AND_RENDER_ERROR';
const clients: QueryClient[] = [];

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.stubGlobal('fetch', vi.fn());
});

afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

type LeafProps = { label: string };
type LeafModule = { default: ComponentType<LeafProps> };

function controlledPage() {
  let resolve!: (module: LeafModule) => void;
  let reject!: (reason: unknown) => void;
  const pending = new Promise<LeafModule>((accept, refuse) => {
    resolve = accept;
    reject = refuse;
  });
  const imported = vi.fn(() => pending);
  const Page = deferredModule(imported);
  const mounted = vi.fn();
  const disposed = vi.fn();

  // This controlled leaf tests loading/lifetime only, not workspace business IO.
  function Content({ label }: LeafProps) {
    const [draft, setDraft] = useState('original draft');
    useEffect(() => {
      mounted(label);
      void fetch('/controlled-page-read');
      return disposed;
    }, [label]);
    return (
      <section aria-label="受控已加载页面">
        <p>{label}</p>
        <label>
          受控草稿
          <input value={draft} onChange={(event) => setDraft(event.target.value)} />
        </label>
      </section>
    );
  }

  return {
    Page,
    imported,
    mounted,
    disposed,
    async resolve() {
      await act(async () => {
        resolve({ default: Content });
        await pending;
      });
    },
    async reject(reason: unknown = new Error(privateDiagnostic)) {
      await act(async () => {
        reject(reason);
        await pending.catch(() => undefined);
      });
    },
  };
}

describe('deferred page loading has no business or navigation ownership', () => {
  it('does not invoke a loader until its lazy leaf is actually rendered', () => {
    const value = controlledPage();
    const view = render(<button>当前行情仍可使用</button>);
    expect(value.imported).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
    view.unmount();
  });

  it('shows an accessible, closed pending marker and back control without mounting the leaf', async () => {
    const value = controlledPage();
    const onBack = vi.fn();
    const outside = vi.fn();
    render(
      <>
        <button onClick={outside}>当前页面继续使用</button>
        <DeferredPage name="策略工作区" onBack={onBack}>
          <value.Page label="first target" />
        </DeferredPage>
      </>,
    );
    const status = screen.getByRole('status');
    expect(status).toHaveTextContent('正在加载策略工作区');
    expect(status).toHaveAttribute('data-secondary-module-pending', 'true');
    expect(value.imported).toHaveBeenCalledTimes(1);
    expect(value.mounted).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '当前页面继续使用' }));
    expect(outside).toHaveBeenCalledTimes(1);
    fireEvent.click(within(status).getByRole('button', { name: '返回行情' }));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(fetch).not.toHaveBeenCalled();
    await value.resolve();
    expect(await screen.findByRole('region', { name: '受控已加载页面' })).toHaveTextContent(
      'first target',
    );
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(document.querySelector('[data-secondary-module-pending]')).not.toBeInTheDocument();
    expect(value.mounted).toHaveBeenCalledExactlyOnceWith('first target');
    expect(fetch).toHaveBeenCalledExactlyOnceWith('/controlled-page-read');
  });

  it('mounts only the current props after a pending target changes', async () => {
    const value = controlledPage();
    const onBack = vi.fn();
    const tree = (label: string) => (
      <DeferredPage name="版本详情" onBack={onBack}>
        <value.Page label={label} />
      </DeferredPage>
    );
    const view = render(tree('old exact target'));
    view.rerender(tree('current exact target'));
    await value.resolve();
    const content = await screen.findByRole('region', { name: '受控已加载页面' });
    expect(content).toHaveTextContent('current exact target');
    expect(content).not.toHaveTextContent('old exact target');
    expect(value.mounted).toHaveBeenCalledExactlyOnceWith('current exact target');
    expect(value.imported).toHaveBeenCalledTimes(1);
  });

  it('never mounts or reads a leaf that resolves after navigation unmounts its boundary', async () => {
    const value = controlledPage();
    const view = render(
      <DeferredPage name="模拟工作区" onBack={vi.fn()}>
        <value.Page label="old page" />
      </DeferredPage>,
    );
    view.rerender(<p>已经返回行情</p>);
    await value.resolve();
    expect(screen.getByText('已经返回行情')).toBeVisible();
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(value.mounted).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('does not replace the current page with a rejection from an unmounted loader', async () => {
    const value = controlledPage();
    const view = render(
      <DeferredPage name="策略工作区" onBack={vi.fn()}>
        <value.Page label="old page" />
      </DeferredPage>,
    );
    view.rerender(<p>当前行情</p>);
    await value.reject();
    expect(screen.getByText('当前行情')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('preserves loaded local state on ordinary parent rerenders', async () => {
    const value = controlledPage();
    const onBack = vi.fn();
    const tree = (name: string) => (
      <DeferredPage name={name} onBack={onBack}>
        <value.Page label="same mounted leaf" />
      </DeferredPage>
    );
    const view = render(tree('策略工作区'));
    await value.resolve();
    const input = await screen.findByRole('textbox', { name: '受控草稿' });
    fireEvent.change(input, { target: { value: 'unsaved local edit' } });
    view.rerender(tree('当前策略工作区'));
    expect(screen.getByRole('textbox', { name: '受控草稿' })).toBe(input);
    expect(input).toHaveValue('unsaved local edit');
    expect(value.mounted).toHaveBeenCalledTimes(1);
    expect(value.disposed).not.toHaveBeenCalled();
    expect(value.imported).toHaveBeenCalledTimes(1);
  });

  it('keeps genuine page unmounts genuine and reuses code without preserving the old local draft', async () => {
    const value = controlledPage();
    const onBack = vi.fn();
    const tree = () => (
      <DeferredPage name="策略工作区" onBack={onBack}>
        <value.Page label="same target" />
      </DeferredPage>
    );
    const view = render(tree());
    await value.resolve();
    fireEvent.change(await screen.findByRole('textbox'), {
      target: { value: 'not a cross-page persistence feature' },
    });
    view.rerender(<p>行情页面</p>);
    expect(value.disposed).toHaveBeenCalledTimes(1);
    view.rerender(tree());
    expect(await screen.findByRole('textbox')).toHaveValue('original draft');
    expect(value.mounted).toHaveBeenCalledTimes(2);
    expect(value.imported).toHaveBeenCalledTimes(1);
  });

  it('does not scroll, write history or storage, or clear unrelated query families', async () => {
    const value = controlledPage();
    const onBack = vi.fn();
    const client = new QueryClient();
    clients.push(client);
    const queryKey = ['unrelated-visible-reader'];
    const sentinel = { held: 'current evidence' };
    client.setQueryData(queryKey, sentinel);
    const scroll = vi.spyOn(window, 'scrollTo').mockClear();
    const push = vi.spyOn(history, 'pushState');
    const replace = vi.spyOn(history, 'replaceState');
    const storage = vi.spyOn(Storage.prototype, 'setItem');
    render(
      <QueryClientProvider client={client}>
        <DeferredPage name="精确版本" onBack={onBack} backLabel="返回上页">
          <value.Page label="never loaded" />
        </DeferredPage>
      </QueryClientProvider>,
    );
    await value.reject();
    fireEvent.click(screen.getByRole('button', { name: '返回上页' }));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(client.getQueryData(queryKey)).toEqual(sentinel);
    expect(scroll).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(storage).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe('deferred failures expose only closed messages and explicit whole-page recovery', () => {
  it.each([
    new Error(privateDiagnostic),
    privateDiagnostic,
    { message: privateDiagnostic, url: privateDiagnostic },
    null,
    undefined,
  ])('sanitizes arbitrary loader rejection %# without retaining its reason', async (reason) => {
    const received: unknown[] = [];
    class Capture extends Component<{ children: ReactNode }, { failed: boolean }> {
      state = { failed: false };
      static getDerivedStateFromError() {
        return { failed: true };
      }
      componentDidCatch(error: unknown) {
        received.push(error);
      }
      render() {
        return this.state.failed ? <p>closed failure</p> : this.props.children;
      }
    }
    const Page = deferredModule<LeafProps>(() => Promise.reject(reason));
    const { Suspense } = await import('react');
    render(
      <Capture>
        <Suspense fallback={<p>loading</p>}>
          <Page label="never mounted" />
        </Suspense>
      </Capture>,
    );
    await screen.findByText('closed failure');
    expect(received).toHaveLength(1);
    const safe = received[0];
    expect(safe).toBeInstanceOf(PageModuleUnavailable);
    expect((safe as Error).message).toBe('PAGE_MODULE_UNAVAILABLE');
    expect(safe).not.toBe(reason);
    expect(safe).not.toHaveProperty('cause');
    expect(String(safe)).not.toContain(privateDiagnostic);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('also sanitizes a synchronous loader throw', async () => {
    const imported = vi.fn((): Promise<LeafModule> => {
      throw new Error(privateDiagnostic);
    });
    const Page = deferredModule(imported);
    render(
      <DeferredPage name="模拟工作区" onBack={vi.fn()}>
        <Page label="never mounted" />
      </DeferredPage>,
    );
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('模拟工作区组件未能载入');
    expect(alert).toHaveAttribute('data-secondary-module-unavailable', 'true');
    expect(alert).not.toHaveTextContent(privateDiagnostic);
    expect(imported).toHaveBeenCalledTimes(1);
  });

  it('offers manual reload with a save-edits warning, never a local module retry', async () => {
    const value = controlledPage();
    const onBack = vi.fn();
    const tree = () => (
      <DeferredPage name="策略工作区" onBack={onBack}>
        <value.Page label="failed leaf" />
      </DeferredPage>
    );
    const view = render(tree());
    await value.reject();
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('策略工作区组件未能载入');
    expect(alert).toHaveAttribute('data-secondary-module-unavailable', 'true');
    expect(alert).toHaveTextContent('请先保存其他编辑');
    expect(alert).not.toHaveTextContent(privateDiagnostic);
    expect(
      within(alert)
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['刷新页面重新载入', '返回行情']);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(document.querySelector('[data-secondary-module-pending]')).not.toBeInTheDocument();
    view.rerender(tree());
    expect(value.imported).toHaveBeenCalledTimes(1);
    expect(value.mounted).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('does not claim an import retry even if the same rejected lazy leaf is mounted again', async () => {
    const value = controlledPage();
    const tree = () => (
      <DeferredPage name="策略工作区" onBack={vi.fn()}>
        <value.Page label="cached rejection" />
      </DeferredPage>
    );
    const view = render(tree());
    await value.reject();
    await screen.findByRole('alert');
    view.rerender(<p>其它页面</p>);
    view.rerender(tree());
    expect(await screen.findByRole('alert')).toHaveTextContent('组件未能载入');
    expect(value.imported).toHaveBeenCalledTimes(1);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('delegates a reload only to the explicit reload button, without retrying or navigating back', async () => {
    const value = controlledPage();
    const onBack = vi.fn();
    render(
      <DeferredPage name="策略工作区" onBack={onBack}>
        <value.Page label="unavailable" />
      </DeferredPage>,
    );
    await value.reject();
    const button = screen.getByRole('button', { name: '刷新页面重新载入' });
    const browserWindow = window;
    const reload = vi.fn();
    // jsdom's native Location is not configurable. Only the event callback's
    // window lookup is replaced here; no document or renderer is remounted.
    vi.stubGlobal('window', { location: { reload } });
    try {
      expect(reload).not.toHaveBeenCalled();
      fireEvent.click(button);
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      vi.stubGlobal('window', browserWindow);
    }
    expect(onBack).not.toHaveBeenCalled();
    expect(value.imported).toHaveBeenCalledTimes(1);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('contains render failures locally and warns that submitted operations may still be pending', async () => {
    let attempts = 0;
    function Broken(): never {
      attempts += 1;
      throw new Error(privateDiagnostic);
    }
    const onBack = vi.fn();
    const tree = () => (
      <>
        <button>提醒与设置继续使用</button>
        <DeferredPage name="模拟工作区" onBack={onBack}>
          <Broken />
        </DeferredPage>
      </>
    );
    const view = render(tree());
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('模拟工作区暂时无法显示');
    expect(alert).toHaveAttribute('data-secondary-module-unavailable', 'true');
    expect(document.querySelector('[data-secondary-module-pending]')).not.toBeInTheDocument();
    expect(alert).toHaveTextContent('已提交请求可能仍在处理中');
    expect(alert).toHaveTextContent('不要重复提交');
    expect(alert).toHaveTextContent('未保存的编辑');
    expect(alert).not.toHaveTextContent(privateDiagnostic);
    expect(within(alert).queryByRole('button', { name: /重试/ })).not.toBeInTheDocument();
    const failedAttempts = attempts;
    view.rerender(tree());
    expect(attempts).toBe(failedAttempts);
    expect(screen.getByRole('button', { name: '提醒与设置继续使用' })).toBeEnabled();
    fireEvent.click(within(alert).getByRole('button', { name: '返回行情' }));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('does not replay or cancel an already submitted operation after a loaded leaf fails', async () => {
    const onBack = vi.fn();
    const submitted = vi.fn();
    const aborted = vi.fn();
    const submittedSignal = new AbortController().signal;
    submittedSignal.addEventListener('abort', aborted);
    function LoadedEditor() {
      const [failed, fail] = useState(false);
      if (failed) throw new Error(privateDiagnostic);
      return (
        <button
          onClick={() => {
            submitted('same-owned-request', submittedSignal);
            fail(true);
          }}
        >
          受控已提交操作
        </button>
      );
    }
    const tree = () => (
      <DeferredPage name="模拟工作区" onBack={onBack}>
        <LoadedEditor />
      </DeferredPage>
    );
    const view = render(tree());
    fireEvent.click(screen.getByRole('button', { name: '受控已提交操作' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('已提交请求可能仍在处理中');
    expect(submitted).toHaveBeenCalledExactlyOnceWith('same-owned-request', submittedSignal);
    view.rerender(tree());
    expect(submitted).toHaveBeenCalledTimes(1);
    expect(submittedSignal.aborted).toBe(false);
    expect(aborted).not.toHaveBeenCalled();
    expect(within(alert).queryByRole('button', { name: /重试/ })).not.toBeInTheDocument();
    expect(onBack).not.toHaveBeenCalled();
  });

  it('does not carry one boundary failure into a separately keyed current leaf', async () => {
    const old = controlledPage();
    const current = controlledPage();
    const view = render(
      <DeferredPage key="old exact identity" name="旧精确版本" onBack={vi.fn()}>
        <old.Page label="old" />
      </DeferredPage>,
    );
    await old.reject();
    await screen.findByRole('alert');
    view.rerender(
      <DeferredPage key="current exact identity" name="当前精确版本" onBack={vi.fn()}>
        <current.Page label="new exact identity" />
      </DeferredPage>,
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('当前精确版本');
    await current.resolve();
    expect(await screen.findByRole('region')).toHaveTextContent('new exact identity');
    expect(current.mounted).toHaveBeenCalledExactlyOnceWith('new exact identity');
    expect(old.mounted).not.toHaveBeenCalled();
  });
});
