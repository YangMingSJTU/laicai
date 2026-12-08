import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const source = (name: string) => readFileSync(resolve(process.cwd(), 'src/market', name), 'utf8');
const catalogStyles = source('catalog.css');
const layoutRules = [
  ...catalogStyles.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g),
].filter(([, selector]) => selector.includes('fund-information-layout'));

// These are stylesheet/DOM-contract guards, not measured browser geometry.
describe('fund information single-column layout', () => {
  it.each(['PublishedMarket.tsx', 'CatalogWatchlist.tsx'])(
    'limits the new layout to the existing fund wrapper in %s',
    (name) => {
      const wrappers = [...source(name).matchAll(/<div\s+className="([^"]*)"/g)]
        .map(([, classes]) => classes.split(/\s+/))
        .filter((classes) => classes.includes('real-detail-grid'));
      expect(wrappers).toHaveLength(1);
      expect(wrappers[0]).toContain('fund-information-layout');
    },
  );

  it('makes only the named fund wrapper a single minmax column', () => {
    const rule = layoutRules.find(
      ([, selector]) => selector.trim() === '.real-detail-grid.fund-information-layout',
    );
    expect(rule).toBeDefined();
    expect(rule?.[2]).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\);/);
    expect(catalogStyles).toMatch(
      /\.real-detail-grid\s*\{\s*display:\s*grid;\s*grid-template-columns:\s*1fr 1fr;/,
    );
    expect(catalogStyles).toMatch(
      /@media\s*\(max-width:\s*760px\)[\s\S]*?\.real-detail-grid\s*\{\s*grid-template-columns:\s*1fr;\s*gap:\s*16px;/,
    );
  });

  it('bounds both direct content bodies to960px without bounding headings or nested rows', () => {
    const bounded = layoutRules.filter(([, , declarations]) =>
      /max-width:\s*960px;/.test(declarations),
    );
    expect(bounded.length).toBeGreaterThan(0);
    const tree = document.createElement('div');
    tree.innerHTML = `
      <div class="real-detail-grid fund-information-layout">
        <section class="real-detail fund-profile">
          <div class="section-heading" data-excluded></div>
          <p data-body></p><dl data-body><div data-excluded></div></dl>
        </section>
        <section class="real-detail fund-distributions">
          <div class="section-heading" data-excluded></div>
          <p data-body></p><ol data-body><li data-excluded></li></ol>
        </section>
      </div>
      <div class="real-detail-grid"><section class="real-detail fund-profile">
        <p data-excluded></p>
      </section></div>`;
    const applies = (element: Element) =>
      bounded.some(([, selector]) => element.matches(selector.trim()));
    expect([...tree.querySelectorAll('[data-body]')].every(applies)).toBe(true);
    expect([...tree.querySelectorAll('[data-excluded]')].some(applies)).toBe(false);
  });

  it('preserves natural flow, existing money fonts and the original narrow layout', () => {
    for (const [, , declarations] of layoutRules)
      expect(declarations).not.toMatch(
        /(?:^|;)\s*(?:height|min-height|max-height|font-size|line-height|overflow(?:-x|-y)?|text-overflow|position|margin(?:-[a-z]+)?)\s*:/,
      );
    expect(source('fund-profile.css')).toMatch(
      /\.fund-profile-summary dd\s*\{[^}]*font-size:\s*24px;/,
    );
    expect(source('distributions.css')).toMatch(
      /\.fund-distribution-summary dd\s*\{[^}]*font-size:\s*21px;/,
    );
    expect(source('distributions.css')).toMatch(
      /\.fund-distribution-record-heading strong\s*\{\s*font-size:\s*15px;/,
    );
  });

  it('keeps the existing section identity and App reading readiness markers', () => {
    expect(source('FundProfile.tsx')).toContain('id="real-profile"');
    const distributions = source('FundDistributions.tsx');
    expect(distributions).toContain('id="real-distributions"');
    expect(distributions).toContain('data-market-distribution-history=');
    expect(distributions).toContain('data-market-distribution-reading-start=');
    expect(distributions).toContain('data-market-layout-pending=');
    expect(distributions).toContain('data-market-distribution-append="fund"');
  });
});
