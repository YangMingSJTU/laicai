import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  captureMarketReadingPosition,
  constrainMarketQueryReadingPosition,
  parseMarketFragmentTarget,
  readMarketReadingPosition,
  resolveMarketStartupReadingPosition,
  saveMarketReadingPosition,
  type MarketReadingIdentity,
} from './market-reading-position';

const ID: MarketReadingIdentity = { scope: 'fixture', instrumentId: 'TEST:RUN_READING' };
const POSITION = { sectionId: 'real-collection', offset: 1200 };
let rectangles: WeakMap<HTMLElement, DOMRect>;
function box(element: HTMLElement, top: number, height = 600, width = 720) {
  rectangles.set(element, new DOMRect(0, top, width, height));
}
function surface() {
  const market = document.createElement('div');
  market.className = 'real-market';
  const root = document.createElement('article');
  root.className = 'published-market';
  root.dataset.marketReadingScope = ID.scope;
  root.dataset.marketReadingInstrument = ID.instrumentId;
  const section = document.createElement('section');
  section.id = 'real-collection';
  const toggle = document.createElement('button');
  toggle.dataset.marketCollectionReadingStart = '';
  toggle.setAttribute('aria-expanded', 'true');
  toggle.textContent = '收起运行信息';
  section.append(toggle);
  root.append(section);
  market.append(root);
  document.body.append(market);
  box(root, -200, 3000);
  box(section, 100);
  box(toggle, 150, 44);
  return { root, section, toggle, market };
}
const constrain = (offset = 1200, top = 1500) =>
  constrainMarketQueryReadingPosition(ID, { ...POSITION, offset }, top);

beforeEach(() => {
  sessionStorage.clear();
  document.body.replaceChildren();
  rectangles = new WeakMap();
  const header = document.createElement('header');
  header.className = 'site-header';
  document.body.append(header);
  box(header, 0, 72);
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(4000);
  vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    if (this.closest('[hidden]')) return new DOMRect();
    return rectangles.get(this) ?? new DOMRect();
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
  sessionStorage.clear();
});

it('saves and reads a closed-set collection section without task facts', () => {
  saveMarketReadingPosition(ID, POSITION);
  expect(readMarketReadingPosition(ID)).toEqual(POSITION);
});
it('accepts a native collection fragment only with an explicit matching identity', () => {
  expect(
    parseMarketFragmentTarget(
      '/?page=market&market_experiment_scope=fixture&market_experiment_instrument=TEST%3ARUN_READING#real-collection',
    ),
  ).toEqual({ identity: ID, sectionId: 'real-collection' });
  expect(parseMarketFragmentTarget('/?page=market#real-collection')).toBeNull();
});
it('captures the independent collection section instead of borrowing data sources', () => {
  const { section } = surface();
  box(section, 20, 1800);
  expect(captureMarketReadingPosition()).toEqual({
    identity: ID,
    position: { sectionId: 'real-collection', offset: 52 },
  });
});
it('returns a formerly deep latest-20 locator to its current expanded toggle after shortening', () => {
  surface();
  expect(constrain()).toBe(578);
});
it('requires both an outgrown offset and a requested position outside the current section', () => {
  surface();
  expect(constrain(599)).toBe(1500);
  expect(constrain(600)).toBe(578);
  expect(constrain(1200, 1127)).toBe(1127);
  expect(constrain(1200, 1128)).toBe(578);
});
it('constrains before a document-bottom clamp can hide an old deep task position', () => {
  surface();
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(1800);
  expect(resolveMarketStartupReadingPosition(ID, POSITION, 1500)).toBe(578);
});
it('keeps a trusted zero and a current in-range task position unchanged', () => {
  surface();
  expect(constrain(1200, 0)).toBe(0);
  expect(constrain(80, 608)).toBe(608);
});
it('waits for visible expanded global-status or task layout even without an instrument query', () => {
  const { section } = surface();
  const pending = document.createElement('p');
  pending.dataset.marketLayoutPending = 'true';
  section.append(pending);
  box(pending, 200, 44);
  expect(constrain()).toBeNull();
  expect(resolveMarketStartupReadingPosition(ID, POSITION, 1500)).toBeNull();
  pending.hidden = true;
  expect(constrain()).toBe(578);
});
it.each(['false', 'missing'])(
  'does not manufacture an expanded query for a %s toggle',
  (expanded) => {
    const { toggle } = surface();
    if (expanded === 'missing') toggle.removeAttribute('aria-expanded');
    else toggle.setAttribute('aria-expanded', expanded);
    expect(constrain()).toBe(1500);
  },
);
it.each(['missing', 'duplicate', 'foreign', 'hidden', 'not-button'])(
  'ignores a %s collection reading control',
  (mode) => {
    const { toggle, section } = surface();
    if (mode === 'missing') toggle.remove();
    if (mode === 'duplicate') {
      const clone = toggle.cloneNode(true) as HTMLElement;
      section.append(clone);
      box(clone, 220, 44);
    }
    if (mode === 'foreign') document.body.append(toggle);
    if (mode === 'hidden') toggle.hidden = true;
    if (mode === 'not-button') {
      const fake = document.createElement('div');
      fake.dataset.marketCollectionReadingStart = '';
      fake.setAttribute('aria-expanded', 'true');
      toggle.replaceWith(fake);
      box(fake, 150, 44);
    }
    expect(constrain()).toBe(1500);
  },
);
it('does not borrow another instrument, hidden Activity root or duplicate root', () => {
  const first = surface();
  first.root.dataset.marketReadingInstrument = 'TEST:OTHER';
  expect(constrain()).toBe(1500);
  first.root.dataset.marketReadingInstrument = ID.instrumentId;
  first.market.hidden = true;
  expect(constrain()).toBe(1500);
  first.market.hidden = false;
  surface();
  expect(constrain()).toBe(1500);
});
it('honors the larger current header or valid toggle margin without moving focus or history', () => {
  const { toggle } = surface();
  toggle.style.scrollMarginTop = '120px';
  const focus = vi.spyOn(toggle, 'focus');
  const scroll = vi.spyOn(window, 'scrollTo');
  const push = vi.spyOn(history, 'pushState');
  const replace = vi.spyOn(history, 'replaceState');
  expect(constrain()).toBe(530);
  for (const spy of [focus, scroll, push, replace]) expect(spy).not.toHaveBeenCalled();
});
