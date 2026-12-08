import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { WholePageUpdate } from './WholePageUpdate';
import { wholePageUpdateUrl } from './whole-page-update-url';

afterEach(() => {
  window.history.replaceState(null, '', '/');
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('changes only the version parameter on the same document URL, retaining repeated query and hash', () => {
  const original = 'https://example.test/laicai/?mode=real&tag=a&tag=b&v=old#recommendations';
  const url = new URL(wholePageUpdateUrl(original, 123));
  expect(url.origin + url.pathname).toBe('https://example.test/laicai/');
  expect(url.searchParams.get('mode')).toBe('real');
  expect(url.searchParams.getAll('tag')).toEqual(['a', 'b']);
  expect(url.searchParams.get('v')).toBe('page-123');
  expect(url.hash).toBe('#recommendations');
  expect(wholePageUpdateUrl(url.href, 123)).not.toBe(url.href);
});

it('offers a native same-window document link without automatic reads or storage mutations', () => {
  window.history.replaceState(null, '', '/laicai/?mode=real#before');
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const clear = vi.spyOn(Storage.prototype, 'clear');
  const remove = vi.spyOn(Storage.prototype, 'removeItem');
  const set = vi.spyOn(Storage.prototype, 'setItem');
  render(<WholePageUpdate />);
  const link = screen.getByRole('link', { name: '更新整个页面' });
  expect(link).not.toHaveAttribute('target');
  expect(new URL(link.getAttribute('href')!).searchParams.get('v')).toBeTruthy();
  expect(window.location.search).toBe('?mode=real');
  expect(screen.getByText('已保存的本地数据会保留；未提交的输入请先保存。')).toBeInTheDocument();
  expect(fetcher).not.toHaveBeenCalled();
  expect(clear).not.toHaveBeenCalled();
  expect(remove).not.toHaveBeenCalled();
  expect(set).not.toHaveBeenCalled();
});

it('rebinds the native link to the current query/hash only on click, without cancelling default navigation', () => {
  render(<WholePageUpdate />);
  window.history.replaceState(null, '', '/laicai/?keep=now#current');
  const link = screen.getByRole('link', { name: '更新整个页面' });
  let cancelledByComponent = false;
  // Observe the actual event after React's delegated handler; suppress jsdom navigation only.
  const observe = (event: MouseEvent) => {
    cancelledByComponent = event.defaultPrevented;
    event.preventDefault();
  };
  document.addEventListener('click', observe, { once: true });
  fireEvent.click(link);
  const url = new URL(link.getAttribute('href')!);
  expect(url.origin).toBe(window.location.origin);
  expect(url.pathname).toBe('/laicai/');
  expect(url.searchParams.get('keep')).toBe('now');
  expect(url.hash).toBe('#current');
  expect(url.searchParams.get('v')).toBeTruthy();
  expect(cancelledByComponent).toBe(false);
});
