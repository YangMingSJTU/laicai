import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MARKET_QUERY_READING_FOCUS_EVENT,
  dispatchMarketQueryReadingFocus,
  parseMarketQueryReadingFocus,
  resolveMarketQueryReadingFocus,
  type MarketQueryReadingFocus,
} from './market-query-reading-focus';

type Rect = { top: number; height: number; width: number; left: number };
let rectangles: WeakMap<HTMLElement, Rect>;
let header: HTMLElement;
let originalScrollingElement: PropertyDescriptor | undefined;
function rect(element: HTMLElement, top: number, height = 44, width = 200, left = 20) {
  rectangles.set(element, { top, height, width, left });
}
function fixture({
  scope = 'real',
  id = 'XSHG:600519',
  top = 900,
  open = true,
}: { scope?: string; id?: string; top?: number; open?: boolean } = {}) {
  const market = document.createElement('div');
  market.className = 'real-market';
  const root = document.createElement('div');
  root.className = 'stock-market';
  root.dataset.marketReadingScope = scope;
  root.dataset.marketReadingInstrument = id;
  const details = document.createElement('details');
  details.className = 'stock-query-history';
  details.open = open;
  const control = document.createElement('button');
  control.className = 'stock-query-more';
  control.textContent = '继续读取本批记录';
  details.append(control);
  root.append(details);
  market.append(root);
  document.body.append(market);
  rect(root, -200, 3000, 720);
  rect(details, 100, 1800, 680);
  rect(control, top);
  control.focus();
  return { market, root, details, control };
}
const event = (detail: unknown, type = MARKET_QUERY_READING_FOCUS_EVENT) =>
  new CustomEvent(type, { detail });
beforeEach(() => {
  rectangles = new WeakMap();
  document.body.replaceChildren();
  header = document.createElement('header');
  header.className = 'site-header';
  document.body.append(header);
  rect(header, 0, 72, 1440, 0);
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
  vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(900);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(5000);
  originalScrollingElement = Object.getOwnPropertyDescriptor(document, 'scrollingElement');
  Object.defineProperty(document, 'scrollingElement', {
    configurable: true,
    get: () => document.documentElement,
  });
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    const value = rectangles.get(this) ?? { top: 0, height: 0, width: 0, left: 0 };
    return {
      x: value.left,
      y: value.top,
      top: value.top,
      bottom: value.top + value.height,
      left: value.left,
      right: value.left + value.width,
      height: value.height,
      width: value.width,
      toJSON: () => ({}),
    };
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  if (originalScrollingElement)
    Object.defineProperty(document, 'scrollingElement', originalScrollingElement);
  else Reflect.deleteProperty(document, 'scrollingElement');
  document.body.replaceChildren();
});

describe('explicit query reading focus messages', () => {
  it('dispatches synchronously and preserves the exact token and control references', () => {
    const { control } = fixture();
    const token = {};
    const message: MarketQueryReadingFocus = { phase: 'start', token, control };
    const order: string[] = [];
    let received: Event | undefined;
    const listener = (incoming: Event) => {
      order.push('listener');
      received = incoming;
    };
    window.addEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listener);
    try {
      order.push('before');
      dispatchMarketQueryReadingFocus(message);
      order.push('after');
      expect(order).toEqual(['before', 'listener', 'after']);
      expect((received as CustomEvent).detail).toBe(message);
      const parsed = parseMarketQueryReadingFocus(received!);
      expect(parsed).toEqual(message);
      expect(parsed!.token).toBe(token);
      expect(parsed!.control).toBe(control);
      expect(MARKET_QUERY_READING_FOCUS_EVENT).toBe('laicai:market-query-reading-focus');
    } finally {
      window.removeEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listener);
    }
  });

  it.each(['start', 'settled', 'cancel'] as const)('accepts only the closed phase %s', (phase) => {
    const { control } = fixture();
    const message = { phase, token: Object.create(null) as object, control };
    expect(parseMarketQueryReadingFocus(event(message))).toEqual(message);
  });

  it('allows a same-document detached control in a cancel message without treating it as resolvable', () => {
    const control = document.createElement('button');
    const message = { phase: 'cancel', token: {}, control };
    expect(parseMarketQueryReadingFocus(event(message))).toEqual(message);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it.each(['START', '', 'finished', 'start\n', null, true])(
    'rejects unsupported phase %j',
    (phase) => {
      const { control } = fixture();
      expect(parseMarketQueryReadingFocus(event({ phase, token: {}, control }))).toBeNull();
    },
  );

  it.each([null, [], true, 1, 'token', undefined, () => ({})])(
    'rejects invalid token %j',
    (token) => {
      const { control } = fixture();
      expect(parseMarketQueryReadingFocus(event({ phase: 'start', token, control }))).toBeNull();
    },
  );

  it('rejects non-HTMLElement and foreign-document controls', () => {
    const foreign = document.implementation.createHTMLDocument('other').createElement('button');
    for (const control of [
      null,
      {},
      'button',
      document.createElementNS('http://www.w3.org/2000/svg', 'svg'),
      foreign,
    ])
      expect(
        parseMarketQueryReadingFocus(event({ phase: 'start', token: {}, control })),
      ).toBeNull();
  });

  it('requires the exact event and three own message keys', () => {
    const { control } = fixture();
    const valid = { phase: 'start', token: {}, control };
    const symbol = { ...valid, [Symbol('extra')]: true };
    const hidden = Object.defineProperty({ ...valid }, 'hidden', { value: true });
    const inherited = Object.assign(Object.create({ phase: 'start' }) as object, {
      token: {},
      control,
    });
    for (const incoming of [
      new Event(MARKET_QUERY_READING_FOCUS_EVENT),
      event(valid, 'other-event'),
      event(null),
      event([]),
      event({ phase: 'start', token: {} }),
      event({ ...valid, scope: 'fixture' }),
      event(symbol),
      event(hidden),
      event(inherited),
    ])
      expect(parseMarketQueryReadingFocus(incoming)).toBeNull();
  });

  it('fails closed on throwing message accessors and non-event input', () => {
    const { control } = fixture();
    const value = {
      phase: 'start',
      get token(): object {
        throw new Error('not exposed');
      },
      control,
    };
    expect(parseMarketQueryReadingFocus(event(value))).toBeNull();
    expect(parseMarketQueryReadingFocus(null as unknown as Event)).toBeNull();
  });
});

describe('pure minimal focused append positioning', () => {
  it('moves down only enough to keep the bottom twelve pixels clear', () => {
    const { control } = fixture();
    expect(resolveMarketQueryReadingFocus(control)).toBe(556);
  });

  it('moves up only enough to clear the current site header plus eight pixels', () => {
    const { control } = fixture({ top: 40 });
    expect(resolveMarketQueryReadingFocus(control)).toBe(460);
    rect(header, 0, 104, 1440, 0);
    expect(resolveMarketQueryReadingFocus(control)).toBe(428);
    const unrelated = document.createElement('header');
    document.body.prepend(unrelated);
    rect(unrelated, 0, 500, 1440);
    expect(resolveMarketQueryReadingFocus(control)).toBe(428);
  });

  it.each([80, 300, 844])(
    'does not move a control already fully inside the band at top %s',
    (top) => {
      const { control } = fixture({ top });
      expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    },
  );

  it('does not add an arbitrary pixel threshold to the minimal fractional delta', () => {
    const { control } = fixture({ top: 79.5 });
    expect(resolveMarketQueryReadingFocus(control)).toBe(499.5);
  });

  it('uses zero for an absent header and ignores a finite negative header bottom', () => {
    const { control } = fixture({ top: 0 });
    rect(header, -100, 72, 1440);
    expect(resolveMarketQueryReadingFocus(control)).toBe(492);
    header.remove();
    expect(resolveMarketQueryReadingFocus(control)).toBe(492);
  });

  it('clamps upward movement at document start and declines a zero actionable delta', () => {
    const { control } = fixture({ top: -900 });
    expect(resolveMarketQueryReadingFocus(control)).toBe(0);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(0);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it('clamps downward movement at the native document end, without claiming impossible remaining movement', () => {
    const { control } = fixture();
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(4090);
    expect(resolveMarketQueryReadingFocus(control)).toBe(4100);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(4100);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it('uses the actual scrolling element and permits a finite negative overscroll position', () => {
    const { control } = fixture();
    const scrolling = document.createElement('div');
    vi.spyOn(scrolling, 'scrollHeight', 'get').mockReturnValue(1430);
    vi.spyOn(document, 'scrollingElement', 'get').mockReturnValue(scrolling);
    expect(resolveMarketQueryReadingFocus(control)).toBe(530);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(-4);
    expect(resolveMarketQueryReadingFocus(control)).toBe(52);
  });

  it('does not move focus belonging to another element', () => {
    const { control } = fixture();
    const other = document.createElement('button');
    document.body.append(other);
    other.focus();
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    expect(document.activeElement).toBe(other);
  });

  it.each([
    { scope: 'fixture', id: 'TEST:QUERY' },
    { scope: 'fixture', id: 'XSHG:600519' },
    { scope: 'real', id: 'TEST:QUERY' },
    { scope: 'real', id: 'XSHG:510300' },
    { scope: 'real', id: 'XSHG:600519\n' },
  ])('rejects a different scope or instrument %j', (identity) => {
    const { control } = fixture(identity);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it('requires one visible matching stock root and ignores a hidden duplicate', () => {
    const first = fixture();
    const duplicate = fixture();
    first.control.focus();
    expect(resolveMarketQueryReadingFocus(first.control)).toBeNull();
    duplicate.market.hidden = true;
    expect(resolveMarketQueryReadingFocus(first.control)).toBe(556);
  });

  it('requires the correct root, native open query details and owned control', () => {
    const { market, root, details, control } = fixture();
    details.open = false;
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    details.open = true;
    details.className = 'other';
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    details.className = 'stock-query-history';
    control.className = 'other';
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    control.className = 'stock-query-more';
    market.className = 'other';
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    market.className = 'real-market';
    const foreign = document.createElement('div');
    foreign.dataset.marketReadingInstrument = 'TEST:OTHER';
    root.append(foreign);
    foreign.append(details);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it('rejects a query hidden inside another closed details element', () => {
    const { root, details, control } = fixture();
    const outer = document.createElement('details');
    root.append(outer);
    outer.append(details);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it('rejects disconnected, withdrawn, invalid and foreign-document controls', () => {
    const { details, control } = fixture();
    details.remove();
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    for (const value of [
      null,
      {},
      document.createElement('button'),
      document.implementation.createHTMLDocument('other').createElement('button'),
    ])
      expect(resolveMarketQueryReadingFocus(value as HTMLElement)).toBeNull();
  });

  it.each(['market', 'root', 'details', 'control'] as const)(
    'rejects a hidden or CSS-inactive %s without relying on mocked zero boxes',
    (name) => {
      const values = fixture();
      const element = values[name];
      element.hidden = true;
      expect(resolveMarketQueryReadingFocus(values.control)).toBeNull();
      element.hidden = false;
      element.style.display = 'none';
      expect(resolveMarketQueryReadingFocus(values.control)).toBeNull();
      element.style.display = '';
      element.style.visibility = 'hidden';
      expect(resolveMarketQueryReadingFocus(values.control)).toBeNull();
    },
  );

  it.each(['root', 'details', 'control'] as const)(
    'requires finite positive box dimensions for %s',
    (name) => {
      const values = fixture();
      for (const dimension of [0, -1, NaN, Infinity]) {
        rect(values[name], 100, dimension, 200);
        expect(resolveMarketQueryReadingFocus(values.control)).toBeNull();
        rect(values[name], 100, 44, dimension);
        expect(resolveMarketQueryReadingFocus(values.control)).toBeNull();
      }
    },
  );

  it.each([NaN, Infinity, -Infinity])(
    'rejects nonfinite positions, header, document and viewport values %s',
    (value) => {
      const { control } = fixture();
      rect(control, value);
      expect(resolveMarketQueryReadingFocus(control)).toBeNull();
      rect(control, 900, 44, 200, value);
      expect(resolveMarketQueryReadingFocus(control)).toBeNull();
      rect(control, 900);
      rect(header, 0, value, 1440);
      expect(resolveMarketQueryReadingFocus(control)).toBeNull();
      rect(header, 0, 72, 1440);
      vi.spyOn(window, 'scrollY', 'get').mockReturnValue(value);
      expect(resolveMarketQueryReadingFocus(control)).toBeNull();
      vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
      vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(value);
      expect(resolveMarketQueryReadingFocus(control)).toBeNull();
      vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(900);
      vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(value);
      expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    },
  );

  it.each([0, -1, 80])('declines invalid or unusable viewport height %s', (height) => {
    const { control } = fixture();
    vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(height);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it('does not propose a position for a control taller than the available band', () => {
    const { control } = fixture({ top: 0 });
    rect(control, 0, 809);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
    rect(control, 0, 808);
    expect(resolveMarketQueryReadingFocus(control)).toBe(420);
  });

  it('rejects a negative scroll height instead of inventing an available movement', () => {
    const { control } = fixture();
    vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(-1);
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  });

  it('parses and resolves without scrolling, focusing, storage, IO or installed work', () => {
    const { control } = fixture();
    const incoming = event({ phase: 'settled', token: {}, control });
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    const network = vi.spyOn(globalThis, 'fetch');
    const read = vi.spyOn(Storage.prototype, 'getItem');
    const write = vi.spyOn(Storage.prototype, 'setItem');
    const replace = vi.spyOn(history, 'replaceState');
    const push = vi.spyOn(history, 'pushState');
    const listen = vi.spyOn(window, 'addEventListener');
    const schedule = vi.spyOn(window, 'setTimeout');
    expect(parseMarketQueryReadingFocus(incoming)?.control).toBe(control);
    expect(resolveMarketQueryReadingFocus(control)).toBe(556);
    expect(document.activeElement).toBe(control);
    for (const spy of [scroll, focus, network, read, write, replace, push, listen, schedule])
      expect(spy).not.toHaveBeenCalled();
  });
});
