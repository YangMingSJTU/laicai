export const MARKET_QUERY_READING_FOCUS_EVENT = 'laicai:market-query-reading-focus';
export type MarketQueryReadingFocus = {
  phase: 'start' | 'settled' | 'cancel';
  token: object;
  control: HTMLElement;
};

function currentControl(value: unknown): value is HTMLElement {
  return value instanceof HTMLElement && value.ownerDocument === document;
}

/** App owns the resulting scroll; this event only identifies an explicit UI action. */
export function dispatchMarketQueryReadingFocus(message: MarketQueryReadingFocus) {
  window.dispatchEvent(new CustomEvent(MARKET_QUERY_READING_FOCUS_EVENT, { detail: message }));
}

export function parseMarketQueryReadingFocus(event: Event): MarketQueryReadingFocus | null {
  try {
    if (!(event instanceof CustomEvent) || event.type !== MARKET_QUERY_READING_FOCUS_EVENT)
      return null;
    const value: unknown = event.detail;
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
    const keys = Reflect.ownKeys(value);
    if (
      keys.length !== 3 ||
      keys.some((key) => typeof key !== 'string' || !['phase', 'token', 'control'].includes(key))
    )
      return null;
    const { phase, token, control } = value as Record<string, unknown>;
    if (
      (phase !== 'start' && phase !== 'settled' && phase !== 'cancel') ||
      typeof token !== 'object' ||
      token === null ||
      Array.isArray(token) ||
      !currentControl(control)
    )
      return null;
    return { phase, token, control };
  } catch {
    return null;
  }
}

function measured(element: HTMLElement): DOMRect | null {
  if (!element.isConnected || element.closest('[hidden]')) return null;
  for (let ancestor: HTMLElement | null = element; ancestor; ancestor = ancestor.parentElement) {
    const style = getComputedStyle(ancestor);
    if (
      style.display === 'none' ||
      style.visibility === 'hidden' ||
      style.visibility === 'collapse'
    )
      return null;
  }
  const rect = element.getBoundingClientRect();
  return rect.width > 0 &&
    rect.height > 0 &&
    [rect.top, rect.bottom, rect.left, rect.right, rect.width, rect.height].every(Number.isFinite)
    ? rect
    : null;
}

function strategyReadingRoot(control: HTMLButtonElement): HTMLElement | null {
  const kind = control.dataset.marketStrategyAppend;
  if (
    !['fixed', 'history', 'preview', 'directory'].includes(kind ?? '') ||
    control.classList.contains('stock-query-more') ||
    control.hasAttribute('data-market-experiment-append') ||
    !measured(control)
  )
    return null;
  const root = control.closest<HTMLElement>('[data-market-reading-instrument]');
  if (
    !root?.matches('.real-market .published-market, .real-market .unpublished-market') ||
    root.parentElement?.closest('[data-market-reading-instrument]') ||
    !measured(root)
  )
    return null;
  const scope = root.dataset.marketReadingScope;
  const id = root.dataset.marketReadingInstrument ?? '';
  if (
    (scope !== 'real' && scope !== 'fixture') ||
    id.length > 80 ||
    !/^[A-Z0-9]+:[A-Z0-9._-]+$/.test(id) ||
    (scope === 'fixture') !== id.startsWith('TEST:')
  )
    return null;
  const roots = [
    ...document.querySelectorAll<HTMLElement>(
      '.real-market .published-market[data-market-reading-instrument], ' +
        '.real-market .unpublished-market[data-market-reading-instrument]',
    ),
  ].filter(
    (candidate) =>
      candidate.dataset.marketReadingScope === scope &&
      candidate.dataset.marketReadingInstrument === id &&
      measured(candidate) !== null,
  );
  if (roots.length !== 1 || roots[0] !== root) return null;
  const own = (selector: string) =>
    [...root.querySelectorAll<HTMLElement>(selector)].filter(
      (element) =>
        element.closest('[data-market-reading-instrument]') === root && measured(element),
    );
  if (kind === 'directory') {
    const selectors = own('.msc-selector');
    const directories = own('.msc-directory');
    return selectors.length === 1 &&
      directories.length === 1 &&
      directories[0].closest('.msc-selector') === selectors[0] &&
      control.closest('.msc-directory') === directories[0]
      ? root
      : null;
  }
  const sections = own('section#real-observations');
  if (sections.length !== 1 || control.closest('#real-observations') !== sections[0]) return null;
  const section = sections[0];
  return kind === 'fixed'
    ? section.dataset.marketStrategyHistory === 'fixed'
      ? root
      : null
    : section.dataset.marketStrategyHistory === 'registered' &&
        section.classList.contains('msc-history')
      ? root
      : null;
}

function distributionReadingRoot(control: HTMLButtonElement): HTMLElement | null {
  if (
    control.dataset.marketDistributionAppend !== 'fund' ||
    control.hasAttribute('data-market-strategy-append') ||
    control.hasAttribute('data-market-experiment-append') ||
    control.classList.contains('stock-query-more') ||
    !measured(control)
  )
    return null;
  const root = control.closest<HTMLElement>('[data-market-reading-instrument]');
  if (
    !root?.matches('.real-market .published-market, .real-market .unpublished-market') ||
    root.parentElement?.closest('[data-market-reading-instrument]') ||
    !measured(root)
  )
    return null;
  const scope = root.dataset.marketReadingScope;
  const id = root.dataset.marketReadingInstrument ?? '';
  if (
    (scope !== 'real' && scope !== 'fixture') ||
    id.length > 80 ||
    !/^[A-Z0-9]+:[A-Z0-9._-]+$/.test(id) ||
    (scope === 'fixture') !== id.startsWith('TEST:')
  )
    return null;
  const roots = [
    ...document.querySelectorAll<HTMLElement>(
      '.real-market .published-market[data-market-reading-instrument], ' +
        '.real-market .unpublished-market[data-market-reading-instrument]',
    ),
  ].filter(
    (candidate) =>
      candidate.dataset.marketReadingScope === scope &&
      candidate.dataset.marketReadingInstrument === id &&
      measured(candidate) !== null,
  );
  if (roots.length !== 1 || roots[0] !== root) return null;
  const sections = [...root.querySelectorAll<HTMLElement>('section#real-distributions')].filter(
    (element) => element.closest('[data-market-reading-instrument]') === root && measured(element),
  );
  return sections.length === 1 &&
    sections[0].classList.contains('fund-distributions') &&
    sections[0].dataset.marketDistributionHistory === 'fund' &&
    control.closest('#real-distributions') === sections[0]
    ? root
    : null;
}

function readingRoot(control: HTMLElement): HTMLElement | null {
  if (
    !currentControl(control) ||
    !(control instanceof HTMLButtonElement) ||
    !control.isConnected ||
    control.closest('details:not([open])')
  )
    return null;
  if (control.hasAttribute('data-access-audit-append')) {
    if (
      control.dataset.accessAuditAppend !== 'history' ||
      control.hasAttribute('data-operation-audit-append') ||
      control.hasAttribute('data-market-distribution-append') ||
      control.hasAttribute('data-market-strategy-append') ||
      control.hasAttribute('data-market-experiment-append') ||
      control.classList.contains('stock-query-more') ||
      !measured(control)
    )
      return null;
    const root = control.closest<HTMLElement>('section.access-audit[aria-label="访问记录"]');
    if (
      !root?.matches('.preview-settings .access-audit-panel section.access-audit') ||
      root.parentElement?.closest('section.access-audit') ||
      !measured(root)
    )
      return null;
    const roots = [
      ...document.querySelectorAll<HTMLElement>(
        '.preview-settings .access-audit-panel section.access-audit[aria-label="访问记录"]',
      ),
    ].filter((candidate) => measured(candidate) !== null);
    return roots.length === 1 && roots[0] === root ? root : null;
  }
  if (control.hasAttribute('data-operation-audit-append')) {
    if (
      control.dataset.operationAuditAppend !== 'history' ||
      control.hasAttribute('data-access-audit-append') ||
      control.hasAttribute('data-market-distribution-append') ||
      control.hasAttribute('data-market-strategy-append') ||
      control.hasAttribute('data-market-experiment-append') ||
      control.classList.contains('stock-query-more') ||
      !measured(control)
    )
      return null;
    const root = control.closest<HTMLElement>('section[data-operation-audit-scope]');
    if (
      !root ||
      !root.matches('.preview-settings .operation-audit-panel section[aria-label="操作记录"]') ||
      root.parentElement?.closest('[data-operation-audit-scope]') ||
      !['real', 'fixture'].includes(root.dataset.operationAuditScope ?? '') ||
      !measured(root)
    )
      return null;
    const roots = [
      ...document.querySelectorAll<HTMLElement>('section[data-operation-audit-scope]'),
    ].filter((candidate) => measured(candidate) !== null);
    return roots.length === 1 && roots[0] === root ? root : null;
  }
  if (control.hasAttribute('data-market-distribution-append'))
    return distributionReadingRoot(control);
  if (control.hasAttribute('data-market-strategy-append')) return strategyReadingRoot(control);
  if (!control.classList.contains('stock-query-more')) {
    const kind = control.dataset.marketExperimentAppend;
    const selector =
      kind === 'directory'
        ? '.me-directory'
        : kind === 'reports'
          ? '.me-history'
          : kind === 'points'
            ? 'details.me-point-details[open]'
            : null;
    if (!selector) return null;
    const panel = control.closest<HTMLElement>(selector);
    const section = control.closest<HTMLElement>('section.me-section#market-experiment');
    const root = control.closest<HTMLElement>('[data-market-reading-instrument]');
    if (
      !panel ||
      !section?.contains(panel) ||
      !root?.contains(section) ||
      !root.matches('.real-market .published-market, .real-market .unpublished-market') ||
      root.querySelectorAll('#market-experiment').length !== 1 ||
      panel.closest('#market-experiment') !== section ||
      !measured(panel) ||
      !measured(section) ||
      !measured(root)
    )
      return null;
    const scope = root.dataset.marketReadingScope;
    const id = root.dataset.marketReadingInstrument ?? '';
    if (
      (scope !== 'real' && scope !== 'fixture') ||
      id.length > 80 ||
      !/^[A-Z0-9]+:[A-Z0-9._-]+$/.test(id) ||
      (scope === 'fixture') !== id.startsWith('TEST:')
    )
      return null;
    const matches = [
      ...document.querySelectorAll<HTMLElement>(
        '.real-market .published-market[data-market-reading-instrument], ' +
          '.real-market .unpublished-market[data-market-reading-instrument]',
      ),
    ].filter(
      (candidate) =>
        candidate.dataset.marketReadingScope === scope &&
        candidate.dataset.marketReadingInstrument === id &&
        measured(candidate) !== null,
    );
    return matches.length === 1 && matches[0] === root ? root : null;
  }
  const details = control.closest<HTMLDetailsElement>('details.stock-query-history');
  if (!details?.open) return null;
  const roots = [
    ...document.querySelectorAll<HTMLElement>(
      '.real-market .stock-market[data-market-reading-scope="real"]' +
        '[data-market-reading-instrument="XSHG:600519"]',
    ),
  ].filter((root) => measured(root) !== null);
  if (roots.length !== 1) return null;
  const root = roots[0];
  if (
    !root.contains(control) ||
    control.closest('[data-market-reading-instrument]') !== root ||
    details.closest('[data-market-reading-instrument]') !== root ||
    !measured(details)
  )
    return null;
  return root;
}

/** A closed structural allowlist shared with App; a marker alone grants no authority. */
export function isMarketQueryReadingControl(control: HTMLElement): boolean {
  return readingRoot(control) !== null;
}

/** Calculate a minimal same-control adjustment, without focus, DOM or browser-state writes. */
export function resolveMarketQueryReadingFocus(control: HTMLElement): number | null {
  if (document.activeElement !== control || !readingRoot(control)) return null;
  const rect = measured(control);
  const headerBottom = document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0;
  const viewport = document.documentElement.clientHeight;
  const scroll = window.scrollY;
  const height = (document.scrollingElement ?? document.documentElement).scrollHeight;
  if (
    !rect ||
    ![headerBottom, viewport, scroll, height].every(Number.isFinite) ||
    viewport <= 0 ||
    height < 0
  )
    return null;
  const upper = Math.max(0, headerBottom) + 8;
  const lower = viewport - 12;
  if (lower <= upper || rect.height > lower - upper) return null;
  if (rect.top >= upper && rect.bottom <= lower) return null;
  const delta = rect.top < upper ? rect.top - upper : rect.bottom - lower;
  const desired = scroll + delta;
  if (!Number.isFinite(desired)) return null;
  const top = Math.min(Math.max(0, desired), Math.max(0, height - viewport));
  return top === scroll ? null : top;
}
