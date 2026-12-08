import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  MARKET_BROWSER_KEY,
  readMarketBrowserPreferences,
  useMarketBrowserPreferences,
} from './browser-preferences';

describe('versioned local browsing preferences', () => {
  it.each([
    '{broken',
    JSON.stringify({ version: 2, categoryId: 'metals', categories: {} }),
    JSON.stringify({ version: 1, categoryId: [], categories: {} }),
  ])('ignores invalid or unsupported storage %s', (saved) => {
    localStorage.setItem(MARKET_BROWSER_KEY, saved);
    expect(readMarketBrowserPreferences()).toEqual({
      version: 1,
      categoryId: null,
      categories: {},
    });
  });
  it('keeps valid category state but drops malformed entries, never recovering quote data', () => {
    localStorage.setItem(
      MARKET_BROWSER_KEY,
      JSON.stringify({
        version: 1,
        categoryId: 'metals',
        categories: {
          metals: {
            instrumentId: 'TEST:GOLD',
            query: 'gold',
            scope: 'all',
            watchlistCategory: 'current',
          },
          us: {
            instrumentId: 'not-canonical',
            query: '',
            scope: 'all',
            watchlistCategory: 'current',
          },
        },
        quote: { close: 42 },
      }),
    );
    expect(readMarketBrowserPreferences()).toEqual({
      version: 1,
      categoryId: 'metals',
      categories: {
        metals: {
          instrumentId: 'TEST:GOLD',
          query: 'gold',
          scope: 'all',
          watchlistCategory: 'current',
        },
      },
    });
  });
  it('remains usable when browser storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage disabled');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Storage disabled');
    });
    function Example() {
      const [value, setValue] = useMarketBrowserPreferences();
      return (
        <button onClick={() => setValue((previous) => ({ ...previous, categoryId: 'metals' }))}>
          {value.categoryId ?? 'none'}
        </button>
      );
    }
    render(<Example />);
    fireEvent.click(screen.getByRole('button', { name: 'none' }));
    expect(screen.getByRole('button', { name: 'metals' })).toBeVisible();
    vi.restoreAllMocks();
  });
});
