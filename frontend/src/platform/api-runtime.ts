import { apiFetch } from './api-fetch';
export const EXPECTED_API_SCHEMA = '0052_intraday_clock_skew';

export type ApiRuntime = {
  contract: 'local-runtime/v2';
  schema_revision: string;
  source_fingerprint: string;
  database_target_fingerprint: string;
  access_policy_fingerprint: string;
  api_instance_id: string;
  started_at: string;
  scope: 'api_process';
};

export class ApiRuntimeError extends Error {
  constructor(readonly code: 'UNAVAILABLE' | 'INVALID_RESPONSE') {
    super(code);
    this.name = 'ApiRuntimeError';
  }
}

const invalid = () => new ApiRuntimeError('INVALID_RESPONSE');
const hash = (value: unknown): value is string =>
  typeof value === 'string' && value.length === 64 && /^[0-9a-f]{64}$/.test(value);
function utc(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value === value.trim() &&
    /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) &&
    !value.startsWith('0000') &&
    Number.isFinite(Date.parse(value)) &&
    new Date(`${value.slice(0, 19)}Z`).toISOString().slice(0, 19) === value.slice(0, 19)
  );
}

export function parseApiRuntime(value: unknown): ApiRuntime {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw invalid();
  const item = value as Record<string, unknown>;
  const keys = [
    'contract',
    'schema_revision',
    'source_fingerprint',
    'database_target_fingerprint',
    'access_policy_fingerprint',
    'api_instance_id',
    'started_at',
    'scope',
  ];
  if (
    Object.keys(item).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(item, key)) ||
    item.contract !== 'local-runtime/v2' ||
    item.scope !== 'api_process' ||
    typeof item.schema_revision !== 'string' ||
    item.schema_revision !== item.schema_revision.trim() ||
    !/^\d{4}_[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/.test(item.schema_revision) ||
    !hash(item.source_fingerprint) ||
    !hash(item.database_target_fingerprint) ||
    !hash(item.access_policy_fingerprint) ||
    typeof item.api_instance_id !== 'string' ||
    item.api_instance_id.length !== 36 ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(item.api_instance_id) ||
    !utc(item.started_at)
  )
    throw invalid();
  return { ...item } as ApiRuntime;
}

const checkAbort = (signal?: AbortSignal) => {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
};

export async function getApiRuntime(signal?: AbortSignal): Promise<ApiRuntime> {
  checkAbort(signal);
  let response: Response;
  try {
    response = await apiFetch('/api/v1/runtime', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    checkAbort(signal);
    throw new ApiRuntimeError('UNAVAILABLE');
  }
  checkAbort(signal);
  if (response.status !== 200) throw new ApiRuntimeError('UNAVAILABLE');
  if (
    response.redirected ||
    !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
  )
    throw invalid();
  let value: unknown;
  try {
    const body = await response.text();
    checkAbort(signal);
    if (body.length > 8192) throw invalid();
    value = JSON.parse(body);
  } catch {
    checkAbort(signal);
    throw invalid();
  }
  return parseApiRuntime(value);
}
