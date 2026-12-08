import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  parseMarketFragmentTarget,
  resolveMarketFragmentPosition,
  resolveMarketReadingPosition,
  type MarketFragmentTarget,
  type MarketReadingIdentity,
} from './market-reading-position';

const STOCK: MarketReadingIdentity = { scope: 'real', instrumentId: 'XSHG:600519' };
const ETF: MarketReadingIdentity = { scope: 'fixture', instrumentId: 'TEST:FRAGMENT_ETF' };
const UUID = '11111111-1111-4111-8111-111111111111';
const ACCOUNT = '22222222-2222-4222-8222-222222222222';
const target: MarketFragmentTarget = { identity: STOCK, sectionId: 'stock-sources' };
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
const href = (search = query(), fragment = 'stock-sources') =>
  `${window.location.origin}/?${search}#${fragment}`;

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
  return { market, root };
}
function section(root: HTMLElement, id = 'stock-sources', top = 900) {
  const element = document.createElement('section');
  element.id = id;
  root.append(element);
  rect(element, top);
  return element;
}
beforeEach(() => {
  window.history.replaceState({ entry: 'unchanged' }, '', '/?page=market#original');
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
    if (this.hidden || this.style.display === 'none') value = { top: 0, height: 0, width: 0 };
    for (let ancestor = this.parentElement; ancestor; ancestor = ancestor.parentElement) {
      if (ancestor.hidden || ancestor.style.display === 'none')
        value = { top: 0, height: 0, width: 0 };
    }
    return {
      x: 0,
      y: value.top,
      top: value.top,
      bottom: value.top + value.height,
      left: 0,
      right: value.width,
      height: value.height,
      width: value.width,
      toJSON: () => ({}),
    };
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

describe('explicit market fragment identity parsing', () => {
  it('accepts the explicit experiment instrument with default or unique market page', () => {
    expect(parseMarketFragmentTarget(href())).toEqual(target);
    expect(parseMarketFragmentTarget(href(`page=market&${query()}`))).toEqual(target);
  });

  it('preserves an exact experiment selection with its report and range', () => {
    const params = new URLSearchParams(query(ETF));
    params.set('market_experiment_account', ACCOUNT);
    params.set('market_experiment_release', UUID);
    params.set('market_experiment_archived', 'true');
    params.set('market_experiment_report', 'a'.repeat(64));
    params.set('market_experiment_start', '2026-10-01T07:00:00Z');
    params.set('market_experiment_end', '2026-10-20T07:00:00Z');
    expect(parseMarketFragmentTarget(href(params.toString(), 'real-observations'))).toEqual({
      identity: ETF,
      sectionId: 'real-observations',
    });
  });

  it.each([false, true])(
    'accepts only the strategy namespace when experiment is absent (%s)',
    (release) => {
      expect(parseMarketFragmentTarget(href(observation(ETF, release), 'real-profile'))).toEqual({
        identity: ETF,
        sectionId: 'real-profile',
      });
    },
  );

  it('accepts matching canonical paired namespaces without changing the selected identity', () => {
    expect(parseMarketFragmentTarget(href(`${query()}&${observation()}`))).toEqual(target);
  });

  it.each([
    'stock-daily',
    'stock-company',
    'stock-financials',
    'stock-distributions',
    'stock-sources',
    'real-bars',
    'market-experiment',
    'real-profile',
    'real-distributions',
    'real-observations',
    'real-sources',
  ])('recognizes only an existing top-level market section %s', (sectionId) => {
    expect(parseMarketFragmentTarget(href(query(), sectionId))).toEqual({
      identity: STOCK,
      sectionId,
    });
  });

  it('decodes an explicit section ID exactly once', () => {
    expect(parseMarketFragmentTarget(href(query(), '%73tock%2Dsources'))).toEqual(target);
    expect(parseMarketFragmentTarget(href(query(), '%2573tock-sources'))).toBeNull();
  });

  it.each([
    '',
    'detail-start',
    'unknown',
    'preview-settings',
    'stock-company-notes',
    '%',
    '%2',
    '%XX',
    '%E0%A4',
    'stock-sources:~:text=source',
    'stock-sources%3A~%3Atext%3Dsource',
    'stock-sources%00',
    'stock-sources%0A',
  ])('rejects unsupported or malformed fragment %j', (fragment) => {
    expect(parseMarketFragmentTarget(href(query(), fragment))).toBeNull();
  });

  it.each([
    `page=strategies&${query()}`,
    `page=simulation&${query()}`,
    `page=&${query()}`,
    `page=market&page=market&${query()}`,
    `page=market&page=strategies&${query()}`,
    '',
    'instrument=XSHG%3A600519',
    'market_experiment_scope=real',
    'market_experiment_instrument=XSHG%3A600519',
    `${query()}&market_experiment_scope=real`,
    `${query()}&market_experiment_unknown=1`,
    `${query()}&market_experiment_account=bad`,
    `${query()}&market_observation_scope=real`,
    `${query()}&${observation()}&market_observation_kind=fixed`,
    `${observation()}&market_experiment_scope=real`,
    `${observation()}&market_experiment_unknown=1`,
    `${query()}&${observation({ scope: 'real', instrumentId: 'XSHG:510300' })}`,
    `${query()}&${observation(ETF)}`,
  ])('never falls back from malformed or mismatched selected context %j', (search) => {
    expect(parseMarketFragmentTarget(href(search))).toBeNull();
  });

  it.each([
    { scope: 'real', instrumentId: 'TEST:FRAGMENT_ETF' },
    { scope: 'fixture', instrumentId: 'XSHG:510300' },
    { scope: 'fixture', instrumentId: 'TEST:../OTHER' },
    { scope: 'real', instrumentId: 'XSHG:600519\n' },
    { scope: 'real', instrumentId: 'xshg:600519' },
  ] as MarketReadingIdentity[])(
    'rejects scope/id mismatch or malformed identity %j',
    (identity) => {
      expect(parseMarketFragmentTarget(href(query(identity)))).toBeNull();
      expect(parseMarketFragmentTarget(href(observation(identity)))).toBeNull();
    },
  );

  it('rejects non-HTTP, foreign origin/port and URL credentials', () => {
    const original = new URL(href());
    const foreign = new URL(original);
    foreign.hostname = original.hostname === 'localhost' ? '127.0.0.1' : 'localhost';
    const port = new URL(original);
    port.port = original.port === '8999' ? '8998' : '8999';
    const credentials = new URL(original);
    credentials.username = 'not-accepted';
    for (const value of [
      foreign.href,
      port.href,
      credentials.href,
      'file:///test#stock-sources',
      'javascript:alert(1)',
    ])
      expect(parseMarketFragmentTarget(value)).toBeNull();
  });

  it.each(['market_observation_release', 'market_experiment_account', 'market_experiment_report'])(
    'rejects decoded control characters in %s without relaxing the existing namespace parser',
    (field) => {
      const params = new URLSearchParams(
        field.startsWith('market_observation_') ? observation(STOCK, true) : query(),
      );
      if (field.startsWith('market_experiment_')) {
        params.set('market_experiment_account', ACCOUNT);
        params.set('market_experiment_release', UUID);
        params.set('market_experiment_archived', 'false');
      }
      params.set(field, `${field.endsWith('report') ? 'a'.repeat(64) : UUID}\n`);
      expect(parseMarketFragmentTarget(href(params.toString()))).toBeNull();
    },
  );

  it('does not coerce nonstring href values', () => {
    const value = {
      toString: () => {
        throw new Error('must not coerce');
      },
    };
    expect(parseMarketFragmentTarget(value as unknown as string)).toBeNull();
  });
});

describe('passive explicit fragment DOM positioning', () => {
  it('calculates the absolute position below the larger header or computed margin', () => {
    const { root } = surface();
    const element = section(root);
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
    element.style.scrollMarginTop = '158px';
    expect(resolveMarketFragmentPosition(target)).toBe(1242);
    rect(header, 0, 190);
    expect(resolveMarketFragmentPosition(target)).toBe(1210);
    rect(header, 0, 80);
    element.style.scrollMarginTop = '180px';
    expect(resolveMarketFragmentPosition(target)).toBe(1220);
  });

  it('uses the existing fixture root identity rather than another page or catalog', () => {
    const other = surface();
    section(other.root, 'real-profile', 10);
    const { root } = surface(ETF, 'published-market');
    section(root, 'real-profile', 400);
    const directory = document.createElement('div');
    directory.id = 'real-profile';
    document.body.prepend(directory);
    rect(directory, 20);
    expect(resolveMarketFragmentPosition({ identity: ETF, sectionId: 'real-profile' })).toBe(828);
  });

  it('does not fall back to the article start or a different instrument when the target is absent', () => {
    const { root } = surface();
    section(root, 'stock-company', 10);
    const other = surface({ scope: 'real', instrumentId: 'XSHG:601318' });
    section(other.root);
    expect(resolveMarketFragmentPosition(target)).toBeNull();
  });

  it('waits for a visible lazy-layout marker even after its target is present', () => {
    const { root } = surface();
    const element = section(root);
    const pending = document.createElement('div');
    pending.dataset.marketLayoutPending = 'true';
    root.prepend(pending);
    rect(pending, 100, 80);
    expect(resolveMarketFragmentPosition(target)).toBeNull();
    expect(resolveMarketReadingPosition(STOCK, { sectionId: 'stock-sources', offset: 0 })).toBe(
      1328,
    );
    pending.remove();
    rect(element, 1137.25);
    expect(resolveMarketFragmentPosition(target)).toBe(1565.25);
  });

  it.each(['hidden', 'display', 'zero-height'] as const)(
    'does not wait for a %s layout marker',
    (kind) => {
      const { root } = surface();
      section(root);
      const pending = document.createElement('div');
      pending.dataset.marketLayoutPending = 'true';
      root.prepend(pending);
      rect(pending, 100, 80);
      if (kind === 'hidden') pending.hidden = true;
      if (kind === 'display') pending.style.display = 'none';
      if (kind === 'zero-height') rect(pending, 100, 0);
      expect(resolveMarketFragmentPosition(target)).toBe(1328);
    },
  );

  it('ignores layout markers in a foreign root, nested foreign root or outside the article', () => {
    const { root } = surface();
    section(root);
    const foreign = surface({ scope: 'real', instrumentId: 'XSHG:601318' });
    const pending = document.createElement('div');
    pending.dataset.marketLayoutPending = 'true';
    foreign.root.append(pending);
    rect(pending, 100, 80);
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
    root.append(foreign.root);
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
    document.body.append(pending);
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
  });

  it('allows the final error layout once the lazy placeholder is replaced', () => {
    const { root } = surface();
    section(root);
    const error = document.createElement('div');
    error.setAttribute('role', 'alert');
    error.textContent = '组件未能加载，其他内容仍可查看';
    root.prepend(error);
    rect(error, 100, 90);
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
  });

  it('does not borrow a nested foreign article section or a zero-width matching root', () => {
    const { root } = surface();
    const nested = document.createElement('div');
    nested.dataset.marketReadingScope = ETF.scope;
    nested.dataset.marketReadingInstrument = ETF.instrumentId;
    root.append(nested);
    section(nested);
    expect(resolveMarketFragmentPosition(target)).toBeNull();
    nested.remove();
    section(root);
    rect(root, -200, 3000, 0);
    expect(resolveMarketFragmentPosition(target)).toBeNull();
  });

  it.each(['hidden', 'display', 'visibility', 'zero-height', 'zero-width'] as const)(
    'refuses a %s target',
    (kind) => {
      const { root } = surface();
      const element = section(root);
      if (kind === 'hidden') element.hidden = true;
      if (kind === 'display') element.style.display = 'none';
      if (kind === 'visibility') element.style.visibility = 'hidden';
      if (kind === 'zero-height') rect(element, 900, 0);
      if (kind === 'zero-width') rect(element, 900, 400, 0);
      expect(resolveMarketFragmentPosition(target)).toBeNull();
    },
  );

  it('does not read an Activity-hidden root or a removed surface', () => {
    const { root, market } = surface();
    section(root);
    market.style.display = 'none';
    expect(resolveMarketFragmentPosition(target)).toBeNull();
    market.style.display = '';
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
    market.remove();
    expect(resolveMarketFragmentPosition(target)).toBeNull();
  });

  it('rejects ambiguous duplicate visible target IDs or duplicate matching article roots', () => {
    const { root } = surface();
    const first = section(root);
    const second = section(root, 'stock-sources', 1000);
    expect(resolveMarketFragmentPosition(target)).toBeNull();
    second.hidden = true;
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
    first.hidden = true;
    expect(resolveMarketFragmentPosition(target)).toBeNull();
    first.hidden = false;
    surface();
    expect(resolveMarketFragmentPosition(target)).toBeNull();
  });

  it.each([
    null,
    { identity: STOCK, sectionId: 'detail-start' },
    { identity: STOCK, sectionId: 'unknown' },
    { identity: { scope: 'real', instrumentId: 'TEST:FRAGMENT_ETF' }, sectionId: 'stock-sources' },
    { identity: { scope: 'real', instrumentId: 'XSHG:600519\n' }, sectionId: 'stock-sources' },
    { identity: STOCK, sectionId: 'stock-sources', fallback: true },
    { identity: { ...STOCK, account: UUID }, sectionId: 'stock-sources' },
  ])('rejects a malformed explicit target %j', (value) => {
    const { root } = surface();
    section(root);
    expect(() => resolveMarketFragmentPosition(value as MarketFragmentTarget)).not.toThrow();
    expect(resolveMarketFragmentPosition(value as MarketFragmentTarget)).toBeNull();
  });

  it('does not use invalid margins and clamps a legitimate above-document target to zero', () => {
    const { root } = surface();
    const element = section(root);
    element.style.scrollMarginTop = '-30px';
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
    element.style.scrollMarginTop = 'auto';
    expect(resolveMarketFragmentPosition(target)).toBe(1328);
    rect(element, -600);
    expect(resolveMarketFragmentPosition(target)).toBe(0);
  });

  it.each([NaN, Infinity, -Infinity])('refuses nonfinite measured geometry %s', (value) => {
    const { root } = surface();
    const element = section(root);
    rect(element, value);
    expect(resolveMarketFragmentPosition(target)).toBeNull();
    rect(element, 900);
    rect(header, 0, value);
    expect(resolveMarketFragmentPosition(target)).toBeNull();
  });

  it('does not focus, scroll, mutate history/storage, fetch or install work while resolving', () => {
    const { root } = surface();
    const element = section(root);
    element.tabIndex = 0;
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
    const parsed = parseMarketFragmentTarget(href());
    expect(resolveMarketFragmentPosition(parsed!)).toBe(1328);
    for (const spy of [scroll, focus, replace, push, get, set, network, listen, timeout])
      expect(spy).not.toHaveBeenCalled();
    expect(window.location.href).toBe(before);
    expect(window.history.state).toEqual({ entry: 'unchanged' });
  });
});
