export type ChartWindow = { start: number; end: number };

function checkLength(length: number): void {
  if (!Number.isSafeInteger(length) || length < 0) {
    throw new RangeError('INVALID_CHART_LENGTH');
  }
}

function checkIndex(value: number): void {
  if (!Number.isSafeInteger(value)) {
    throw new RangeError('INVALID_CHART_WINDOW');
  }
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

/** Both endpoints are inclusive; an empty series has the sole empty window. */
export function fullWindow(length: number): ChartWindow {
  checkLength(length);
  return { start: 0, end: length - 1 };
}

/** Clamp integer endpoints, folding a reversed window to its clamped start. */
export function normalizeWindow(window: ChartWindow, length: number): ChartWindow {
  checkLength(length);
  if (typeof window !== 'object' || window === null || Array.isArray(window)) {
    throw new RangeError('INVALID_CHART_WINDOW');
  }
  checkIndex(window.start);
  checkIndex(window.end);
  if (length === 0) return fullWindow(0);
  const start = clamp(window.start, 0, length - 1);
  return { start, end: Math.max(start, clamp(window.end, 0, length - 1)) };
}

/** Keep the right endpoint; fill forward only when earlier samples run out. */
export function zoomWindow(
  window: ChartWindow,
  length: number,
  direction: 'in' | 'out',
): ChartWindow {
  const normalized = normalizeWindow(window, length);
  if (direction !== 'in' && direction !== 'out') {
    throw new RangeError('INVALID_CHART_DIRECTION');
  }
  if (length <= 1) return normalized;
  const oldCount = normalized.end - normalized.start + 1;
  const requested = Math.ceil(direction === 'in' ? oldCount * 0.6 : oldCount / 0.6);
  const count = clamp(requested, 2, length);
  const start = Math.max(0, normalized.end - count + 1);
  return { start, end: start + count - 1 };
}

/** Move an admitted window without changing its number of visible samples. */
export function panWindow(window: ChartWindow, length: number, newStart: number): ChartWindow {
  const normalized = normalizeWindow(window, length);
  checkIndex(newStart);
  if (length === 0) return normalized;
  const count = normalized.end - normalized.start + 1;
  const start = clamp(newStart, 0, length - count);
  return { start, end: start + count - 1 };
}
