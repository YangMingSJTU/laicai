import * as React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

beforeEach(() => {
  vi.resetModules();
  vi.doMock('react', () => React);
});
afterEach(() => {
  cleanup();
  vi.doUnmock('./OperationAuditHistory');
  vi.doUnmock('react');
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function setup() {
  let resolve!: (module: {
    OperationAuditHistory: React.ComponentType<{ explicitOpen: boolean }>;
  }) => void;
  let reject!: (error: Error) => void;
  const pending = new Promise<{
    OperationAuditHistory: React.ComponentType<{ explicitOpen: boolean }>;
  }>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  const imported = vi.fn(() => pending);
  vi.doMock('./OperationAuditHistory', imported);
  const { OperationAuditPanel } = await import('./OperationAuditPanel');
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const mounted = vi.fn(),
    unmounted = vi.fn();
  function Content({ explicitOpen }: { explicitOpen: boolean }) {
    React.useEffect(() => {
      mounted(explicitOpen);
      return () => {
        unmounted();
      };
    }, [explicitOpen]);
    return <p>本次操作记录</p>;
  }
  render(
    <>
      <button>其他设置</button>
      <OperationAuditPanel />
    </>,
  );
  return {
    imported,
    fetcher,
    mounted,
    unmounted,
    async finish() {
      await act(async () => {
        resolve({ OperationAuditHistory: Content });
        await pending;
      });
    },
    async fail() {
      await act(async () => {
        reject(new Error('PRIVATE_MODULE_DETAIL'));
        await pending.catch(() => undefined);
      });
    },
  };
}
const toggle = () => fireEvent.click(screen.getByRole('button', { name: '操作记录' }));

it('keeps history code/data unloaded until explicit expansion, then remounts a fresh reader', async () => {
  const state = await setup();
  expect(state.imported).not.toHaveBeenCalled();
  expect(state.fetcher).not.toHaveBeenCalled();
  toggle();
  await waitFor(() => expect(state.imported).toHaveBeenCalledOnce());
  expect(screen.getByRole('status')).toHaveTextContent('正在载入操作记录');
  expect(screen.getByRole('button', { name: '其他设置' })).toBeEnabled();
  await state.finish();
  expect(await screen.findByText('本次操作记录')).toBeVisible();
  expect(state.mounted).toHaveBeenLastCalledWith(true);
  toggle();
  expect(state.unmounted).toHaveBeenCalledOnce();
  toggle();
  await screen.findByText('本次操作记录');
  expect(state.mounted).toHaveBeenCalledTimes(2);
  expect(state.imported).toHaveBeenCalledOnce();
});

it('does not mount history if its import finishes after collapse', async () => {
  const state = await setup();
  toggle();
  await waitFor(() => expect(state.imported).toHaveBeenCalledOnce());
  toggle();
  await state.finish();
  expect(state.mounted).not.toHaveBeenCalled();
  expect(screen.queryByText('本次操作记录')).not.toBeInTheDocument();
});

it('contains a failed import and offers explicit reload with a save warning', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  const state = await setup();
  toggle();
  await waitFor(() => expect(state.imported).toHaveBeenCalledOnce());
  await state.fail();
  expect(await screen.findByRole('alert')).toHaveTextContent('请先保存其他编辑');
  expect(screen.getByRole('alert')).not.toHaveTextContent('PRIVATE_MODULE_DETAIL');
  expect(screen.getByRole('button', { name: '刷新页面重新载入' })).toBeEnabled();
  expect(state.fetcher).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: '其他设置' })).toBeEnabled();
});
