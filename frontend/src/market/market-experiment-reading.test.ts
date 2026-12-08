import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  constrainMarketQueryReadingPosition,
  resolveMarketStartupReadingPosition,
} from './market-reading-position';
import { resolveMarketQueryReadingFocus } from './market-query-reading-focus';

const ID = { scope: 'fixture' as const, instrumentId: 'TEST:EXPERIMENT_READING' };
const POSITION = { sectionId: 'market-experiment', offset: 2500 };
let boxes: WeakMap<HTMLElement, DOMRect>;
function box(element: HTMLElement, top: number, height = 44, width = 700) {
  boxes.set(element, new DOMRect(0, top, width, height));
}
function surface(kind = 'directory', published = true) {
  const market = document.createElement('div');
  market.className = 'real-market';
  const root = document.createElement('article');
  root.className = published ? 'published-market' : 'unpublished-market';
  root.dataset.marketReadingScope = ID.scope;
  root.dataset.marketReadingInstrument = ID.instrumentId;
  const section = document.createElement('section');
  section.id = 'market-experiment';
  section.className = 'me-section';
  section.dataset.marketExperimentReadingActive = 'true';
  const heading = document.createElement('h2');
  heading.dataset.marketExperimentReadingStart = '';
  heading.textContent = '所选实验';
  const panel = document.createElement(kind === 'points' ? 'details' : 'div');
  panel.className =
    kind === 'directory' ? 'me-directory' : kind === 'reports' ? 'me-history' : 'me-point-details';
  if (panel instanceof HTMLDetailsElement) panel.open = true;
  const control = document.createElement('button');
  control.dataset.marketExperimentAppend = kind;
  control.textContent = '追加已核验记录';
  panel.append(control);
  section.append(heading, panel);
  root.append(section);
  market.append(root);
  document.body.append(market);
  box(root, -200, 4000);
  box(section, 100, 600);
  box(heading, 120);
  box(panel, 200, 400);
  box(control, 1100, 44, 220);
  control.focus();
  return { root, section, heading, panel, control, market };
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

it.each(['directory', 'reports', 'points'])(
  'minimally exposes the same focused %s append control without taking scroll ownership',
  (kind) => {
    const { control } = surface(kind);
    const scroll = vi.spyOn(window, 'scrollTo');
    const focus = vi.spyOn(control, 'focus');
    expect(resolveMarketQueryReadingFocus(control)).toBe(756);
    expect(scroll).not.toHaveBeenCalled();
    expect(focus).not.toHaveBeenCalled();
  },
);
it('supports a genuine unavailable-overview root without claiming a published quote', () => {
  const { control, root } = surface('directory', false);
  expect(root).not.toHaveClass('published-market');
  expect(resolveMarketQueryReadingFocus(control)).toBe(756);
});
it.each(['already-visible', 'blurred', 'hidden', 'detached', 'closed-points', 'unknown-kind'])(
  'refuses %s append authority',
  (mode) => {
    const { control, panel } = surface(mode === 'closed-points' ? 'points' : 'directory');
    if (mode === 'already-visible') box(control, 300, 44, 220);
    if (mode === 'blurred') control.blur();
    if (mode === 'hidden') panel.hidden = true;
    if (mode === 'detached') control.remove();
    if (mode === 'closed-points') (panel as HTMLDetailsElement).open = false;
    if (mode === 'unknown-kind') control.dataset.marketExperimentAppend = 'anything';
    expect(resolveMarketQueryReadingFocus(control)).toBeNull();
  },
);
it.each([
  'wrong-scope',
  'mismatched-test',
  'trailing-newline',
  'foreign-panel',
  'foreign-root',
  'duplicate-root',
])('does not borrow %s for an experiment append', (mode) => {
  const { root, section, control, panel } = surface();
  if (mode === 'wrong-scope') root.dataset.marketReadingScope = 'unknown';
  if (mode === 'mismatched-test') root.dataset.marketReadingScope = 'real';
  if (mode === 'trailing-newline') root.dataset.marketReadingInstrument = `${ID.instrumentId}\n`;
  if (mode === 'foreign-panel') section.append(control);
  if (mode === 'foreign-root') document.body.append(panel);
  if (mode === 'duplicate-root') surface();
  control.focus();
  expect(resolveMarketQueryReadingFocus(control)).toBeNull();
});
it('brings an above-header control down only enough, and respects document limits', () => {
  const { control } = surface('reports');
  box(control, 20);
  expect(resolveMarketQueryReadingFocus(control)).toBe(440);
  box(control, 1100);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(1500);
  expect(resolveMarketQueryReadingFocus(control)).toBe(600);
});
it('returns an outgrown whole-experiment locator to its neutral title, not a guessed subpanel', () => {
  surface();
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(548);
});
it('does not clamp a valid offset or requested position merely because directory rows shrink', () => {
  const { section } = surface();
  box(section, 100, 4000);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
  box(section, 100, 600);
  expect(constrainMarketQueryReadingPosition(ID, { ...POSITION, offset: 500 }, 3000)).toBe(3000);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 700)).toBe(700);
});
it('uses the neutral whole-section title even when both directory and report controls exist', () => {
  const { section, control } = surface();
  const second = control.cloneNode(true) as HTMLElement;
  second.dataset.marketExperimentAppend = 'reports';
  section.append(second);
  box(second, 600);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(548);
});
it('checks the original outgrown position before physical document-bottom clamping', () => {
  surface();
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(1500);
  expect(resolveMarketStartupReadingPosition(ID, POSITION, 3000)).toBe(548);
});
it('waits for current summary, directory, report or lazy-chart layout markers', () => {
  const { section } = surface();
  const pending = document.createElement('p');
  pending.dataset.marketLayoutPending = 'true';
  section.append(pending);
  box(pending, 300);
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBeNull();
  pending.hidden = true;
  expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(548);
});
it.each(['inactive', 'missing-heading', 'duplicate-heading', 'not-heading', 'hidden-heading'])(
  'does not invent a reading start for %s',
  (mode) => {
    const { section, heading } = surface();
    if (mode === 'inactive') section.dataset.marketExperimentReadingActive = 'false';
    if (mode === 'missing-heading') heading.remove();
    if (mode === 'duplicate-heading') {
      const clone = heading.cloneNode(true) as HTMLElement;
      section.append(clone);
      box(clone, 150);
    }
    if (mode === 'not-heading') {
      const fake = document.createElement('div');
      fake.dataset.marketExperimentReadingStart = '';
      heading.replaceWith(fake);
      box(fake, 120);
    }
    if (mode === 'hidden-heading') heading.hidden = true;
    expect(constrainMarketQueryReadingPosition(ID, POSITION, 3000)).toBe(3000);
  },
);
