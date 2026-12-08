import { Activity, type Dispatch, type SetStateAction } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  MarketDisclosureProvider,
  RememberedMarketDetails,
  useMarketDisclosure,
} from './market-disclosures';

const STORAGE_KEY = 'laicai.market-disclosures.v1';
const ID = 'XSHG:600519';
const KEY = 'stock.company-notes';
const recordKey = (index: number) =>
  `fund.distribution-record:${index.toString(16).padStart(64, '0')}`;
const observationKey = (index: number) => `etf.observation:${index.toString(16).padStart(64, '0')}`;
type Setter = Dispatch<SetStateAction<boolean>>;
function saved() {
  return JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? '{"version":1,"items":{}}') as {
    version: number;
    items: Record<string, Record<string, boolean>>;
  };
}
function Probe({
  name = KEY,
  label = '展开',
  capture,
}: {
  name?: string;
  label?: string;
  capture?: (setter: Setter) => void;
}) {
  const [open, setOpen] = useMarketDisclosure(name);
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
      <button onClick={() => setOpen(false)}>关闭 {label}</button>
      <button onClick={() => setOpen(true)}>打开 {label}</button>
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
    <MarketDisclosureProvider scope={scope} instrumentId={id}>
      <Probe name={name} />
    </MarketDisclosureProvider>
  );
}
const button = (name = '展开') => screen.getByRole('button', { name });
const expectOpen = (value: boolean, name = '展开') =>
  expect(button(name)).toHaveAttribute('aria-expanded', String(value));
afterEach(() => vi.restoreAllMocks());

describe('passive market disclosure preferences', () => {
  it('adds no DOM and does not write defaults or initiate a request', () => {
    const network = vi.spyOn(globalThis, 'fetch');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const view = render(<Page />);
    expect(view.container.children).toHaveLength(4);
    expect(view.container.firstElementChild).toBe(button());
    expectOpen(false);
    expect(writes).not.toHaveBeenCalled();
    expect(network).not.toHaveBeenCalled();
  });

  it('synchronously saves the last event before immediate unmount', () => {
    const view = render(<Page />);
    fireEvent.click(button());
    expect(saved()).toEqual({ version: 1, items: { [`real:${ID}`]: { [KEY]: true } } });
    view.unmount();
    render(<Page />);
    expectOpen(true);
  });

  it('stores false and functional updates use the latest event value', () => {
    render(<Page />);
    fireEvent.click(button('连续切换 展开'));
    expectOpen(false);
    expect(saved().items[`real:${ID}`][KEY]).toBe(false);
    fireEvent.click(button());
    expectOpen(true);
    fireEvent.click(button('关闭 展开'));
    expectOpen(false);
    expect(saved().items[`real:${ID}`][KEY]).toBe(false);
  });

  it('writes only when the boolean changes', () => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page />);
    fireEvent.click(button('关闭 展开'));
    expect(writes).not.toHaveBeenCalled();
    fireEvent.click(button('打开 展开'));
    expect(writes).toHaveBeenCalledTimes(1);
    fireEvent.click(button('打开 展开'));
    expect(writes).toHaveBeenCalledTimes(1);
  });

  it('synchronizes consumers of the same key without dropping other keys', () => {
    render(
      <MarketDisclosureProvider scope="real" instrumentId={ID}>
        <Probe label="甲" />
        <Probe label="乙" />
        <Probe name="stock.financial-raw" label="财报" />
      </MarketDisclosureProvider>,
    );
    fireEvent.click(button('甲'));
    expectOpen(true, '乙');
    fireEvent.click(button('财报'));
    fireEvent.click(button('乙'));
    expectOpen(false, '甲');
    expectOpen(true, '财报');
    expect(saved().items[`real:${ID}`]).toEqual({ [KEY]: false, 'stock.financial-raw': true });
  });

  it('isolates valid real and fixture identities without requiring a caller key', () => {
    const view = render(<Page />);
    fireEvent.click(button());
    view.rerender(<Page scope="fixture" id="TEST:DISCLOSURES" />);
    expectOpen(false);
    fireEvent.click(button('连续切换 展开'));
    expectOpen(false);
    view.rerender(<Page />);
    expectOpen(true);
    expect(saved().items['fixture:TEST:DISCLOSURES'][KEY]).toBe(false);
    expect(saved().items[`real:${ID}`][KEY]).toBe(true);
  });

  it.each([
    ['fixture', ID],
    ['real', 'TEST:DISCLOSURES'],
  ] as const)(
    'keeps mismatched %s / %s only locally usable without reading or writing it',
    (scope, id) => {
      sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ version: 1, items: { [`${scope}:${id}`]: { [KEY]: true } } }),
      );
      const writes = vi.spyOn(Storage.prototype, 'setItem');
      render(<Page scope={scope} id={id} />);
      expectOpen(false);
      fireEvent.click(button());
      expectOpen(true);
      fireEvent.click(button());
      expectOpen(false);
      expect(writes).not.toHaveBeenCalled();
    },
  );

  it('isolates instrument changes and restores the original identity', () => {
    const view = render(<Page />);
    fireEvent.click(button());
    view.rerender(<Page id="XSHG:510300" />);
    expectOpen(false);
    fireEvent.click(button());
    view.rerender(<Page />);
    expectOpen(true);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`][KEY]).toBe(false);
    expect(saved().items['real:XSHG:510300'][KEY]).toBe(true);
  });

  it('keeps a late old setter bound to the original identity', () => {
    let original: Setter | undefined;
    const view = render(
      <MarketDisclosureProvider scope="real" instrumentId={ID}>
        <Probe capture={(setter) => (original = setter)} />
      </MarketDisclosureProvider>,
    );
    fireEvent.click(button());
    view.rerender(
      <MarketDisclosureProvider scope="real" instrumentId="XSHG:510300">
        <Probe />
      </MarketDisclosureProvider>,
    );
    act(() => original!(false));
    expectOpen(false);
    expect(saved().items[`real:${ID}`][KEY]).toBe(false);
    expect(saved().items['real:XSHG:510300']).toBeUndefined();
  });

  it('stays interactive when session storage refuses writes', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    render(<Page />);
    fireEvent.click(button());
    expectOpen(true);
    fireEvent.click(button());
    expectOpen(false);
    fireEvent.click(button());
    expectOpen(true);
    expect(sessionStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it('stays interactive when session storage cannot be read', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    render(<Page />);
    fireEvent.click(button());
    expectOpen(true);
    fireEvent.click(button());
    expectOpen(false);
  });

  it('works locally without a provider and never writes a session record', () => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const view = render(<Probe />);
    expectOpen(false);
    fireEvent.click(button());
    expectOpen(true);
    view.unmount();
    render(<Probe />);
    expectOpen(false);
    expect(writes).not.toHaveBeenCalled();
  });

  it.each([
    ['broken JSON', '{'],
    ['null', 'null'],
    ['array', '[]'],
    ['wrong version', '{"version":2,"items":{}}'],
    ['string version', '{"version":"1","items":{}}'],
    ['array items', '{"version":1,"items":[]}'],
    ['extra top field', '{"version":1,"items":{},"facts":true}'],
    ['oversized input', ' '.repeat(1_000_001)],
  ])('ignores %s and can replace it with bounded boolean preferences', (_name, raw) => {
    sessionStorage.setItem(STORAGE_KEY, raw);
    render(<Page />);
    expectOpen(false);
    fireEvent.click(button());
    expect(saved()).toEqual({ version: 1, items: { [`real:${ID}`]: { [KEY]: true } } });
  });

  it('never coerces a nonstring storage response or instrument identity', () => {
    const bad = {
      toString: () => {
        throw new Error('must not coerce');
      },
    };
    vi.spyOn(Storage.prototype, 'getItem').mockReturnValue(bad as unknown as string);
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page id={bad as unknown as string} />);
    expectOpen(false);
    fireEvent.click(button());
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
  });

  it.each(['XSHG:600519\n', 'xshg:600519', 'XSHG', 'XSHG:', 'XSHG:600519?mode=real'])(
    'does not persist unsupported instrument identity %j',
    (id) => {
      const writes = vi.spyOn(Storage.prototype, 'setItem');
      render(<Page id={id} />);
      fireEvent.click(button());
      expectOpen(true);
      expect(writes).not.toHaveBeenCalled();
    },
  );

  it('discards unsupported identity, key, shape and nonboolean saved values', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [`real:${ID}`]: {
            [KEY]: 'true',
            'stock.financial-raw': 1,
            'stock.daily-evidence': { open: true },
            'fund.profile-evidence': true,
            permission: true,
          },
          'demo:XSHG:600519': { [KEY]: true },
          'real:XSHG:600519\n': { [KEY]: true },
          'fixture:TEST:INVALID': [],
        },
      }),
    );
    render(<Page />);
    expectOpen(false);
    fireEvent.click(button());
    expect(saved().items).toEqual({
      [`real:${ID}`]: { [KEY]: true, 'fund.profile-evidence': true },
    });
  });

  it.each([
    'stock.company-notes',
    'stock.financial-raw',
    'stock.distribution-notes',
    'stock.latest-evidence',
    'stock.original-evidence',
    'stock.daily-evidence',
    'fund.profile-evidence',
    'fund.profile-refresh-evidence',
    'fund.distribution-coverage',
    'chart.price-comparison-evidence',
  ])('supports the closed static key %s', (name) => {
    render(<Page name={name} />);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`]).toEqual({ [name]: true });
  });

  it('persists distinct immutable record IDs rather than indexes or dates', () => {
    const view = render(<Page name={recordKey(1)} />);
    fireEvent.click(button());
    view.rerender(<Page name={recordKey(2)} />);
    expectOpen(false);
    fireEvent.click(button());
    view.rerender(<Page name={observationKey(1)} />);
    expectOpen(false);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`]).toEqual({
      [recordKey(1)]: true,
      [recordKey(2)]: true,
      [observationKey(1)]: true,
    });
  });

  it.each([
    'fund.distribution-record:2026-10-21',
    'fund.distribution-record:0',
    `fund.distribution-record:${'a'.repeat(63)}`,
    `fund.distribution-record:${'a'.repeat(65)}`,
    `fund.distribution-record:${'A'.repeat(64)}`,
    `etf.observation:${'b'.repeat(64)}\n`,
    'etf.observation:snapshot-v1-observation-23',
    'stock.pagination',
  ])('uses only local state for unsupported key %j', (name) => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page name={name} />);
    fireEvent.click(button());
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
  });

  it('never coerces an invalid key or nonboolean update', () => {
    let update: Setter | undefined;
    render(<Probe capture={(setter) => (update = setter)} />);
    fireEvent.click(button());
    act(() =>
      update!({
        toString: () => {
          throw new Error('must not coerce');
        },
      } as unknown as boolean),
    );
    expectOpen(true);
  });

  it('does not coerce a nonstring hook key into a storage key', () => {
    const invalid = {
      toString: () => {
        throw new Error('must not coerce');
      },
    };
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page name={invalid as unknown as string} />);
    fireEvent.click(button());
    expectOpen(false);
    expect(writes).not.toHaveBeenCalled();
  });

  it('bounds an identity to the latest 64 preference keys', () => {
    const view = render(<Page name={recordKey(0)} />);
    for (let index = 0; index < 65; index += 1) {
      view.rerender(<Page name={recordKey(index)} />);
      fireEvent.click(button());
    }
    const values = saved().items[`real:${ID}`];
    expect(Object.keys(values)).toHaveLength(64);
    expect(values[recordKey(0)]).toBeUndefined();
    expect(values[recordKey(64)]).toBe(true);
    expect(Object.values(values).every((value) => typeof value === 'boolean')).toBe(true);
  });

  it('sanitizes oversized saved identities and keys before the next write', () => {
    const values = Object.fromEntries(
      Array.from({ length: 70 }, (_, index) => [recordKey(index), true]),
    );
    const items = Object.fromEntries(
      Array.from({ length: 105 }, (_, index) => [`fixture:TEST:IDENTITY_${index}`, values]),
    );
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ version: 1, items }));
    render(<Page />);
    fireEvent.click(button());
    const stored = saved();
    expect(Object.keys(stored.items)).toHaveLength(100);
    expect(stored.items[`real:${ID}`]).toEqual({ [KEY]: true });
    expect(Object.values(stored.items).every((value) => Object.keys(value).length <= 64)).toBe(
      true,
    );
    expect(stored.items['fixture:TEST:IDENTITY_0']).toBeUndefined();
  });

  it('keeps the final click through actual Activity hiding and same-DOM restoration', () => {
    const content = (
      <MarketDisclosureProvider scope="real" instrumentId={ID}>
        <Probe />
      </MarketDisclosureProvider>
    );
    const view = render(<Activity mode="visible">{content}</Activity>);
    const original = button();
    fireEvent.click(original);
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    expect(saved().items[`real:${ID}`][KEY]).toBe(true);
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(button()).toBe(original);
    expectOpen(true);
  });
});

describe('remembered native market details', () => {
  it('uses controlled open/toggle while forwarding ordinary native props', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { [`real:${ID}`]: { [KEY]: true } } }),
    );
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    let native: HTMLDetailsElement | null = null;
    render(
      <MarketDisclosureProvider scope="real" instrumentId={ID}>
        <RememberedMarketDetails
          disclosureKey={KEY}
          className="original-details"
          aria-label="公司说明"
          ref={(element) => {
            native = element;
          }}
        >
          <summary>同页说明</summary>
          原始公司说明
        </RememberedMarketDetails>
      </MarketDisclosureProvider>,
    );
    const details = screen.getByLabelText('公司说明') as HTMLDetailsElement;
    expect(details).toBe(native);
    expect(details).toHaveClass('original-details');
    expect(details.open).toBe(true);
    fireEvent(details, new Event('toggle'));
    expect(writes).not.toHaveBeenCalled();
    act(() => {
      details.open = false;
      fireEvent(details, new Event('toggle'));
    });
    expect(details.open).toBe(false);
    expect(saved().items[`real:${ID}`][KEY]).toBe(false);
    expect(writes).toHaveBeenCalledTimes(1);
  });

  it('retains usable native toggle state without a provider', () => {
    render(
      <RememberedMarketDetails disclosureKey="fund.profile-evidence" aria-label="基金说明">
        <summary>展开说明</summary>
        基金原文
      </RememberedMarketDetails>,
    );
    const details = screen.getByLabelText('基金说明') as HTMLDetailsElement;
    expect(details.open).toBe(false);
    act(() => {
      details.open = true;
      fireEvent(details, new Event('toggle'));
    });
    expect(details.open).toBe(true);
    expect(sessionStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it('does not allow native open or onToggle to override the remembered controller', () => {
    const external = vi.fn();
    const unsupported = { open: true, onToggle: external };
    render(
      <MarketDisclosureProvider scope="real" instrumentId={ID}>
        <RememberedMarketDetails {...unsupported} disclosureKey={KEY} aria-label="唯一控制">
          <summary>详情</summary>
        </RememberedMarketDetails>
      </MarketDisclosureProvider>,
    );
    const details = screen.getByLabelText('唯一控制') as HTMLDetailsElement;
    expect(details.open).toBe(false);
    act(() => {
      details.open = true;
      fireEvent(details, new Event('toggle'));
    });
    expect(details.open).toBe(true);
    expect(external).not.toHaveBeenCalled();
    expect(saved().items[`real:${ID}`][KEY]).toBe(true);
  });
});

const reportPointsKey = (index: number) =>
  `experiment.report-points:${index.toString(16).padStart(64, '0')}`;
const ACCOUNT = '11111111-1111-4111-8111-111111111111';
const VERSION = '22222222-2222-4222-8222-222222222222';
const accountProvenanceKey = (account = ACCOUNT, version = VERSION) =>
  `experiment.account-provenance:${account}:${version}`;

describe('passive experiment evidence preferences', () => {
  it.each([reportPointsKey(1), accountProvenanceKey()])(
    'persists and restores acquired evidence %s as a bool without issuing a request',
    (name) => {
      const view = render(<Page name={name} />);
      fireEvent.click(button());
      expect(saved().items[`real:${ID}`]).toEqual({ [name]: true });
      view.unmount();
      const writes = vi.spyOn(Storage.prototype, 'setItem');
      const network = vi.spyOn(globalThis, 'fetch');
      render(<Page name={name} />);
      expectOpen(true);
      expect(writes).not.toHaveBeenCalled();
      expect(network).not.toHaveBeenCalled();
    },
  );

  it('keeps prior passive keys, report identities and ordered account/version pairs independent', () => {
    const names = [
      KEY,
      observationKey(1),
      reportPointsKey(1),
      reportPointsKey(2),
      accountProvenanceKey(),
      accountProvenanceKey(VERSION, ACCOUNT),
    ];
    const view = render(<Page name={names[0]} />);
    for (const name of names) {
      view.rerender(<Page name={name} />);
      expectOpen(false);
      fireEvent.click(button());
    }
    view.rerender(<Page name={reportPointsKey(1)} />);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`]).toEqual(
      Object.fromEntries(names.map((name) => [name, name !== reportPointsKey(1)])),
    );
  });

  it('isolates the same acquired evidence ID across real and fixture instrument identities', () => {
    const name = reportPointsKey(1);
    const view = render(<Page name={name} />);
    fireEvent.click(button());
    view.rerender(<Page scope="fixture" id="TEST:EXPERIMENT_EVIDENCE" name={name} />);
    expectOpen(false);
    fireEvent.click(button());
    view.rerender(<Page id="XSHG:510300" name={name} />);
    expectOpen(false);
    view.rerender(<Page name={name} />);
    expectOpen(true);
    expect(saved().items).toEqual({
      [`real:${ID}`]: { [name]: true },
      'fixture:TEST:EXPERIMENT_EVIDENCE': { [name]: true },
    });
  });

  it.each([
    `experiment.report-points:${'a'.repeat(63)}`,
    `experiment.report-points:${'a'.repeat(65)}`,
    `experiment.report-points:${'A'.repeat(64)}`,
    `${reportPointsKey(1)}\n`,
    'experiment.report-points:2026-10-21',
    `experiment.account-provenance:${ACCOUNT}`,
    `${accountProvenanceKey()}:cursor`,
    accountProvenanceKey(ACCOUNT.replaceAll('-', ''), VERSION),
    accountProvenanceKey(ACCOUNT, VERSION.replaceAll('-', '')),
    accountProvenanceKey('abcdefab-cdef-4abc-8def-abcdefabcdef'.toUpperCase()),
    `${accountProvenanceKey()}\n`,
    'experiment.directory',
    'experiment.details',
  ])('does not persist malformed, uppercase or query-driven passive key %j', (name) => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page name={name} />);
    fireEvent.click(button());
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
  });

  it('sanitizes new saved keys without admitting facts, task state or query intent', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [`real:${ID}`]: {
            [KEY]: true,
            [reportPointsKey(1)]: true,
            [reportPointsKey(2)]: 'true',
            [accountProvenanceKey()]: false,
            'experiment.directory': true,
            'experiment.details': true,
            account_id: ACCOUNT,
            report: { equity: 100 },
            cursor: 'old',
          },
        },
      }),
    );
    render(<Page name={accountProvenanceKey()} />);
    expectOpen(false);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`]).toEqual({
      [KEY]: true,
      [reportPointsKey(1)]: true,
      [accountProvenanceKey()]: true,
    });
  });

  it('keeps the original 64-key and 100-identity caps for mixed acquired experiment evidence', () => {
    const values = {
      ...Object.fromEntries(
        Array.from({ length: 70 }, (_, index) => [reportPointsKey(index), true]),
      ),
      [accountProvenanceKey()]: false,
    };
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: Object.fromEntries(
          Array.from({ length: 105 }, (_, index) => [`fixture:TEST:EXPERIMENT_${index}`, values]),
        ),
      }),
    );
    render(<Page scope="fixture" id="TEST:EXPERIMENT_5" name={accountProvenanceKey()} />);
    fireEvent.click(button());
    const stored = saved();
    expect(Object.keys(stored.items)).toHaveLength(100);
    expect(stored.items['fixture:TEST:EXPERIMENT_0']).toBeUndefined();
    expect(Object.keys(stored.items['fixture:TEST:EXPERIMENT_5'])).toHaveLength(64);
    expect(stored.items['fixture:TEST:EXPERIMENT_5'][reportPointsKey(0)]).toBeUndefined();
    expect(stored.items['fixture:TEST:EXPERIMENT_5'][accountProvenanceKey()]).toBe(true);
    expect(Object.values(stored.items).every((entry) => Object.keys(entry).length <= 64)).toBe(
      true,
    );
  });

  it('restores the same acquired-evidence DOM through Activity without touching query intents', () => {
    sessionStorage.setItem('laicai.market-query-intents.v1', 'untouched-query-intents');
    const name = reportPointsKey(1);
    const content = <Page name={name} />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    const original = button();
    fireEvent.click(original);
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    const network = vi.spyOn(globalThis, 'fetch');
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(button()).toBe(original);
    expectOpen(true);
    expect(saved().items[`real:${ID}`]).toEqual({ [name]: true });
    expect(network).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('laicai.market-query-intents.v1')).toBe(
      'untouched-query-intents',
    );
  });

  it('keeps acquired evidence locally usable when storage refuses it', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('denied', 'SecurityError');
    });
    render(<Page name={accountProvenanceKey()} />);
    fireEvent.click(button());
    expectOpen(true);
    fireEvent.click(button());
    expectOpen(false);
  });
});

const STRATEGY_RELEASE = 'abcdefab-cdef-4abc-8def-abcdefabcdef';
const OTHER_STRATEGY_RELEASE = 'bcdefabc-defa-4bcd-8efa-bcdefabcdefa';
const strategyHistoryKey = (release = STRATEGY_RELEASE, archived: 0 | 1 = 0) =>
  `strategy.history-expanded:${release}:${archived}`;
const strategyObservationKey = (index: number) =>
  `strategy.observation:${index.toString(16).padStart(64, '0')}`;

describe('passive registered-strategy history and acquired observation evidence', () => {
  it.each([
    strategyHistoryKey(),
    strategyHistoryKey(STRATEGY_RELEASE, 1),
    strategyObservationKey(1),
  ])('persists and restores %s without a read or loaded-row count', (name) => {
    const view = render(<Page name={name} />);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`]).toEqual({ [name]: true });
    view.unmount();
    const network = vi.spyOn(globalThis, 'fetch');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page name={name} />);
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
    expect(network).not.toHaveBeenCalled();
  });

  it('keeps release/archive pairs and immutable observations independent of older passive keys', () => {
    const names = [
      KEY,
      reportPointsKey(1),
      observationKey(1),
      strategyHistoryKey(),
      strategyHistoryKey(STRATEGY_RELEASE, 1),
      strategyHistoryKey(OTHER_STRATEGY_RELEASE),
      strategyObservationKey(1),
      strategyObservationKey(2),
    ];
    const view = render(<Page name={names[0]} />);
    for (const name of names) {
      view.rerender(<Page name={name} />);
      expectOpen(false);
      fireEvent.click(button());
    }
    view.rerender(<Page name={strategyHistoryKey()} />);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`]).toEqual(
      Object.fromEntries(names.map((name) => [name, name !== strategyHistoryKey()])),
    );
  });

  it.each([
    `strategy.history-expanded:${STRATEGY_RELEASE}:true`,
    `strategy.history-expanded:${STRATEGY_RELEASE}:false`,
    `strategy.history-expanded:${STRATEGY_RELEASE}:2`,
    `strategy.history-expanded:${STRATEGY_RELEASE}:00`,
    `strategy.history-expanded:${STRATEGY_RELEASE.replaceAll('-', '')}:0`,
    `strategy.history-expanded:${STRATEGY_RELEASE.toUpperCase()}:0`,
    `${strategyHistoryKey()}:cursor`,
    `${strategyHistoryKey()}\n`,
    `strategy.observation:${'a'.repeat(63)}`,
    `strategy.observation:${'a'.repeat(65)}`,
    `strategy.observation:${'A'.repeat(64)}`,
    `${strategyObservationKey(1)}\n`,
    'strategy.observation:2026-10-21',
    `strategy.context:${'a'.repeat(64)}`,
    'strategy.directory',
  ])('keeps malformed or query-driven key %j local without persistence', (name) => {
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page name={name} />);
    fireEvent.click(button());
    expectOpen(true);
    expect(writes).not.toHaveBeenCalled();
  });

  it('hydrates only strict known booleans while excluding context, facts and pagination', () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [`real:${ID}`]: {
            [KEY]: false,
            [strategyHistoryKey()]: true,
            [strategyHistoryKey(STRATEGY_RELEASE, 1)]: 'true',
            [strategyObservationKey(1)]: false,
            [strategyObservationKey(2)]: { open: true },
            [`strategy.context:${'a'.repeat(64)}`]: true,
            'strategy.directory': true,
            count: 20,
            cursor: 'old',
            report: { target_weight: 1 },
          },
        },
      }),
    );
    render(<Page name={strategyHistoryKey()} />);
    expectOpen(true);
    fireEvent.click(button());
    expect(saved().items[`real:${ID}`]).toEqual({
      [KEY]: false,
      [strategyHistoryKey()]: false,
      [strategyObservationKey(1)]: false,
    });
  });

  it('isolates the same strategy evidence across real instruments and explicit TEST scope', () => {
    const name = strategyObservationKey(1);
    const view = render(<Page name={name} />);
    fireEvent.click(button());
    view.rerender(<Page scope="fixture" id="TEST:STRATEGY_EVIDENCE" name={name} />);
    expectOpen(false);
    fireEvent.click(button());
    view.rerender(<Page id="XSHG:510300" name={name} />);
    expectOpen(false);
    view.rerender(<Page name={name} />);
    expectOpen(true);
    expect(saved().items).toEqual({
      [`real:${ID}`]: { [name]: true },
      'fixture:TEST:STRATEGY_EVIDENCE': { [name]: true },
    });
  });

  it('keeps scope/TEST-mismatched strategy preferences local without storage access', () => {
    const reads = vi.spyOn(Storage.prototype, 'getItem');
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    render(<Page scope="real" id="TEST:STRATEGY_EVIDENCE" name={strategyHistoryKey()} />);
    fireEvent.click(button());
    expectOpen(true);
    expect(reads).not.toHaveBeenCalled();
    expect(writes).not.toHaveBeenCalled();
  });

  it('keeps the original 64-key and 100-identity bounds for registered-strategy preferences', () => {
    const values = Object.fromEntries(
      Array.from({ length: 70 }, (_, index) => [strategyObservationKey(index), true]),
    );
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        version: 1,
        items: Object.fromEntries(
          Array.from({ length: 105 }, (_, index) => [`fixture:TEST:STRATEGY_${index}`, values]),
        ),
      }),
    );
    render(<Page scope="fixture" id="TEST:STRATEGY_5" name={strategyHistoryKey()} />);
    fireEvent.click(button());
    expect(Object.keys(saved().items)).toHaveLength(100);
    expect(saved().items['fixture:TEST:STRATEGY_0']).toBeUndefined();
    expect(Object.keys(saved().items['fixture:TEST:STRATEGY_5'])).toHaveLength(64);
    expect(saved().items['fixture:TEST:STRATEGY_5'][strategyHistoryKey()]).toBe(true);
    expect(saved().items['fixture:TEST:STRATEGY_5'][strategyObservationKey(0)]).toBeUndefined();
  });

  it('retains registered-history expansion through Activity without changing query intent', () => {
    sessionStorage.setItem('laicai.market-query-intents.v1', 'unchanged-query-intent');
    const content = <Page name={strategyHistoryKey()} />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    const original = button();
    fireEvent.click(original);
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    const network = vi.spyOn(globalThis, 'fetch');
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(button()).toBe(original);
    expectOpen(true);
    expect(saved().items[`real:${ID}`][strategyHistoryKey()]).toBe(true);
    expect(network).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('laicai.market-query-intents.v1')).toBe('unchanged-query-intent');
  });

  it.each(['getItem', 'setItem'] as const)(
    'keeps new passive controls usable after refused %s',
    (method) => {
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException('blocked', 'SecurityError');
      });
      render(<Page name={strategyObservationKey(1)} />);
      fireEvent.click(button());
      expectOpen(true);
      fireEvent.click(button());
      expectOpen(false);
    },
  );

  it('controls an acquired registered-observation native details without render IO', () => {
    const name = strategyObservationKey(1);
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ version: 1, items: { [`real:${ID}`]: { [name]: true } } }),
    );
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const network = vi.spyOn(globalThis, 'fetch');
    render(
      <MarketDisclosureProvider scope="real" instrumentId={ID}>
        <RememberedMarketDetails disclosureKey={name} aria-label="原观察依据">
          <summary>原观察依据</summary>
          原始只读字段
        </RememberedMarketDetails>
      </MarketDisclosureProvider>,
    );
    const details = screen.getByLabelText('原观察依据') as HTMLDetailsElement;
    expect(details.open).toBe(true);
    expect(writes).not.toHaveBeenCalled();
    expect(network).not.toHaveBeenCalled();
    act(() => {
      details.open = false;
      fireEvent(details, new Event('toggle'));
    });
    expect(saved().items[`real:${ID}`][name]).toBe(false);
  });
});
