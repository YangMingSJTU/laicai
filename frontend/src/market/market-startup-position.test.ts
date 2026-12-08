import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  parseMarketFragmentTarget,
  parseMarketUnfragmentedIdentity,
  resolveMarketStartupReadingPosition,
  type MarketReadingIdentity,
  type MarketReadingPosition,
} from './market-reading-position';

const STOCK: MarketReadingIdentity = { scope: 'real', instrumentId: 'XSHG:600519' };
const ETF: MarketReadingIdentity = { scope: 'fixture', instrumentId: 'TEST:STARTUP_ETF' };
const UUID = '11111111-1111-4111-8111-111111111111';
const ACCOUNT = '22222222-2222-4222-8222-222222222222';
const POSITION: MarketReadingPosition = { sectionId: 'stock-financials', offset: 22.5 };
const query = (identity = STOCK) =>
  new URLSearchParams({
    market_experiment_scope: identity.scope,
    market_experiment_instrument: identity.instrumentId,
  }).toString();
const observation = (identity = STOCK, release = false) =>
  new URLSearchParams({
    market_observation_scope: identity.scope,
    market_observation_instrument: identity.instrumentId,
    market_observation_kind: release ? 'release' : 'fixed',
    ...(release ? { market_observation_release: UUID, market_observation_archived: 'false' } : {}),
  }).toString();
const href = (search = query()) => `${window.location.origin}/?${search}`;
type Rect = { top: number; height: number; width: number };
let rectangles: WeakMap<HTMLElement, Rect>;
let header: HTMLElement;
let originalHref: string;
let originalState: unknown;
let originalScrollingElement: PropertyDescriptor | undefined;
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
  return { market, root };
}
function section(root: HTMLElement, id = POSITION.sectionId, top = 900) {
  const element = document.createElement('section');
  element.id = id;
  root.append(element);
  rect(element, top);
  return element;
}
function pending(root: HTMLElement) {
  const element = document.createElement('div');
  element.dataset.marketLayoutPending = 'true';
  root.prepend(element);
  rect(element, 100, 80);
  return element;
}
function resolve(value: unknown = POSITION, entryTop?: unknown) {
  return resolveMarketStartupReadingPosition(
    STOCK,
    value as MarketReadingPosition | null,
    entryTop as number | undefined,
  );
}
beforeEach(() => {
  originalHref = window.location.href;
  originalState = window.history.state;
  window.history.replaceState({ entry: 'unchanged' }, '', '/?page=market#original');
  document.body.replaceChildren();
  rectangles = new WeakMap();
  header = document.createElement('header');
  header.className = 'site-header';
  document.body.append(header);
  rect(header, 0, 72);
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(5000);
  vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(900);
  originalScrollingElement = Object.getOwnPropertyDescriptor(document, 'scrollingElement');
  Object.defineProperty(document, 'scrollingElement', {
    configurable: true,
    get: () => document.documentElement,
  });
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
  if (originalScrollingElement)
    Object.defineProperty(document, 'scrollingElement', originalScrollingElement);
  else Reflect.deleteProperty(document, 'scrollingElement');
  document.body.replaceChildren();
  window.history.replaceState(originalState, '', originalHref);
});

describe('strict fragment-free startup identity', () => {
  it('accepts explicit experiment instruments with default or unique market page', () => {
    expect(parseMarketUnfragmentedIdentity(href())).toEqual(STOCK);
    expect(parseMarketUnfragmentedIdentity(href(`page=market&${query(ETF)}`))).toEqual(ETF);
  });

  it('retains an exact selected experiment identity including original report and range', () => {
    const params = new URLSearchParams(query(ETF));
    params.set('market_experiment_account', ACCOUNT);
    params.set('market_experiment_release', UUID);
    params.set('market_experiment_archived', 'true');
    params.set('market_experiment_report', 'a'.repeat(64));
    params.set('market_experiment_start', '2026-10-01T07:00:00Z');
    params.set('market_experiment_end', '2026-10-20T07:00:00Z');
    expect(parseMarketUnfragmentedIdentity(href(params.toString()))).toEqual(ETF);
  });

  it.each([false, true])('accepts an explicit fixed/release strategy selection (%s)', (release) => {
    expect(parseMarketUnfragmentedIdentity(href(observation(ETF, release)))).toEqual(ETF);
  });

  it('accepts matching paired namespaces, unrelated encoded query values and relative queries', () => {
    expect(parseMarketUnfragmentedIdentity(href(`${query()}&${observation()}`))).toEqual(STOCK);
    expect(parseMarketUnfragmentedIdentity(href(`${query()}&note=%23saved`))).toEqual(STOCK);
    expect(parseMarketUnfragmentedIdentity(`?page=market&${query()}`)).toEqual(STOCK);
  });

  it.each(['', 'stock-financials', 'unknown', '%', '%2', '%XX', ':~:text=quote', '%23'])(
    'rejects every explicit raw fragment including empty or malformed #%s',
    (fragment) => {
      expect(parseMarketUnfragmentedIdentity(`${href()}#${fragment}`)).toBeNull();
    },
  );

  it('does not use empty input to erase the current fragment or infer a selected identity', () => {
    window.history.replaceState({}, '', `${href()}#stock-financials`);
    expect(parseMarketUnfragmentedIdentity('')).toBeNull();
    window.history.replaceState({}, '', href());
    expect(parseMarketUnfragmentedIdentity('')).toBeNull();
    expect(parseMarketUnfragmentedIdentity('  \t')).toBeNull();
    window.history.replaceState({}, '', `${href()}#`);
    expect(parseMarketUnfragmentedIdentity('')).toBeNull();
  });

  it.each([
    '',
    'instrument=XSHG%3A600519',
    'market_experiment_scope=real',
    'market_experiment_instrument=XSHG%3A600519',
    `page=strategies&${query()}`,
    `page=simulation&${query()}`,
    `page=&${query()}`,
    `page=market&page=market&${query()}`,
    `page=market&page=strategies&${query()}`,
    `${query()}&market_experiment_scope=real`,
    `${query()}&market_experiment_unknown=1`,
    `${query()}&market_experiment_account=bad`,
    `${query()}&market_observation_scope=real`,
    `${query()}&${observation()}&market_observation_kind=fixed`,
    `${observation()}&market_experiment_scope=real`,
    `${observation()}&market_experiment_unknown=1`,
    `${query()}&${observation({ scope: 'real', instrumentId: 'XSHG:510300' })}`,
    `${query()}&${observation(ETF)}`,
  ])('does not fall back from invalid, conflicting or implicit selection %j', (search) => {
    expect(parseMarketUnfragmentedIdentity(href(search))).toBeNull();
  });

  it.each([
    { scope: 'real', instrumentId: 'TEST:STARTUP_ETF' },
    { scope: 'fixture', instrumentId: 'XSHG:510300' },
    { scope: 'fixture', instrumentId: 'TEST:../OTHER' },
    { scope: 'real', instrumentId: 'XSHG:600519\n' },
    { scope: 'real', instrumentId: 'XSHG:600519\u00a0' },
    { scope: 'real', instrumentId: 'xshg:600519' },
    { scope: 'fixture', instrumentId: `TEST:${'A'.repeat(80)}` },
  ] as MarketReadingIdentity[])('rejects malformed identity %j in either namespace', (identity) => {
    expect(parseMarketUnfragmentedIdentity(href(query(identity)))).toBeNull();
    expect(parseMarketUnfragmentedIdentity(href(observation(identity)))).toBeNull();
  });

  it.each(['\u0000', '\n', '\r', '\t', ' ', '\u007f'])(
    'rejects decoded namespace control/whitespace %j instead of trimming it',
    (suffix) => {
      const params = new URLSearchParams(observation(STOCK, true));
      params.set('market_observation_release', `${UUID}${suffix}`);
      expect(parseMarketUnfragmentedIdentity(href(params.toString()))).toBeNull();
      const experiment = new URLSearchParams(query());
      experiment.set('market_experiment_account', `${ACCOUNT}${suffix}`);
      experiment.set('market_experiment_release', UUID);
      experiment.set('market_experiment_archived', 'false');
      expect(parseMarketUnfragmentedIdentity(href(experiment.toString()))).toBeNull();
    },
  );

  it('rejects cross-origin, cross-port, credentials and non-HTTP URLs', () => {
    const original = new URL(href());
    const foreign = new URL(original);
    foreign.hostname = original.hostname === 'localhost' ? '127.0.0.1' : 'localhost';
    const port = new URL(original);
    port.port = original.port === '8999' ? '8998' : '8999';
    const credentials = new URL(original);
    credentials.password = 'not-accepted';
    for (const value of [
      foreign.href,
      port.href,
      credentials.href,
      'file:///test',
      'javascript:alert(1)',
      'https://[broken',
    ])
      expect(parseMarketUnfragmentedIdentity(value)).toBeNull();
  });

  it('never coerces a nonstring input', () => {
    const input = {
      toString: () => {
        throw new Error('must not coerce');
      },
    };
    expect(parseMarketUnfragmentedIdentity(input as unknown as string)).toBeNull();
  });

  it('leaves explicit fragment parsing unchanged when sharing identity validation', () => {
    expect(parseMarketFragmentTarget(`${href()}#stock-financials`)).toEqual({
      identity: STOCK,
      sectionId: 'stock-financials',
    });
    expect(parseMarketFragmentTarget(`${href()}#detail-start`)).toBeNull();
    expect(parseMarketFragmentTarget(`${href()}#%`)).toBeNull();
  });
});

describe('passive startup reading resolution', () => {
  it('recalculates saved section offsets with the current header, not fragment margin', () => {
    const { root } = surface();
    const element = section(root);
    element.style.scrollMarginTop = '180px';
    expect(resolve()).toBe(1350.5);
    rect(header, 0, 190);
    expect(resolve()).toBe(1232.5);
    header.remove();
    expect(resolve()).toBe(1422.5);
  });

  it('allows detail-start only as the matched root and resolves a fixture article', () => {
    const { root } = surface();
    section(root, 'detail-start', 900);
    expect(resolve({ sectionId: 'detail-start', offset: 20 })).toBe(248);
    const etf = surface(ETF, 'published-market');
    section(etf.root, 'real-sources', 400);
    expect(resolveMarketStartupReadingPosition(ETF, { sectionId: 'real-sources', offset: 2 })).toBe(
      830,
    );
  });

  it.each([0, 0.5, 1200, 10_000_000])('prioritizes valid exact entry top %s', (entryTop) => {
    surface();
    expect(resolve(null, entryTop)).toBe(Math.min(entryTop, 4100));
    expect(resolve({ sectionId: 'missing', offset: -1 }, entryTop)).toBe(Math.min(entryTop, 4100));
  });

  it.each([null, true, '0', -1, 10_000_001, NaN, Infinity, -Infinity])(
    'rejects an invalid explicit entry top %j without falling back to the locator',
    (entryTop) => {
      const { root } = surface();
      section(root);
      expect(resolve(POSITION, entryTop)).toBeNull();
    },
  );

  it('clamps negative saved geometry and positions below the native document end', () => {
    const { root } = surface();
    const element = section(root, POSITION.sectionId, -900);
    expect(resolve()).toBe(0);
    rect(element, 4900);
    expect(resolve()).toBe(4100);
    vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(800);
    expect(resolve()).toBe(0);
  });

  it('uses the actual scrolling element height for native clamping', () => {
    surface();
    const scrolling = document.createElement('div');
    vi.spyOn(scrolling, 'scrollHeight', 'get').mockReturnValue(2000);
    vi.spyOn(document, 'scrollingElement', 'get').mockReturnValue(scrolling);
    expect(resolve(null, 2000)).toBe(1100);
  });

  it.each([
    null,
    {},
    { scope: 'real', instrumentId: 'TEST:STARTUP_ETF' },
    { scope: 'fixture', instrumentId: 'XSHG:600519' },
    { scope: 'real', instrumentId: 'XSHG:600519\n' },
    { ...STOCK, account: UUID },
  ])('refuses malformed identity %j even with a valid entry top', (identity) => {
    surface();
    expect(
      resolveMarketStartupReadingPosition(identity as MarketReadingIdentity, null, 0),
    ).toBeNull();
  });

  it.each([
    null,
    {},
    { sectionId: 'unknown', offset: 0 },
    { sectionId: 'stock-financials', offset: -1 },
    { sectionId: 'stock-financials', offset: 10_000_001 },
    { sectionId: 'stock-financials', offset: NaN },
    { sectionId: 'stock-financials', offset: Infinity },
    { sectionId: 'stock-financials', offset: '0' },
    { sectionId: 'stock-financials', offset: true },
    { ...POSITION, fallback: true },
  ])('does not fall back from malformed stored position %j', (value) => {
    const { root } = surface();
    section(root);
    expect(resolve(value)).toBeNull();
  });

  it('requires one current visible matching root and never borrows directory or foreign targets', () => {
    const directory = section(document.body);
    const foreign = surface({ scope: 'real', instrumentId: 'XSHG:601318' });
    section(foreign.root);
    expect(resolve()).toBeNull();
    expect(resolve(null, 0)).toBeNull();
    const { root } = surface();
    expect(resolve()).toBeNull();
    root.append(foreign.root);
    expect(resolve()).toBeNull();
    section(root);
    expect(resolve()).toBe(1350.5);
    const duplicate = surface();
    section(duplicate.root);
    expect(resolve()).toBeNull();
    duplicate.market.hidden = true;
    expect(resolve()).toBe(1350.5);
    directory.remove();
  });

  it('rejects duplicate visible targets, not an additional hidden target', () => {
    const { root } = surface();
    section(root);
    const duplicate = section(root, POSITION.sectionId, 1000);
    expect(resolve()).toBeNull();
    duplicate.hidden = true;
    expect(resolve()).toBe(1350.5);
  });

  it.each(['hidden', 'display', 'visibility', 'zero-height', 'zero-width', 'removed'] as const)(
    'rejects a %s target without jumping to the root',
    (kind) => {
      const { root } = surface();
      const element = section(root);
      if (kind === 'hidden') element.hidden = true;
      if (kind === 'display') element.style.display = 'none';
      if (kind === 'visibility') element.style.visibility = 'hidden';
      if (kind === 'zero-height') rect(element, 900, 0);
      if (kind === 'zero-width') rect(element, 900, 400, 0);
      if (kind === 'removed') element.remove();
      expect(resolve()).toBeNull();
    },
  );

  it('waits while the market is Activity-hidden or removed, including absolute entry restoration', () => {
    const { root, market } = surface();
    section(root);
    market.style.display = 'none';
    expect(resolve()).toBeNull();
    expect(resolve(null, 0)).toBeNull();
    market.style.display = '';
    expect(resolve()).toBe(1350.5);
    market.remove();
    expect(resolve()).toBeNull();
  });

  it('waits for own visible lazy layout before either entry or locator restoration', () => {
    const { root } = surface();
    section(root);
    const placeholder = pending(root);
    expect(resolve()).toBeNull();
    expect(resolve(null, 0)).toBeNull();
    placeholder.remove();
    expect(resolve()).toBe(1350.5);
    expect(resolve(null, 0)).toBe(0);
  });

  it.each(['hidden', 'display', 'visibility', 'zero-height'] as const)(
    'does not wait for a %s placeholder',
    (kind) => {
      const { root } = surface();
      section(root);
      const placeholder = pending(root);
      if (kind === 'hidden') placeholder.hidden = true;
      if (kind === 'display') placeholder.style.display = 'none';
      if (kind === 'visibility') placeholder.style.visibility = 'hidden';
      if (kind === 'zero-height') rect(placeholder, 100, 0);
      expect(resolve()).toBe(1350.5);
    },
  );

  it('ignores a foreign, nested foreign or outside placeholder without borrowing its section', () => {
    const { root } = surface();
    section(root);
    const foreign = surface(ETF, 'published-market');
    const placeholder = pending(foreign.root);
    expect(resolve()).toBe(1350.5);
    root.append(foreign.root);
    expect(resolve()).toBe(1350.5);
    document.body.append(placeholder);
    expect(resolve()).toBe(1350.5);
  });

  it.each([NaN, Infinity, -Infinity])('rejects nonfinite geometry %s', (value) => {
    const { root } = surface();
    const element = section(root);
    rect(element, value);
    expect(resolve()).toBeNull();
    rect(element, 900);
    rect(root, value, 3000);
    expect(resolve(null, 0)).toBeNull();
    rect(root, -200, 3000);
    rect(header, 0, value);
    expect(resolve(null, 0)).toBeNull();
    rect(header, 0, 72);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(value);
    expect(resolve(null, 0)).toBeNull();
  });

  it.each([NaN, Infinity, -1, 0])('rejects invalid viewport height %s', (value) => {
    surface();
    vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(value);
    expect(resolve(null, 0)).toBeNull();
  });

  it.each([NaN, Infinity, -1])('rejects invalid scrollable height %s', (value) => {
    surface();
    vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(value);
    expect(resolve(null, 0)).toBeNull();
  });

  it('does not focus, scroll, fetch, write storage/history or subscribe while parsing/resolving', () => {
    const { root } = surface();
    section(root);
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    const replace = vi.spyOn(history, 'replaceState');
    const push = vi.spyOn(history, 'pushState');
    const get = vi.spyOn(Storage.prototype, 'getItem');
    const set = vi.spyOn(Storage.prototype, 'setItem');
    const network = vi.spyOn(globalThis, 'fetch');
    const listen = vi.spyOn(window, 'addEventListener');
    const timeout = vi.spyOn(window, 'setTimeout');
    const before = window.location.href;
    expect(parseMarketUnfragmentedIdentity(href())).toEqual(STOCK);
    expect(resolve()).toBe(1350.5);
    expect(resolve(null, 0)).toBe(0);
    for (const spy of [scroll, focus, replace, push, get, set, network, listen, timeout])
      expect(spy).not.toHaveBeenCalled();
    expect(window.location.href).toBe(before);
    expect(window.history.state).toEqual({ entry: 'unchanged' });
  });
});
