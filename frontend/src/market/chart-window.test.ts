import { describe, expect, it } from 'vitest';
import {
  fullWindow,
  normalizeWindow,
  panWindow,
  zoomWindow,
  type ChartWindow,
} from './chart-window';

const invalidNumbers = [NaN, Infinity, -Infinity, 0.1, 1.5, Number.MAX_SAFE_INTEGER + 1];

describe('chart-window input admission', () => {
  it.each([0, 1, 2, 43, Number.MAX_SAFE_INTEGER])('builds the full length %s', (length) => {
    expect(fullWindow(length)).toEqual({ start: 0, end: length - 1 });
    expect(fullWindow(length)).not.toBe(fullWindow(length));
  });

  it.each([...invalidNumbers, -1, -Number.MAX_SAFE_INTEGER])(
    'rejects invalid length %s at every entry point',
    (length) => {
      const window = { start: 0, end: 1 };
      for (const invoke of [
        () => fullWindow(length),
        () => normalizeWindow(window, length),
        () => zoomWindow(window, length, 'in'),
        () => panWindow(window, length, 0),
      ]) {
        expect(invoke).toThrow(new RangeError('INVALID_CHART_LENGTH'));
      }
    },
  );

  it('does not coerce number-like length, endpoint or pan input', () => {
    for (const value of [null, undefined, true, '2', {}, []]) {
      const number = value as number;
      expect(() => fullWindow(number)).toThrow(new RangeError('INVALID_CHART_LENGTH'));
      expect(() => normalizeWindow({ start: number, end: 1 }, 5)).toThrow(
        new RangeError('INVALID_CHART_WINDOW'),
      );
      expect(() => normalizeWindow({ start: 0, end: number }, 5)).toThrow(
        new RangeError('INVALID_CHART_WINDOW'),
      );
      expect(() => panWindow({ start: 0, end: 1 }, 5, number)).toThrow(
        new RangeError('INVALID_CHART_WINDOW'),
      );
    }
  });

  it.each(invalidNumbers)('rejects invalid endpoint %s even for an empty series', (value) => {
    for (const length of [0, 1, 20]) {
      for (const window of [
        { start: value, end: 0 },
        { start: 0, end: value },
      ]) {
        expect(() => normalizeWindow(window, length)).toThrow(
          new RangeError('INVALID_CHART_WINDOW'),
        );
        expect(() => zoomWindow(window, length, 'in')).toThrow(
          new RangeError('INVALID_CHART_WINDOW'),
        );
        expect(() => panWindow(window, length, 0)).toThrow(new RangeError('INVALID_CHART_WINDOW'));
      }
      expect(() => panWindow(fullWindow(length), length, value)).toThrow(
        new RangeError('INVALID_CHART_WINDOW'),
      );
    }
  });

  it('rejects missing or nonobject window input without a property access error', () => {
    for (const value of [null, undefined, false, 1, 'window', [], {}, { start: 1 }]) {
      expect(() => normalizeWindow(value as ChartWindow, 10)).toThrow(
        new RangeError('INVALID_CHART_WINDOW'),
      );
    }
  });

  it('rejects an unknown zoom direction rather than treating it as zoom out', () => {
    for (const length of [0, 1, 20]) {
      expect(() => zoomWindow(fullWindow(length), length, 'sideways' as 'in')).toThrow(
        new RangeError('INVALID_CHART_DIRECTION'),
      );
    }
  });
});

describe('inclusive window normalization', () => {
  it.each([
    [{ start: -5, end: 30 }, 10, { start: 0, end: 9 }],
    [{ start: -5, end: -1 }, 10, { start: 0, end: 0 }],
    [{ start: 20, end: 30 }, 10, { start: 9, end: 9 }],
    [{ start: 7, end: 2 }, 10, { start: 7, end: 7 }],
    [{ start: 0, end: -1 }, 0, { start: 0, end: -1 }],
    [{ start: -20, end: 20 }, 0, { start: 0, end: -1 }],
    [{ start: -20, end: 20 }, 1, { start: 0, end: 0 }],
    [{ start: 3, end: 7 }, 10, { start: 3, end: 7 }],
  ] as const)('normalizes %j at length %s', (window, length, expected) => {
    expect(normalizeWindow(window, length)).toEqual(expected);
  });
});

describe('right-anchored zoom', () => {
  it.each([
    [{ start: 0, end: 9 }, 20, 'in', { start: 4, end: 9 }],
    [{ start: 10, end: 19 }, 20, 'out', { start: 3, end: 19 }],
    [{ start: 0, end: 5 }, 20, 'out', { start: 0, end: 9 }],
    [{ start: 1, end: 5 }, 20, 'out', { start: 0, end: 8 }],
    [{ start: 2, end: 4 }, 20, 'in', { start: 3, end: 4 }],
    [{ start: 3, end: 4 }, 20, 'in', { start: 3, end: 4 }],
    [{ start: 0, end: 0 }, 20, 'in', { start: 0, end: 1 }],
    [{ start: 7, end: 7 }, 20, 'in', { start: 6, end: 7 }],
    [{ start: 0, end: 1 }, 2, 'out', { start: 0, end: 1 }],
    [{ start: 0, end: 0 }, 1, 'out', { start: 0, end: 0 }],
    [{ start: 0, end: -1 }, 0, 'in', { start: 0, end: -1 }],
    [{ start: 0, end: -1 }, 0, 'out', { start: 0, end: -1 }],
  ] as const)('zooms %j at length %s %s', (window, length, direction, expected) => {
    expect(zoomWindow(window, length, direction)).toEqual(expected);
  });

  it('normalizes prior range shrink before zooming', () => {
    expect(zoomWindow({ start: 10, end: 19 }, 5, 'out')).toEqual({ start: 3, end: 4 });
  });

  it('repeatedly reaches the full series, then zooms down to two samples', () => {
    let window = { start: 2, end: 3 };
    for (let i = 0; i < 30; i++) window = zoomWindow(window, 500, 'out');
    expect(window).toEqual(fullWindow(500));
    for (let i = 0; i < 30; i++) window = zoomWindow(window, 500, 'in');
    expect(window).toEqual({ start: 498, end: 499 });
  });
});

describe('count-preserving pan', () => {
  it.each([
    [{ start: 3, end: 7 }, 20, 9, { start: 9, end: 13 }],
    [{ start: 3, end: 7 }, 20, -20, { start: 0, end: 4 }],
    [{ start: 3, end: 7 }, 20, 30, { start: 15, end: 19 }],
    [{ start: 0, end: 19 }, 20, 10, { start: 0, end: 19 }],
    [{ start: 4, end: 4 }, 20, 10, { start: 10, end: 10 }],
    [{ start: 0, end: 0 }, 1, 100, { start: 0, end: 0 }],
    [{ start: 0, end: -1 }, 0, 100, { start: 0, end: -1 }],
    [{ start: 10, end: 19 }, 5, 0, { start: 0, end: 0 }],
  ] as const)('pans %j at length %s to %s', (window, length, start, expected) => {
    expect(panWindow(window, length, start)).toEqual(expected);
  });
});

describe('bounds and ownership', () => {
  it('always returns new objects without changing frozen inputs', () => {
    for (const length of [0, 1, 2, 43]) {
      const window = Object.freeze(fullWindow(length));
      const original = { ...window };
      for (const result of [
        normalizeWindow(window, length),
        zoomWindow(window, length, 'in'),
        zoomWindow(window, length, 'out'),
        panWindow(window, length, 0),
      ]) {
        expect(result).not.toBe(window);
      }
      expect(window).toEqual(original);
    }
  });

  it('keeps integer bounds, pan counts and the zoom endpoint across a broad grid', () => {
    for (const length of [0, 1, 2, 3, 5, 17, 43, 250, 1000, Number.MAX_SAFE_INTEGER]) {
      for (const start of [-10, 0, 1, Math.floor(length / 2), length - 1, length + 10]) {
        for (const end of [-1, 0, 2, Math.floor(length / 2), length - 1]) {
          // Boundaries beyond MAX_SAFE_INTEGER are deliberately invalid inputs.
          if (!Number.isSafeInteger(start)) continue;
          const original = Object.freeze({ start, end });
          const normalized = normalizeWindow(original, length);
          const oldCount = normalized.end - normalized.start + 1;
          const results = [zoomWindow(original, length, 'in'), zoomWindow(original, length, 'out')];
          for (const target of [-100, 0, Math.floor(length / 2), length]) {
            const panned = panWindow(original, length, target);
            expect(panned.end - panned.start + 1).toBe(oldCount);
            results.push(panned);
          }
          for (const result of results) {
            expect(Number.isSafeInteger(result.start) && Number.isSafeInteger(result.end)).toBe(
              true,
            );
            if (length === 0) {
              expect(result).toEqual({ start: 0, end: -1 });
            } else {
              expect(result.start).toBeGreaterThanOrEqual(0);
              expect(result.end).toBeGreaterThanOrEqual(result.start);
              expect(result.end).toBeLessThan(length);
            }
          }
          for (const direction of ['in', 'out'] as const) {
            const zoomed = zoomWindow(original, length, direction);
            const count = zoomed.end - zoomed.start + 1;
            if (length > 1) {
              expect(count).toBeGreaterThanOrEqual(2);
              if (normalized.end >= count - 1) expect(zoomed.end).toBe(normalized.end);
              else expect(zoomed.start).toBe(0);
            }
          }
          expect(original).toEqual({ start, end });
        }
      }
    }
  });
});
