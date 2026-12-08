// An entry ID is only a browser-local scroll locator, never an authorization
// token. Equal URLs can occur at different positions in the history stack.
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
export const HISTORY_ENTRY_POSITION_MAX = 1_000_000;

// Local traversal metadata is not a router, permission or persisted page data.
// A new scope begins wherever earlier history positions cannot be established.
export type HistoryEntryPosition = Readonly<{ scope: string; index: number }>;

function readPosition(value: unknown): HistoryEntryPosition | null {
  if (
    typeof value !== 'object' ||
    value === null ||
    Array.isArray(value) ||
    Object.keys(value).length !== 2 ||
    !Object.prototype.hasOwnProperty.call(value, 'scope') ||
    !Object.prototype.hasOwnProperty.call(value, 'index') ||
    !('scope' in value) ||
    !('index' in value) ||
    typeof value.scope !== 'string' ||
    !UUID.test(value.scope) ||
    typeof value.index !== 'number' ||
    !Number.isSafeInteger(value.index) ||
    value.index < 0 ||
    value.index > HISTORY_ENTRY_POSITION_MAX
  )
    return null;
  return Object.freeze({ scope: value.scope, index: value.index });
}

export function historyEntryPosition(state: unknown): HistoryEntryPosition | null {
  return typeof state === 'object' && state !== null && 'laicaiEntryPosition' in state
    ? readPosition(state.laicaiEntryPosition)
    : null;
}

// The exact distance is only meaningful inside one admitted local scope.
export function historyPositionDelta(from: unknown, to: unknown): number | null {
  const previous = readPosition(from);
  const next = readPosition(to);
  return previous !== null && next !== null && previous.scope === next.scope
    ? next.index - previous.index
    : null;
}

function advancePosition(previous: HistoryEntryPosition): HistoryEntryPosition {
  if (previous.index === HISTORY_ENTRY_POSITION_MAX)
    throw new RangeError('HISTORY_ENTRY_POSITION_OVERFLOW');
  return { scope: previous.scope, index: previous.index + 1 };
}

export function historyEntryKey(state: unknown): string | null {
  const value =
    typeof state === 'object' && state !== null && 'laicaiEntryId' in state
      ? state.laicaiEntryId
      : null;
  return typeof value === 'string' && UUID.test(value) ? value : null;
}

export function ensureHistoryEntry(): string {
  const existing = historyEntryKey(window.history.state);
  const position = historyEntryPosition(window.history.state);
  if (existing && position) return existing;
  const key = existing ?? crypto.randomUUID();
  window.history.replaceState(
    {
      ...(typeof window.history.state === 'object' && window.history.state !== null
        ? window.history.state
        : {}),
      laicaiEntryId: key,
      laicaiEntryPosition: position ?? { scope: crypto.randomUUID(), index: 0 },
    },
    '',
    window.location.href,
  );
  return key;
}

export function pushHistoryEntry(url: string | URL, state: unknown = window.history.state) {
  ensureHistoryEntry();
  // Caller-supplied state can belong to an older entry. Only the actual current
  // position authorizes advancing this local history segment by one step.
  const position = historyEntryPosition(window.history.state)!;
  const next = advancePosition(position);
  window.history.pushState(
    {
      ...(typeof state === 'object' && state !== null ? state : {}),
      laicaiEntryId: crypto.randomUUID(),
      laicaiEntryPosition: next,
    },
    '',
    url,
  );
}

// A new native fragment entry can have no state or inherit the current entry's
// state. A different valid key is still a real application-history traversal,
// even when only the hash (or nothing in the URL) differs.
export function isNativeFragmentEntry(
  previous: { href: string; key: string | null },
  href: string,
  state: unknown,
): boolean {
  const from = new URL(previous.href);
  const to = new URL(href);
  const key = historyEntryKey(state);
  return (
    from.origin === to.origin &&
    from.pathname === to.pathname &&
    from.search === to.search &&
    (from.hash !== to.hash || from.href.includes('#') !== to.href.includes('#')) &&
    (key === null || key === previous.key)
  );
}

export function replaceFragmentHistoryEntry(
  previousPosition?: HistoryEntryPosition | null,
): string {
  const previous = previousPosition == null ? null : readPosition(previousPosition);
  if (previousPosition != null && previous === null)
    throw new TypeError('HISTORY_ENTRY_POSITION_INVALID');
  const next = previous === null ? null : advancePosition(previous);
  const state: Record<string, unknown> =
    typeof window.history.state === 'object' && window.history.state !== null
      ? { ...window.history.state }
      : {};
  // Keep unrelated state, but never reuse another entry's position or identity.
  delete state.laicaiEntryScroll;
  delete state.laicaiEntryScrollKey;
  delete state.laicaiEntryPosition;
  const key = crypto.randomUUID();
  window.history.replaceState(
    { ...state, laicaiEntryId: key, ...(next === null ? {} : { laicaiEntryPosition: next }) },
    '',
    window.location.href,
  );
  return key;
}
