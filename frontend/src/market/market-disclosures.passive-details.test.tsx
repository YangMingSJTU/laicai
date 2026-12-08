import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MarketDisclosureProvider, useMarketDisclosure } from './market-disclosures';

const STORAGE = 'laicai.market-disclosures.v1';
const ID = 'XSHG:600519';
const SNAPSHOT = 'a'.repeat(64);
const RECEIPT = 'b'.repeat(64);
const RELEASE = '11111111-1111-4111-8111-111111111111';
const row = (position = '1', snapshot = SNAPSHOT) => `stock.query-row:${snapshot}:${position}`;
const batch = (receipt = RECEIPT) => `stock.query-evidence:${SNAPSHOT}:${receipt}`;
const page = (round = '1', number = '1', receipt = RECEIPT) =>
  `stock.query-page:${receipt}:${round}:${number}`;
const context = (archive = '0', release = RELEASE) =>
  `strategy.history-context:${release}:${archive}`;
const valid = [
  'stock.daily-refresh-evidence',
  'stock.profile-refresh-evidence',
  'experiment.data-gates',
  ...['1', '9', '10', '39', '40'].map((position) => row(position)),
  batch(),
  page(),
  page('2', '8'),
  context(),
  context('1'),
];
function Probe({ name }: { name: string }) {
  const [open, setOpen] = useMarketDisclosure(name);
  return (
    <button aria-expanded={open} onClick={() => setOpen(!open)}>
      展开说明
    </button>
  );
}
function View({ name, id = ID }: { name: string; id?: string }) {
  return (
    <MarketDisclosureProvider scope="real" instrumentId={id}>
      <Probe name={name} />
    </MarketDisclosureProvider>
  );
}
const button = () => screen.getByRole('button', { name: '展开说明' });
const values = () =>
  (
    JSON.parse(sessionStorage.getItem(STORAGE) ?? '{"items":{}}') as {
      items: Record<string, Record<string, boolean>>;
    }
  ).items;
afterEach(() => vi.restoreAllMocks());

describe('bounded passive detail identities', () => {
  it.each(valid)('remounts only the boolean preference for %s without fetching', (name) => {
    const network = vi.spyOn(globalThis, 'fetch');
    const first = render(<View name={name} />);
    expect(button()).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(button());
    expect(values()).toEqual({ [`real:${ID}`]: { [name]: true } });
    first.unmount();
    const second = render(<View name={name} />);
    expect(button()).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(button());
    expect(values()[`real:${ID}`]).toEqual({ [name]: false });
    second.unmount();
    render(<View name={name} />);
    expect(button()).toHaveAttribute('aria-expanded', 'false');
    expect(network).not.toHaveBeenCalled();
  });

  const invalid = [
    ...['0', '41', '01', '+1', '-1', '1.0', '1e1', '１', '', '1\n'].map((v) => row(v)),
    row('1', 'a'.repeat(63)),
    row('1', 'a'.repeat(65)),
    row('1', 'A'.repeat(64)),
    `${row()}:extra`,
    `stock.query-evidence:${SNAPSHOT}`,
    batch('b'.repeat(63)),
    `${batch()}\n`,
    ...['0', '3', '01', '1\n'].map((v) => page(v)),
    ...['0', '9', '01', '1.0', '8\n'].map((v) => page('1', v)),
    `${page()}:extra`,
    page('1', '1', 'B'.repeat(64)),
    context('2'),
    context('false'),
    context('0\n'),
    context('0', RELEASE.toUpperCase().replace('1', 'A')),
    context('0', 'opaque-current-context'),
    `${context()}:cursor`,
    'stock.query-cursor:page-20',
    'experiment.data-gates:account-id',
  ];
  it.each(invalid)('keeps noncanonical or unsupported key %j local only', (name) => {
    sessionStorage.setItem(
      STORAGE,
      JSON.stringify({ version: 1, items: { [`real:${ID}`]: { [name]: true } } }),
    );
    const writes = vi.spyOn(Storage.prototype, 'setItem');
    const first = render(<View name={name} />);
    expect(button()).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(button());
    expect(button()).toHaveAttribute('aria-expanded', 'true');
    expect(writes).not.toHaveBeenCalled();
    first.unmount();
    render(<View name="stock.daily-refresh-evidence" />);
    fireEvent.click(button());
    expect(values()).toEqual({
      [`real:${ID}`]: { 'stock.daily-refresh-evidence': true },
    });
  });

  it.each([
    [row(), row('2')],
    [row(), row('1', 'c'.repeat(64))],
    [batch(), batch('c'.repeat(64))],
    [page(), page('2')],
    [page(), page('1', '2')],
    [page(), page('1', '1', 'c'.repeat(64))],
    [context(), context('1')],
    [context(), context('0', '22222222-2222-4222-8222-222222222222')],
  ])('does not share the preference between %s and %s', (first, other) => {
    const view = render(<View name={first} />);
    fireEvent.click(button());
    view.rerender(<View name={other} />);
    expect(button()).toHaveAttribute('aria-expanded', 'false');
    view.rerender(<View name={first} />);
    expect(button()).toHaveAttribute('aria-expanded', 'true');
    view.rerender(<View name={first} id="XSHG:510300" />);
    expect(button()).toHaveAttribute('aria-expanded', 'false');
  });

  it('retains the existing64-key bound across new families', () => {
    const names = [
      ...valid,
      ...Array.from({ length: 60 }, (_, i) => row('1', i.toString(16).padStart(64, '0'))),
    ];
    const view = render(<View name={names[0]} />);
    for (const name of names) {
      view.rerender(<View name={name} />);
      fireEvent.click(button());
    }
    const stored = values()[`real:${ID}`];
    expect(Object.keys(stored)).toHaveLength(64);
    expect(stored[names[0]]).toBeUndefined();
    expect(stored[names.at(-1)!]).toBe(true);
    expect(Object.values(stored).every((value) => typeof value === 'boolean')).toBe(true);
  });

  it('does not serialize a failed storage write or stop local interaction', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    render(<View name={batch()} />);
    act(() => fireEvent.click(button()));
    expect(button()).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(button());
    expect(button()).toHaveAttribute('aria-expanded', 'false');
    expect(sessionStorage.getItem(STORAGE)).toBeNull();
  });
});
