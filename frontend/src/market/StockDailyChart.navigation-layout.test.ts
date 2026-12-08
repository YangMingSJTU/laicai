import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const stockStyles = readFileSync(resolve(process.cwd(), 'src/market/stock-profile.css'), 'utf8');
const appStyles = readFileSync(resolve(process.cwd(), 'src/styles.css'), 'utf8');

// Static stylesheet guards only. Actual wrapped navigation visibility requires
// built-browser geometry and hit testing; JSDOM cannot prove it.
describe('stock chart navigation layout contract', () => {
  it('limits the 232px anchor offset to the stock core chart at widths up to389px', () => {
    expect(stockStyles).toMatch(
      /@media\s*\(max-width:\s*389px\)\s*\{\s*\.stock-core-layout\s*>\s*\.stock-daily-chart\s*\{\s*scroll-margin-top:\s*232px;\s*\}\s*\}/,
    );
    const offsetSelectors = [...stockStyles.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
      .filter(([, , body]) => /scroll-margin-top:\s*232px\s*;/.test(body))
      .map(([, selector]) => selector.trim().replace(/\s+/g, ' '));
    expect(offsetSelectors).toEqual(['.stock-core-layout > .stock-daily-chart']);
  });

  it('keeps the established plot, touch target and wide quote-column sizes', () => {
    expect(stockStyles).toMatch(
      /\.stock-daily-chart \.price-chart\s*\{\s*height:\s*302px;\s*min-height:\s*302px;/,
    );
    expect(stockStyles).toMatch(
      /\.stock-daily-tools \.segmented button\s*\{\s*min-height:\s*44px;/,
    );
    expect(stockStyles).toMatch(
      /@media\s*\(min-width:\s*1280px\)\s*\{\s*\.stock-core-layout\s*\{\s*grid-template-columns:\s*340px minmax\(0,\s*1fr\);/,
    );
  });

  it('uses only header whitespace adjustments in the 640–760px transition', () => {
    const transition = appStyles.match(
      /@media\s*\(min-width:\s*640px\)\s*and\s*\(max-width:\s*760px\)\s*\{((?:[^{}]*\{[^{}]*\}\s*)+)\}/,
    );
    expect(transition).not.toBeNull();
    expect(transition?.[1]).toMatch(
      /^\s*\.header-inner\s*\{\s*padding-inline:\s*20px;\s*\}\s*\.primary-nav\s*\{\s*margin-left:\s*0;\s*\}\s*$/,
    );
    expect(transition?.[1]).not.toMatch(
      /\b(?:height|min-height|max-height|font-size|overflow(?:-x|-y)?)\s*:/,
    );
    expect(appStyles).toMatch(/\.site-header\s*\{\s*height:\s*72px;/);
  });
});
