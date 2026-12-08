import { parseMarketExperimentLocation } from './experiment-selection';
import { parseMarketStrategyLocation } from './market-strategy-selection';

// Browser-local locators only. These values never carry facts or capabilities.
export const MARKET_READING_POSITION_KEY = 'laicai.market-reading-positions.v1';
export type MarketReadingIdentity = {
  scope: 'real' | 'fixture';
  instrumentId: string;
};
export type MarketReadingPosition = { sectionId: string; offset: number };
export type MarketFragmentTarget = { identity: MarketReadingIdentity; sectionId: string };
const sections = new Set([
  'detail-start',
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
  'real-collection',
]);
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function validIdentity(identity: MarketReadingIdentity) {
  return (
    (identity.scope === 'real' || identity.scope === 'fixture') &&
    typeof identity.instrumentId === 'string' &&
    identity.instrumentId.length <= 80 &&
    /^[A-Z0-9]+:[A-Z0-9._-]+$/.test(identity.instrumentId) &&
    (identity.scope === 'fixture') === identity.instrumentId.startsWith('TEST:')
  );
}
function position(value: unknown): MarketReadingPosition | null {
  if (
    !object(value) ||
    Object.keys(value).length !== 2 ||
    typeof value.sectionId !== 'string' ||
    !sections.has(value.sectionId) ||
    typeof value.offset !== 'number' ||
    !Number.isFinite(value.offset) ||
    value.offset < 0 ||
    value.offset > 10_000_000
  )
    return null;
  return { sectionId: value.sectionId, offset: value.offset };
}
const key = (identity: MarketReadingIdentity) => `${identity.scope}:${identity.instrumentId}`;
function savedItems() {
  const items: Record<string, MarketReadingPosition> = {};
  try {
    const saved: unknown = JSON.parse(
      sessionStorage.getItem(MARKET_READING_POSITION_KEY) ?? 'null',
    );
    if (!object(saved) || saved.version !== 1 || !object(saved.items)) return items;
    for (const [name, raw] of Object.entries(saved.items).slice(-100)) {
      const split = name.indexOf(':');
      const identity = {
        scope: name.slice(0, split),
        instrumentId: name.slice(split + 1),
      } as MarketReadingIdentity;
      const accepted = position(raw);
      if (validIdentity(identity) && accepted) items[name] = accepted;
    }
  } catch {
    // Session storage may be disabled. App also retains current-session locators.
  }
  return items;
}
export function readMarketReadingPosition(identity: MarketReadingIdentity) {
  return validIdentity(identity) ? (savedItems()[key(identity)] ?? null) : null;
}
export function saveMarketReadingPosition(
  identity: MarketReadingIdentity,
  value: MarketReadingPosition,
) {
  const accepted = position(value);
  if (!validIdentity(identity) || !accepted) return;
  const entries = Object.entries(savedItems()).filter(([name]) => name !== key(identity));
  const items = { ...Object.fromEntries(entries.slice(-99)), [key(identity)]: accepted };
  try {
    sessionStorage.setItem(MARKET_READING_POSITION_KEY, JSON.stringify({ version: 1, items }));
  } catch {
    // A locator must never prevent normal navigation.
  }
}
function roots() {
  return document.querySelectorAll<HTMLElement>(
    '.real-market .stock-market[data-market-reading-instrument], ' +
      '.real-market .published-market[data-market-reading-instrument], ' +
      '.real-market .unpublished-market[data-market-reading-instrument]',
  );
}
function identityOf(root: HTMLElement): MarketReadingIdentity | null {
  const identity = {
    scope: root.dataset.marketReadingScope,
    instrumentId: root.dataset.marketReadingInstrument,
  } as MarketReadingIdentity;
  return validIdentity(identity) ? identity : null;
}
function visible(element: HTMLElement) {
  const rect = element.getBoundingClientRect();
  return (
    element.isConnected &&
    !element.closest('[hidden]') &&
    rect.height > 0 &&
    getComputedStyle(element).display !== 'none' &&
    getComputedStyle(element).visibility !== 'hidden'
  );
}
function readingLine() {
  return Math.max(0, document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0);
}
export function captureMarketReadingPosition(): {
  identity: MarketReadingIdentity;
  position: MarketReadingPosition;
} | null {
  const line = readingLine();
  for (const root of roots()) {
    const identity = identityOf(root);
    const rect = root.getBoundingClientRect();
    if (!identity || !visible(root) || rect.top > line || rect.bottom <= line) continue;
    let sectionId = 'detail-start';
    let top = rect.top;
    let selectedBottom = rect.bottom;
    for (const candidate of root.querySelectorAll<HTMLElement>('[id]')) {
      if (!sections.has(candidate.id) || !visible(candidate)) continue;
      const candidateRect = candidate.getBoundingClientRect();
      const candidateTop = candidateRect.top;
      // Side-by-side sections can share a top. Prefer the one still crossing
      // the reading line only after the previously selected column has ended.
      const activeColumn =
        sectionId !== 'detail-start' &&
        candidateTop === top &&
        selectedBottom <= line &&
        candidateRect.bottom > line;
      if (candidateTop <= line && (candidateTop > top || activeColumn)) {
        sectionId = candidate.id;
        top = candidateTop;
        selectedBottom = candidateRect.bottom;
      }
    }
    const accepted = position({ sectionId, offset: line - top });
    if (accepted) return { identity, position: accepted };
  }
  return null;
}
export function resolveMarketReadingPosition(
  identity: MarketReadingIdentity,
  value: MarketReadingPosition,
  fallback = false,
): number | null {
  if (!validIdentity(identity) || !position(value)) return null;
  for (const root of roots()) {
    const actual = identityOf(root);
    if (!actual || key(actual) !== key(identity) || !visible(root)) continue;
    const target =
      value.sectionId === 'detail-start'
        ? root
        : [...root.querySelectorAll<HTMLElement>('[id]')].find(
            (element) => element.id === value.sectionId && visible(element),
          );
    if (!target && !fallback) return null;
    return Math.max(
      0,
      (target ?? root).getBoundingClientRect().top +
        window.scrollY +
        (target ? value.offset : 0) -
        readingLine(),
    );
  }
  return null;
}

function selectedMarketIdentity(href: string) {
  if (typeof href !== 'string') return null;
  try {
    const url = new URL(href, window.location.href);
    if (
      (url.protocol !== 'http:' && url.protocol !== 'https:') ||
      url.origin !== window.location.origin ||
      url.username !== '' ||
      url.password !== '' ||
      url.searchParams.getAll('page').length > 1 ||
      (url.searchParams.has('page') && url.searchParams.get('page') !== 'market')
    )
      return null;
    for (const [name, value] of url.searchParams)
      if (
        (name.startsWith('market_experiment_') || name.startsWith('market_observation_')) &&
        [...value].some(
          (character) => character.charCodeAt(0) <= 32 || character.charCodeAt(0) === 127,
        )
      )
        return null;
    const experiment = parseMarketExperimentLocation(url.search);
    const strategy = parseMarketStrategyLocation(url.search);
    if (experiment.kind === 'invalid' || strategy.kind === 'invalid') return null;
    const experimentIdentity =
      experiment.kind === 'instrument'
        ? { scope: experiment.scope, instrumentId: experiment.instrumentId }
        : experiment.kind === 'selection'
          ? { scope: experiment.selection.scope, instrumentId: experiment.selection.instrumentId }
          : null;
    const strategyIdentity =
      strategy.kind === 'selection'
        ? { scope: strategy.scope, instrumentId: strategy.instrumentId }
        : null;
    if (experimentIdentity && strategyIdentity && key(experimentIdentity) !== key(strategyIdentity))
      return null;
    const identity = experimentIdentity ?? strategyIdentity;
    return identity && validIdentity(identity) && !/\s/.test(identity.instrumentId)
      ? { identity, url }
      : null;
  } catch {
    return null;
  }
}

export function parseMarketFragmentTarget(href: string): MarketFragmentTarget | null {
  const selected = selectedMarketIdentity(href);
  if (!selected) return null;
  try {
    const sectionId = decodeURIComponent(selected.url.hash.slice(1));
    return sectionId !== 'detail-start' && sections.has(sectionId)
      ? { identity: selected.identity, sectionId }
      : null;
  } catch {
    return null;
  }
}

export function parseMarketUnfragmentedIdentity(href: string): MarketReadingIdentity | null {
  if (typeof href !== 'string' || href.trim() === '' || href.includes('#')) return null;
  const selected = selectedMarketIdentity(href);
  return selected && !selected.url.href.includes('#') ? selected.identity : null;
}

export function resolveMarketFragmentPosition(target: MarketFragmentTarget): number | null {
  if (
    !object(target) ||
    Object.keys(target).length !== 2 ||
    !object(target.identity) ||
    Object.keys(target.identity).length !== 2 ||
    !validIdentity(target.identity) ||
    /\s/.test(target.identity.instrumentId) ||
    typeof target.sectionId !== 'string' ||
    target.sectionId === 'detail-start' ||
    !sections.has(target.sectionId)
  )
    return null;
  const candidates = [...roots()].filter((root) => {
    const actual = identityOf(root);
    const rect = root.getBoundingClientRect();
    return (
      actual &&
      key(actual) === key(target.identity) &&
      visible(root) &&
      rect.width > 0 &&
      Number.isFinite(rect.width) &&
      Number.isFinite(rect.height)
    );
  });
  if (candidates.length !== 1) return null;
  if (
    [...candidates[0].querySelectorAll<HTMLElement>('[data-market-layout-pending]')].some(
      (element) =>
        element.closest('[data-market-reading-instrument]') === candidates[0] && visible(element),
    )
  )
    return null;
  const matches = [...candidates[0].querySelectorAll<HTMLElement>('[id]')].filter(
    (element) =>
      element.id === target.sectionId &&
      element.closest('[data-market-reading-instrument]') === candidates[0] &&
      visible(element),
  );
  if (matches.length !== 1) return null;
  const element = matches[0];
  const rect = element.getBoundingClientRect();
  const headerBottom = document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0;
  const line = Math.max(0, headerBottom);
  if (
    rect.width <= 0 ||
    !Number.isFinite(rect.top) ||
    !Number.isFinite(rect.height) ||
    !Number.isFinite(rect.width) ||
    !Number.isFinite(window.scrollY) ||
    !Number.isFinite(headerBottom) ||
    !Number.isFinite(line)
  )
    return null;
  const rawMargin = Number.parseFloat(getComputedStyle(element).scrollMarginTop);
  const margin = Number.isFinite(rawMargin) && rawMargin >= 0 ? rawMargin : 0;
  return Math.max(0, rect.top + window.scrollY - Math.max(line, margin));
}

export function resolveMarketStartupReadingPosition(
  identity: MarketReadingIdentity,
  value: MarketReadingPosition | null,
  entryTop?: number,
): number | null {
  if (
    !object(identity) ||
    Object.keys(identity).length !== 2 ||
    !validIdentity(identity) ||
    (entryTop !== undefined &&
      (typeof entryTop !== 'number' ||
        !Number.isFinite(entryTop) ||
        entryTop < 0 ||
        entryTop > 10_000_000)) ||
    (entryTop === undefined && !position(value))
  )
    return null;
  const candidates = [...roots()].filter((root) => {
    const actual = identityOf(root);
    const rect = root.getBoundingClientRect();
    return (
      actual &&
      key(actual) === key(identity) &&
      visible(root) &&
      rect.width > 0 &&
      [rect.top, rect.bottom, rect.width, rect.height].every(Number.isFinite)
    );
  });
  if (candidates.length !== 1) return null;
  const root = candidates[0];
  if (
    [...root.querySelectorAll<HTMLElement>('[data-market-layout-pending]')].some(
      (element) => element.closest('[data-market-reading-instrument]') === root && visible(element),
    )
  )
    return null;
  const headerBottom = document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0;
  const scrolling = document.scrollingElement ?? document.documentElement;
  const height = scrolling.scrollHeight;
  const viewport = document.documentElement.clientHeight;
  if (
    !Number.isFinite(headerBottom) ||
    !Number.isFinite(window.scrollY) ||
    !Number.isFinite(height) ||
    !Number.isFinite(viewport) ||
    height < 0 ||
    viewport <= 0
  )
    return null;
  let top = entryTop;
  if (top === undefined) {
    const accepted = position(value)!;
    const matches =
      accepted.sectionId === 'detail-start'
        ? [root]
        : [...root.querySelectorAll<HTMLElement>('[id]')].filter(
            (element) =>
              element.id === accepted.sectionId &&
              element.closest('[data-market-reading-instrument]') === root &&
              visible(element),
          );
    if (matches.length !== 1) return null;
    const rect = matches[0].getBoundingClientRect();
    if (rect.width <= 0 || ![rect.top, rect.bottom, rect.width, rect.height].every(Number.isFinite))
      return null;
    // Saved reading offsets retain the original header-line semantics, not fragment margins.
    top = rect.top + window.scrollY + accepted.offset - Math.max(0, headerBottom);
  }
  // Preserve the requested position until the query-shrink check has seen it.
  // A document-bottom clamp can otherwise disguise an old row9 as a valid row5.
  const constrained = Number.isFinite(top)
    ? constrainMarketQueryReadingPosition(identity, value, Math.max(0, top))
    : null;
  return constrained !== null
    ? Math.min(Math.max(0, constrained), Math.max(0, height - viewport))
    : null;
}

export function constrainMarketQueryReadingPosition(
  identity: MarketReadingIdentity,
  value: MarketReadingPosition | null,
  top: number,
): number | null {
  if (
    !object(identity) ||
    Object.keys(identity).length !== 2 ||
    !validIdentity(identity) ||
    /\s/.test(identity.instrumentId) ||
    typeof top !== 'number' ||
    !Number.isFinite(top) ||
    top < 0
  )
    return null;
  const accepted = position(value);
  if (
    !accepted ||
    ![
      'stock-distributions',
      'real-collection',
      'market-experiment',
      'real-observations',
      'real-distributions',
    ].includes(accepted.sectionId)
  )
    return top;
  const collection = accepted.sectionId === 'real-collection';
  const experiment = accepted.sectionId === 'market-experiment';
  const strategy = accepted.sectionId === 'real-observations';
  const distribution = accepted.sectionId === 'real-distributions';
  const queryVisible = (element: HTMLElement) => {
    if (!visible(element)) return false;
    if (strategy || distribution)
      for (
        let ancestor: HTMLElement | null = element;
        ancestor;
        ancestor = ancestor.parentElement
      ) {
        const style = getComputedStyle(ancestor);
        if (
          style.display === 'none' ||
          style.visibility === 'hidden' ||
          style.visibility === 'collapse'
        )
          return false;
      }
    return true;
  };
  const sectionSelector = `#${accepted.sectionId}`;
  const candidates = [...roots()].filter((root) => {
    const actual = identityOf(root);
    return (
      actual &&
      key(actual) === key(identity) &&
      queryVisible(root) &&
      root.getBoundingClientRect().width > 0
    );
  });
  if (candidates.length !== 1) return top;
  const root = candidates[0];
  if (
    (strategy || distribution) &&
    (!root.matches('.real-market .published-market, .real-market .unpublished-market') ||
      root.parentElement?.closest('[data-market-reading-instrument]'))
  )
    return top;
  const rootRect = root.getBoundingClientRect();
  if (![rootRect.top, rootRect.bottom, rootRect.width, rootRect.height].every(Number.isFinite))
    return top;
  const matches = [...root.querySelectorAll<HTMLElement>('[id]')].filter(
    (element) =>
      element.id === accepted.sectionId &&
      element.closest('[data-market-reading-instrument]') === root &&
      queryVisible(element),
  );
  if (matches.length !== 1) return top;
  const section = matches[0];
  const rect = section.getBoundingClientRect();
  if (rect.width <= 0 || ![rect.top, rect.bottom, rect.width, rect.height].every(Number.isFinite))
    return top;
  if (
    strategy &&
    (section.tagName !== 'SECTION' ||
      (section.dataset.marketStrategyHistory !== 'fixed' &&
        (section.dataset.marketStrategyHistory !== 'registered' ||
          !section.classList.contains('msc-history'))))
  )
    return top;
  if (
    distribution &&
    (section.tagName !== 'SECTION' ||
      !section.classList.contains('fund-distributions') ||
      section.dataset.marketDistributionHistory !== 'fund')
  )
    return top;
  if (
    [...section.querySelectorAll<HTMLElement>('[data-market-layout-pending]')].some(
      (element) =>
        element.closest('[data-market-reading-instrument]') === root &&
        element.closest(sectionSelector) === section &&
        queryVisible(element),
    )
  )
    return null;
  const summaries = [
    ...section.querySelectorAll<HTMLElement>(
      experiment
        ? '[data-market-experiment-reading-start]'
        : strategy
          ? '[data-market-strategy-reading-start]'
          : distribution
            ? '[data-market-distribution-reading-start]'
            : collection
              ? 'button[data-market-collection-reading-start]'
              : 'summary[data-market-query-reading-start]',
    ),
  ].filter(
    (element) =>
      element.closest('[data-market-reading-instrument]') === root &&
      element.closest(sectionSelector) === section &&
      queryVisible(element),
  );
  if (summaries.length !== 1) return top;
  const summary = summaries[0];
  if (
    (experiment
      ? summary.tagName !== 'H2' || section.dataset.marketExperimentReadingActive !== 'true'
      : strategy || distribution
        ? summary.tagName !== 'H2'
        : collection
          ? !(summary instanceof HTMLButtonElement) ||
            summary.getAttribute('aria-expanded') !== 'true'
          : !(summary.parentElement instanceof HTMLDetailsElement) ||
            !summary.parentElement.open) ||
    summary.closest('details:not([open])')
  )
    return top;
  const summaryRect = summary.getBoundingClientRect();
  const headerBottom = document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0;
  const line = readingLine();
  if (
    summaryRect.width <= 0 ||
    ![
      summaryRect.top,
      summaryRect.bottom,
      summaryRect.width,
      summaryRect.height,
      headerBottom,
      line,
      window.scrollY,
    ].every(Number.isFinite)
  )
    return top;
  const bottom = rect.bottom + window.scrollY;
  const readingTop = top + line;
  if (
    !Number.isFinite(bottom) ||
    !Number.isFinite(readingTop) ||
    accepted.offset < rect.height ||
    readingTop < bottom
  )
    return top;
  const rawMargin = Number.parseFloat(getComputedStyle(summary).scrollMarginTop);
  const margin = Number.isFinite(rawMargin) && rawMargin >= 0 ? rawMargin : 0;
  const constrained = summaryRect.top + window.scrollY - Math.max(line, margin);
  return Number.isFinite(constrained) ? Math.max(0, constrained) : top;
}
