import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  isMarketQueryReadingControl,
  resolveMarketQueryReadingFocus,
} from '../market/market-query-reading-focus';

function fixture() {
  document.body.innerHTML =
    '<section class="preview-settings"><section class="access-audit-panel"><section class="access-audit" aria-label="访问记录"><button data-access-audit-append="history">继续读取</button></section></section></section>';
  return {
    root: document.querySelector<HTMLElement>('.access-audit')!,
    button: document.querySelector<HTMLButtonElement>('button')!,
  };
}

beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    const top = this.tagName === 'BUTTON' ? 850 : 100;
    return {
      top,
      bottom: top + 44,
      height: 44,
      left: 10,
      right: 210,
      width: 200,
      x: 10,
      y: top,
      toJSON() {
        return {};
      },
    };
  });
  vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(800);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(3000);
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(400);
});
afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

it('admits only the visible application access history and minimally exposes append', () => {
  const { button } = fixture();
  expect(isMarketQueryReadingControl(button)).toBe(true);
  button.focus();
  expect(resolveMarketQueryReadingFocus(button)).toBe(506);
});

it.each(['marker', 'duplicate', 'outside', 'hidden', 'nested', 'business', 'market', 'details'])(
  'rejects %s without granting access history scroll authority',
  (kind) => {
    const { root, button } = fixture();
    if (kind === 'marker') button.dataset.accessAuditAppend = 'all';
    if (kind === 'duplicate') root.parentElement!.append(root.cloneNode(true));
    if (kind === 'outside') document.body.append(root);
    if (kind === 'hidden') root.hidden = true;
    if (kind === 'nested') {
      const parent = document.createElement('section');
      parent.className = 'access-audit';
      root.replaceWith(parent);
      parent.append(root);
    }
    if (kind === 'business') button.dataset.operationAuditAppend = 'history';
    if (kind === 'market') button.dataset.marketStrategyAppend = 'history';
    if (kind === 'details') {
      const details = document.createElement('details');
      button.replaceWith(details);
      details.append(button);
    }
    button.focus();
    expect(isMarketQueryReadingControl(button)).toBe(false);
    expect(resolveMarketQueryReadingFocus(button)).toBeNull();
  },
);
