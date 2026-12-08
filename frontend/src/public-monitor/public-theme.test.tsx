import { StrictMode, useEffect, useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { PublicThemeToggle } from './PublicThemeToggle';
import { createPublicThemeStore, publicThemeStore, PUBLIC_THEME_STORAGE_KEY } from './theme-store';

const stores: ReturnType<typeof createPublicThemeStore>[] = [];
function system(dark: boolean, legacy = false) {
  const listeners = new Set<() => void>();
  const add = vi.fn((_event: string, listener: () => void) => listeners.add(listener));
  const remove = vi.fn((_event: string, listener: () => void) => listeners.delete(listener));
  const media = {
    matches: dark,
    addEventListener: legacy ? undefined : add,
    removeEventListener: legacy ? undefined : remove,
    addListener: vi.fn((listener: () => void) => listeners.add(listener)),
    removeListener: vi.fn((listener: () => void) => listeners.delete(listener)),
  };
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => media as unknown as MediaQueryList),
  );
  return {
    media,
    change(next: boolean) {
      media.matches = next;
      listeners.forEach((listener) => listener());
    },
  };
}
function create() {
  const store = createPublicThemeStore(window, document);
  stores.push(store);
  return store;
}
beforeEach(() => {
  localStorage.removeItem(PUBLIC_THEME_STORAGE_KEY);
  delete document.documentElement.dataset.theme;
});
afterEach(() => {
  stores.splice(0).forEach((store) => store.dispose());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.removeItem(PUBLIC_THEME_STORAGE_KEY);
  localStorage.removeItem('test-saved-favorite');
  delete document.documentElement.dataset.theme;
});

it.each([false, true])(
  'applies system dark=%s before render without writing a preference',
  (dark) => {
    const os = system(dark);
    const write = vi.spyOn(Storage.prototype, 'setItem');
    const store = create();
    store.initialize();
    expect(document.documentElement.dataset.theme).toBe(dark ? 'dark' : 'light');
    expect(write).not.toHaveBeenCalled();
    os.change(!dark);
    expect(store.snapshot()).toBe(dark ? 'light' : 'dark');
    expect(document.documentElement.dataset.theme).toBe(store.snapshot());
  },
);

it('lets an exact saved choice override system changes and remembers only the independent key', () => {
  localStorage.setItem(PUBLIC_THEME_STORAGE_KEY, 'light');
  const os = system(true);
  const write = vi.spyOn(Storage.prototype, 'setItem');
  const store = create();
  store.initialize();
  expect(store.snapshot()).toBe('light');
  os.change(false);
  os.change(true);
  expect(store.snapshot()).toBe('light');
  store.set('dark');
  expect(write.mock.calls).toEqual([[PUBLIC_THEME_STORAGE_KEY, 'dark']]);
  const reloaded = create();
  reloaded.initialize();
  expect(reloaded.snapshot()).toBe('dark');
});

it.each(['"dark"', '{}', 'system', ''])(
  'rejects saved value %j and follows the system',
  (value) => {
    localStorage.setItem(PUBLIC_THEME_STORAGE_KEY, value);
    system(true);
    create().initialize();
    expect(document.documentElement.dataset.theme).toBe('dark');
  },
);

it('still switches in memory when both storage reads and writes throw', () => {
  const os = system(true);
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new Error('unavailable');
  });
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('unavailable');
  });
  const store = create();
  store.initialize();
  store.set('light');
  os.change(false);
  os.change(true);
  expect(store.snapshot()).toBe('light');
  expect(document.documentElement.dataset.theme).toBe('light');
});

it('synchronizes only the same local preference and follows the system after removal', () => {
  const os = system(false);
  const store = create();
  store.initialize();
  const update = (key: string | null, value: string | null, storageArea: Storage | null = null) =>
    window.dispatchEvent(new StorageEvent('storage', { key, newValue: value, storageArea }));
  update('unrelated', 'dark');
  expect(store.snapshot()).toBe('light');
  update(PUBLIC_THEME_STORAGE_KEY, 'dark', sessionStorage);
  expect(store.snapshot()).toBe('light');
  update(PUBLIC_THEME_STORAGE_KEY, 'dark', localStorage);
  expect(store.snapshot()).toBe('dark');
  update(PUBLIC_THEME_STORAGE_KEY, null, localStorage);
  expect(store.snapshot()).toBe('light');
  os.change(true);
  expect(store.snapshot()).toBe('dark');
});

it('supports legacy matchMedia and keeps initialization/subscriptions idempotent', () => {
  const os = system(false, true);
  const store = create();
  const listener = vi.fn();
  store.initialize();
  store.initialize();
  const unsubscribe = store.subscribe(listener);
  unsubscribe();
  store.subscribe(listener);
  expect(os.media.addListener).toHaveBeenCalledTimes(1);
  os.change(true);
  expect(listener).toHaveBeenCalledTimes(1);
  store.dispose();
  expect(os.media.removeListener).toHaveBeenCalledTimes(1);
});

it('exports an explicit system preference and restores following the system by removing only its key', () => {
  const os = system(true);
  const store = create();
  store.initialize();
  expect(store.preferenceSnapshot()).toBe('system');
  expect(store.snapshot()).toBe('dark');
  store.setPreference('light', { requirePersistence: true });
  expect(store.preferenceSnapshot()).toBe('light');
  expect(localStorage.getItem(PUBLIC_THEME_STORAGE_KEY)).toBe('light');
  localStorage.setItem('test-saved-favorite', 'untouched');
  store.setPreference('system', { requirePersistence: true });
  expect(localStorage.getItem(PUBLIC_THEME_STORAGE_KEY)).toBeNull();
  expect(store.preferenceSnapshot()).toBe('system');
  expect(store.snapshot()).toBe('dark');
  os.change(false);
  expect(store.snapshot()).toBe('light');
  expect(localStorage.getItem('test-saved-favorite')).toBe('untouched');
});

it('notifies preference readers when a choice changes without changing the resolved color', () => {
  system(false);
  const store = create(),
    changed = vi.fn();
  store.subscribe(changed);
  store.setPreference('light', { requirePersistence: true });
  expect(store.snapshot()).toBe('light');
  expect(store.preferenceSnapshot()).toBe('light');
  expect(changed).toHaveBeenCalledTimes(1);
  store.setPreference('system', { requirePersistence: true });
  expect(store.snapshot()).toBe('light');
  expect(store.preferenceSnapshot()).toBe('system');
  expect(changed).toHaveBeenCalledTimes(2);
  window.dispatchEvent(
    new StorageEvent('storage', { key: PUBLIC_THEME_STORAGE_KEY, newValue: 'light' }),
  );
  expect(store.preferenceSnapshot()).toBe('light');
  expect(changed).toHaveBeenCalledTimes(3);
});

it('strict import does not claim or apply a preference when persistent writes fail', () => {
  system(false);
  const store = create();
  store.initialize();
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('TEST quota');
  });
  expect(() => store.setPreference('dark', { requirePersistence: true })).toThrow(
    'PUBLIC_THEME_SAVE_UNCONFIRMED',
  );
  expect(store.preferenceSnapshot()).toBe('system');
  expect(store.snapshot()).toBe('light');
  expect(document.documentElement.dataset.theme).toBe('light');
  // The existing header toggle retains its deliberate in-memory fallback.
  expect(() => store.set('dark')).not.toThrow();
  expect(store.snapshot()).toBe('dark');
});

it('strict system import also preserves the old choice when removal fails', () => {
  system(true);
  const store = create();
  store.setPreference('light', { requirePersistence: true });
  vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
    throw new Error('TEST unavailable');
  });
  expect(() => store.setPreference('system', { requirePersistence: true })).toThrow(
    'PUBLIC_THEME_SAVE_UNCONFIRMED',
  );
  expect(store.preferenceSnapshot()).toBe('light');
  expect(store.snapshot()).toBe('light');
  expect(localStorage.getItem(PUBLIC_THEME_STORAGE_KEY)).toBe('light');
});

it('changes only appearance under StrictMode, preserving a resident draft and saved local data', () => {
  system(false);
  localStorage.setItem('test-saved-favorite', 'retained');
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  let mounts = 0;
  function Resident() {
    const [draft, setDraft] = useState('');
    useEffect(() => {
      mounts += 1;
    }, []);
    return (
      <input aria-label="TEST draft" value={draft} onChange={(e) => setDraft(e.target.value)} />
    );
  }
  render(
    <StrictMode>
      <PublicThemeToggle />
      <Resident />
    </StrictMode>,
  );
  stores.push(publicThemeStore());
  const draft = screen.getByRole('textbox');
  fireEvent.change(draft, { target: { value: 'unsaved input' } });
  const initialMounts = mounts;
  const write = vi.spyOn(Storage.prototype, 'setItem');
  const clear = vi.spyOn(Storage.prototype, 'clear');
  fireEvent.click(screen.getByRole('button', { name: '切换到深色模式' }));
  expect(screen.getByRole('button', { name: '切换到浅色模式' })).toHaveClass('public-theme-toggle');
  expect(document.documentElement.dataset.theme).toBe('dark');
  expect(screen.getByRole('textbox')).toBe(draft);
  expect(draft).toHaveValue('unsaved input');
  expect(mounts).toBe(initialMounts);
  expect(localStorage.getItem('test-saved-favorite')).toBe('retained');
  expect(write.mock.calls).toEqual([[PUBLIC_THEME_STORAGE_KEY, 'dark']]);
  expect(clear).not.toHaveBeenCalled();
  expect(fetcher).not.toHaveBeenCalled();
  act(() =>
    window.dispatchEvent(
      new StorageEvent('storage', { key: PUBLIC_THEME_STORAGE_KEY, newValue: 'light' }),
    ),
  );
  expect(screen.getByRole('button', { name: '切换到深色模式' })).toBeInTheDocument();
});
