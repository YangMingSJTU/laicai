import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  constrainMarketQueryReadingPosition,
  type MarketReadingIdentity,
  type MarketReadingPosition,
} from './market-reading-position';

const STOCK: MarketReadingIdentity = { scope: 'real', instrumentId: 'XSHG:600519' };
const FIXTURE: MarketReadingIdentity = { scope: 'fixture', instrumentId: 'TEST:QUERY_READING' };
const POSITION: MarketReadingPosition = { sectionId: 'stock-distributions', offset: 1200 };
const TOP = 1500;
type Rect = { top: number; height: number; width: number };
let rectangles: WeakMap<HTMLElement, Rect>;
let header: HTMLElement;
function rect(element: HTMLElement, top: number, height = 400, width = 720) {
  rectangles.set(element, { top, height, width });
}
function surface(identity = STOCK, className = 'stock-market') {
  const market = document.createElement('div');
  market.className = 'real-market';
  const root = document.createElement('div');
  root.className = className;
  root.dataset.marketReadingScope = identity.scope;
  root.dataset.marketReadingInstrument = identity.instrumentId;
  market.append(root);
  document.body.append(market);
  rect(root, -200, 3000);
  return { root, market };
}
function section(root: HTMLElement, id = 'stock-distributions') {
  const element = document.createElement('section');
  element.id = id;
  root.append(element);
  rect(element, 100, 600);
  return element;
}
function querySummary(parent: HTMLElement, open = true) {
  const details = document.createElement('details');
  details.open = open;
  const summary = document.createElement('summary');
  summary.dataset.marketQueryReadingStart = '';
  summary.textContent = '展开查询所得历史';
  details.append(summary);
  parent.append(details);
  rect(details, 150, 400);
  rect(summary, 150, 44);
  return { summary, details };
}
function fixture(identity = STOCK) {
  const result = surface(identity);
  const distribution = section(result.root);
  return { ...result, distribution, ...querySummary(distribution) };
}
const constrain = (value: unknown = POSITION, top: unknown = TOP) =>
  constrainMarketQueryReadingPosition(STOCK, value as MarketReadingPosition | null, top as number);
beforeEach(() => {
  document.body.replaceChildren();
  rectangles = new WeakMap();
  header = document.createElement('header');
  header.className = 'site-header';
  document.body.append(header);
  rect(header, 0, 72);
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    let value = rectangles.get(this) ?? { top: 0, height: 0, width: 0 };
    if (this.hidden || this.style.display === 'none') value = { top: 0, height: 0, width: 0 };
    for (let ancestor = this.parentElement; ancestor; ancestor = ancestor.parentElement)
      if (ancestor.hidden || ancestor.style.display === 'none')
        value = { top: 0, height: 0, width: 0 };
    return {
      x: 0,
      y: value.top,
      top: value.top,
      bottom: value.top + value.height,
      left: 0,
      right: value.width,
      width: value.width,
      height: value.height,
      toJSON: () => ({}),
    };
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

describe('bounded query-history reading constraint', () => {
  it('returns the open query summary when a formerly deep offset would land after the short first batch', () => {
    fixture();
    expect(constrain()).toBe(578);
  });

  it('requires both an outgrown saved offset and an already resolved position beyond the section', () => {
    fixture();
    expect(constrain({ ...POSITION, offset: 599 })).toBe(TOP);
    expect(constrain({ ...POSITION, offset: 600 })).toBe(578);
    expect(constrain(POSITION, 1127)).toBe(1127);
    expect(constrain(POSITION, 1128)).toBe(578);
  });

  it('preserves an explicit entry top zero instead of replacing it with the remembered deep read', () => {
    fixture();
    expect(constrain(POSITION, 0)).toBe(0);
  });

  it('uses only the current site header and the larger valid computed summary margin', () => {
    const { summary } = fixture();
    const unrelated = document.createElement('header');
    document.body.prepend(unrelated);
    rect(unrelated, 0, 900);
    summary.style.scrollMarginTop = '158px';
    expect(constrain()).toBe(492);
    rect(header, 0, 190);
    expect(constrain()).toBe(460);
    header.remove();
    expect(constrain()).toBe(492);
    summary.style.scrollMarginTop = '';
    expect(constrain()).toBe(650);
  });

  it.each(['auto', '-30px', 'calc(bad)', ''])(
    'falls back from an unusable margin %j to the header',
    (margin) => {
      const { summary } = fixture();
      summary.style.scrollMarginTop = margin;
      expect(constrain()).toBe(578);
    },
  );

  it('does not produce a negative document coordinate', () => {
    const { root, distribution, summary } = fixture();
    rect(root, -1000, 3000);
    rect(distribution, -600, 600);
    rect(summary, -480, 44);
    expect(constrain()).toBe(0);
  });

  it('retains the legal fixture scope and never borrows another instrument or a catalog marker', () => {
    const foreign = fixture();
    const directory = document.createElement('div');
    document.body.prepend(directory);
    querySummary(directory);
    const actual = fixture(FIXTURE);
    rect(actual.summary, 200, 44);
    expect(constrainMarketQueryReadingPosition(FIXTURE, POSITION, TOP)).toBe(628);
    foreign.market.remove();
    expect(constrain()).toBe(TOP);
  });

  it.each([
    null,
    {},
    { ...POSITION, offset: -1 },
    { ...POSITION, offset: NaN },
    { ...POSITION, offset: '1200' },
    { ...POSITION, cursor: 'old' },
    { sectionId: 'unknown', offset: 1200 },
  ])('leaves a missing or malformed locator %j unchanged', (value) => {
    fixture();
    expect(constrain(value)).toBe(TOP);
  });

  it.each(['detail-start', 'stock-company', 'stock-sources', 'real-distributions', 'real-sources'])(
    'does not apply query-history policy to the other section %s',
    (sectionId) => {
      fixture();
      expect(constrain({ sectionId, offset: 1200 })).toBe(TOP);
    },
  );

  it.each([null, true, '1500', undefined, -1, NaN, Infinity, -Infinity])(
    'rejects invalid resolved top %j',
    (top) => {
      fixture();
      expect(constrainMarketQueryReadingPosition(STOCK, POSITION, top as number)).toBeNull();
    },
  );

  it.each([
    null,
    {},
    { scope: 'real', instrumentId: 'TEST:QUERY_READING' },
    { scope: 'fixture', instrumentId: 'XSHG:600519' },
    { ...STOCK, extra: true },
    { scope: 'real', instrumentId: 'XSHG:600519\n' },
  ])(
    'rejects an invalid identity %j rather than interpreting it as a different root',
    (identity) => {
      fixture();
      expect(
        constrainMarketQueryReadingPosition(identity as MarketReadingIdentity, POSITION, TOP),
      ).toBeNull();
    },
  );

  it('leaves missing and ambiguous roots or sections unchanged', () => {
    expect(constrain()).toBe(TOP);
    const first = fixture();
    const duplicate = fixture();
    expect(constrain()).toBe(TOP);
    duplicate.market.remove();
    const secondSection = section(first.root);
    querySummary(secondSection);
    expect(constrain()).toBe(TOP);
    secondSection.hidden = true;
    expect(constrain()).toBe(578);
  });

  it('requires one visible open native summary, not an arbitrary marker or a closed query', () => {
    const { distribution, summary, details } = fixture();
    details.open = false;
    expect(constrain()).toBe(TOP);
    details.open = true;
    summary.removeAttribute('data-market-query-reading-start');
    const arbitrary = document.createElement('div');
    arbitrary.dataset.marketQueryReadingStart = '';
    distribution.append(arbitrary);
    rect(arbitrary, 150, 44);
    expect(constrain()).toBe(TOP);
    summary.dataset.marketQueryReadingStart = '';
    const duplicate = querySummary(distribution);
    expect(constrain()).toBe(TOP);
    duplicate.details.hidden = true;
    expect(constrain()).toBe(578);
  });

  it('does not borrow a marker outside the section, in a nested foreign root or behind a closed ancestor', () => {
    const { root, distribution, details } = fixture();
    root.append(details);
    expect(constrain()).toBe(TOP);
    distribution.append(details);
    const outer = document.createElement('details');
    outer.open = false;
    distribution.append(outer);
    outer.append(details);
    expect(constrain()).toBe(TOP);
    outer.open = true;
    expect(constrain()).toBe(578);
    const foreign = surface(FIXTURE);
    distribution.append(foreign.root);
    foreign.root.append(details);
    expect(constrain()).toBe(TOP);
  });

  it.each(['root', 'section', 'summary'] as const)(
    'leaves an Activity-hidden or nonmeasurable %s unchanged',
    (target) => {
      const values = fixture();
      const element =
        target === 'root'
          ? values.root
          : target === 'section'
            ? values.distribution
            : values.summary;
      element.hidden = true;
      expect(constrain()).toBe(TOP);
      element.hidden = false;
      element.style.visibility = 'hidden';
      expect(constrain()).toBe(TOP);
      element.style.visibility = '';
      rect(element, 100, 0);
      expect(constrain()).toBe(TOP);
      rect(element, 100, 400, 0);
      expect(constrain()).toBe(TOP);
    },
  );

  it('waits only for visible own-section layout, without adding a missing-marker fallback', () => {
    const { distribution, summary } = fixture();
    const pending = document.createElement('div');
    pending.dataset.marketLayoutPending = 'true';
    distribution.prepend(pending);
    rect(pending, 200, 80);
    expect(constrain()).toBeNull();
    summary.removeAttribute('data-market-query-reading-start');
    expect(constrain()).toBeNull();
    pending.hidden = true;
    expect(constrain()).toBe(TOP);
  });

  it('ignores hidden, out-of-section and nested foreign pending placeholders', () => {
    const { root, distribution } = fixture();
    const pending = document.createElement('div');
    pending.dataset.marketLayoutPending = 'true';
    root.prepend(pending);
    rect(pending, 20, 80);
    expect(constrain()).toBe(578);
    distribution.append(pending);
    pending.style.display = 'none';
    expect(constrain()).toBe(578);
    pending.style.display = '';
    const foreign = surface(FIXTURE);
    distribution.append(foreign.root);
    foreign.root.append(pending);
    expect(constrain()).toBe(578);
  });

  it.each([NaN, Infinity, -Infinity])('does not act on nonfinite measured geometry %s', (value) => {
    const { root, distribution, summary } = fixture();
    rect(root, value, 3000);
    expect(constrain()).toBe(TOP);
    rect(root, -200, 3000);
    rect(distribution, value, 600);
    expect(constrain()).toBe(TOP);
    rect(distribution, 100, 600);
    rect(summary, value, 44);
    expect(constrain()).toBe(TOP);
    rect(summary, 150, 44);
    rect(header, 0, value);
    expect(constrain()).toBe(TOP);
    rect(header, 0, 72);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(value);
    expect(constrain()).toBe(TOP);
  });

  it('does not scroll, focus, fetch, mutate history/storage or install a second restoration owner', () => {
    fixture();
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    const network = vi.spyOn(globalThis, 'fetch');
    const replace = vi.spyOn(history, 'replaceState');
    const push = vi.spyOn(history, 'pushState');
    const read = vi.spyOn(Storage.prototype, 'getItem');
    const write = vi.spyOn(Storage.prototype, 'setItem');
    const listen = vi.spyOn(window, 'addEventListener');
    const schedule = vi.spyOn(window, 'setTimeout');
    expect(constrain()).toBe(578);
    for (const spy of [scroll, focus, network, replace, push, read, write, listen, schedule])
      expect(spy).not.toHaveBeenCalled();
  });
});
