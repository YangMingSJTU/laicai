import { Activity, StrictMode, type Dispatch, type SetStateAction } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MarketQueryIntentProvider, useMarketQueryIntent } from './market-query-intents';

const STORAGE_KEY = 'laicai.market-query-intents.v1';
const KEY = 'stock.distribution-history';
const ID = 'XSHG:600519';
type Setter = Dispatch<SetStateAction<boolean>>;
const saved = () =>
  JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? '{"version":1,"items":{}}') as {
    version: number;
    items: Record<string, Record<string, boolean>>;
  };
function Probe({
  name = KEY,
  label = '查询历史',
  capture,
}: {
  name?: string;
  label?: string;
  capture?: (setter: Setter) => void;
}) {
  const [open, setOpen] = useMarketQueryIntent(name);
  return (
    <>
      <button
        aria-expanded={open}
        onClick={() => {
          setOpen((previous) => !previous);
          capture?.(setOpen);
        }}
      >
        {label}
      </button>
      <button onClick={() => setOpen(true)}>打开 {label}</button>
      <button onClick={() => setOpen(false)}>关闭 {label}</button>
      <button
        onClick={() => {
          setOpen((previous) => !previous);
          setOpen((previous) => !previous);
        }}
      >
        连续切换 {label}
      </button>
    </>
  );
}
function Page({
  scope = 'real',
  id = ID,
  name = KEY,
}: {
  scope?: 'real' | 'fixture';
  id?: string;
  name?: string;
}) {
  return (
    <MarketQueryIntentProvider scope={scope} instrumentId={id}>
      <Probe name={name} />
    </MarketQueryIntentProvider>
  );
}
const button = (name = '查询历史') => screen.getByRole('button', { name });
const expectOpen = (value: boolean, label = '查询历史') =>
  expect(button(label)).toHaveAttribute('aria-expanded', String(value));
beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
});

describe('independent bounded market query intents', () => {
  it('adds no DOM, defaults closed and performs no render-time write or IO', () => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const network = vi.spyOn(globalThis, 'fetch');
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    const replace = vi.spyOn(history, 'replaceState');
    const push = vi.spyOn(history, 'pushState');
    const view = render(<Page />);
    expect(view.container.children).toHaveLength(4);
    expect(view.container.firstElementChild).toBe(button());
    expectOpen(false);
    for (const spy of [writes, network, scroll, focus, replace, push])
      expect(spy).not.toHaveBeenCalled();
  });

  it('does not write during StrictMode render or hydration of remembered true', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { [`real:${ID}`]: { [KEY]: true } } }),
    );
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const network = vi.spyOn(globalThis, 'fetch');
    render(
      <StrictMode>
        <Page />
      </StrictMode>,
    );
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
    expect(network).not.toHaveBeenCalled();
  });

  it('synchronously saves an explicit last event before unmount and restores only the bool', () => {
    const view = render(<Page />);
    fireEvent.click(button());
    expect(saved()).toEqual({ version: 1, items: { [`real:${ID}`]: { [KEY]: true } } });
    view.unmount();
    const network = vi.spyOn(globalThis, 'fetch');
    render(<Page />);
    expectOpen(true);
    expect(network).not.toHaveBeenCalled();
  });

  it('saves false, applies functional updates to the latest state and skips unchanged writes', () => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page />);
    fireEvent.click(button('关闭 查询历史'));
    expect(writes).not.toHaveBeenCalled();
    fireEvent.click(button('打开 查询历史'));
    fireEvent.click(button('打开 查询历史'));
    expect(writes).toHaveBeenCalledTimes(1);
    fireEvent.click(button('连续切换 查询历史'));
    expectOpen(true);
    expect(writes).toHaveBeenCalledTimes(3);
    fireEvent.click(button('关闭 查询历史'));
    expectOpen(false);
    expect(saved().items[`real:${ID}`][KEY]).toBe(false);
  });

  it('synchronizes consumers inside one provider', () => {
    render(
      <MarketQueryIntentProvider scope="real" instrumentId={ID}>
        <Probe label="甲" />
        <Probe label="乙" />
      </MarketQueryIntentProvider>,
    );
    fireEvent.click(button('甲'));
    expectOpen(true, '乙');
    fireEvent.click(button('乙'));
    expectOpen(false, '甲');
  });

  it('isolates identity changes without a caller key and restores each valid identity', () => {
    const view = render(<Page />);
    fireEvent.click(button());
    view.rerender(<Page id="XSHG:510300" />);
    expectOpen(false);
    fireEvent.click(button('连续切换 查询历史'));
    view.rerender(<Page scope="fixture" id="TEST:QUERY_INTENT" />);
    expectOpen(false);
    fireEvent.click(button());
    view.rerender(<Page />);
    expectOpen(true);
    expect(saved().items).toEqual({
      [`real:${ID}`]: { [KEY]: true },
      'real:XSHG:510300': { [KEY]: false },
      'fixture:TEST:QUERY_INTENT': { [KEY]: true },
    });
  });

  it('keeps an old setter bound to its original identity instead of mutating the new one', () => {
    let original: Setter | undefined;
    const view = render(
      <MarketQueryIntentProvider scope="real" instrumentId={ID}>
        <Probe capture={(setter) => (original = setter)} />
      </MarketQueryIntentProvider>,
    );
    fireEvent.click(button());
    view.rerender(<Page scope="fixture" id="TEST:QUERY_INTENT" />);
    act(() => original!(false));
    expectOpen(false);
    expect(saved().items[`real:${ID}`]).toEqual({ [KEY]: false });
    expect(saved().items['fixture:TEST:QUERY_INTENT']).toBeUndefined();
  });

  it('does not read or write passive preferences, locators, local storage or query data', () => {
    sessionStorage.setItem('laicai.market-disclosures.v1', 'passive-unchanged');
    sessionStorage.setItem('laicai.market-reading-positions.v1', 'locator-unchanged');
    localStorage.setItem(STORAGE_KEY, 'not-session');
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const network = vi.spyOn(globalThis, 'fetch');
    render(<Page />);
    fireEvent.click(button());
    expect(reads.mock.calls.every(([name]) => name === STORAGE_KEY)).toBe(true);
    expect(writes.mock.calls.every(([name]) => name === STORAGE_KEY)).toBe(true);
    expect(writes.mock.instances.every((storage) => storage === sessionStorage)).toBe(true);
    expect(network).not.toHaveBeenCalled();
    reads.mockRestore();
    expect(sessionStorage.getItem('laicai.market-disclosures.v1')).toBe('passive-unchanged');
    expect(sessionStorage.getItem('laicai.market-reading-positions.v1')).toBe('locator-unchanged');
    expect(localStorage.getItem(STORAGE_KEY)).toBe('not-session');
  });

  it('keeps contextless consumers local and does not share state across mounts or consumers', () => {
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const view = render(
      <>
        <Probe label="甲" />
        <Probe label="乙" />
      </>,
    );
    fireEvent.click(button('甲'));
    expectOpen(true, '甲');
    expectOpen(false, '乙');
    view.unmount();
    render(<Probe label="甲" />);
    expectOpen(false, '甲');
    expect(reads).not.toHaveBeenCalled();
    expect(writes).not.toHaveBeenCalled();
  });

  it.each([
    'stock.company-notes',
    'stock.distribution-history:cursor',
    'stock.distribution-history\n',
    'experiment.details:cursor',
    'permission',
    '',
  ])('keeps the unknown string key %j local, not a persisted query or permission', (name) => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page name={name} />);
    expectOpen(false);
    fireEvent.click(button());
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
  });

  it('does not confuse an unknown local key with the recognized provider value', () => {
    render(
      <MarketQueryIntentProvider scope="real" instrumentId={ID}>
        <Probe label="合法" />
        <Probe name="permission" label="本地" />
      </MarketQueryIntentProvider>,
    );
    fireEvent.click(button('本地'));
    expectOpen(false, '合法');
    fireEvent.click(button('合法'));
    expect(saved().items[`real:${ID}`]).toEqual({ [KEY]: true });
  });

  it.each([
    ['fixture', ID],
    ['real', 'TEST:QUERY_INTENT'],
    ['real', 'XSHG:600519\n'],
    ['real', 'XSHG:600519\u00a0'],
    ['real', 'xshg:600519'],
    ['real', 'XSHG'],
    ['real', 'XSHG:'],
    ['real', 'XSHG:600519?mode=fixture'],
    ['real', `XSHG:${'A'.repeat(76)}`],
    ['fixture', 'TEST:../OTHER'],
    ['demo', ID],
  ])('keeps invalid identity %s / %j local without storage access', (scope, id) => {
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page scope={scope as 'real' | 'fixture'} id={id} />);
    expectOpen(false);
    fireEvent.click(button());
    expectOpen(true);
    expect(reads).not.toHaveBeenCalled();
    expect(writes).not.toHaveBeenCalled();
  });

  it('never coerces a nonstring identity or key', () => {
    const bad = {
      toString: () => {
        throw new Error('must not coerce');
      },
    };
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const view = render(<Page id={bad as unknown as string} />);
    fireEvent.click(button());
    expectOpen(true);
    view.rerender(<Page name={bad as unknown as string} />);
    expectOpen(false);
    fireEvent.click(button());
    expectOpen(false);
    expect(writes).not.toHaveBeenCalled();
  });

  it('rejects nonboolean direct and functional updates without coercion', () => {
    let update: Setter | undefined;
    render(
      <MarketQueryIntentProvider scope="real" instrumentId={ID}>
        <Probe capture={(setter) => (update = setter)} />
      </MarketQueryIntentProvider>,
    );
    fireEvent.click(button());
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    act(() => update!('false' as unknown as boolean));
    act(() => update!(() => 0 as unknown as boolean));
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
  });

  it.each([
    ['broken JSON', '{'],
    ['null', 'null'],
    ['array', '[]'],
    ['wrong version', '{"version":2,"items":{}}'],
    ['string version', '{"version":"1","items":{}}'],
    ['missing items', '{"version":1}'],
    ['array items', '{"version":1,"items":[]}'],
    ['extra top field', '{"version":1,"items":{},"cursor":"bad"}'],
    ['oversized raw', ' '.repeat(1_000_001)],
  ])('ignores %s without a render write and writes only the new explicit bool', (_label, raw) => {
    sessionStorage.setItem(STORAGE_KEY, raw);
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page />);
    expectOpen(false);
    expect(writes).not.toHaveBeenCalled();
    fireEvent.click(button());
    expect(saved()).toEqual({ version: 1, items: { [`real:${ID}`]: { [KEY]: true } } });
  });

  it('filters saved facts, cursors, invalid values, unknown keys and malformed identities', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [`real:${ID}`]: { [KEY]: 'true', cursor: 'do-not-replay', permission: true },
          'real:XSHG:510300': { [KEY]: false, facts: { cash: 100 } },
          'fixture:TEST:VALID': { [KEY]: true },
          'fixture:XSHG:600519': { [KEY]: true },
          'real:TEST:BAD': { [KEY]: true },
          'demo:XSHG:600519': { [KEY]: true },
          'real:XSHG:600519\n': { [KEY]: true },
          'fixture:TEST:ARRAY': [],
        },
      }),
    );
    render(<Page />);
    expectOpen(false);
    fireEvent.click(button());
    expect(saved()).toEqual({
      version: 1,
      items: {
        'real:XSHG:510300': { [KEY]: false },
        'fixture:TEST:VALID': { [KEY]: true },
        [`real:${ID}`]: { [KEY]: true },
      },
    });
  });

  it.each([true, false])(
    'restores the saved boolean %s without treating it as a request',
    (open) => {
      sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ version: 1, items: { [`real:${ID}`]: { [KEY]: open } } }),
      );
      const network = vi.spyOn(globalThis, 'fetch');
      render(<Page />);
      expectOpen(open);
      expect(network).not.toHaveBeenCalled();
    },
  );

  it('ignores a nonstring storage response without string conversion', () => {
    const bad = {
      toString: () => {
        throw new Error('must not coerce');
      },
    };
    vi.spyOn(Storage.prototype, 'getItem').mockReturnValue(bad as unknown as string);
    render(<Page />);
    expectOpen(false);
    fireEvent.click(button());
    expectOpen(true);
  });

  it.each(['getItem', 'setItem'] as const)(
    'remains interactive when storage rejects %s',
    (method) => {
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException('denied', 'SecurityError');
      });
      render(<Page />);
      fireEvent.click(button());
      expectOpen(true);
      fireEvent.click(button());
      expectOpen(false);
    },
  );

  it('bounds stored identities to 100 and refreshes recency only on an actual change', () => {
    const items = Object.fromEntries(
      Array.from({ length: 105 }, (_, index) => [`fixture:TEST:QUERY_${index}`, { [KEY]: true }]),
    );
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ version: 1, items }));
    const view = render(<Page scope="fixture" id="TEST:QUERY_5" />);
    expectOpen(true);
    fireEvent.click(button());
    view.rerender(<Page />);
    fireEvent.click(button());
    const stored = saved();
    expect(Object.keys(stored.items)).toHaveLength(100);
    expect(stored.items['fixture:TEST:QUERY_0']).toBeUndefined();
    expect(stored.items['fixture:TEST:QUERY_6']).toBeUndefined();
    expect(stored.items['fixture:TEST:QUERY_5']).toEqual({ [KEY]: false });
    expect(
      Object.values(stored.items).every(
        (value) => Object.keys(value).length === 1 && typeof value[KEY] === 'boolean',
      ),
    ).toBe(true);
  });

  it('preserves another identity changed after this mounted store was initialized', () => {
    render(<Page />);
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { 'fixture:TEST:OTHER': { [KEY]: true } } }),
    );
    fireEvent.click(button());
    expect(saved().items['fixture:TEST:OTHER']).toEqual({ [KEY]: true });
  });

  it('preserves the last click through actual Activity cleanup and same-DOM reveal', () => {
    const content = <Page />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    const original = button();
    fireEvent.click(original);
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    expect(saved().items[`real:${ID}`][KEY]).toBe(true);
    const network = vi.spyOn(globalThis, 'fetch');
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(button()).toBe(original);
    expectOpen(true);
    expect(network).not.toHaveBeenCalled();
  });
});

const RUNS_KEY = 'etf.collection-runs';
function PairedPage({
  scope = 'real',
  id = 'XSHG:510300',
}: {
  scope?: 'real' | 'fixture';
  id?: string;
}) {
  return (
    <MarketQueryIntentProvider scope={scope} instrumentId={id}>
      <Probe label="分红历史" />
      <Probe name={RUNS_KEY} label="运行信息" />
    </MarketQueryIntentProvider>
  );
}

describe('independent collection-run and distribution query intents', () => {
  it('persists the new closed run-info key as a boolean, independently of stock intent', () => {
    render(<PairedPage />);
    fireEvent.click(button('运行信息'));
    expectOpen(true, '运行信息');
    expectOpen(false, '分红历史');
    expect(saved()).toEqual({
      version: 1,
      items: { 'real:XSHG:510300': { [RUNS_KEY]: true } },
    });
    fireEvent.click(button('分红历史'));
    expect(saved().items['real:XSHG:510300']).toEqual({ [KEY]: true, [RUNS_KEY]: true });
    fireEvent.click(button('运行信息'));
    expect(saved().items['real:XSHG:510300']).toEqual({ [KEY]: true, [RUNS_KEY]: false });
    expectOpen(true, '分红历史');
  });

  it('reads an existing stock-only v1 entry and preserves it while saving run intent', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { 'real:XSHG:510300': { [KEY]: true } } }),
    );
    render(<PairedPage />);
    expectOpen(true, '分红历史');
    expectOpen(false, '运行信息');
    fireEvent.click(button('运行信息'));
    expect(saved()).toEqual({
      version: 1,
      items: { 'real:XSHG:510300': { [KEY]: true, [RUNS_KEY]: true } },
    });
  });

  it('hydrates both known booleans without a render write, fetch or query data', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: { 'real:XSHG:510300': { [KEY]: true, [RUNS_KEY]: true } },
      }),
    );
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const network = vi.spyOn(globalThis, 'fetch');
    render(
      <StrictMode>
        <PairedPage />
      </StrictMode>,
    );
    expectOpen(true, '分红历史');
    expectOpen(true, '运行信息');
    expect(writes).not.toHaveBeenCalled();
    expect(network).not.toHaveBeenCalled();
  });

  it('shares the same run key within one provider but never shares another key', () => {
    render(
      <MarketQueryIntentProvider scope="real" instrumentId="XSHG:510300">
        <Probe label="分红历史" />
        <Probe name={RUNS_KEY} label="运行甲" />
        <Probe name={RUNS_KEY} label="运行乙" />
      </MarketQueryIntentProvider>,
    );
    fireEvent.click(button('运行甲'));
    expectOpen(true, '运行乙');
    expectOpen(false, '分红历史');
    fireEvent.click(button('运行乙'));
    expectOpen(false, '运行甲');
    expect(saved().items['real:XSHG:510300']).toEqual({ [RUNS_KEY]: false });
  });

  it.each([
    [KEY, RUNS_KEY],
    [RUNS_KEY, KEY],
  ])('saving %s preserves another key changed after mount', (updatedKey, otherKey) => {
    render(<PairedPage />);
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { 'real:XSHG:510300': { [otherKey]: false } } }),
    );
    fireEvent.click(button(updatedKey === KEY ? '分红历史' : '运行信息'));
    expect(saved().items['real:XSHG:510300']).toEqual({ [otherKey]: false, [updatedKey]: true });
  });

  it('keeps both keys isolated across valid real and fixture identities', () => {
    const view = render(<PairedPage />);
    fireEvent.click(button('运行信息'));
    view.rerender(<PairedPage scope="fixture" id="TEST:COLLECTION_RUNS" />);
    expectOpen(false, '运行信息');
    expectOpen(false, '分红历史');
    fireEvent.click(button('分红历史'));
    view.rerender(<PairedPage />);
    expectOpen(true, '运行信息');
    expectOpen(false, '分红历史');
    expect(saved().items).toEqual({
      'real:XSHG:510300': { [RUNS_KEY]: true },
      'fixture:TEST:COLLECTION_RUNS': { [KEY]: true },
    });
  });

  it('keeps a mismatched identity usable locally without reading or writing storage', () => {
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<PairedPage scope="real" id="TEST:COLLECTION_RUNS" />);
    fireEvent.click(button('运行信息'));
    expectOpen(true, '运行信息');
    expectOpen(false, '分红历史');
    fireEvent.click(button('分红历史'));
    expectOpen(true, '分红历史');
    expectOpen(true, '运行信息');
    expect(reads).not.toHaveBeenCalled();
    expect(writes).not.toHaveBeenCalled();
  });

  it('retains only independently strict boolean keys from a mixed saved entry', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          'real:XSHG:510300': { [KEY]: 'true', [RUNS_KEY]: false, permission: true, cursor: 'old' },
          [`real:${ID}`]: { [KEY]: true, [RUNS_KEY]: { open: true } },
        },
      }),
    );
    render(<PairedPage />);
    expectOpen(false, '分红历史');
    expectOpen(false, '运行信息');
    fireEvent.click(button('运行信息'));
    expect(saved().items).toEqual({
      [`real:${ID}`]: { [KEY]: true },
      'real:XSHG:510300': { [RUNS_KEY]: true },
    });
  });

  it('keeps near-match and unknown run keys local without erasing either known value', () => {
    render(
      <MarketQueryIntentProvider scope="real" instrumentId="XSHG:510300">
        <Probe name={RUNS_KEY} label="运行信息" />
        <Probe name="etf.collection-runs:cursor" label="未知" />
      </MarketQueryIntentProvider>,
    );
    fireEvent.click(button('运行信息'));
    const before = sessionStorage.getItem(STORAGE_KEY);
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    fireEvent.click(button('未知'));
    expectOpen(true, '未知');
    expectOpen(true, '运行信息');
    expect(writes).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(STORAGE_KEY)).toBe(before);
  });

  it('keeps contextless run intents local to each consumer and mount', () => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const view = render(
      <>
        <Probe name={RUNS_KEY} label="运行甲" />
        <Probe name={RUNS_KEY} label="运行乙" />
      </>,
    );
    fireEvent.click(button('运行甲'));
    expectOpen(true, '运行甲');
    expectOpen(false, '运行乙');
    view.unmount();
    render(<Probe name={RUNS_KEY} label="运行甲" />);
    expectOpen(false, '运行甲');
    expect(reads).not.toHaveBeenCalled();
    expect(writes).not.toHaveBeenCalled();
  });

  it.each(['getItem', 'setItem'] as const)(
    'keeps both panels usable after rejected %s',
    (method) => {
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException('denied', 'SecurityError');
      });
      render(<PairedPage />);
      fireEvent.click(button('运行信息'));
      fireEvent.click(button('分红历史'));
      expectOpen(true, '运行信息');
      expectOpen(true, '分红历史');
      fireEvent.click(button('运行信息'));
      expectOpen(false, '运行信息');
      expectOpen(true, '分红历史');
    },
  );

  it('keeps the 100-identity bound for entries containing either or both closed keys', () => {
    const items = Object.fromEntries(
      Array.from({ length: 105 }, (_, index) => [
        `fixture:TEST:RUN_${index}`,
        index % 2 ? { [KEY]: true, [RUNS_KEY]: false } : { [RUNS_KEY]: true },
      ]),
    );
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ version: 1, items }));
    render(<PairedPage scope="fixture" id="TEST:RUN_5" />);
    expectOpen(true, '分红历史');
    expectOpen(false, '运行信息');
    fireEvent.click(button('运行信息'));
    const stored = saved();
    expect(Object.keys(stored.items)).toHaveLength(100);
    expect(stored.items['fixture:TEST:RUN_0']).toBeUndefined();
    expect(stored.items['fixture:TEST:RUN_5']).toEqual({ [KEY]: true, [RUNS_KEY]: true });
    expect(
      Object.values(stored.items).every((value) =>
        Object.entries(value).every(
          ([key, value]) => (key === KEY || key === RUNS_KEY) && typeof value === 'boolean',
        ),
      ),
    ).toBe(true);
  });

  it('saves both functional updates before Activity cleanup and restores the same controls', () => {
    const content = <PairedPage />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    const original = button('运行信息');
    fireEvent.click(original);
    fireEvent.click(button('分红历史'));
    fireEvent.click(button('连续切换 运行信息'));
    expect(saved().items['real:XSHG:510300']).toEqual({ [KEY]: true, [RUNS_KEY]: true });
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    const network = vi.spyOn(globalThis, 'fetch');
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(button('运行信息')).toBe(original);
    expectOpen(true, '运行信息');
    expectOpen(true, '分红历史');
    expect(network).not.toHaveBeenCalled();
  });
});

const EXPERIMENT_KEYS = ['experiment.directory', 'experiment.details'] as const;
const ALL_INTENTS = [KEY, RUNS_KEY, ...EXPERIMENT_KEYS] as const;
function ExperimentIntents({
  scope = 'real',
  id = 'XSHG:510300',
}: {
  scope?: 'real' | 'fixture';
  id?: string;
}) {
  return (
    <MarketQueryIntentProvider scope={scope} instrumentId={id}>
      {ALL_INTENTS.map((name) => (
        <Probe key={name} name={name} label={name} />
      ))}
    </MarketQueryIntentProvider>
  );
}

describe('experiment query-intent preferences, never selected subjects or permissions', () => {
  it.each(EXPERIMENT_KEYS)('persists and restores only the independent %s boolean', (name) => {
    const view = render(<ExperimentIntents />);
    fireEvent.click(button(name));
    expect(saved().items['real:XSHG:510300']).toEqual({ [name]: true });
    view.unmount();
    const network = vi.spyOn(globalThis, 'fetch');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<ExperimentIntents />);
    for (const intent of ALL_INTENTS) expectOpen(intent === name, intent);
    expect(writes).not.toHaveBeenCalled();
    expect(network).not.toHaveBeenCalled();
  });

  it('keeps all four query keys independent through same-event functional updates', () => {
    render(<ExperimentIntents />);
    for (const name of ALL_INTENTS) fireEvent.click(button(name));
    expect(saved().items['real:XSHG:510300']).toEqual(
      Object.fromEntries(ALL_INTENTS.map((name) => [name, true])),
    );
    fireEvent.click(button('关闭 experiment.directory'));
    fireEvent.click(button('连续切换 experiment.details'));
    for (const name of ALL_INTENTS) expectOpen(name !== 'experiment.directory', name);
    expect(saved().items['real:XSHG:510300']).toEqual({
      [KEY]: true,
      [RUNS_KEY]: true,
      'experiment.directory': false,
      'experiment.details': true,
    });
  });

  it.each(ALL_INTENTS)('saving %s preserves the other three keys changed after mount', (name) => {
    render(<ExperimentIntents />);
    const others = Object.fromEntries(
      ALL_INTENTS.filter((other) => other !== name).map((other) => [other, false]),
    );
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { 'real:XSHG:510300': others } }),
    );
    fireEvent.click(button(name));
    expect(saved().items['real:XSHG:510300']).toEqual({ ...others, [name]: true });
  });

  it('shares one experiment key only within the same provider, never another key', () => {
    render(
      <MarketQueryIntentProvider scope="fixture" instrumentId="TEST:EXPERIMENT_INTENTS">
        <Probe name="experiment.details" label="详情甲" />
        <Probe name="experiment.details" label="详情乙" />
        <Probe name="experiment.directory" label="目录" />
      </MarketQueryIntentProvider>,
    );
    fireEvent.click(button('详情甲'));
    expectOpen(true, '详情乙');
    expectOpen(false, '目录');
    expect(saved().items['fixture:TEST:EXPERIMENT_INTENTS']).toEqual({
      'experiment.details': true,
    });
  });

  it('isolates both experiment preferences by valid scope and instrument identity', () => {
    const view = render(<ExperimentIntents />);
    fireEvent.click(button('experiment.directory'));
    view.rerender(<ExperimentIntents scope="fixture" id="TEST:EXPERIMENT_INTENTS" />);
    expectOpen(false, 'experiment.directory');
    expectOpen(false, 'experiment.details');
    fireEvent.click(button('experiment.details'));
    view.rerender(<ExperimentIntents id="XSHG:600519" />);
    expectOpen(false, 'experiment.details');
    fireEvent.click(button('experiment.directory'));
    view.rerender(<ExperimentIntents />);
    expectOpen(true, 'experiment.directory');
    expectOpen(false, 'experiment.details');
    expect(saved().items).toEqual({
      'real:XSHG:510300': { 'experiment.directory': true },
      'fixture:TEST:EXPERIMENT_INTENTS': { 'experiment.details': true },
      'real:XSHG:600519': { 'experiment.directory': true },
    });
  });

  it.each([' experiment.directory', 'experiment.directory:cursor', 'experiment.details\n'])(
    'keeps the near-match key %j local without accepting a query subject',
    (name) => {
      const writes = vi.spyOn(Storage.prototype, 'setItem');
      render(<Page name={name} />);
      fireEvent.click(button());
      expectOpen(true);
      expect(writes).not.toHaveBeenCalled();
    },
  );

  it('sanitizes each new value independently without preserving account, report or cursor fields', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          'real:XSHG:510300': {
            [KEY]: true,
            [RUNS_KEY]: false,
            'experiment.directory': 'true',
            'experiment.details': false,
            account_id: 'do-not-store',
            report: { cash: 100 },
            cursor: 'old',
            archived: true,
            range: '1y',
          },
        },
      }),
    );
    render(<ExperimentIntents />);
    expectOpen(false, 'experiment.directory');
    expectOpen(false, 'experiment.details');
    fireEvent.click(button('experiment.directory'));
    expect(saved().items['real:XSHG:510300']).toEqual({
      [KEY]: true,
      [RUNS_KEY]: false,
      'experiment.directory': true,
      'experiment.details': false,
    });
  });

  it('retains all four preferences through actual Activity cleanup without query or passive writes', () => {
    sessionStorage.setItem('laicai.market-disclosures.v1', 'untouched-passive');
    const content = <ExperimentIntents />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    const original = button('experiment.details');
    for (const name of ALL_INTENTS) fireEvent.click(button(name));
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    const network = vi.spyOn(globalThis, 'fetch');
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(button('experiment.details')).toBe(original);
    for (const name of ALL_INTENTS) expectOpen(true, name);
    expect(network).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('laicai.market-disclosures.v1')).toBe('untouched-passive');
  });

  it('keeps all four usable but unpersisted when the scope and TEST identity mismatch', () => {
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<ExperimentIntents scope="real" id="TEST:EXPERIMENT_INTENTS" />);
    for (const name of ALL_INTENTS) fireEvent.click(button(name));
    for (const name of ALL_INTENTS) expectOpen(true, name);
    expect(reads).not.toHaveBeenCalled();
    expect(writes).not.toHaveBeenCalled();
  });

  it('retains the 100-identity bound with all four strict preferences', () => {
    const values = Object.fromEntries(ALL_INTENTS.map((name) => [name, false]));
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: Object.fromEntries(
          Array.from({ length: 105 }, (_, index) => [`fixture:TEST:EXPERIMENT_${index}`, values]),
        ),
      }),
    );
    render(<ExperimentIntents scope="fixture" id="TEST:EXPERIMENT_5" />);
    fireEvent.click(button('experiment.details'));
    expect(Object.keys(saved().items)).toHaveLength(100);
    expect(saved().items['fixture:TEST:EXPERIMENT_0']).toBeUndefined();
    expect(saved().items['fixture:TEST:EXPERIMENT_5']).toEqual({
      ...values,
      'experiment.details': true,
    });
  });
});

const STRATEGY_DIRECTORY = 'strategy.directory';
const STRATEGY_INTENTS = [...ALL_INTENTS, STRATEGY_DIRECTORY];
function StrategyIntents({
  scope = 'real',
  id = 'XSHG:510300',
}: {
  scope?: 'real' | 'fixture';
  id?: string;
}) {
  return (
    <MarketQueryIntentProvider scope={scope} instrumentId={id}>
      {STRATEGY_INTENTS.map((name) => (
        <Probe key={name} name={name} label={name} />
      ))}
    </MarketQueryIntentProvider>
  );
}

describe('registered strategy directory intent, not loaded-history expansion', () => {
  it('restores only its explicit bool without a render write, fetch or selected release', () => {
    const view = render(<StrategyIntents />);
    fireEvent.click(button(STRATEGY_DIRECTORY));
    expect(saved().items['real:XSHG:510300']).toEqual({ [STRATEGY_DIRECTORY]: true });
    view.unmount();
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const network = vi.spyOn(globalThis, 'fetch');
    render(<StrategyIntents />);
    for (const name of STRATEGY_INTENTS) expectOpen(name === STRATEGY_DIRECTORY, name);
    expect(writes).not.toHaveBeenCalled();
    expect(network).not.toHaveBeenCalled();
  });

  it('keeps all five booleans independently merged through functional updates', () => {
    render(<StrategyIntents />);
    for (const name of STRATEGY_INTENTS) fireEvent.click(button(name));
    fireEvent.click(button(`连续切换 ${STRATEGY_DIRECTORY}`));
    fireEvent.click(button('关闭 experiment.directory'));
    expect(saved().items['real:XSHG:510300']).toEqual(
      Object.fromEntries(STRATEGY_INTENTS.map((name) => [name, name !== 'experiment.directory'])),
    );
    for (const name of STRATEGY_INTENTS) expectOpen(name !== 'experiment.directory', name);
  });

  it.each(STRATEGY_INTENTS)('saving %s preserves all other keys written after mount', (name) => {
    render(<StrategyIntents />);
    const others = Object.fromEntries(
      STRATEGY_INTENTS.filter((other) => other !== name).map((other) => [other, false]),
    );
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { 'real:XSHG:510300': others } }),
    );
    fireEvent.click(button(name));
    expect(saved().items['real:XSHG:510300']).toEqual({ ...others, [name]: true });
  });

  it('isolates real instruments and explicit TEST scope without requiring a caller key', () => {
    const view = render(<StrategyIntents />);
    fireEvent.click(button(STRATEGY_DIRECTORY));
    view.rerender(<StrategyIntents scope="fixture" id="TEST:STRATEGY_INTENTS" />);
    expectOpen(false, STRATEGY_DIRECTORY);
    fireEvent.click(button(STRATEGY_DIRECTORY));
    view.rerender(<StrategyIntents id="XSHG:600519" />);
    expectOpen(false, STRATEGY_DIRECTORY);
    view.rerender(<StrategyIntents />);
    expectOpen(true, STRATEGY_DIRECTORY);
    expect(saved().items).toEqual({
      'real:XSHG:510300': { [STRATEGY_DIRECTORY]: true },
      'fixture:TEST:STRATEGY_INTENTS': { [STRATEGY_DIRECTORY]: true },
    });
  });

  it('keeps invalid scope/TEST identity local without touching storage', () => {
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<StrategyIntents scope="real" id="TEST:STRATEGY_INTENTS" />);
    fireEvent.click(button(STRATEGY_DIRECTORY));
    expectOpen(true, STRATEGY_DIRECTORY);
    expect(reads).not.toHaveBeenCalled();
    expect(writes).not.toHaveBeenCalled();
  });

  it.each([
    ' strategy.directory',
    'strategy.directory:cursor',
    'strategy.history',
    'strategy.observation',
  ])('keeps non-query and near-match strategy key %j unpersisted', (name) => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page name={name} />);
    fireEvent.click(button());
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
  });

  it('sanitizes release references, cursors, expanded counts and nonboolean intent values', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          'real:XSHG:510300': {
            [KEY]: true,
            [STRATEGY_DIRECTORY]: 'true',
            release_id: 'not-a-preference',
            cursor: 'old',
            loaded_count: 40,
            'strategy.history': true,
          },
        },
      }),
    );
    render(<StrategyIntents />);
    expectOpen(false, STRATEGY_DIRECTORY);
    fireEvent.click(button(STRATEGY_DIRECTORY));
    expect(saved().items['real:XSHG:510300']).toEqual({
      [KEY]: true,
      [STRATEGY_DIRECTORY]: true,
    });
  });

  it.each(['getItem', 'setItem'] as const)(
    'keeps strategy intent usable after refused %s',
    (method) => {
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException('blocked', 'SecurityError');
      });
      render(<StrategyIntents />);
      fireEvent.click(button(STRATEGY_DIRECTORY));
      expectOpen(true, STRATEGY_DIRECTORY);
      fireEvent.click(button(STRATEGY_DIRECTORY));
      expectOpen(false, STRATEGY_DIRECTORY);
    },
  );

  it('retains the same strategy control through Activity without a query or passive write', () => {
    sessionStorage.setItem('laicai.market-disclosures.v1', 'unchanged-passive');
    const content = <StrategyIntents />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    const original = button(STRATEGY_DIRECTORY);
    fireEvent.click(original);
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    const network = vi.spyOn(globalThis, 'fetch');
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(button(STRATEGY_DIRECTORY)).toBe(original);
    expectOpen(true, STRATEGY_DIRECTORY);
    expect(saved().items['real:XSHG:510300'][STRATEGY_DIRECTORY]).toBe(true);
    expect(network).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('laicai.market-disclosures.v1')).toBe('unchanged-passive');
  });

  it('preserves the 100-identity cap with the new directory intent and older keys', () => {
    const values = Object.fromEntries(STRATEGY_INTENTS.map((name) => [name, false]));
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: Object.fromEntries(
          Array.from({ length: 105 }, (_, index) => [`fixture:TEST:STRATEGY_${index}`, values]),
        ),
      }),
    );
    render(<StrategyIntents scope="fixture" id="TEST:STRATEGY_5" />);
    fireEvent.click(button(STRATEGY_DIRECTORY));
    expect(Object.keys(saved().items)).toHaveLength(100);
    expect(saved().items['fixture:TEST:STRATEGY_0']).toBeUndefined();
    expect(saved().items['fixture:TEST:STRATEGY_5']).toEqual({
      ...values,
      [STRATEGY_DIRECTORY]: true,
    });
  });
});
