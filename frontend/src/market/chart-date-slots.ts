import type { Bar } from './fixtures';
import { fullWindow, normalizeWindow, type ChartWindow } from './chart-window';
import { coverageDay } from './market-coverage-api';

export type ChartDateSlot = { date: string; barIndex: number | null };

const MAX_BARS = 5_000;
const MAX_MISSING = 10_000;
const rejectSlots = (): never => {
  throw new RangeError('INVALID_CHART_DATE_SLOTS');
};

/** Recheck a complete projection, not a window slice or a caller-sorted axis. */
function checkSlots(slots: readonly ChartDateSlot[]): number {
  if (!Array.isArray(slots) || slots.length > MAX_BARS + MAX_MISSING) return rejectSlots();
  let previous = '';
  let bars = 0;
  let missing = 0;
  for (const slot of slots) {
    if (
      typeof slot !== 'object' ||
      slot === null ||
      Array.isArray(slot) ||
      Object.keys(slot).length !== 2 ||
      !Object.hasOwn(slot, 'date') ||
      !Object.hasOwn(slot, 'barIndex') ||
      !coverageDay(slot.date) ||
      slot.date <= previous
    )
      return rejectSlots();
    if (slot.barIndex === null) {
      missing++;
      if (bars === 0 || missing > MAX_MISSING) return rejectSlots();
    } else {
      if (missing !== 0 || slot.barIndex !== bars || bars >= MAX_BARS) return rejectSlots();
      bars++;
    }
    previous = slot.date;
  }
  return bars;
}

/**
 * Drawing metadata only. Callers provide already-admitted calendar dates;
 * ordering is checked here but calendar provenance is not established here.
 * Preserve every original row index and append only the exact later dates.
 * No Bar, price, weekday or intermediate calendar date is created or changed.
 */
export function buildChartDateSlots(
  bars: readonly Bar[],
  missingDates: readonly string[] = [],
): ChartDateSlot[] {
  if (
    !Array.isArray(bars) ||
    !Array.isArray(missingDates) ||
    bars.length > MAX_BARS ||
    missingDates.length > MAX_MISSING ||
    (bars.length === 0 && missingDates.length !== 0)
  )
    return rejectSlots();
  const slots: ChartDateSlot[] = [];
  let previous = '';
  for (const bar of bars) {
    if (
      typeof bar !== 'object' ||
      bar === null ||
      Array.isArray(bar) ||
      !Object.hasOwn(bar, 'date') ||
      !Object.hasOwn(bar, 'close') ||
      !coverageDay(bar.date) ||
      bar.date <= previous ||
      !Number.isFinite(bar.close) ||
      bar.close <= 0
    )
      return rejectSlots();
    slots.push({ date: bar.date, barIndex: slots.length });
    previous = bar.date;
  }
  for (const date of missingDates) {
    if (!coverageDay(date) || date <= previous) return rejectSlots();
    slots.push({ date, barIndex: null });
    previous = date;
  }
  return slots;
}

/**
 * Align a complete original price/MA series before slicing a chart window.
 * Length must equal the original row count: extra/missing values fail closed.
 * Finite values (including negative/zero MA) and original nulls stay exact;
 * only missing-date slots gain null, never interpolation or a synthetic zero.
 */
export function alignChartSlotSeries(
  values: readonly (number | null)[],
  slots: readonly ChartDateSlot[],
): (number | null)[] {
  const count = checkSlots(slots);
  if (!Array.isArray(values) || values.length !== count) {
    throw new RangeError('INVALID_CHART_SLOT_SERIES');
  }
  for (const value of values) {
    if (value !== null && !Number.isFinite(value)) {
      throw new RangeError('INVALID_CHART_SLOT_SERIES');
    }
  }
  return slots.map((slot) => (slot.barIndex === null ? null : values[slot.barIndex]));
}

/**
 * Reconcile only the optional tail-mode window; the price window is separate.
 * Identical dates retain bounds even when a missing date gains a real price.
 * Exact tail extension grows a full view, but never shifts a local view.
 * Other changes retain new-axis dates inside the old normalized date interval;
 * no remaining date means the new full view. Invalid windows still reject via
 * normalizeWindow. All results are fresh objects and contain inclusive bounds.
 */
export function reconcileTailWindow(
  previousSlots: readonly ChartDateSlot[],
  nextSlots: readonly ChartDateSlot[],
  window: ChartWindow,
): ChartWindow {
  checkSlots(previousSlots);
  checkSlots(nextSlots);
  const normalized = normalizeWindow(window, previousSlots.length);
  if (nextSlots.length === 0) return fullWindow(0);
  const prefix =
    previousSlots.length <= nextSlots.length &&
    previousSlots.every((slot, index) => slot.date === nextSlots[index].date);
  if (prefix) {
    if (previousSlots.length === nextSlots.length) return normalized;
    return normalized.start === 0 && normalized.end === previousSlots.length - 1
      ? fullWindow(nextSlots.length)
      : normalized;
  }
  const firstDate = previousSlots[normalized.start]?.date;
  const lastDate = previousSlots[normalized.end]?.date;
  let start = -1;
  let end = -1;
  for (let index = 0; index < nextSlots.length; index++) {
    const date = nextSlots[index].date;
    if (date >= firstDate && date <= lastDate) {
      if (start === -1) start = index;
      end = index;
    }
  }
  return start === -1
    ? fullWindow(nextSlots.length)
    : normalizeWindow({ start, end }, nextSlots.length);
}
