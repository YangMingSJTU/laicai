import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MARKET_READING_POSITION_KEY,
  captureMarketReadingPosition,
  readMarketReadingPosition,
  resolveMarketReadingPosition,
  saveMarketReadingPosition,
  type MarketReadingIdentity,
  type MarketReadingPosition,
} from './market-reading-position';

const STOCK: MarketReadingIdentity = { scope: 'real', instrumentId: 'XSHG:600519' };
const OTHER_STOCK: MarketReadingIdentity = { scope: 'real', instrumentId: 'XSHG:601318' };
const ETF: MarketReadingIdentity = { scope: 'fixture', instrumentId: 'TEST:READING_ETF' };
const POSITION: MarketReadingPosition = { sectionId: 'stock-company', offset: 22.5 };
const key = (identity: MarketReadingIdentity) => `${identity.scope}:${identity.instrumentId}`;
const saved = () => JSON.parse(sessionStorage.getItem(MARKET_READING_POSITION_KEY)!);
type Rect = { top: number; height: number; width?: number };
let rectangles: WeakMap<HTMLElement, Rect>;
let header: HTMLElement;
let originalHref: string;
let originalState: unknown;

function rect(element: HTMLElement, top: number, height: number, width = 720) {
  rectangles.set(element, { top, height, width });
}
function section(root: HTMLElement, id: string, top: number, height = 500) {
  const element = document.createElement('section');
  element.id = id;
  root.append(element);
  rect(element, top, height);
  return element;
}
function surface(identity = STOCK, className = 'stock-market') {
  const market = document.createElement('div');
  market.className = 'real-market';
  const root = document.createElement('div');
  root.className = className;
  root.setAttribute('data-market-reading-scope', identity.scope);
  root.setAttribute('data-market-reading-instrument', identity.instrumentId);
  market.append(root);
  document.body.append(market);
  rect(root, -550, 3000);
  return { root, market };
}
function positionedStock() {
  const result = surface();
  section(result.root, 'stock-daily', -500, 550);
  const company = section(result.root, 'stock-company', 50, 700);
  section(result.root, 'stock-sources', 1000, 700);
  return { ...result, company };
}

beforeEach(() => {
  originalHref = window.location.href;
  originalState = window.history.state;
  window.history.replaceState({ original: 'unchanged' }, '', '/?page=market#original');
  sessionStorage.clear();
  localStorage.clear();
  rectangles = new WeakMap();
  document.body.replaceChildren();
  header = document.createElement('header');
  header.className = 'site-header';
  document.body.append(header);
  rect(header, 0, 72);
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    let value = rectangles.get(this) ?? { top: 0, height: 0, width: 0 };
    // Real layout has no box under display:none, including an Activity host.
    if (this.style.display === 'none') value = { top: 0, height: 0, width: 0 };
    for (let ancestor = this.parentElement; ancestor; ancestor = ancestor.parentElement) {
      if (ancestor.style.display === 'none') value = { top: 0, height: 0, width: 0 };
    }
    return {
      x: 0,
      y: value.top,
      top: value.top,
      bottom: value.top + value.height,
      left: 0,
      right: value.width ?? 720,
      height: value.height,
      width: value.width ?? 720,
      toJSON: () => ({}),
    };
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState(originalState, '', originalHref);
});

describe('versioned browser-only market reading positions', () => {
  it('uses its own session namespace without touching chart preferences or local storage', () => {
    expect(MARKET_READING_POSITION_KEY).toBe('laicai.market-reading-positions.v1');
    localStorage.setItem('laicai.stock-daily-view.real.v1', 'stock-chart-preferences');
    sessionStorage.setItem('laicai.mode', '"real"');
    saveMarketReadingPosition(STOCK, POSITION);
    expect(saved()).toEqual({ version: 1, items: { [key(STOCK)]: POSITION } });
    expect(readMarketReadingPosition(STOCK)).toEqual(POSITION);
    expect(localStorage.getItem('laicai.stock-daily-view.real.v1')).toBe('stock-chart-preferences');
    expect(localStorage.getItem(MARKET_READING_POSITION_KEY)).toBeNull();
    expect(sessionStorage.getItem('laicai.mode')).toBe('"real"');
  });

  it('separates exact real/TEST identities and preserves another instrument on update', () => {
    const etf = { sectionId: 'real-bars', offset: 18 };
    saveMarketReadingPosition(STOCK, POSITION);
    saveMarketReadingPosition(OTHER_STOCK, { sectionId: 'stock-sources', offset: 100 });
    saveMarketReadingPosition(ETF, etf);
    saveMarketReadingPosition(STOCK, { ...POSITION, offset: 90 });
    expect(readMarketReadingPosition(STOCK)).toEqual({ ...POSITION, offset: 90 });
    expect(readMarketReadingPosition(OTHER_STOCK)).toEqual({
      sectionId: 'stock-sources',
      offset: 100,
    });
    expect(readMarketReadingPosition(ETF)).toEqual(etf);
  });

  it.each([
    ['bad scope', { scope: 'demo', instrumentId: 'XSHG:600519' }],
    ['real TEST', { scope: 'real', instrumentId: 'TEST:READING_ETF' }],
    ['fixture real', { scope: 'fixture', instrumentId: 'XSHG:600519' }],
    ['lowercase', { scope: 'real', instrumentId: 'xshg:600519' }],
    ['traversal', { scope: 'fixture', instrumentId: 'TEST:../../OTHER' }],
    ['too long', { scope: 'fixture', instrumentId: `TEST:${'A'.repeat(80)}` }],
    ['non-string', { scope: 'real', instrumentId: { toString: null, valueOf: null } }],
  ])('rejects invalid identity %s without importing or persisting it', (_label, value) => {
    const identity = value as unknown as MarketReadingIdentity;
    expect(() => saveMarketReadingPosition(identity, POSITION)).not.toThrow();
    expect(readMarketReadingPosition(identity)).toBeNull();
    expect(sessionStorage.getItem(MARKET_READING_POSITION_KEY)).toBeNull();
  });

  it.each([
    ['invalid JSON', '{broken'],
    ['wrong version', JSON.stringify({ version: 2, items: { [key(STOCK)]: POSITION } })],
    ['array envelope', '[]'],
    ['missing items', JSON.stringify({ version: 1 })],
    ['array items', JSON.stringify({ version: 1, items: [] })],
    ['null item', JSON.stringify({ version: 1, items: { [key(STOCK)]: null } })],
  ])('ignores %s without rewriting stored evidence', (_label, raw) => {
    sessionStorage.setItem(MARKET_READING_POSITION_KEY, raw);
    expect(readMarketReadingPosition(STOCK)).toBeNull();
    expect(sessionStorage.getItem(MARKET_READING_POSITION_KEY)).toBe(raw);
  });

  it.each([
    ['unknown section', { sectionId: 'account-private', offset: 1 }],
    ['URL section', { sectionId: 'https://example.invalid/private', offset: 1 }],
    ['object section', { sectionId: { toString: null, valueOf: null }, offset: 1 }],
    ['negative', { sectionId: 'stock-company', offset: -1 }],
    ['over limit', { sectionId: 'stock-company', offset: 10_000_001 }],
    ['string offset', { sectionId: 'stock-company', offset: '22' }],
    ['boolean offset', { sectionId: 'stock-company', offset: true }],
    ['null offset', { sectionId: 'stock-company', offset: null }],
  ])('rejects malformed position %s on both read and save', (_label, value) => {
    const raw = JSON.stringify({ version: 1, items: { [key(STOCK)]: value } });
    sessionStorage.setItem(MARKET_READING_POSITION_KEY, raw);
    expect(readMarketReadingPosition(STOCK)).toBeNull();
    sessionStorage.removeItem(MARKET_READING_POSITION_KEY);
    expect(() =>
      saveMarketReadingPosition(STOCK, value as unknown as MarketReadingPosition),
    ).not.toThrow();
    expect(readMarketReadingPosition(STOCK)).toBeNull();
  });

  it.each([0, 10_000_000, 0.5])('accepts finite offset boundary %s', (offset) => {
    const position = { sectionId: 'detail-start', offset };
    saveMarketReadingPosition(STOCK, position);
    expect(readMarketReadingPosition(STOCK)).toEqual(position);
  });

  it.each([NaN, Infinity, -Infinity])('does not persist nonfinite offset %s', (offset) => {
    saveMarketReadingPosition(STOCK, { sectionId: 'stock-daily', offset });
    expect(readMarketReadingPosition(STOCK)).toBeNull();
  });

  it('rejects position objects carrying facts, URLs, permissions or account references', () => {
    const extra = {
      ...POSITION,
      snapshot: { close: '1330' },
      href: 'https://example.invalid/?account=private',
      accountId: 'private-account',
      researchEnabled: true,
    };
    saveMarketReadingPosition(STOCK, extra);
    expect(sessionStorage.getItem(MARKET_READING_POSITION_KEY)).toBeNull();
    sessionStorage.setItem(
      MARKET_READING_POSITION_KEY,
      JSON.stringify({ version: 1, items: { [key(STOCK)]: extra } }),
    );
    expect(readMarketReadingPosition(STOCK)).toBeNull();
  });

  it('bounds the valid map to 100 entries and keeps the explicitly saved instrument', () => {
    const items = Object.fromEntries(
      Array.from({ length: 120 }, (_, index) => [
        `fixture:TEST:READING_${index}`,
        { sectionId: 'real-bars', offset: index },
      ]),
    );
    sessionStorage.setItem(MARKET_READING_POSITION_KEY, JSON.stringify({ version: 1, items }));
    saveMarketReadingPosition(STOCK, POSITION);
    expect(Object.keys(saved().items).length).toBeLessThanOrEqual(100);
    expect(readMarketReadingPosition(STOCK)).toEqual(POSITION);
  });

  it('cleans malformed neighboring positions rather than coercing them on a save', () => {
    sessionStorage.setItem(
      MARKET_READING_POSITION_KEY,
      JSON.stringify({
        version: 1,
        items: {
          [key(OTHER_STOCK)]: {
            sectionId: { toString: null, valueOf: null },
            offset: 1,
          },
        },
      }),
    );
    expect(() => saveMarketReadingPosition(STOCK, POSITION)).not.toThrow();
    expect(saved()).toEqual({ version: 1, items: { [key(STOCK)]: POSITION } });
  });

  it('remains nonthrowing when browser session storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage unavailable');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Storage unavailable');
    });
    expect(readMarketReadingPosition(STOCK)).toBeNull();
    expect(() => saveMarketReadingPosition(STOCK, POSITION)).not.toThrow();
  });
});

describe('capture only actual market detail reading', () => {
  it('captures the current stock section relative to the fixed header reading line', () => {
    positionedStock();
    expect(captureMarketReadingPosition()).toEqual({
      identity: STOCK,
      position: { sectionId: 'stock-company', offset: 22 },
    });
  });

  it('supports a TEST ETF only inside its actual published market root', () => {
    const { root } = surface(ETF, 'published-market');
    section(root, 'real-bars', -300, 300);
    section(root, 'real-profile', 40, 800);
    expect(captureMarketReadingPosition()).toEqual({
      identity: ETF,
      position: { sectionId: 'real-profile', offset: 32 },
    });
  });

  it('uses detail-start when the reading line has not reached a registered section', () => {
    const { root } = surface();
    rect(root, -20, 2000);
    section(root, 'stock-daily', 400, 800);
    expect(captureMarketReadingPosition()).toEqual({
      identity: STOCK,
      position: { sectionId: 'detail-start', offset: 92 },
    });
  });

  it('captures a section exactly at the reading line with offset zero', () => {
    const { root } = surface();
    section(root, 'stock-company', 72, 700);
    expect(captureMarketReadingPosition()).toEqual({
      identity: STOCK,
      position: { sectionId: 'stock-company', offset: 0 },
    });
  });

  it('does not turn an expanded-directory click position into an instrument reading', () => {
    const { root, market } = surface();
    const directory = document.createElement('section');
    directory.className = 'catalog-directory';
    market.prepend(directory);
    rect(directory, -100, 1200);
    rect(root, 1100, 3000);
    section(root, 'stock-company', 1400, 700);
    expect(captureMarketReadingPosition()).toBeNull();
  });

  it.each(['root hidden', 'ancestor hidden', 'ancestor display none'])('ignores %s', (mode) => {
    const { root, market } = positionedStock();
    if (mode === 'root hidden') root.hidden = true;
    if (mode === 'ancestor hidden') market.hidden = true;
    if (mode === 'ancestor display none') market.style.display = 'none';
    expect(captureMarketReadingPosition()).toBeNull();
  });

  it.each([
    ['zero height', 0, 0],
    ['above the reading line', -900, 800],
    ['below the reading line', 73, 700],
  ])('ignores a root with %s', (_label, top, height) => {
    const { root } = positionedStock();
    rect(root, top, height);
    expect(captureMarketReadingPosition()).toBeNull();
  });

  it('ignores unscoped or invalid identity DOM without accepting inferred fixture permission', () => {
    const { root } = positionedStock();
    root.removeAttribute('data-market-reading-scope');
    expect(captureMarketReadingPosition()).toBeNull();
    root.setAttribute('data-market-reading-scope', 'fixture');
    expect(captureMarketReadingPosition()).toBeNull();
  });

  it('does not capture a similarly named detail outside the real-market container', () => {
    const { root } = positionedStock();
    document.body.append(root);
    expect(captureMarketReadingPosition()).toBeNull();
  });

  it('ignores hidden and zero-height sections and sections outside the detail root', () => {
    const { root, company } = positionedStock();
    company.hidden = true;
    section(root, 'stock-financials', 65, 0);
    const foreign = section(document.body, 'stock-distributions', 70, 500);
    expect(foreign.closest('.stock-market')).toBeNull();
    expect(captureMarketReadingPosition()).toEqual({
      identity: STOCK,
      position: { sectionId: 'stock-daily', offset: 572 },
    });
  });

  it('skips a hidden Activity root and captures the currently displayed different instrument', () => {
    const old = positionedStock();
    old.market.style.display = 'none';
    const { root } = surface(ETF, 'published-market');
    section(root, 'real-bars', -30, 800);
    expect(captureMarketReadingPosition()).toEqual({
      identity: ETF,
      position: { sectionId: 'real-bars', offset: 102 },
    });
  });
});

describe('resolve one relative position without owning scrolling', () => {
  it('recomputes the target using current scroll, section position and header height', () => {
    const { company } = positionedStock();
    const captured = captureMarketReadingPosition()!;
    rect(header, 0, 104);
    rect(company, 200, 700);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(50);
    expect(resolveMarketReadingPosition(captured.identity, captured.position)).toBe(168);
  });

  it('resolves an offscreen selected root without requiring it already cover the reading line', () => {
    const { root } = surface();
    rect(root, 1000, 2500);
    section(root, 'stock-company', 1300, 700);
    expect(resolveMarketReadingPosition(STOCK, { sectionId: 'stock-company', offset: 22 })).toBe(
      1750,
    );
  });

  it('resolves detail-start and clamps a negative document target to zero', () => {
    const { root } = surface();
    rect(root, -500, 2000);
    expect(resolveMarketReadingPosition(STOCK, { sectionId: 'detail-start', offset: 0 })).toBe(0);
    expect(resolveMarketReadingPosition(STOCK, { sectionId: 'detail-start', offset: 100 })).toBe(
      28,
    );
  });

  it('keeps an absent asynchronous section pending until explicit fallback', () => {
    const { root } = surface();
    rect(root, 200, 2000);
    expect(resolveMarketReadingPosition(STOCK, POSITION)).toBeNull();
    expect(resolveMarketReadingPosition(STOCK, POSITION, true)).toBe(628);
    section(root, 'stock-company', 400, 700);
    expect(resolveMarketReadingPosition(STOCK, POSITION)).toBe(850.5);
  });

  it('does not borrow another identity or an external section even in fallback mode', () => {
    const { root } = surface(OTHER_STOCK);
    section(root, 'stock-company', 50, 700);
    section(document.body, 'stock-company', 20, 700);
    expect(resolveMarketReadingPosition(STOCK, POSITION)).toBeNull();
    expect(resolveMarketReadingPosition(STOCK, POSITION, true)).toBeNull();
  });

  it('does not resolve a hidden market or unavailable section as visible content', () => {
    const { root, company, market } = positionedStock();
    company.hidden = true;
    expect(resolveMarketReadingPosition(STOCK, POSITION)).toBeNull();
    rect(root, 200, 3000);
    expect(resolveMarketReadingPosition(STOCK, POSITION, true)).toBe(628);
    market.style.display = 'none';
    expect(resolveMarketReadingPosition(STOCK, POSITION, true)).toBeNull();
  });

  it('rejects invalid positions rather than using fallback to bypass validation', () => {
    positionedStock();
    const invalid = { sectionId: 'private-account', offset: -1 };
    expect(resolveMarketReadingPosition(STOCK, invalid, true)).toBeNull();
  });

  it('never changes URL/history/focus, scrolls, persists or starts a read by itself', () => {
    const { company } = positionedStock();
    company.tabIndex = -1;
    company.focus();
    const scroll = vi.spyOn(window, 'scrollTo');
    const push = vi.spyOn(window.history, 'pushState');
    const replace = vi.spyOn(window.history, 'replaceState');
    const storageWrite = vi.spyOn(Storage.prototype, 'setItem');
    const fetcher = vi.spyOn(window, 'fetch');
    const before = { href: window.location.href, state: window.history.state };
    const captured = captureMarketReadingPosition()!;
    expect(resolveMarketReadingPosition(captured.identity, captured.position)).toBe(500);
    expect(window.location.href).toBe(before.href);
    expect(window.history.state).toEqual(before.state);
    expect(document.activeElement).toBe(company);
    for (const effect of [scroll, push, replace, storageWrite, fetcher])
      expect(effect).not.toHaveBeenCalled();
  });
});
