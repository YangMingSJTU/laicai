import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  isMarketQueryReadingControl,
  resolveMarketQueryReadingFocus,
} from '../market/market-query-reading-focus';

function fixture() {
  document.body.innerHTML =
    '<section class="preview-settings"><section class="operation-audit-panel"><section aria-label="操作记录" data-operation-audit-scope="real"><button data-operation-audit-append="history">继续读取</button></section></section></section>';
  const root = document.querySelector<HTMLElement>('[data-operation-audit-scope]')!;
  const button = document.querySelector<HTMLButtonElement>('button')!;
  return { root, button };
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

it('admits the one visible settings reader and minimally exposes its focused append control', () => {
  const { button } = fixture();
  expect(isMarketQueryReadingControl(button)).toBe(true);
  button.focus();
  expect(resolveMarketQueryReadingFocus(button)).toBe(506);
});
it.each(['scope', 'duplicate', 'outside', 'hidden', 'mixed'])(
  'rejects %s markers without granting scroll authority',
  (kind) => {
    const { root, button } = fixture();
    if (kind === 'scope') root.dataset.operationAuditScope = 'unknown';
    if (kind === 'duplicate') root.parentElement!.append(root.cloneNode(true));
    if (kind === 'outside') document.body.append(root);
    if (kind === 'hidden') root.hidden = true;
    if (kind === 'mixed') button.dataset.marketStrategyAppend = 'history';
    button.focus();
    expect(isMarketQueryReadingControl(button)).toBe(false);
    expect(resolveMarketQueryReadingFocus(button)).toBeNull();
  },
);
