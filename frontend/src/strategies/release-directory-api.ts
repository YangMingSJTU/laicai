import { apiFetch } from '../platform/api-fetch';
import { isStrategyRelease, type Release } from './api';
import type { BacktestRun } from './backtest-api';
import { parseFocusedRelease } from './release-focus-api';

export type ReleaseDirectoryRequest = { context: string; cursor?: string };
type Identity = {
  release_id: string;
  instrument_id: string;
  scope: 'real' | 'fixture';
  config_hash: string;
  code_hash: string;
};
type DirectoryPage<T> = Identity & {
  contract: string;
  checked_at: string;
  context: string;
  total_count: number;
  next_cursor: string | null;
  items: T[];
};
export type ReleaseAccount = {
  account_id: string;
  name: string;
  instrument_id: string;
  scope: 'real' | 'fixture';
  currency: string;
  created_at: string;
  archived: boolean;
  release_archived: boolean;
  release: {
    id: string;
    version: number;
    algorithm_id: Release['config']['algorithm_id'];
    published_at: string;
    config_hash: string;
    code_hash: string;
  };
};
export type ReleaseAccountsPage = DirectoryPage<ReleaseAccount> & {
  contract: 'strategy-release-accounts/v1';
  include_archived: true;
  simulation_enabled: false;
};
export type ReleaseBacktestsPage = DirectoryPage<BacktestRun> & {
  contract: 'strategy-release-backtests/v1';
};
export type ReleaseDirectoryPage = ReleaseAccountsPage | ReleaseBacktestsPage;
type Kind = 'accounts' | 'backtests';
export class ReleaseDirectoryApiError extends Error {
  constructor(
    readonly code:
      | 'INVALID_OPTIONS'
      | 'INVALID_RESPONSE'
      | 'CONTEXT_CHANGED'
      | 'CONTEXT_INVALID'
      | 'CAPACITY_EXCEEDED'
      | 'UNAVAILABLE',
    readonly status = 0,
  ) {
    super('RELEASE_DIRECTORY_' + code);
    this.name = 'ReleaseDirectoryApiError';
  }
}
function fail(): never {
  throw new ReleaseDirectoryApiError('INVALID_RESPONSE', 502);
}
const exact = (value: unknown, keys: readonly string[]): value is Record<string, unknown> =>
  typeof value === 'object' &&
  value !== null &&
  !Array.isArray(value) &&
  Object.keys(value).length === keys.length &&
  keys.every((key) => Object.hasOwn(value, key));
const integer = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) >= 0;
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v);
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const currency = (v: unknown): v is string => typeof v === 'string' && /^[A-Z]{3}$/.test(v);
const text = (v: unknown, max: number): v is string =>
  typeof v === 'string' &&
  v.trim().length > 0 &&
  v.length <= max &&
  !Array.from(v).some(
    (character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127,
  );
const positiveDecimal = (v: unknown): v is string =>
  typeof v === 'string' && v.length <= 128 && /^\d+(?:\.\d+)?$/.test(v) && /[1-9]/.test(v);
export function releaseDirectoryMicros(v: unknown): bigint | null {
  if (typeof v !== 'string') return null;
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(v);
  if (!match || v.startsWith('0000')) return null;
  const base = Date.parse(match[1] + 'Z');
  return Number.isFinite(base) && new Date(base).toISOString().slice(0, 19) === match[1]
    ? BigInt(base) * 1000n + BigInt((match[2] ?? '').padEnd(6, '0'))
    : null;
}
function identity(release: Release): Identity {
  try {
    if (!isStrategyRelease(release)) throw new Error('INVALID_RELEASE');
    const instrumentId = release.config.instrument_ids[0];
    const scope = instrumentId.startsWith('TEST:') ? 'fixture' : 'real';
    parseFocusedRelease(release, { releaseId: release.id, instrumentId, scope });
    return {
      release_id: release.id,
      instrument_id: instrumentId,
      scope,
      config_hash: release.config_hash,
      code_hash: release.code_hash,
    };
  } catch {
    throw new ReleaseDirectoryApiError('INVALID_OPTIONS', 422);
  }
}
function canonical(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (typeof value === 'object' && value !== null)
    return (
      '{' +
      Object.keys(value)
        .sort()
        .map(
          (key) => JSON.stringify(key) + ':' + canonical((value as Record<string, unknown>)[key]),
        )
        .join(',') +
      '}'
    );
  return JSON.stringify(value);
}
function token(value: unknown): Record<string, unknown> {
  if (typeof value !== 'string' || value.length > 2048 || !/^[A-Za-z0-9_-]+$/.test(value)) fail();
  try {
    const binary = atob(value.replaceAll('-', '+').replaceAll('_', '/'));
    if (btoa(binary).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '') !== value) fail();
    const raw = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(
      Uint8Array.from(binary, (char) => char.charCodeAt(0)),
    );
    const parsed: unknown = JSON.parse(raw);
    if (
      typeof parsed !== 'object' ||
      parsed === null ||
      Array.isArray(parsed) ||
      canonical(parsed) !== raw
    )
      fail();
    return parsed as Record<string, unknown>;
  } catch {
    return fail();
  }
}
async function sha(value: string): Promise<string> {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, '0')).join('');
}
function context(value: unknown, kind: Kind, selected: Identity) {
  const parsed = token(value);
  const expected = { ...selected, ...(kind === 'accounts' ? { include_archived: true } : {}) };
  if (
    !exact(parsed, [
      'version',
      'kind',
      'database',
      'identity',
      'limit',
      'members_hash',
      'members_count',
    ]) ||
    parsed.version !== 1 ||
    parsed.kind !== `release_${kind}` ||
    !hash(parsed.database) ||
    !hash(parsed.members_hash) ||
    parsed.limit !== 20 ||
    !integer(parsed.members_count) ||
    !exact(parsed.identity, Object.keys(expected)) ||
    Object.entries(expected).some(
      ([key, item]) => (parsed.identity as Record<string, unknown>)[key] !== item,
    )
  )
    fail();
  return { total: parsed.members_count };
}
async function offset(value: unknown, contextValue: string, total: number) {
  const parsed = token(value);
  if (
    !exact(parsed, ['context_id', 'offset']) ||
    parsed.context_id !== (await sha(contextValue)) ||
    !integer(parsed.offset) ||
    parsed.offset === 0 ||
    parsed.offset % 20 !== 0 ||
    parsed.offset >= total
  )
    fail();
  return parsed.offset;
}
async function checkedRequest(release: Release, kind: Kind, request?: ReleaseDirectoryRequest) {
  const selected = identity(release);
  if (request === undefined) return { selected, start: 0 };
  try {
    if (
      !exact(request, request.cursor === undefined ? ['context'] : ['context', 'cursor']) ||
      typeof request.context !== 'string'
    )
      fail();
    const { total } = context(request.context, kind, selected);
    const start =
      request.cursor === undefined ? 0 : await offset(request.cursor, request.context, total);
    return { selected, start };
  } catch {
    throw new ReleaseDirectoryApiError('INVALID_OPTIONS', 422);
  }
}
const common = [
  'contract',
  'release_id',
  'instrument_id',
  'scope',
  'config_hash',
  'code_hash',
  'checked_at',
  'context',
  'total_count',
  'next_cursor',
  'items',
];
function itemId(item: ReleaseAccount | BacktestRun) {
  return 'account_id' in item ? item.account_id : item.id;
}
function descending(left: ReleaseAccount | BacktestRun, right: ReleaseAccount | BacktestRun) {
  const a = releaseDirectoryMicros(left.created_at);
  const b = releaseDirectoryMicros(right.created_at);
  return a !== null && b !== null && (a > b || (a === b && itemId(left) > itemId(right)));
}
function account(
  value: unknown,
  release: Release,
  selected: Identity,
  checked: bigint,
): value is ReleaseAccount {
  if (
    !exact(value, [
      'account_id',
      'name',
      'instrument_id',
      'scope',
      'currency',
      'created_at',
      'archived',
      'release_archived',
      'release',
    ])
  )
    return false;
  const published = releaseDirectoryMicros(release.published_at)!;
  const created = releaseDirectoryMicros(value.created_at);
  return (
    uuid(value.account_id) &&
    text(value.name, 80) &&
    value.instrument_id === selected.instrument_id &&
    value.scope === selected.scope &&
    currency(value.currency) &&
    created !== null &&
    created >= published &&
    created <= checked &&
    typeof value.archived === 'boolean' &&
    typeof value.release_archived === 'boolean' &&
    exact(value.release, [
      'id',
      'version',
      'algorithm_id',
      'published_at',
      'config_hash',
      'code_hash',
    ]) &&
    value.release.id === release.id &&
    value.release.version === release.version &&
    value.release.algorithm_id === release.config.algorithm_id &&
    releaseDirectoryMicros(value.release.published_at) === published &&
    value.release.config_hash === release.config_hash &&
    value.release.code_hash === release.code_hash
  );
}
function backtest(
  value: unknown,
  release: Release,
  selected: Identity,
  checked: bigint,
): value is BacktestRun {
  if (
    !exact(value, [
      'id',
      'release_id',
      'dataset_id',
      'status',
      'reason_code',
      'attempt',
      'report_id',
      'kind',
      'created_at',
      'updated_at',
      'data_mode',
      'instrument_id',
      'currency',
      'start_at',
      'end_at',
      'initial_cash',
    ])
  )
    return false;
  const created = releaseDirectoryMicros(value.created_at),
    updated = releaseDirectoryMicros(value.updated_at);
  const start = releaseDirectoryMicros(value.start_at),
    end = releaseDirectoryMicros(value.end_at);
  return (
    uuid(value.id) &&
    value.release_id === release.id &&
    text(value.dataset_id, 200) &&
    ['queued', 'running', 'retry_wait', 'succeeded', 'failed', 'cancelled'].includes(
      String(value.status),
    ) &&
    (value.reason_code === null ||
      (typeof value.reason_code === 'string' &&
        /^[A-Z][A-Z0-9_]{0,127}$/.test(value.reason_code))) &&
    integer(value.attempt) &&
    (value.report_id === null || hash(value.report_id)) &&
    (value.status === 'succeeded' ? value.report_id !== null : value.report_id === null) &&
    value.kind === 'historical_backtest' &&
    value.data_mode === selected.scope &&
    value.instrument_id === selected.instrument_id &&
    currency(value.currency) &&
    created !== null &&
    updated !== null &&
    created >= releaseDirectoryMicros(release.published_at)! &&
    created <= updated &&
    updated <= checked &&
    start !== null &&
    end !== null &&
    start <= end &&
    positiveDecimal(value.initial_cash)
  );
}
/** The same closed run admission for an exact reference, without a directory cursor. */
export function parseReleaseBacktestItem(
  value: unknown,
  release: Release,
  checkedAt: unknown,
): BacktestRun {
  const selected = identity(release);
  const checked = releaseDirectoryMicros(checkedAt);
  if (
    checked === null ||
    checked < releaseDirectoryMicros(release.published_at)! ||
    !backtest(value, release, selected, checked)
  )
    fail();
  return value;
}
async function parse(
  value: unknown,
  release: Release,
  kind: Kind,
  request?: ReleaseDirectoryRequest,
) {
  const { selected, start } = await checkedRequest(release, kind, request);
  if (
    !exact(value, [
      ...common,
      ...(kind === 'accounts' ? ['include_archived', 'simulation_enabled'] : []),
    ])
  )
    fail();
  if (
    value.contract !== `strategy-release-${kind}/v1` ||
    Object.entries(selected).some(([key, item]) => value[key] !== item)
  )
    fail();
  const checked = releaseDirectoryMicros(value.checked_at);
  if (checked === null || checked < releaseDirectoryMicros(release.published_at)!) fail();
  const details = context(value.context, kind, selected);
  if (request && value.context !== request.context) fail();
  if (
    !integer(value.total_count) ||
    value.total_count !== details.total ||
    !Array.isArray(value.items) ||
    value.items.length !== Math.min(20, value.total_count - start) ||
    value.total_count < start
  )
    fail();
  if (
    kind === 'accounts' &&
    (value.include_archived !== true || value.simulation_enabled !== false)
  )
    fail();
  const items: (ReleaseAccount | BacktestRun)[] = [];
  for (const item of value.items) {
    if (
      !(kind === 'accounts'
        ? account(item, release, selected, checked)
        : backtest(item, release, selected, checked))
    )
      fail();
    items.push(item);
  }
  if (
    new Set(items.map(itemId)).size !== items.length ||
    items.some((item, index) => index > 0 && !descending(items[index - 1], item))
  )
    fail();
  const next = start + items.length;
  if (next < value.total_count) {
    if (
      (await offset(value.next_cursor, value.context as string, value.total_count)) !== next ||
      value.next_cursor === request?.cursor
    )
      fail();
  } else if (value.next_cursor !== null) fail();
  return value;
}
export async function parseReleaseAccounts(
  value: unknown,
  release: Release,
  request?: ReleaseDirectoryRequest,
): Promise<ReleaseAccountsPage> {
  return (await parse(value, release, 'accounts', request)) as ReleaseAccountsPage;
}
export async function parseReleaseBacktests(
  value: unknown,
  release: Release,
  request?: ReleaseDirectoryRequest,
): Promise<ReleaseBacktestsPage> {
  return (await parse(value, release, 'backtests', request)) as ReleaseBacktestsPage;
}
/** Cross-page admission after each page's strict parser; never silently deduplicate. */
export function admitReleaseDirectoryPage<T extends ReleaseDirectoryPage>(
  pages: readonly T[],
  next: T,
  request?: ReleaseDirectoryRequest,
): T {
  if (!pages.length) {
    if (request?.cursor !== undefined) fail();
    return next;
  }
  const first = pages[0],
    previous = pages.at(-1)!;
  if (
    !request ||
    request.context !== first.context ||
    request.cursor !== previous.next_cursor ||
    previous.next_cursor === null ||
    next.context !== first.context ||
    next.total_count !== first.total_count ||
    next.contract !== first.contract ||
    next.release_id !== first.release_id ||
    next.scope !== first.scope ||
    next.instrument_id !== first.instrument_id ||
    next.config_hash !== first.config_hash ||
    next.code_hash !== first.code_hash ||
    releaseDirectoryMicros(next.checked_at)! < releaseDirectoryMicros(previous.checked_at)!
  )
    fail();
  const all: (ReleaseAccount | BacktestRun)[] = [
    ...pages.reduce<(ReleaseAccount | BacktestRun)[]>(
      (items, page) => [...items, ...page.items],
      [],
    ),
    ...next.items,
  ];
  if (
    new Set(all.map(itemId)).size !== all.length ||
    all.some((item, index) => index > 0 && !descending(all[index - 1], item)) ||
    all.length > next.total_count ||
    (next.next_cursor === null ? all.length !== next.total_count : all.length >= next.total_count)
  )
    fail();
  return next;
}
export const releaseDirectoryKey = (release: Release, kind: Kind) => {
  const selected = identity(release);
  return ['release-directory', kind, ...Object.values(selected)] as const;
};
function abort(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException('The read was aborted', 'AbortError');
}
async function get(
  release: Release,
  kind: Kind,
  request?: ReleaseDirectoryRequest,
  signal?: AbortSignal,
) {
  abort(signal);
  const { selected } = await checkedRequest(release, kind, request);
  abort(signal);
  const query = new URLSearchParams({
    scope: selected.scope,
    instrument_id: selected.instrument_id,
    limit: '20',
    ...(kind === 'accounts' ? { include_archived: 'true' } : {}),
    ...(request ?? {}),
  });
  let response: Response;
  try {
    response = await apiFetch(
      `/api/v1/strategies/releases/${encodeURIComponent(release.id)}/${kind}?${query}`,
      {
        method: 'GET',
        cache: 'no-store',
        redirect: 'error',
        headers: { Accept: 'application/json' },
        signal,
      },
    );
  } catch {
    abort(signal);
    throw new ReleaseDirectoryApiError('UNAVAILABLE');
  }
  abort(signal);
  if (response.status !== 200) {
    const code =
      response.status === 409
        ? 'CONTEXT_CHANGED'
        : response.status === 422
          ? 'CONTEXT_INVALID'
          : 'UNAVAILABLE';
    throw new ReleaseDirectoryApiError(code, response.status);
  }
  try {
    if (
      response.redirected ||
      !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
      !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
    )
      fail();
    const body = await response.text();
    abort(signal);
    if (new TextEncoder().encode(body).length > 8 * 1024 * 1024) fail();
    const value = await parse(JSON.parse(body) as unknown, release, kind, request);
    abort(signal);
    return value;
  } catch (error) {
    abort(signal);
    if (error instanceof ReleaseDirectoryApiError) throw error;
    return fail();
  }
}
export async function getReleaseAccounts(
  release: Release,
  request?: ReleaseDirectoryRequest,
  signal?: AbortSignal,
): Promise<ReleaseAccountsPage> {
  return (await get(release, 'accounts', request, signal)) as ReleaseAccountsPage;
}
export async function getReleaseBacktests(
  release: Release,
  request?: ReleaseDirectoryRequest,
  signal?: AbortSignal,
): Promise<ReleaseBacktestsPage> {
  return (await get(release, 'backtests', request, signal)) as ReleaseBacktestsPage;
}
