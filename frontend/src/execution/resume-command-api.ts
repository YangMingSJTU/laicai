import { apiFetch } from '../platform/api-fetch';
import { accountScopeMatches, type AccountDetail, type AccountScope } from './accounts-api';

export type ResumeCommandIdentity = {
  account: AccountDetail;
  scope: AccountScope;
  checkId: string;
  key: string;
};
export type ResumeCommandReceipt = {
  contract: 'simulation-resume-command/v1';
  account_id: string;
  instrument_id: string;
  data_mode: AccountScope;
  expected_revision: number;
  check_id: string;
  idempotency_key: string;
  status: 'found' | 'not_found';
  result: null | {
    fact_id: string;
    revision: number;
    state_hash: string;
    binding_hash: string;
    processed_at: string;
  };
};
export class ResumeCommandError extends Error {
  constructor(public status = 0) {
    super('RESUME_COMMAND_UNCONFIRMED');
  }
}
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const closed = (value: Record<string, unknown>, keys: string[]) =>
  Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const instant = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}\+00:00$/.test(value) &&
  !value.startsWith('0000') &&
  Number.isFinite(Date.parse(value)) &&
  new Date(value).toISOString().slice(0, 19) === value.slice(0, 19);
const notBefore = (value: string, origin: string) => {
  if (value.slice(0, 19) !== origin.slice(0, 19)) return value.slice(0, 19) > origin.slice(0, 19);
  const parts = [value, origin].map((raw) => raw.match(/\.(\d+)/)?.[1] ?? '');
  const precision = Math.max(parts[0].length, parts[1].length);
  return parts[0].padEnd(precision, '0') >= parts[1].padEnd(precision, '0');
};

export function parseResumeCommand(value: unknown, original: ResumeCommandIdentity) {
  const { account, scope, checkId, key } = original;
  const revision = account.revision;
  const reject = () => {
    throw new ResumeCommandError();
  };
  if (typeof revision !== 'number') return reject();
  if (
    !accountScopeMatches(account, scope) ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(account.id) ||
    !Number.isInteger(revision) ||
    revision < 0 ||
    revision > 2_147_483_646 ||
    !hash(account.binding_hash) ||
    !hash(checkId) ||
    !/^[A-Za-z0-9_.:-]{8,128}$/.test(key) ||
    !object(value) ||
    !closed(value, [
      'contract',
      'account_id',
      'instrument_id',
      'data_mode',
      'expected_revision',
      'check_id',
      'idempotency_key',
      'status',
      'result',
    ]) ||
    value.contract !== 'simulation-resume-command/v1' ||
    value.account_id !== account.id ||
    value.instrument_id !== account.instrument_id ||
    value.data_mode !== scope ||
    value.expected_revision !== revision ||
    value.check_id !== checkId ||
    value.idempotency_key !== key
  )
    reject();
  if (!object(value)) return reject();
  if (value.status === 'not_found' && value.result === null) return value as ResumeCommandReceipt;
  if (
    value.status !== 'found' ||
    !object(value.result) ||
    !closed(value.result, ['fact_id', 'revision', 'state_hash', 'binding_hash', 'processed_at']) ||
    !hash(value.result.fact_id) ||
    value.result.revision !== revision + 1 ||
    !hash(value.result.state_hash) ||
    value.result.binding_hash !== account.binding_hash ||
    !instant(value.result.processed_at) ||
    !notBefore(value.result.processed_at, account.created_at)
  )
    return reject();
  return value as ResumeCommandReceipt;
}

export async function getResumeCommand(original: ResumeCommandIdentity, signal: AbortSignal) {
  const { account, scope, checkId, key } = original;
  // Reuse the same parser for local identity admission before initiating any read.
  parseResumeCommand(
    {
      contract: 'simulation-resume-command/v1',
      account_id: account.id,
      instrument_id: account.instrument_id,
      data_mode: scope,
      expected_revision: account.revision,
      check_id: checkId,
      idempotency_key: key,
      status: 'not_found',
      result: null,
    },
    original,
  );
  const params = new URLSearchParams({
    scope,
    expected_revision: String(account.revision),
    check_id: checkId,
  });
  const response = await apiFetch(
    `/api/v1/simulations/accounts/${encodeURIComponent(account.id)}/resume-commands/${encodeURIComponent(key)}?${params}`,
    { cache: 'no-store', signal },
  );
  if (!response.ok) throw new ResumeCommandError(response.status);
  if (
    response.headers.get('content-type') !== 'application/json' ||
    response.headers.get('cache-control') !== 'no-store' ||
    response.headers.get('x-content-type-options') !== 'nosniff'
  )
    throw new ResumeCommandError();
  return parseResumeCommand(await response.json(), original);
}
