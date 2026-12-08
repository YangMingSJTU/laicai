import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  constrainMarketQueryReadingPosition,
  resolveMarketStartupReadingPosition,
} from './market-reading-position';
import {
  isMarketQueryReadingControl,
  resolveMarketQueryReadingFocus,
} from './market-query-reading-focus';

const ID = { scope: 'fixture' as const, instrumentId: 'TEST:STRATEGY_READING' };
const POSITION = { sectionId: 'real-observations', offset: 2500 };
const KINDS = ['fixed', 'history', 'preview', 'directory'] as const;
type Kind = (typeof KINDS)[number];
let boxes: WeakMap<HTMLElement, DOMRect>;
const box = (element: HTMLElement, top: number, height = 44, width = 700) =>
  boxes.set(element, new DOMRect(0, top, width, height));
function surface(kind: Kind = 'fixed', published = true) {
  const market = document.createElement('div');
  market.className = 'real-market';
  const root = document.createElement('article');
  root.className = published ? 'published-market' : 'unpublished-market';
  root.dataset.marketReadingScope = ID.scope;
  root.dataset.marketReadingInstrument = ID.instrumentId;
  const section = document.createElement('section');
  section.id = 'real-observations';
  section.className = kind === 'fixed' ? 'real-detail' : 'msc-history';
  section.dataset.marketStrategyHistory = kind === 'fixed' ? 'fixed' : 'registered';
  const heading = document.createElement('h2');
  heading.dataset.marketStrategyReadingStart = '';
  heading.textContent = '策略观察历史';
  section.append(heading);
  const selector = document.createElement('div');
  selector.className = 'msc-selector';
  const directory = document.createElement('div');
  directory.className = 'msc-directory';
  selector.append(directory);
  root.append(selector, section);
  const control = document.createElement('button');
  control.dataset.marketStrategyAppend = kind;
  control.textContent = '追加同批原记录';
  (kind === 'directory' ? directory : section).append(control);
  market.append(root);
  document.body.append(market);
  box(root, -200, 4000);
  box(section, 100, 600);
  box(heading, 120);
  box(selector, -100, 160);
  box(directory, -70, 110);
  box(control, 1100, 44, 220);
  control.focus();
  return { market, root, section, heading, selector, directory, control };
}
beforeEach(() => {
  boxes = new WeakMap();
  document.body.replaceChildren();
  const header = document.createElement('header');
  header.className = 'site-header';
  document.body.append(header);
  box(header, 0, 72);
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(5000);
  vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(900);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    return this.closest('[hidden]') ? new DOMRect() : (boxes.get(this) ?? new DOMRect());
  });
});
afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

it.each(KINDS)('admits only the explicit same-root %s button and minimally exposes it', (kind) => {
  const { control } = surface(kind);
  const scroll = vi.spyOn(window, 'scrollTo');
  const focus = vi.spyOn(control, 'focus');
  const fetch = vi.spyOn(globalThis, 'fetch');
  const writes = vi.spyOn(Storage.prototype, 'setItem');
  const push = vi.spyOn(history, 'pushState');
  const replace = vi.spyOn(history, 'replaceState');
  expect(isMarketQueryReadingControl(control)).toBe(true);
  expect(resolveMarketQueryReadingFocus(control)).toBe(756);
  for (const spy of [scroll, focus, fetch, writes, push, replace])
    expect(spy).not.toHaveBeenCalled();
});

it.each([true, false])('supports an identity-matched real published=%s root', (published) => {
  const { root, control } = surface('history', published);
  root.dataset.marketReadingScope = 'real';
  root.dataset.marketReadingInstrument = 'XSHG:510300';
  expect(resolveMarketQueryReadingFocus(control)).toBe(756);
});

it('keeps focused terminal buttons valid without requiring another activation', () => {
  const { control } = surface('history');
  control.setAttribute('aria-disabled', 'true');
  control.tabIndex = -1;
  expect(resolveMarketQueryReadingFocus(control)).toBe(756);
  box(control, 300);
  expect(isMarketQueryReadingControl(control)).toBe(true);
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});

it.each([
  'wrong-kind',
  'wrong-fixed-marker',
  'wrong-history-marker',
  'missing-marker',
  'missing-history-class',
  'not-button',
  'mixed-family',
  'foreign-panel',
  'duplicate-selector',
  'duplicate-directory',
  'duplicate-section',
] as const)('rejects the %s structural lookalike', (mode) => {
  const s = surface(
    mode.includes('selector') || mode.includes('directory') || mode === 'foreign-panel'
      ? 'directory'
      : 'history',
  );
  let control: HTMLElement = s.control;
  if (mode === 'wrong-kind') control.dataset.marketStrategyAppend = 'anything';
  if (mode === 'wrong-fixed-marker') control.dataset.marketStrategyAppend = 'fixed';
  if (mode === 'wrong-history-marker') s.section.dataset.marketStrategyHistory = 'fixed';
  if (mode === 'missing-marker') delete s.section.dataset.marketStrategyHistory;
  if (mode === 'missing-history-class') s.section.className = '';
  if (mode === 'not-button') {
    const fake = document.createElement('div');
    fake.tabIndex = 0;
    fake.dataset.marketStrategyAppend = 'history';
    control.replaceWith(fake);
    box(fake, 1100);
    control = fake;
  }
  if (mode === 'mixed-family') control.dataset.marketExperimentAppend = 'reports';
  if (mode === 'foreign-panel') s.section.append(control);
  if (mode === 'duplicate-selector') {
    const clone = document.createElement('div');
    clone.className = 'msc-selector';
    s.root.append(clone);
    box(clone, 300, 100);
  }
  if (mode === 'duplicate-directory') {
    const clone = document.createElement('div');
    clone.className = 'msc-directory';
    s.selector.append(clone);
    box(clone, 300, 100);
  }
  if (mode === 'duplicate-section') {
    const clone = s.section.cloneNode() as HTMLElement;
    s.root.append(clone);
    box(clone, 300, 100);
  }
  control.focus();
  expect(isMarketQueryReadingControl(control)).toBe(false);
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});

it.each([
  'scope',
  'test-mismatch',
  'hidden',
  'css-hidden',
  'foreign-nested',
  'nested-published',
  'duplicate-root',
  'detached',
] as const)('rejects a %s root without borrowing another reader identity', (mode) => {
  const { root, section, control, market } = surface('preview');
  if (mode === 'scope') root.dataset.marketReadingScope = 'unknown';
  if (mode === 'test-mismatch') root.dataset.marketReadingScope = 'real';
  if (mode === 'hidden') market.hidden = true;
  if (mode === 'css-hidden') market.style.display = 'none';
  if (mode === 'foreign-nested') {
    const foreign = document.createElement('div');
    foreign.dataset.marketReadingInstrument = 'TEST:OTHER';
    root.append(foreign);
    foreign.append(section);
    box(foreign, 100, 1000);
  }
  if (mode === 'nested-published') {
    const outer = document.createElement('article');
    outer.className = 'published-market';
    outer.dataset.marketReadingScope = 'fixture';
    outer.dataset.marketReadingInstrument = 'TEST:OTHER';
    market.append(outer);
    outer.append(root);
    box(outer, -300, 5000);
  }
  if (mode === 'duplicate-root') surface('history');
  if (mode === 'detached') root.remove();
  control.focus();
  expect(isMarketQueryReadingControl(control)).toBe(false);
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});

it('ignores a hidden duplicate but does not move a blurred or invalid-geometry control', () => {
  const { control } = surface();
  surface('history').market.hidden = true;
  control.focus();
  expect(resolveMarketQueryReadingFocus(control)).toBe(756);
  control.blur();
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  control.focus();
  box(control, Number.NaN);
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});

it.each(['fixed', 'registered'] as const)(
  'bounds only an outgrown whole %s history to its neutral H2',
  (kind) => {
    surface(kind === 'fixed' ? 'fixed' : 'history');
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(548);
    expect(scroll).not.toHaveBeenCalled();
    expect(focus).not.toHaveBeenCalled();
  },
);

it('does not confuse a shortened directory or valid whole-history offset with an old report row', () => {
  const { section } = surface('directory');
  box(section, 100, 4000);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
  box(section, 100, 600);
  expect(constrainMarketQueryReadingPosition(ID, { ...POSITION, offset: 500 }, 3000)).toBe(3000);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 700)).toBe(700);
  section.remove();
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
  expect(
    constrainMarketQueryReadingPosition(ID, { sectionId: 'msc-directory', offset: 2500 }, 3000),
  ).toBe(3000);
});

it('checks an old requested position before native document-bottom clamping', () => {
  surface('history');
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(1500);
  expect(resolveMarketStartupReadingPosition(ID, POSITION, 3000)).toBe(548);
});

it('waits only for an own visible pending history, not hidden or foreign markers', () => {
  const { root, section } = surface('history');
  const pending = document.createElement('p');
  pending.dataset.marketLayoutPending = '';
  section.append(pending);
  box(pending, 300);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBeNull();
  pending.hidden = true;
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(548);
  pending.hidden = false;
  root.prepend(pending);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(548);
});

it.each([
  'missing-kind',
  'invalid-kind',
  'wrong-class',
  'missing-heading',
  'duplicate-heading',
  'not-h2',
  'hidden-heading',
  'foreign-heading',
  'duplicate-root',
  'nonfinite',
] as const)('preserves the old position instead of inventing a target for %s', (mode) => {
  const { root, section, heading } = surface('history');
  if (mode === 'missing-kind') delete section.dataset.marketStrategyHistory;
  if (mode === 'invalid-kind') section.dataset.marketStrategyHistory = 'latest';
  if (mode === 'wrong-class') section.className = '';
  if (mode === 'missing-heading') heading.remove();
  if (mode === 'duplicate-heading') {
    const copy = heading.cloneNode(true) as HTMLElement;
    section.append(copy);
    box(copy, 150);
  }
  if (mode === 'not-h2') {
    const fake = document.createElement('div');
    fake.dataset.marketStrategyReadingStart = '';
    heading.replaceWith(fake);
    box(fake, 120);
  }
  if (mode === 'hidden-heading') heading.hidden = true;
  if (mode === 'foreign-heading') root.prepend(heading);
  if (mode === 'duplicate-root') surface();
  if (mode === 'nonfinite') box(section, Number.NaN, 600);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
});

it.each([Number.NaN, Number.POSITIVE_INFINITY, -1])(
  'rejects an invalid requested top %s',
  (top) => {
    surface();
    expect(constrainMarketQueryReadingPosition(ID, POSITION, top)).toBeNull();
  },
);

it.each(['ancestor-display', 'ancestor-visibility', 'nested-identity', 'stock-root'] as const)(
  'does not borrow a neutral heading from a %s history',
  (mode) => {
    const { market, root } = surface('history');
    if (mode === 'ancestor-display') market.style.display = 'none';
    if (mode === 'ancestor-visibility') market.style.visibility = 'hidden';
    if (mode === 'stock-root') root.className = 'stock-market';
    if (mode === 'nested-identity') {
      const parent = document.createElement('div');
      parent.dataset.marketReadingInstrument = 'TEST:OTHER';
      market.append(parent);
      parent.append(root);
      box(parent, -300, 5000);
    }
    expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
  },
);

it('does not turn an invalid history kind into a pending wait', () => {
  const { section } = surface('history');
  delete section.dataset.marketStrategyHistory;
  const pending = document.createElement('p');
  pending.dataset.marketLayoutPending = '';
  section.append(pending);
  box(pending, 300);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
});
