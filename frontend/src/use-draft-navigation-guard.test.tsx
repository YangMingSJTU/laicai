import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ensureHistoryEntry,
  historyEntryKey,
  historyEntryPosition,
  historyPositionDelta,
  pushHistoryEntry,
} from './navigation-history';
import type { DraftLeaveController } from './strategies/draft-leave-guard';
import { useDraftNavigationGuard, type DraftHistoryLocation } from './use-draft-navigation-guard';

type Entry = { location: DraftHistoryLocation; state: unknown };
type Traversal = ReturnType<ReturnType<typeof useDraftNavigationGuard>['traverse']>;
const prototype = HTMLDialogElement.prototype;
const originalShowModal = Object.getOwnPropertyDescriptor(prototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(prototype, 'close');

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  Object.defineProperty(prototype, 'showModal', {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.setAttribute('open', '');
    },
  });
  Object.defineProperty(prototype, 'close', {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.removeAttribute('open');
    },
  });
  // These are state-machine tests, not evidence of native browser traversal.
  vi.spyOn(window.history, 'go').mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  if (originalShowModal) Object.defineProperty(prototype, 'showModal', originalShowModal);
  else Reflect.deleteProperty(prototype, 'showModal');
  if (originalClose) Object.defineProperty(prototype, 'close', originalClose);
  else Reflect.deleteProperty(prototype, 'close');
});

function capture(): Entry {
  return {
    location: {
      href: window.location.href,
      key: historyEntryKey(window.history.state),
      position: historyEntryPosition(window.history.state),
    },
    state: structuredClone(window.history.state),
  };
}

function entries() {
  window.history.replaceState({ unrelated: 'keep' }, '', '/?page=market');
  ensureHistoryEntry();
  const first = capture();
  pushHistoryEntry('/?page=simulation');
  const middle = capture();
  pushHistoryEntry('/?page=strategies');
  const source = capture();
  return { first, middle, source };
}

// The test controls delivery of a would-be popstate. It never lets jsdom's
// asynchronous native history implementation stand in for a real browser.
function arrive(entry: Entry) {
  window.history.replaceState(structuredClone(entry.state), '', entry.location.href);
}

function editor(overrides: Partial<DraftLeaveController> = {}): DraftLeaveController {
  return {
    owner: crypto.randomUUID(),
    name: '专项本地草稿',
    dirty: true,
    busy: false,
    canSave: true,
    save: vi.fn(async () => false),
    ...overrides,
  };
}

function deferred() {
  let resolve!: (value: boolean) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<boolean>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

function mountGuard(initial = editor()) {
  const hook = renderHook(() => useDraftNavigationGuard());
  const contents = () => (
    <>
      <input aria-label="编辑器本地输入" defaultValue="尚未保存的合成输入" />
      {hook.result.current.dialog}
    </>
  );
  // Render only this hook's actual dialog, with locally scoped native-method
  // shims. The fake editor carries no financial facts or backend permissions.
  const view = render(contents());
  const sync = () => view.rerender(contents());
  const register = (value: DraftLeaveController) => {
    let unregister!: () => void;
    act(() => {
      unregister = hook.result.current.register(value);
    });
    sync();
    return unregister;
  };
  const unregister = register(initial);
  return {
    hook,
    unregister,
    register,
    request(run: () => void) {
      act(() => hook.result.current.request(run));
      sync();
    },
    traverse(source: Entry, admit = vi.fn(), top = 735, leavesEditor = true) {
      let answer!: Traversal;
      act(() => {
        answer = hook.result.current.traverse(source.location, leavesEditor, admit, top);
      });
      sync();
      return answer;
    },
    click(name: string) {
      fireEvent.click(screen.getByRole('button', { name }));
      sync();
    },
    async settle(work: () => void = () => {}) {
      await act(async () => {
        work();
        await Promise.resolve();
      });
      sync();
    },
    advance(milliseconds: number) {
      act(() => vi.advanceTimersByTime(milliseconds));
      sync();
    },
    unmount() {
      hook.unmount();
      view.unmount();
    },
  };
}

const saveButton = () => screen.getByRole('button', { name: '保存草稿并继续' });
const discardButton = () => screen.getByRole('button', { name: '放弃修改并继续' });

describe('draft navigation intent leases', () => {
  it('allows a clean idle editor without presenting a dialog or submitting a save', () => {
    entries();
    const value = editor({ dirty: false, canSave: false });
    const guard = mountGuard(value);
    const run = vi.fn();
    guard.request(run);
    expect(run).toHaveBeenCalledOnce();
    expect(value.save).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('retains only the first pending action and cancels without changing local input or history', () => {
    entries();
    const guard = mountGuard();
    const first = vi.fn();
    const second = vi.fn();
    const replace = vi.spyOn(window.history, 'replaceState');
    const push = vi.spyOn(window.history, 'pushState');
    fireEvent.change(screen.getByLabelText('编辑器本地输入'), {
      target: { value: '保留这次输入' },
    });
    guard.request(first);
    guard.request(second);
    guard.click('继续编辑');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByLabelText('编辑器本地输入')).toHaveValue('保留这次输入');
    expect(first).not.toHaveBeenCalled();
    expect(second).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    guard.request(first);
    guard.click('放弃修改并继续');
    expect(first).toHaveBeenCalledOnce();
    expect(second).not.toHaveBeenCalled();
  });

  it('does not leave or repeat work while an existing write is awaiting confirmation', () => {
    entries();
    const value = editor({ dirty: false, busy: true, canSave: false });
    const guard = mountGuard(value);
    const run = vi.fn();
    guard.request(run);
    expect(saveButton()).toBeDisabled();
    expect(discardButton()).toBeDisabled();
    guard.click('放弃修改并继续');
    expect(run).not.toHaveBeenCalled();
    expect(value.save).not.toHaveBeenCalled();
    guard.click('继续编辑');
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('rolls back a native Back during a programmatic intent without writing the destination', () => {
    const { first, source } = entries();
    const guard = mountGuard();
    const run = vi.fn();
    guard.request(run);
    arrive(first);
    const state = structuredClone(window.history.state);
    const href = window.location.href;
    const replace = vi.spyOn(window.history, 'replaceState');
    const push = vi.spyOn(window.history, 'pushState');
    expect(guard.traverse(source)).toEqual({ blocked: true });
    expect(window.history.go).toHaveBeenLastCalledWith(2);
    expect(guard.hook.result.current.holdsHistory()).toBe(true);
    expect(window.history.state).toEqual(state);
    expect(window.location.href).toBe(href);
    expect(replace).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(saveButton()).toBeDisabled();
    arrive(source);
    expect(guard.traverse(source)).toEqual({ blocked: true, restoreTop: 0 });
    expect(guard.hook.result.current.holdsHistory()).toBe(false);
    expect(saveButton()).toBeEnabled();
    guard.click('放弃修改并继续');
    expect(run).toHaveBeenCalledOnce();
  });

  it('keeps an unknown native entry untouched and retains the original programmatic intent', async () => {
    const { source } = entries();
    const value = editor({ save: vi.fn(async () => true) });
    const guard = mountGuard(value);
    const run = vi.fn();
    guard.request(run);
    window.history.replaceState({ unrelated: 'unknown-original' }, '', '/?page=market#unknown');
    const state = structuredClone(window.history.state);
    const href = window.location.href;
    const replace = vi.spyOn(window.history, 'replaceState');
    const push = vi.spyOn(window.history, 'pushState');
    expect(guard.traverse(source)).toEqual({ blocked: true });
    guard.click('继续编辑');
    expect(screen.getByRole('dialog')).toBeVisible();
    expect(guard.hook.result.current.holdsHistory()).toBe(true);
    expect(screen.getByLabelText('编辑器本地输入')).toHaveValue('尚未保存的合成输入');
    guard.click('放弃修改并继续');
    guard.click('保存草稿并继续');
    await guard.settle();
    expect(value.save).toHaveBeenCalledOnce();
    expect(run).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('草稿已保存，但尚未返回原编辑条目');
    expect(window.history.go).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(window.history.state).toEqual(state);
    expect(window.location.href).toBe(href);
    arrive(source);
    guard.traverse(source);
    guard.click('继续编辑');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(run).not.toHaveBeenCalled();
  });
});

describe('controlled history traversal state machine', () => {
  it.each(['backward', 'forward'] as const)(
    'waits for the exact original entry, then replays the original multi-step %s target',
    (direction) => {
      const all = entries();
      const source = direction === 'backward' ? all.source : all.first;
      const target = direction === 'backward' ? all.first : all.source;
      arrive(source);
      const guard = mountGuard();
      const admit = vi.fn();
      arrive(target);
      const delta = historyPositionDelta(source.location.position, target.location.position)!;
      expect(guard.traverse(source, admit)).toEqual({ blocked: true });
      expect(window.history.go).toHaveBeenLastCalledWith(-delta);
      arrive(source);
      expect(guard.traverse(source, admit)).toEqual({ blocked: true, restoreTop: 735 });
      guard.click('放弃修改并继续');
      expect(window.history.go).toHaveBeenLastCalledWith(delta);
      expect(saveButton()).toBeDisabled();
      arrive(target);
      expect(guard.traverse(source, admit)).toEqual({ blocked: false });
      expect(guard.hook.result.current.holdsHistory()).toBe(false);
      expect(screen.queryByRole('dialog')).toBeNull();
      // App admits the ordinary traversal; the callback is only for explicit
      // admission at an already-current unknown entry.
      expect(admit).not.toHaveBeenCalled();
    },
  );

  it('never retargets a displayed intent when another native traversal arrives', () => {
    const { first, middle, source } = entries();
    const guard = mountGuard();
    arrive(first);
    guard.traverse(source);
    arrive(source);
    guard.traverse(source);
    arrive(middle);
    expect(guard.traverse(source)).toEqual({ blocked: true });
    expect(window.history.go).toHaveBeenLastCalledWith(1);
    arrive(source);
    guard.traverse(source);
    guard.click('放弃修改并继续');
    expect(window.history.go).toHaveBeenLastCalledWith(-2);
  });

  it('cancels an in-flight initial rollback only after the exact source returns', () => {
    const { first, source } = entries();
    const guard = mountGuard();
    arrive(first);
    guard.traverse(source);
    guard.click('继续编辑');
    expect(guard.hook.result.current.holdsHistory()).toBe(true);
    expect(screen.getByRole('dialog')).toBeVisible();
    arrive(source);
    expect(guard.traverse(source)).toEqual({ blocked: true, restoreTop: 735 });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(window.history.go).toHaveBeenCalledExactlyOnceWith(2);
  });

  it.each(['discard', 'saved-clean'] as const)(
    'keeps cancel authoritative while an already-issued %s replay reaches its target',
    async (kind) => {
      const { first, source } = entries();
      const completion = deferred();
      const value = editor({ save: vi.fn(() => completion.promise) });
      const guard = mountGuard(value);
      const admit = vi.fn();
      arrive(first);
      guard.traverse(source, admit);
      arrive(source);
      guard.traverse(source, admit);
      if (kind === 'discard') guard.click('放弃修改并继续');
      else {
        guard.click('保存草稿并继续');
        guard.register({ ...value, dirty: false, canSave: false });
        await guard.settle(() => completion.resolve(true));
        expect(value.save).toHaveBeenCalledOnce();
      }
      expect(window.history.go).toHaveBeenLastCalledWith(-2);
      guard.click('继续编辑');
      expect(guard.hook.result.current.holdsHistory()).toBe(true);
      arrive(first);
      expect(guard.traverse(source, admit)).toEqual({ blocked: true });
      expect(window.history.go).toHaveBeenLastCalledWith(2);
      arrive(source);
      expect(guard.traverse(source, admit)).toEqual({ blocked: true, restoreTop: 735 });
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(guard.hook.result.current.holdsHistory()).toBe(false);
      expect(admit).not.toHaveBeenCalled();
      expect(screen.getByLabelText('编辑器本地输入')).toHaveValue('尚未保存的合成输入');
    },
  );

  it.each(['initial rollback', 'later rollback', 'replay'] as const)(
    'makes an unconfirmed %s uncertain at the existing two-second boundary',
    (phase) => {
      const { first, middle, source } = entries();
      const guard = mountGuard();
      arrive(first);
      guard.traverse(source);
      if (phase !== 'initial rollback') {
        arrive(source);
        guard.traverse(source);
        if (phase === 'replay') guard.click('放弃修改并继续');
        else {
          arrive(middle);
          guard.traverse(source);
        }
      }
      const calls = vi.mocked(window.history.go).mock.calls.length;
      guard.advance(1999);
      expect(saveButton()).toBeDisabled();
      expect(screen.queryByRole('alert')).toBeNull();
      guard.advance(1);
      expect(screen.getByRole('alert')).toHaveTextContent('未确认到达预期历史条目');
      expect(screen.getByRole('dialog')).toHaveAttribute('aria-busy', 'false');
      expect(guard.hook.result.current.holdsHistory()).toBe(true);
      guard.advance(5000);
      expect(window.history.go).toHaveBeenCalledTimes(calls);
      expect(screen.getByRole('alert')).toHaveTextContent('本地输入仍保留');
    },
  );

  it('does not reuse an old watchdog when a later rollback starts', () => {
    const { first, middle, source } = entries();
    const guard = mountGuard();
    arrive(first);
    guard.traverse(source);
    guard.advance(1500);
    arrive(source);
    guard.traverse(source);
    arrive(middle);
    guard.traverse(source);
    guard.advance(500);
    expect(screen.queryByRole('alert')).toBeNull();
    guard.advance(1499);
    expect(saveButton()).toBeDisabled();
    guard.advance(1);
    expect(screen.getByRole('alert')).toHaveTextContent('未确认到达预期历史条目');
  });

  it('does not invent a distance or mutate a target with no position scope', () => {
    const { source } = entries();
    const guard = mountGuard();
    window.history.replaceState({ unrelated: 'unknown' }, '', '/?page=market#unknown');
    const target = capture();
    const replace = vi.spyOn(window.history, 'replaceState');
    const push = vi.spyOn(window.history, 'pushState');
    const admit = vi.fn();
    expect(guard.traverse(source, admit)).toEqual({ blocked: true });
    guard.click('继续编辑');
    expect(screen.getByRole('dialog')).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('请使用浏览器前进或后退返回原编辑条目');
    expect(guard.hook.result.current.holdsHistory()).toBe(true);
    expect(window.history.state).toEqual(target.state);
    expect(window.location.href).toBe(target.location.href);
    expect(replace).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(window.history.go).not.toHaveBeenCalled();
    expect(admit).not.toHaveBeenCalled();
    arrive(source);
    expect(guard.traverse(source, admit)).toEqual({ blocked: true, restoreTop: 735 });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByLabelText('编辑器本地输入')).toHaveValue('尚未保存的合成输入');
  });
});

describe('asynchronous save and editor ownership', () => {
  it.each(['resolve', 'reject'] as const)(
    'ignores a late save %s after hook unmount',
    async (ending) => {
      entries();
      const completion = deferred();
      const guard = mountGuard(editor({ save: vi.fn(() => completion.promise) }));
      const run = vi.fn();
      guard.request(run);
      guard.click('保存草稿并继续');
      guard.unmount();
      await act(async () => {
        if (ending === 'resolve') completion.resolve(true);
        else completion.reject(new Error('synthetic save failure'));
        await Promise.resolve();
      });
      expect(run).not.toHaveBeenCalled();
      expect(window.history.go).not.toHaveBeenCalled();
    },
  );

  it('does not navigate after continue-editing revokes an outstanding save intent', async () => {
    entries();
    const completion = deferred();
    const guard = mountGuard(editor({ save: vi.fn(() => completion.promise) }));
    const run = vi.fn();
    guard.request(run);
    guard.click('保存草稿并继续');
    guard.click('继续编辑');
    await guard.settle(() => completion.resolve(true));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(run).not.toHaveBeenCalled();
  });

  it.each(['resolve', 'reject'] as const)(
    'does not let an old owner save %s or cleanup disturb the successor save lease',
    async (ending) => {
      entries();
      const old = deferred();
      const next = deferred();
      const first = editor({ name: '旧草稿', save: vi.fn(() => old.promise) });
      const second = editor({ name: '新草稿', save: vi.fn(() => next.promise) });
      const guard = mountGuard(first);
      const oldRun = vi.fn();
      const nextRun = vi.fn();
      guard.request(oldRun);
      guard.click('保存草稿并继续');
      guard.register(second);
      await guard.settle(() => guard.unregister());
      expect(screen.queryByRole('dialog')).toBeNull();
      guard.request(nextRun);
      expect(screen.getByText('新草稿')).toBeVisible();
      expect(saveButton()).toBeEnabled();
      guard.click('保存草稿并继续');
      expect(second.save).toHaveBeenCalledOnce();
      await guard.settle(() => {
        if (ending === 'resolve') old.resolve(true);
        else old.reject(new Error('old synthetic failure'));
      });
      expect(screen.queryByRole('alert')).toBeNull();
      expect(saveButton()).toBeDisabled();
      expect(discardButton()).toBeDisabled();
      expect(oldRun).not.toHaveBeenCalled();
      expect(nextRun).not.toHaveBeenCalled();
      await guard.settle(() => next.resolve(true));
      expect(nextRun).toHaveBeenCalledOnce();
      expect(oldRun).not.toHaveBeenCalled();
    },
  );

  it('preserves an intent through a same-owner effect cleanup and immediate re-registration', async () => {
    entries();
    const first = editor();
    const guard = mountGuard(first);
    const run = vi.fn();
    guard.request(run);
    const replacement = { ...first, name: '同一编辑器的新状态', save: vi.fn(async () => false) };
    act(() => {
      guard.unregister();
      guard.hook.result.current.register(replacement);
    });
    await guard.settle();
    expect(screen.getByText('同一编辑器的新状态')).toBeVisible();
    guard.click('保存草稿并继续');
    await guard.settle();
    expect(replacement.save).toHaveBeenCalledOnce();
    expect(first.save).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('草稿尚未确认保存');
    expect(run).not.toHaveBeenCalled();
  });

  it('revokes a departed owner save lease before a later successor starts its own save', async () => {
    entries();
    const old = deferred();
    const next = deferred();
    const guard = mountGuard(editor({ save: vi.fn(() => old.promise) }));
    const oldRun = vi.fn();
    const nextRun = vi.fn();
    guard.request(oldRun);
    guard.click('保存草稿并继续');
    await guard.settle(() => guard.unregister());
    expect(screen.queryByRole('dialog')).toBeNull();
    const successor = editor({ save: vi.fn(() => next.promise) });
    guard.register(successor);
    guard.request(nextRun);
    expect(saveButton()).toBeEnabled();
    guard.click('保存草稿并继续');
    expect(successor.save).toHaveBeenCalledOnce();
    await guard.settle(() => old.reject(new Error('departed owner failure')));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(saveButton()).toBeDisabled();
    await guard.settle(() => next.resolve(true));
    expect(nextRun).toHaveBeenCalledOnce();
    expect(oldRun).not.toHaveBeenCalled();
  });
});
