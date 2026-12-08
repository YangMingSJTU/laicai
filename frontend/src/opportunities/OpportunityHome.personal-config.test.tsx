import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  favoritesRevision,
  importFavorites,
  indexedDbDriver,
  type LocalFavorite,
} from '../local-ai/storage';
import { publicMonitorConfig } from '../public-monitor/config';
import { publicThemeStore } from '../public-monitor/theme-store';
import { OpportunityHome } from './OpportunityHome';

const aiLifecycle = vi.hoisted(() => ({ mounts: 0, unmounts: 0 }));
vi.mock('./use-opportunities', async (original) => ({
  ...(await original<typeof import('./use-opportunities')>()),
  // No quote or recommendation IO belongs to this local-preferences integration test.
  useOpportunities: () => ({
    data: undefined,
    pending: false,
    error: false,
    visible: true,
    expired: false,
    refresh: () => undefined,
  }),
}));
vi.mock('./use-opportunity-charts', () => ({
  useOpportunityCharts: () => ({
    data: undefined,
    pending: false,
    error: false,
    refresh: () => undefined,
  }),
}));
vi.mock('../ai-connection/AiConnectionPanel', async () => {
  const { useEffect, useState } = await import('react');
  return {
    AiConnectionPanel: function TestAiConnectionPanel() {
      const [draft, setDraft] = useState('');
      useEffect(() => {
        aiLifecycle.mounts++;
        return () => {
          aiLifecycle.unmounts++;
        };
      }, []);
      return (
        <label>
          TEST AI 连接草稿
          <input value={draft} onChange={(event) => setDraft(event.target.value)} />
        </label>
      );
    },
  };
});

const config = publicMonitorConfig({
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-config.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-config.tailfixture.ts.net',
});
const originalFavorite: LocalFavorite = {
  instrument_id: 'STOCK:SH.600001',
  name: 'TEST原有观察',
  added_at: '2026-12-07T01:00:00Z',
};
const importedFavorite: LocalFavorite = {
  instrument_id: 'STOCK:SZ.000001',
  name: 'TEST导入观察',
  added_at: '2026-12-08T01:00:00Z',
};
let persisted: LocalFavorite[];
const dialogPrototype = HTMLDialogElement.prototype;
const originalShow = Object.getOwnPropertyDescriptor(dialogPrototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(dialogPrototype, 'close');

beforeEach(() => {
  persisted = [structuredClone(originalFavorite)];
  aiLifecycle.mounts = 0;
  aiLifecycle.unmounts = 0;
  // Keep real same-document invalidations while avoiding a Node BroadcastChannel handle.
  vi.stubGlobal('BroadcastChannel', undefined);
  vi.spyOn(indexedDbDriver, 'read').mockImplementation(async (store) => {
    expect(store).toBe('favorites');
    return structuredClone(persisted);
  });
  vi.spyOn(indexedDbDriver, 'write').mockImplementation(async (store, update) => {
    expect(store).toBe('favorites');
    persisted = structuredClone(update(structuredClone(persisted)) as LocalFavorite[]);
  });
  for (const [name, open] of [
    ['showModal', true],
    ['close', false],
  ] as const) {
    Object.defineProperty(dialogPrototype, name, {
      configurable: true,
      value: function (this: HTMLDialogElement) {
        this.toggleAttribute('open', open);
      },
    });
  }
});

afterEach(() => {
  cleanup();
  publicThemeStore().dispose();
  if (originalShow) Object.defineProperty(dialogPrototype, 'showModal', originalShow);
  else Reflect.deleteProperty(dialogPrototype, 'showModal');
  if (originalClose) Object.defineProperty(dialogPrototype, 'close', originalClose);
  else Reflect.deleteProperty(dialogPrototype, 'close');
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('re-reads an open watchlist after the actual import notification and unsubscribes on unmount', async () => {
  const view = render(<OpportunityHome config={config} />);
  fireEvent.click(screen.getByRole('button', { name: /^我的观察/ }));
  expect(await screen.findByText('TEST原有观察')).toBeInTheDocument();
  expect(indexedDbDriver.read).toHaveBeenCalledTimes(1);
  await act(async () => {
    await importFavorites([importedFavorite], 'merge', favoritesRevision(persisted));
  });
  expect(await screen.findByText('TEST导入观察')).toBeInTheDocument();
  expect(screen.getByText('TEST原有观察')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /^我的观察\s*2$/ })).toBeInTheDocument();
  expect(indexedDbDriver.read).toHaveBeenCalledTimes(2);
  view.unmount();
  await importFavorites([], 'replace', favoritesRevision(persisted));
  expect(indexedDbDriver.read).toHaveBeenCalledTimes(2);
});

it.each(['success', 'failure'] as const)(
  'ignores a late old favorite read %s after importing and reading the newer snapshot',
  async (oldOutcome) => {
    let resolveOld!: (rows: LocalFavorite[]) => void;
    let rejectOld!: (reason: Error) => void;
    vi.mocked(indexedDbDriver.read).mockImplementationOnce(
      () =>
        new Promise<LocalFavorite[]>((resolve, reject) => {
          resolveOld = resolve;
          rejectOld = reject;
        }),
    );
    render(<OpportunityHome config={config} />);
    fireEvent.click(screen.getByRole('button', { name: /^我的观察/ }));
    await waitFor(() => expect(indexedDbDriver.read).toHaveBeenCalledTimes(1));
    await act(async () => {
      await importFavorites([importedFavorite], 'replace', favoritesRevision(persisted));
    });
    expect(await screen.findByText('TEST导入观察')).toBeInTheDocument();
    expect(indexedDbDriver.read).toHaveBeenCalledTimes(2);
    await act(async () => {
      if (oldOutcome === 'success') resolveOld([originalFavorite]);
      else rejectOld(new Error('TEST old read failed'));
    });
    expect(screen.getByText('TEST导入观察')).toBeInTheDocument();
    expect(screen.queryByText('TEST原有观察')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^我的观察\s*1$/ })).toBeInTheDocument();
  },
);

it('withdraws an old read-error notice after an import notification produces a successful fresh read', async () => {
  vi.mocked(indexedDbDriver.read).mockRejectedValueOnce(new Error('TEST initial read unavailable'));
  render(<OpportunityHome config={config} />);
  fireEvent.click(screen.getByRole('button', { name: /^我的观察/ }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '浏览器本地存储不可用，收藏暂时无法保存。',
  );
  await act(async () => {
    await importFavorites([importedFavorite], 'merge', favoritesRevision(persisted));
  });
  expect(await screen.findByText('TEST导入观察')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(indexedDbDriver.read).toHaveBeenCalledTimes(2);
});

it('does not clear a separate failed-write notice when a subsequent import refreshes favorites', async () => {
  render(<OpportunityHome config={config} />);
  fireEvent.click(screen.getByRole('button', { name: /^我的观察/ }));
  await screen.findByText('TEST原有观察');
  vi.mocked(indexedDbDriver.write).mockRejectedValueOnce(new Error('TEST removal unconfirmed'));
  fireEvent.click(screen.getByRole('button', { name: '移除观察' }));
  const failure = '收藏未能保存，请检查浏览器存储权限或收藏数量。';
  expect(await screen.findByRole('alert')).toHaveTextContent(failure);
  await act(async () => {
    await importFavorites([importedFavorite], 'merge', favoritesRevision(persisted));
  });
  expect(await screen.findByText('TEST导入观察')).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent(failure);
});

it('keeps the active AI panel and its original unsaved draft mounted while personal settings open and close', async () => {
  render(<OpportunityHome config={config} />);
  await waitFor(() => expect(indexedDbDriver.read).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('button', { name: 'AI 连接' }));
  const originalInput = screen.getByRole('textbox', { name: 'TEST AI 连接草稿' });
  fireEvent.change(originalInput, { target: { value: 'TEST unsaved original draft' } });
  expect(aiLifecycle).toEqual({ mounts: 1, unmounts: 0 });
  const trigger = screen.getByRole('button', { name: '个人配置' });
  fireEvent.click(trigger);
  expect(screen.getByRole('dialog', { name: '个人配置' })).toBeInTheDocument();
  expect(originalInput.isConnected).toBe(true);
  expect(originalInput).toHaveValue('TEST unsaved original draft');
  expect(aiLifecycle).toEqual({ mounts: 1, unmounts: 0 });
  fireEvent.click(screen.getByRole('button', { name: '关闭个人配置' }));
  expect(screen.queryByRole('dialog', { name: '个人配置' })).not.toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: 'TEST AI 连接草稿' })).toBe(originalInput);
  expect(originalInput).toHaveValue('TEST unsaved original draft');
  expect(aiLifecycle).toEqual({ mounts: 1, unmounts: 0 });
  expect(trigger).toHaveFocus();
});
