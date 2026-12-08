import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  captureMarketReadingPosition,
  constrainMarketQueryReadingPosition,
  resolveMarketStartupReadingPosition,
} from './market-reading-position';
import {
  isMarketQueryReadingControl,
  resolveMarketQueryReadingFocus,
} from './market-query-reading-focus';

const ID = { scope: 'real' as const, instrumentId: 'XSHG:510300' };
const POSITION = { sectionId: 'real-distributions', offset: 2500 };
let boxes: WeakMap<HTMLElement, DOMRect>;
const box = (element: HTMLElement, top: number, height = 44, width = 700) =>
  boxes.set(element, new DOMRect(0, top, width, height));
function surface(published = true) {
  const market = document.createElement('div');
  market.className = 'real-market';
  const root = document.createElement('article');
  root.className = published ? 'published-market' : 'unpublished-market';
  root.dataset.marketReadingScope = ID.scope;
  root.dataset.marketReadingInstrument = ID.instrumentId;
  const section = document.createElement('section');
  section.id = 'real-distributions';
  section.className = 'fund-distributions';
  section.dataset.marketDistributionHistory = 'fund';
  const heading = document.createElement('h2');
  heading.dataset.marketDistributionReadingStart = '';
  heading.textContent = '收益分配';
  section.append(heading);
  const control = document.createElement('button');
  control.dataset.marketDistributionAppend = 'fund';
  control.textContent = '追加同批公告';
  section.append(control);
  root.append(section);
  market.append(root);
  document.body.append(market);
  box(root, -200, 4000);
  box(section, 100, 600);
  box(heading, 120);
  box(control, 1100, 44, 220);
  control.focus();
  return { market, root, section, heading, control };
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

it.each([true, false])(
  'captures the long fund column after its same-top profile has ended on published=%s',
  (published) => {
    const { root, section } = surface(published);
    const profile = document.createElement('section');
    profile.id = 'real-profile';
    root.prepend(profile);
    box(root, -400, 4000);
    box(profile, -200, 100);
    box(section, -200, 1400);
    const scroll = vi.spyOn(window, 'scrollTo');
    const store = vi.spyOn(Storage.prototype, 'setItem');
    const fetch = vi.spyOn(globalThis, 'fetch');
    expect(captureMarketReadingPosition()).toEqual({
      identity: ID,
      position: { sectionId: 'real-distributions', offset: 272 },
    });
    for (const spy of [scroll, store, fetch]) expect(spy).not.toHaveBeenCalled();
  },
);

it.each([
  ['profile still contains the line', 1400, 100, false, 'real-profile'],
  ['both contain the line', 1400, 1400, false, 'real-profile'],
  ['both ended', 100, 200, false, 'real-profile'],
  ['profile ends exactly at the line', 272, 1400, false, 'real-distributions'],
  ['fund ends exactly at the line', 100, 272, false, 'real-profile'],
  ['hidden fund is not a reading target', 100, 1400, true, 'real-profile'],
] as const)(
  'preserves same-top capture semantics when %s',
  (_name, profileHeight, fundHeight, hidden, expected) => {
    const { root, section } = surface();
    const profile = document.createElement('section');
    profile.id = 'real-profile';
    root.prepend(profile);
    box(root, -400, 4000);
    box(profile, -200, profileHeight);
    box(section, -200, fundHeight);
    section.hidden = hidden;
    expect(captureMarketReadingPosition()).toEqual({
      identity: ID,
      position: { sectionId: expected, offset: 272 },
    });
  },
);

it.each([true, false])(
  'admits only the own fund button on published=%s without writes',
  (published) => {
    const { control } = surface(published);
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(control, 'focus');
    const fetch = vi.spyOn(globalThis, 'fetch');
    const store = vi.spyOn(Storage.prototype, 'setItem');
    const push = vi.spyOn(history, 'pushState');
    const replace = vi.spyOn(history, 'replaceState');
    expect(isMarketQueryReadingControl(control)).toBe(true);
    expect(resolveMarketQueryReadingFocus(control)).toBe(756);
    for (const spy of [scroll, focus, fetch, store, push, replace])
      expect(spy).not.toHaveBeenCalled();
  },
);

it('keeps the original focused terminal control eligible but does not move a visible one', () => {
  const { control } = surface();
  control.setAttribute('aria-disabled', 'true');
  control.tabIndex = -1;
  expect(resolveMarketQueryReadingFocus(control)).toBe(756);
  box(control, 300);
  expect(isMarketQueryReadingControl(control)).toBe(true);
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});

it.each([
  'kind',
  'marker',
  'missing-marker',
  'class',
  'section',
  'not-button',
  'strategy',
  'experiment',
  'stock-control',
  'duplicate-section',
] as const)('rejects a %s structural lookalike', (mode) => {
  const s = surface();
  let control: HTMLElement = s.control;
  if (mode === 'kind') s.control.dataset.marketDistributionAppend = 'other';
  if (mode === 'marker') s.section.dataset.marketDistributionHistory = 'other';
  if (mode === 'missing-marker') delete s.section.dataset.marketDistributionHistory;
  if (mode === 'class') s.section.className = '';
  if (mode === 'section') s.section.id = 'real-observations';
  if (mode === 'strategy') s.control.dataset.marketStrategyAppend = 'fixed';
  if (mode === 'experiment') s.control.dataset.marketExperimentAppend = 'reports';
  if (mode === 'stock-control') s.control.className = 'stock-query-more';
  if (mode === 'duplicate-section') {
    const clone = s.section.cloneNode() as HTMLElement;
    s.root.append(clone);
    box(clone, 300, 100);
  }
  if (mode === 'not-button') {
    control = document.createElement('div');
    control.tabIndex = 0;
    control.dataset.marketDistributionAppend = 'fund';
    s.control.replaceWith(control);
    box(control, 1100);
    control.focus();
  }
  expect(isMarketQueryReadingControl(control)).toBe(false);
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});

it.each([
  'scope',
  'identity',
  'nested-identity',
  'stock-root',
  'duplicate-root',
  'hidden',
  'ancestor-display',
  'ancestor-visibility',
] as const)('does not borrow a fund control from %s', (mode) => {
  const s = surface();
  if (mode === 'scope') s.root.dataset.marketReadingScope = 'fixture';
  if (mode === 'identity') s.root.dataset.marketReadingInstrument = 'wrong';
  if (mode === 'nested-identity') {
    const parent = document.createElement('div');
    parent.dataset.marketReadingInstrument = 'XSHG:510050';
    s.market.append(parent);
    parent.append(s.root);
    box(parent, -300, 5000);
  }
  if (mode === 'stock-root') s.root.className = 'stock-market';
  if (mode === 'duplicate-root') surface();
  if (mode === 'hidden') s.root.hidden = true;
  if (mode === 'ancestor-display') s.market.style.display = 'none';
  if (mode === 'ancestor-visibility') s.market.style.visibility = 'hidden';
  s.control.focus();
  expect(isMarketQueryReadingControl(s.control)).toBe(false);
  expect(resolveMarketQueryReadingFocus(s.control)).toBeNull();
});

it('ignores hidden duplicates and never pulls back a blurred or nonfinite control', () => {
  const { control } = surface();
  surface().market.hidden = true;
  control.focus();
  expect(resolveMarketQueryReadingFocus(control)).toBe(756);
  control.blur();
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  control.focus();
  box(control, Number.NaN);
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});

it.each([true, false])(
  'bounds only a proven outgrown whole fund region published=%s',
  (published) => {
    surface(published);
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(548);
    expect(scroll).not.toHaveBeenCalled();
    expect(focus).not.toHaveBeenCalled();
  },
);

it('does not shrink an offset still within the whole region or a requested line before its end', () => {
  const { section } = surface();
  box(section, 100, 4000);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
  box(section, 100, 600);
  expect(constrainMarketQueryReadingPosition(ID, { ...POSITION, offset: 500 }, 3000)).toBe(3000);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 700)).toBe(700);
});

it('waits only for its own visible pending distribution body', () => {
  const { root, section } = surface();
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
  'marker',
  'class',
  'missing-heading',
  'duplicate-heading',
  'not-h2',
  'hidden-heading',
  'foreign-heading',
  'duplicate-root',
  'nonfinite',
] as const)('does not invent a neutral target for %s', (mode) => {
  const s = surface();
  if (mode === 'marker') delete s.section.dataset.marketDistributionHistory;
  if (mode === 'class') s.section.className = '';
  if (mode === 'missing-heading') s.heading.remove();
  if (mode === 'duplicate-heading') {
    const clone = s.heading.cloneNode(true) as HTMLElement;
    s.section.append(clone);
    box(clone, 140);
  }
  if (mode === 'not-h2') {
    const replacement = document.createElement('div');
    replacement.dataset.marketDistributionReadingStart = '';
    s.heading.replaceWith(replacement);
    box(replacement, 120);
  }
  if (mode === 'hidden-heading') s.heading.hidden = true;
  if (mode === 'foreign-heading') s.root.prepend(s.heading);
  if (mode === 'duplicate-root') surface();
  if (mode === 'nonfinite') box(s.section, Number.NaN, 600);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
});

it('does not wait on an initial failure or withdrawn section with a stale pending marker', () => {
  const { section } = surface();
  delete section.dataset.marketDistributionHistory;
  const pending = document.createElement('p');
  pending.dataset.marketLayoutPending = '';
  section.append(pending);
  box(pending, 300);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
});

it('checks the old requested read before document-bottom clamping', () => {
  surface();
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(1500);
  expect(resolveMarketStartupReadingPosition(ID, POSITION, 3000)).toBe(548);
});
