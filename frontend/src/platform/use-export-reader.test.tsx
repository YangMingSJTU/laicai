import { act, cleanup, fireEvent, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Activity, type PropsWithChildren } from 'react';
import { useExportReader } from './use-export-reader';

beforeEach(() => {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  vi.stubGlobal('URL', Object.assign(class extends URL {}, { revokeObjectURL: vi.fn() }));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
describe('component-owned export GET and download URL leases', () => {
  it('withdraws an Activity-hidden owner and never revives its old request on activation', () => {
    let mode: 'visible' | 'hidden' = 'visible';
    const withdraw = vi.fn();
    const view = renderHook(() => useExportReader('fixed', true, withdraw), {
      wrapper: ({ children }: PropsWithChildren) => <Activity mode={mode}>{children}</Activity>,
    });
    const original = view.result.current.begin()!;
    mode = 'hidden';
    view.rerender();
    expect(original.controller.signal.aborted).toBe(true);
    expect(view.result.current.begin()).toBeNull();
    mode = 'visible';
    view.rerender();
    const replacement = view.result.current.begin()!;
    expect(replacement).not.toBeNull();
    expect(view.result.current.finish(original)).toBe(false);
    expect(view.result.current.current(replacement)).toBe(true);
    expect(withdraw).toHaveBeenCalledOnce();
  });
  it.each(['identity', 'permission', 'hidden', 'unmount'] as const)(
    'cancels only its own reader on %s and prevents a late completion from clearing a replacement',
    (change) => {
      const independent = new AbortController(),
        withdraw = vi.fn();
      const view = renderHook(
        ({ identity, allowed }) => useExportReader(identity, allowed, withdraw),
        { initialProps: { identity: 'original', allowed: true } },
      );
      const old = view.result.current.begin()!;
      expect(view.result.current.begin()).toBeNull();
      if (change === 'identity') view.rerender({ identity: 'replacement', allowed: true });
      if (change === 'permission') view.rerender({ identity: 'original', allowed: false });
      if (change === 'hidden') {
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
        fireEvent(document, new Event('visibilitychange'));
      }
      if (change === 'unmount') view.unmount();
      expect(old.controller.signal.aborted).toBe(true);
      expect(independent.signal.aborted).toBe(false);
      expect(view.result.current.current(old)).toBe(false);
      expect(view.result.current.finish(old)).toBe(false);
      if (change === 'unmount') return;
      if (change === 'hidden') vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
      view.rerender({ identity: 'replacement', allowed: true });
      const replacement = view.result.current.begin()!;
      expect(replacement).not.toBeNull();
      expect(view.result.current.finish(old)).toBe(false);
      expect(view.result.current.current(replacement)).toBe(true);
      expect(view.result.current.begin()).toBeNull();
      expect(withdraw).toHaveBeenCalled();
    },
  );
  it('clears already-admitted feedback on withdrawal even without a pending GET, using the current callback', () => {
    const initial = vi.fn(),
      latest = vi.fn();
    const view = renderHook(
      ({ allowed, callback }) => useExportReader('fixed', allowed, callback),
      { initialProps: { allowed: true, callback: initial } },
    );
    const lease = view.result.current.begin()!;
    expect(view.result.current.finish(lease)).toBe(true);
    view.rerender({ allowed: false, callback: latest });
    expect(initial).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledOnce();
    expect(view.result.current.begin()).toBeNull();
  });
  it('retains the original1000ms revoke and revokes immediately on hiding without a later duplicate', () => {
    vi.useFakeTimers();
    const view = renderHook(() => useExportReader('fixed', true, vi.fn()));
    view.result.current.retain('blob:first');
    view.result.current.retire('blob:first');
    act(() => vi.advanceTimersByTime(999));
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:first');
    view.result.current.retain('blob:second');
    view.result.current.retire('blob:second');
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(URL.revokeObjectURL).toHaveBeenLastCalledWith('blob:second');
    view.result.current.retire('blob:second');
    act(() => vi.advanceTimersByTime(1000));
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);
  });
});
