import { Activity } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MarketSectionNav } from './MarketSectionNav';

const sections = [
  { id: 'test-trend', label: '日线走势' },
  { id: 'test-profile', label: '公司资料' },
  { id: 'test-source', label: '数据来源' },
];
const geometry = new Map<string, { top: number; height: number }>();
let frames: Map<number, FrameRequestCallback>;
let frameId: number;
const observers: { callback: ResizeObserverCallback; disconnect: ReturnType<typeof vi.fn> }[] = [];

function Layout({ profile = true, hidden = false }: { profile?: boolean; hidden?: boolean }) {
  return (
    <div className="stock-market">
      <MarketSectionNav label="测试页内容" sections={sections} />
      <section id="test-trend" style={{ scrollMarginTop: 158 }}>
        日线原值
      </section>
      {profile && (
        <div data-testid="profile-group">
          <section id="test-profile" hidden={hidden} style={{ scrollMarginTop: 158 }}>
            公司原值
          </section>
        </div>
      )}
      <section id="test-source" style={{ scrollMarginTop: 100 }}>
        来源原值
      </section>
    </div>
  );
}
async function flushFrames() {
  await act(async () => {
    await Promise.resolve();
    const pending = [...frames.values()];
    frames.clear();
    pending.forEach((callback) => callback(0));
  });
}
const link = (name: string) => screen.getByRole('link', { name });
const current = (name: string) => expect(link(name)).toHaveAttribute('aria-current', 'location');
beforeEach(() => {
  frames = new Map();
  frameId = 0;
  observers.length = 0;
  geometry.clear();
  geometry.set('test-trend', { top: 200, height: 400 });
  geometry.set('test-profile', { top: 800, height: 400 });
  geometry.set('test-source', { top: 1400, height: 300 });
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    frames.set(++frameId, callback);
    return frameId;
  });
  vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id));
  vi.stubGlobal(
    'ResizeObserver',
    class {
      disconnect = vi.fn();
      observe = vi.fn();
      constructor(callback: ResizeObserverCallback) {
        observers.push({ callback, disconnect: this.disconnect });
      }
    },
  );
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    const value = geometry.get(this.id) ?? { top: 0, height: 0 };
    return {
      x: 0,
      y: value.top,
      top: value.top,
      bottom: value.top + value.height,
      left: 0,
      right: 600,
      height: value.height,
      width: 600,
      toJSON: () => ({}),
    };
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('same-page market section navigation', () => {
  it('renders only targets actually present in this market root', async () => {
    const view = render(<Layout profile={false} />);
    expect(link('日线走势')).toHaveAttribute('href', '#test-trend');
    expect(screen.queryByRole('link', { name: '公司资料' })).toBeNull();
    view.rerender(<Layout />);
    await flushFrames();
    expect(link('公司资料')).toHaveAttribute('href', '#test-profile');
    view.rerender(<Layout profile={false} />);
    await flushFrames();
    expect(screen.queryByRole('link', { name: '公司资料' })).toBeNull();
  });

  it('ignores a same-name section elsewhere on the page', () => {
    render(
      <>
        <section id="test-profile">别的页面</section>
        <Layout profile={false} />
      </>,
    );
    expect(screen.queryByRole('link', { name: '公司资料' })).toBeNull();
    current('日线走势');
  });

  it('uses each existing scroll margin, with only one current link', async () => {
    render(<Layout />);
    current('日线走势');
    geometry.set('test-trend', { top: -500, height: 400 });
    geometry.set('test-profile', { top: 157, height: 400 });
    fireEvent.scroll(window);
    await flushFrames();
    current('公司资料');
    expect(link('日线走势')).not.toHaveAttribute('aria-current');
    geometry.set('test-source', { top: 110, height: 300 });
    fireEvent.scroll(window);
    await flushFrames();
    current('公司资料');
    geometry.set('test-profile', { top: -300, height: 400 });
    geometry.set('test-source', { top: 100, height: 300 });
    fireEvent.scroll(window);
    await flushFrames();
    current('数据来源');
  });

  it('does not change URL, history or scroll position while highlighting', async () => {
    window.history.replaceState({ original: true }, '', '/?page=market#original');
    const push = vi.spyOn(window.history, 'pushState');
    const replace = vi.spyOn(window.history, 'replaceState');
    const scroll = vi.spyOn(window, 'scrollTo');
    render(<Layout />);
    geometry.set('test-profile', { top: 100, height: 400 });
    fireEvent.scroll(window);
    fireEvent.resize(window);
    fireEvent(window, new HashChangeEvent('hashchange'));
    await flushFrames();
    current('公司资料');
    expect(window.location.href).toContain('/?page=market#original');
    expect(window.history.state).toEqual({ original: true });
    expect(push).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(scroll).not.toHaveBeenCalled();
  });

  it('keeps native fragment links and does not cancel their click', async () => {
    render(<Layout />);
    const target = link('公司资料');
    let cancelled: boolean | undefined;
    target.addEventListener('click', (event) => {
      cancelled = event.defaultPrevented;
      // Avoid JSDOM navigation; the component itself must leave it native.
      event.preventDefault();
    });
    fireEvent.click(target);
    expect(cancelled).toBe(false);
    expect(target).toHaveAttribute('href', '#test-profile');
    expect(target).not.toHaveAttribute('target');
    await flushFrames();
  });

  it('preserves the focused link when another section becomes current', async () => {
    render(<Layout />);
    const focused = link('日线走势');
    focused.focus();
    geometry.set('test-profile', { top: 100, height: 400 });
    fireEvent.scroll(window);
    await flushFrames();
    current('公司资料');
    expect(document.activeElement).toBe(focused);
    expect(link('日线走势')).toBe(focused);
  });

  it('remeasures expanded content without adding scroll history', async () => {
    render(<Layout />);
    geometry.set('test-profile', { top: 170, height: 400 });
    fireEvent.scroll(window);
    await flushFrames();
    current('日线走势');
    geometry.set('test-profile', { top: 150, height: 400 });
    act(() => observers[0].callback([], {} as ResizeObserver));
    await flushFrames();
    current('公司资料');
  });

  it('removes hidden targets and never highlights their old position', async () => {
    const view = render(<Layout />);
    geometry.set('test-profile', { top: 100, height: 400 });
    fireEvent.scroll(window);
    await flushFrames();
    current('公司资料');
    view.rerender(<Layout hidden />);
    await flushFrames();
    expect(screen.queryByRole('link', { name: '公司资料' })).toBeNull();
    current('日线走势');
  });

  it('keeps the first section when two columns start at the same height', async () => {
    render(<Layout />);
    geometry.set('test-profile', { top: 100, height: 400 });
    geometry.set('test-source', { top: 100, height: 300 });
    fireEvent.scroll(window);
    await flushFrames();
    current('公司资料');
  });

  it('never makes a zero-height first anchor current', async () => {
    geometry.set('test-trend', { top: 0, height: 0 });
    render(<Layout />);
    expect(link('日线走势')).toHaveAttribute('href', '#test-trend');
    expect(link('日线走势')).not.toHaveAttribute('aria-current');
    current('公司资料');
    geometry.set('test-profile', { top: 0, height: 0 });
    geometry.set('test-source', { top: 0, height: 0 });
    fireEvent.scroll(window);
    await flushFrames();
    expect(screen.getAllByRole('link').every((item) => !item.hasAttribute('aria-current'))).toBe(
      true,
    );
  });

  it('withdraws a link when its mounted ancestor becomes display none', async () => {
    render(<Layout />);
    geometry.set('test-profile', { top: 100, height: 400 });
    fireEvent.scroll(window);
    await flushFrames();
    current('公司资料');
    screen.getByTestId('profile-group').style.display = 'none';
    await flushFrames();
    expect(screen.queryByRole('link', { name: '公司资料' })).toBeNull();
    current('日线走势');
    screen.getByTestId('profile-group').style.display = '';
    await flushFrames();
    current('公司资料');
  });

  it('allows the last short section to become current at the actual page end', async () => {
    const height = vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(900);
    const total = vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(2000);
    const position = vi.spyOn(window, 'scrollY', 'get').mockReturnValue(1100);
    render(<Layout />);
    current('数据来源');
    height.mockRestore();
    total.mockRestore();
    position.mockRestore();
    await flushFrames();
  });

  it('does not select a zero-height terminal anchor at the page end', () => {
    vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(900);
    vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(2000);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(1100);
    geometry.set('test-source', { top: 900, height: 0 });
    render(<Layout />);
    expect(link('数据来源')).not.toHaveAttribute('aria-current');
    current('公司资料');
  });

  it('coalesces scroll events into one frame', async () => {
    render(<Layout />);
    await flushFrames();
    frames.clear();
    for (let index = 0; index < 10; index += 1) fireEvent.scroll(window);
    expect(frames.size).toBe(1);
    await flushFrames();
    expect(frames.size).toBe(0);
  });

  it('cleans up in a real hidden Activity and remeasures the same DOM on restoration', async () => {
    const view = render(
      <Activity mode="visible">
        <Layout />
      </Activity>,
    );
    await flushFrames();
    const original = link('日线走势');
    const prior = observers[0];
    const removed = vi.spyOn(window, 'removeEventListener');
    view.rerender(
      <Activity mode="hidden">
        <Layout />
      </Activity>,
    );
    expect(prior.disconnect).toHaveBeenCalled();
    for (const name of ['scroll', 'resize', 'hashchange'])
      expect(removed).toHaveBeenCalledWith(name, expect.any(Function));
    frames.clear();
    geometry.set('test-profile', { top: 100, height: 400 });
    fireEvent.scroll(window);
    act(() => prior.callback([], {} as ResizeObserver));
    expect(frames.size).toBe(0);
    view.rerender(
      <Activity mode="visible">
        <Layout />
      </Activity>,
    );
    await flushFrames();
    expect(link('日线走势')).toBe(original);
    current('公司资料');
    expect(observers).toHaveLength(2);
  });

  it('cancels a pending measurement and all observers on unmount', async () => {
    const view = render(<Layout />);
    await flushFrames();
    fireEvent.scroll(window);
    expect(frames.size).toBe(1);
    view.unmount();
    expect(frames.size).toBe(0);
    expect(observers[0].disconnect).toHaveBeenCalled();
    act(() => observers[0].callback([], {} as ResizeObserver));
    expect(frames.size).toBe(0);
  });

  it('supports a page with no currently mounted sections', async () => {
    render(<MarketSectionNav label="空页内容" sections={sections} />);
    expect(screen.getByRole('navigation', { name: '空页内容' })).toBeEmptyDOMElement();
    await waitFor(() => expect(screen.queryByRole('link')).toBeNull());
  });
});
