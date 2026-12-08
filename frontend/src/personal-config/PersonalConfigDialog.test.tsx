import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocalStorageError } from '../local-ai/storage';
import { PersonalConfigDialog } from './PersonalConfigDialog';
import { serializePersonalConfig } from './contract';
import { RUNTIME_PREFERENCE_KEY } from '../ai-connection/provider-preference';

const fake = vi.hoisted(() => ({
  list: vi.fn(),
  write: vi.fn(),
  theme: vi.fn(),
  preference: 'system',
}));
vi.mock('../local-ai/storage', async (original) => ({
  ...(await original<typeof import('../local-ai/storage')>()),
  listFavorites: fake.list,
  importFavorites: fake.write,
}));
vi.mock('../public-monitor/theme-store', () => ({
  publicThemeStore: () => ({
    subscribe: () => () => {},
    preferenceSnapshot: () => fake.preference,
    setPreference: fake.theme,
  }),
}));
const row = {
  instrument_id: 'TEST:SH.600001',
  name: 'TEST迁移标的',
  added_at: '2026-12-08T00:00:00Z',
};
const documentText = serializePersonalConfig('dark', [row]);
const proto = HTMLDialogElement.prototype;
const originals = ['showModal', 'close'].map((key) => Object.getOwnPropertyDescriptor(proto, key));
let trigger: HTMLButtonElement;
let createUrl: ReturnType<typeof vi.fn<(blob: Blob | MediaSource) => string>>;
beforeEach(() => {
  fake.list.mockReset().mockResolvedValue([]);
  fake.write.mockReset().mockResolvedValue([row]);
  fake.theme.mockReset();
  fake.preference = 'system';
  for (const [name, open] of [
    ['showModal', true],
    ['close', false],
  ] as const) {
    Object.defineProperty(proto, name, {
      configurable: true,
      value: function (this: HTMLDialogElement) {
        this.toggleAttribute('open', open);
      },
    });
  }
  trigger = document.createElement('button');
  document.body.append(trigger);
  createUrl = vi.fn<(blob: Blob | MediaSource) => string>(() => 'blob:test-config');
  vi.stubGlobal(
    'URL',
    class extends URL {
      static createObjectURL = createUrl;
      static revokeObjectURL = vi.fn();
    },
  );
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  trigger.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.removeItem(RUNTIME_PREFERENCE_KEY);
  ['showModal', 'close'].forEach((key, i) => {
    if (originals[i]) Object.defineProperty(proto, key, originals[i]!);
    else Reflect.deleteProperty(proto, key);
  });
});
function open() {
  return render(<PersonalConfigDialog trigger={trigger} onClose={vi.fn()} />);
}
function select(source = documentText, bytes?: Promise<ArrayBuffer>) {
  const file = {
    name: 'personal.json',
    size: source.length,
    arrayBuffer: () => bytes ?? Promise.resolve(new TextEncoder().encode(source).buffer),
  };
  fireEvent.change(screen.getByLabelText('选择配置文件'), { target: { files: [file] } });
}

it('previews without writes, merges on explicit confirmation, and leaves AI authorization intact', async () => {
  localStorage.setItem('laicai.ai-connection.v1', 'TEST-original-session-ticket');
  open();
  select();
  await screen.findByText('导入预览');
  expect(fake.write).not.toHaveBeenCalled();
  expect(fake.theme).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
  await screen.findByText('个人配置已导入');
  expect(fake.write).toHaveBeenCalledWith([row], 'merge', expect.any(String));
  expect(fake.theme).toHaveBeenCalledWith('dark', { requirePersistence: true });
  expect(localStorage.getItem('laicai.ai-connection.v1')).toBe('TEST-original-session-ticket');
  localStorage.removeItem('laicai.ai-connection.v1');
});
it('requires explicit replace acknowledgement, including an empty file that clears favorites', async () => {
  open();
  select(serializePersonalConfig('system', []));
  await screen.findByText('导入预览');
  fireEvent.click(screen.getByLabelText('替换观察列表'));
  expect(screen.getByRole('button', { name: '确认导入' })).toBeDisabled();
  fireEvent.click(screen.getByLabelText(/我确认用文件中的 0 个标的/));
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
  await screen.findByText('个人配置已导入');
  expect(fake.write).toHaveBeenCalledWith([], 'replace', expect.any(String));
});
it('commits favorites once and retries only the failed theme write', async () => {
  fake.theme.mockImplementationOnce(() => {
    throw new Error('TEST persistence failure');
  });
  open();
  select();
  await screen.findByText('导入预览');
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
  await screen.findByText(/观察列表已导入，主题保存未确认/);
  expect(screen.getByLabelText('选择配置文件')).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '重试保存主题' }));
  await screen.findByText('个人配置已导入');
  expect(fake.write).toHaveBeenCalledTimes(1);
  expect(fake.theme).toHaveBeenCalledTimes(2);
});
it('rejects a stale preview without applying theme and requires a new preview', async () => {
  fake.write.mockRejectedValue(new LocalStorageError('conflict'));
  open();
  select();
  await screen.findByText('导入预览');
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
  await screen.findByRole('alert');
  expect(screen.queryByText('导入预览')).not.toBeInTheDocument();
  expect(fake.theme).not.toHaveBeenCalled();
});
it('discards a late file read after selecting another file or closing the dialog', async () => {
  let finish!: (value: ArrayBuffer) => void;
  const bytes = new Promise<ArrayBuffer>((resolve) => {
    finish = resolve;
  });
  const mounted = open();
  select(documentText, bytes);
  select(serializePersonalConfig('light', []));
  await screen.findByText('文件中的观察列表为空。');
  mounted.unmount();
  await act(async () => finish(new TextEncoder().encode(documentText).buffer));
  expect(fake.write).not.toHaveBeenCalled();
  expect(fake.theme).not.toHaveBeenCalled();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});
it('does not create a successful empty backup when reading favorites fails', async () => {
  fake.list.mockRejectedValue(new LocalStorageError('unavailable'));
  open();
  fireEvent.click(screen.getByRole('button', { name: '导出配置' }));
  await screen.findByRole('alert');
  expect(createUrl).not.toHaveBeenCalled();
});
it('refuses a misleading default AI preference when local preferences cannot be read', async () => {
  const original = Storage.prototype.getItem;
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function (this: Storage, key) {
    if (key === RUNTIME_PREFERENCE_KEY) throw new Error('TEST storage unavailable');
    return original.call(this, key);
  });
  open();
  fireEvent.click(screen.getByRole('button', { name: '导出配置' }));
  await screen.findByRole('alert');
  expect(createUrl).not.toHaveBeenCalled();
});
it('exports an allowlisted document using the actual system preference', async () => {
  fake.list.mockResolvedValue([row]);
  open();
  fireEvent.click(screen.getByRole('button', { name: '导出配置' }));
  await waitFor(() => expect(createUrl).toHaveBeenCalledTimes(1));
  const blob = createUrl.mock.calls[0][0] as Blob;
  const source = await new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.readAsText(blob);
  });
  const parsed = JSON.parse(source);
  expect(Object.keys(parsed)).toEqual([
    'format',
    'version',
    'exported_at',
    'appearance',
    'watchlist',
    'ai',
  ]);
  expect(parsed.appearance.theme).toBe('system');
  expect(parsed.watchlist).toEqual([row]);
});

it('imports only the chosen runtime preference and leaves it unchanged for a legacy file', async () => {
  open();
  select(serializePersonalConfig('system', [row], new Date(), 'qoder'));
  await screen.findByText('导入预览');
  expect(localStorage.getItem(RUNTIME_PREFERENCE_KEY)).toBeNull();
  expect(screen.getByLabelText('同时应用 AI 工具偏好：Qoder')).toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
  await screen.findByText('个人配置已导入');
  expect(localStorage.getItem(RUNTIME_PREFERENCE_KEY)).toBe('qoder');
  const modern = JSON.parse(documentText);
  delete modern.ai;
  modern.version = 1;
  select(JSON.stringify(modern));
  await screen.findByText('导入预览');
  expect(screen.queryByLabelText(/同时应用 AI 工具偏好/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
  await screen.findByText('个人配置已导入');
  expect(localStorage.getItem(RUNTIME_PREFERENCE_KEY)).toBe('qoder');
});
it('retries failed runtime preference without replaying favorites or a saved theme', async () => {
  const saved = Storage.prototype.setItem;
  let deny = true;
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
    if (key === RUNTIME_PREFERENCE_KEY && deny) throw new Error('TEST storage failure');
    saved.call(this, key, value);
  });
  open();
  select(serializePersonalConfig('dark', [row], new Date(), 'antigravity'));
  await screen.findByText('导入预览');
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
  await screen.findByText(/观察列表已导入，AI 工具偏好保存未确认/);
  expect(fake.write).toHaveBeenCalledTimes(1);
  expect(fake.theme).toHaveBeenCalledTimes(1);
  deny = false;
  fireEvent.click(screen.getByRole('button', { name: '重试保存偏好' }));
  await screen.findByText('个人配置已导入');
  expect(fake.write).toHaveBeenCalledTimes(1);
  expect(fake.theme).toHaveBeenCalledTimes(1);
  expect(localStorage.getItem(RUNTIME_PREFERENCE_KEY)).toBe('antigravity');
});
