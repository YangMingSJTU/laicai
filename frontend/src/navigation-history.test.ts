import { describe, expect, it } from 'vitest';
import {
  ensureHistoryEntry,
  HISTORY_ENTRY_POSITION_MAX,
  historyEntryKey,
  historyEntryPosition,
  historyPositionDelta,
  isNativeFragmentEntry,
  pushHistoryEntry,
  replaceFragmentHistoryEntry,
} from './navigation-history';

describe('history entry scroll identities', () => {
  it('assigns a local ID without adding a history step and retains unrelated state', () => {
    window.history.replaceState({ other: 'keep', laicaiEntryScroll: 123 }, '', '/?page=market');
    const before = window.history.length;
    const key = ensureHistoryEntry();
    expect(historyEntryKey(window.history.state)).toBe(key);
    expect(ensureHistoryEntry()).toBe(key);
    expect(window.history.length).toBe(before);
    expect(window.history.state).toMatchObject({ other: 'keep', laicaiEntryScroll: 123 });
  });

  it('gives repeated identical URLs different identities while replace retains the current one', () => {
    const url = '/?page=market';
    window.history.replaceState(null, '', url);
    const first = ensureHistoryEntry();
    pushHistoryEntry(url, { laicaiEntryScroll: 2000 });
    const second = ensureHistoryEntry();
    expect(second).not.toBe(first);
    window.history.replaceState({ ...window.history.state, other: 'keep' }, '', url);
    expect(ensureHistoryEntry()).toBe(second);
    pushHistoryEntry(url);
    expect(ensureHistoryEntry()).not.toBe(second);
  });

  it.each([null, 'bad', {}, { laicaiEntryId: 'bad' }, { laicaiEntryId: 123 }])(
    'does not trust malformed IDs %j',
    (state) => {
      expect(historyEntryKey(state)).toBeNull();
      window.history.replaceState(state, '', '/');
      expect(historyEntryKey({ laicaiEntryId: ensureHistoryEntry() })).not.toBeNull();
    },
  );
});

describe('bounded local history positions', () => {
  const scope = '11111111-1111-4111-8111-111111111111';
  const otherScope = '22222222-2222-4222-8222-222222222222';
  const key = '33333333-3333-4333-8333-333333333333';
  const state = (index: number) => ({ laicaiEntryPosition: { scope, index } });

  it('adds missing position without replacing a valid entry key or adding a step', () => {
    window.history.replaceState(
      { laicaiEntryId: key, laicaiEntryScroll: 42, other: 'keep' },
      '',
      '/?page=strategies',
    );
    const length = window.history.length;
    expect(ensureHistoryEntry()).toBe(key);
    const position = historyEntryPosition(window.history.state)!;
    expect(position.index).toBe(0);
    expect(historyEntryKey({ laicaiEntryId: position.scope })).not.toBeNull();
    expect(window.history.state).toMatchObject({
      laicaiEntryId: key,
      laicaiEntryScroll: 42,
      other: 'keep',
    });
    expect(ensureHistoryEntry()).toBe(key);
    expect(historyEntryPosition(window.history.state)).toEqual(position);
    expect(window.history.length).toBe(length);
  });

  it('returns a detached readonly position rather than sharing history state', () => {
    const raw = { scope, index: 8 };
    const position = historyEntryPosition({ laicaiEntryPosition: raw });
    expect(position).toEqual(raw);
    expect(position).not.toBe(raw);
    expect(Object.isFrozen(position)).toBe(true);
    expect(raw).toEqual({ scope, index: 8 });
  });

  it.each([
    undefined,
    null,
    'bad',
    [],
    {},
    { scope },
    { index: 0 },
    { scope: 'bad', index: 0 },
    { scope: 'AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA', index: 0 },
    { scope, index: -1 },
    { scope, index: 0.5 },
    { scope, index: '1' },
    { scope, index: true },
    { scope, index: NaN },
    { scope, index: Infinity },
    { scope, index: HISTORY_ENTRY_POSITION_MAX + 1 },
    { scope, index: Number.MAX_SAFE_INTEGER },
    { scope, index: 0, extra: 'not part of protocol' },
  ])('does not trust invalid position %j', (position) => {
    expect(historyEntryPosition({ laicaiEntryPosition: position })).toBeNull();
    expect(historyPositionDelta(position, { scope, index: 1 })).toBeNull();
    expect(historyPositionDelta({ scope, index: 1 }, position)).toBeNull();
  });

  it('admits both inclusive bounds and exact multi-step deltas in the same scope', () => {
    expect(historyEntryPosition(state(0))).toEqual({ scope, index: 0 });
    expect(historyEntryPosition(state(HISTORY_ENTRY_POSITION_MAX))).toEqual({
      scope,
      index: HISTORY_ENTRY_POSITION_MAX,
    });
    expect(historyPositionDelta({ scope, index: 10 }, { scope, index: 3 })).toBe(-7);
    expect(historyPositionDelta({ scope, index: 3 }, { scope, index: 10 })).toBe(7);
    expect(historyPositionDelta({ scope, index: 10 }, { scope, index: 10 })).toBe(0);
    expect(
      historyPositionDelta({ scope, index: 0 }, { scope, index: HISTORY_ENTRY_POSITION_MAX }),
    ).toBe(HISTORY_ENTRY_POSITION_MAX);
  });

  it('does not infer distance across scopes or unknown history entries', () => {
    expect(historyPositionDelta({ scope, index: 10 }, { scope: otherScope, index: 3 })).toBeNull();
    expect(historyEntryPosition(null)).toBeNull();
    expect(historyEntryPosition({ laicaiEntryId: key })).toBeNull();
    expect(historyPositionDelta(null, { scope, index: 0 })).toBeNull();
  });

  it('advances from actual current position, never a caller-supplied older state', () => {
    window.history.replaceState({ laicaiEntryId: key, ...state(9) }, '', '/?page=market');
    const supplied = {
      laicaiEntryId: 'bad',
      laicaiEntryPosition: { scope: otherScope, index: 99 },
      other: 'keep',
    };
    const length = window.history.length;
    pushHistoryEntry('/?page=strategies', supplied);
    expect(historyEntryPosition(window.history.state)).toEqual({ scope, index: 10 });
    expect(historyEntryKey(window.history.state)).not.toBe(key);
    expect(window.history.state.other).toBe('keep');
    expect(supplied.laicaiEntryPosition).toEqual({ scope: otherScope, index: 99 });
    expect(window.history.length).toBe(length + 1);
  });

  it('keeps distinct positions and identities for consecutive identical URLs', () => {
    const url = '/?page=market';
    window.history.replaceState({ laicaiEntryId: key, ...state(1) }, '', url);
    pushHistoryEntry(url);
    const second = historyEntryKey(window.history.state);
    expect(historyEntryPosition(window.history.state)).toEqual({ scope, index: 2 });
    pushHistoryEntry(url);
    expect(historyEntryKey(window.history.state)).not.toBe(second);
    expect(historyEntryPosition(window.history.state)).toEqual({ scope, index: 3 });
  });

  it('starts a fresh scope for an unknown actual entry even when supplied state has a position', () => {
    window.history.replaceState({ other: 'actual' }, '', '/?page=market');
    pushHistoryEntry('/?page=strategies', {
      laicaiEntryPosition: { scope, index: 20 },
      other: 'supplied',
    });
    const position = historyEntryPosition(window.history.state)!;
    expect(position.scope).not.toBe(scope);
    expect(position.index).toBe(1);
    expect(window.history.state.other).toBe('supplied');
  });

  it('refuses overflow without wrapping, pushing, or altering the current entry', () => {
    const before = { laicaiEntryId: key, ...state(HISTORY_ENTRY_POSITION_MAX), draft: 'keep' };
    window.history.replaceState(before, '', '/?page=strategies');
    const length = window.history.length;
    expect(() => pushHistoryEntry('/?page=market')).toThrow('HISTORY_ENTRY_POSITION_OVERFLOW');
    expect(window.history.state).toEqual(before);
    expect(window.location.search).toBe('?page=strategies');
    expect(window.history.length).toBe(length);
  });

  it('only gives a confirmed new native fragment the previous position plus one', () => {
    window.history.replaceState(
      {
        laicaiEntryId: key,
        ...state(40),
        laicaiEntryScroll: 100,
        laicaiEntryScrollKey: key,
        other: 'keep',
      },
      '',
      '/?page=market#sources',
    );
    const length = window.history.length;
    const previous = { scope: otherScope, index: 7 };
    const next = replaceFragmentHistoryEntry(previous);
    expect(historyEntryPosition(window.history.state)).toEqual({ scope: otherScope, index: 8 });
    expect(window.history.state).toEqual({
      laicaiEntryId: next,
      laicaiEntryPosition: { scope: otherScope, index: 8 },
      other: 'keep',
    });
    expect(window.history.length).toBe(length);
    expect(previous).toEqual({ scope: otherScope, index: 7 });
  });

  it('drops inherited position when rekeying a native fragment without a confirmed predecessor', () => {
    window.history.replaceState(
      { laicaiEntryId: key, ...state(40), other: 'keep' },
      '',
      '/?page=market#sources',
    );
    const next = replaceFragmentHistoryEntry();
    expect(window.history.state).toEqual({ laicaiEntryId: next, other: 'keep' });
    expect(historyEntryPosition(window.history.state)).toBeNull();
  });

  it('does not partially replace a fragment on overflow or an invalid explicit predecessor', () => {
    const before = { laicaiEntryId: key, ...state(4), other: 'keep' };
    window.history.replaceState(before, '', '/?page=market#sources');
    const length = window.history.length;
    expect(() => replaceFragmentHistoryEntry({ scope, index: HISTORY_ENTRY_POSITION_MAX })).toThrow(
      'HISTORY_ENTRY_POSITION_OVERFLOW',
    );
    expect(() => replaceFragmentHistoryEntry({ scope: 'bad', index: 4 })).toThrow(
      'HISTORY_ENTRY_POSITION_INVALID',
    );
    expect(window.history.state).toEqual(before);
    expect(window.history.length).toBe(length);
  });
});

describe('native fragment identity boundaries', () => {
  const key = '11111111-1111-4111-8111-111111111111';
  const other = '22222222-2222-4222-8222-222222222222';
  const href = new URL('/?page=market', window.location.href).href;

  it.each([
    ['missing state', '#sources', null, true],
    ['invalid state', '#sources', { laicaiEntryId: 'invalid' }, true],
    ['inherited key', '#sources', { laicaiEntryId: key }, true],
    ['distinct entry', '#sources', { laicaiEntryId: other }, false],
    ['identical URL', '', { laicaiEntryId: key }, false],
    ['empty fragment', '#', { laicaiEntryId: key }, true],
  ] as const)(
    'classifies %s without confusing distinct history entries',
    (_, suffix, state, expected) => {
      expect(isNativeFragmentEntry({ href, key }, href + suffix, state)).toBe(expected);
    },
  );

  it.each([
    '/?page=strategies#sources',
    '/other?page=market#sources',
    'https://example.invalid/?page=market#sources',
  ])('does not treat a different application location as a native fragment: %s', (next) => {
    expect(
      isNativeFragmentEntry({ href, key }, new URL(next, href).href, { laicaiEntryId: key }),
    ).toBe(false);
  });

  it('recognizes fragment removal without discarding a distinct traversal key', () => {
    expect(
      isNativeFragmentEntry({ href: href + '#sources', key }, href, { laicaiEntryId: key }),
    ).toBe(true);
    expect(
      isNativeFragmentEntry({ href: href + '#sources', key }, href, { laicaiEntryId: other }),
    ).toBe(false);
  });

  it('rekeys only the current native entry, discarding inherited entry position but keeping unrelated state', () => {
    window.history.replaceState(
      {
        laicaiEntryId: key,
        laicaiEntryScroll: 320,
        laicaiEntryScrollKey: key,
        laicaiPageScroll: { strategies: 900 },
        other: 'keep',
      },
      '',
      href + '#sources',
    );
    const length = window.history.length;
    const next = replaceFragmentHistoryEntry();
    expect(next).not.toBe(key);
    expect(historyEntryKey(window.history.state)).toBe(next);
    expect(window.history.state).toEqual({
      laicaiEntryId: next,
      laicaiPageScroll: { strategies: 900 },
      other: 'keep',
    });
    expect(window.location.href).toBe(href + '#sources');
    expect(window.history.length).toBe(length);
  });
});
