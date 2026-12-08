export const PROMPT_VERSION = 'local-evidence-explanation/v1';
export const MAX_EVIDENCE_BYTES = 24 * 1024;
export const MAX_ANALYSIS_CHARS = 16000;

export type LocalAiEvidence = {
  contract: 'local-ai-evidence/v1';
  as_of: string;
  scope: string;
  rule_version: string;
  items: {
    instrument_id: string;
    name: string;
    facts: { label: string; value: string }[];
    reasons: string[];
    risks: string[];
  }[];
};
export type LocalModel = { name: string; digest: string };
export type LocalFavorite = { instrument_id: string; name: string; added_at: string };
export type LocalAiAnalysis = {
  contract: 'local-ai-analysis/v1';
  id: string;
  input_hash: string;
  cache_key: string;
  evidence: LocalAiEvidence;
  rule_version: string;
  model: LocalModel;
  prompt_version: typeof PROMPT_VERSION;
  created_at: string;
  text: string;
};

export const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
export const closed = (value: Record<string, unknown>, keys: string[]) =>
  Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
export const text = (value: unknown, max: number): value is string =>
  typeof value === 'string' &&
  value.trim().length > 0 &&
  value.length <= max &&
  !Array.from(value).some((character) => {
    const code = character.charCodeAt(0);
    return (code < 32 && ![9, 10, 13].includes(code)) || code === 127;
  });
export const utc = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) &&
  Number.isFinite(Date.parse(value)) &&
  new Date(value).toISOString().slice(0, 19) === value.slice(0, 19);
export const instrumentId = (value: unknown): value is string =>
  typeof value === 'string' && /^(?:STOCK|ETF|TEST):(?:SH|SZ)\.\d{6}$/.test(value);
export const digest = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
export const validModel = (value: unknown): value is LocalModel =>
  object(value) &&
  closed(value, ['name', 'digest']) &&
  typeof value.name === 'string' &&
  /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(value.name) &&
  !/(?:-cloud|:cloud)(?::[^/]*)?$/i.test(value.name) &&
  digest(value.digest);

export function validEvidence(value: unknown): value is LocalAiEvidence {
  return (
    object(value) &&
    closed(value, ['contract', 'as_of', 'scope', 'rule_version', 'items']) &&
    value.contract === 'local-ai-evidence/v1' &&
    utc(value.as_of) &&
    text(value.scope, 160) &&
    text(value.rule_version, 120) &&
    Array.isArray(value.items) &&
    value.items.length > 0 &&
    value.items.length <= 16 &&
    new Set(value.items.map((item: unknown) => (object(item) ? item.instrument_id : null))).size ===
      value.items.length &&
    value.items.every(
      (item: unknown) =>
        object(item) &&
        closed(item, ['instrument_id', 'name', 'facts', 'reasons', 'risks']) &&
        instrumentId(item.instrument_id) &&
        text(item.name, 120) &&
        Array.isArray(item.facts) &&
        item.facts.length <= 16 &&
        item.facts.every(
          (fact: unknown) =>
            object(fact) &&
            closed(fact, ['label', 'value']) &&
            text(fact.label, 80) &&
            text(fact.value, 300),
        ) &&
        [item.reasons, item.risks].every(
          (rows) =>
            Array.isArray(rows) &&
            rows.length <= 12 &&
            rows.every((row: unknown) => text(row, 500)),
        ),
    ) &&
    new TextEncoder().encode(canonical(value)).byteLength <= MAX_EVIDENCE_BYTES
  );
}

export function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (object(value))
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`)
      .join(',')}}`;
  if (
    value === null ||
    typeof value === 'string' ||
    typeof value === 'boolean' ||
    (typeof value === 'number' && Number.isFinite(value))
  )
    return JSON.stringify(value);
  throw new Error('LOCAL_AI_INVALID');
}

export async function sha256(value: string): Promise<string> {
  if (!globalThis.crypto?.subtle) throw new Error('LOCAL_AI_CRYPTO_UNAVAILABLE');
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export async function makeAnalysis(
  evidence: LocalAiEvidence,
  model: LocalModel,
  response: string,
): Promise<LocalAiAnalysis> {
  if (!validEvidence(evidence) || !validModel(model) || !text(response, MAX_ANALYSIS_CHARS))
    throw new Error('LOCAL_AI_INVALID');
  model = { ...model };
  const frozen = JSON.parse(canonical(evidence)) as LocalAiEvidence;
  const input_hash = await sha256(canonical(frozen));
  const cache_key = await sha256(
    canonical({
      input_hash,
      rule_version: frozen.rule_version,
      model,
      prompt_version: PROMPT_VERSION,
    }),
  );
  return {
    contract: 'local-ai-analysis/v1',
    id: crypto.randomUUID(),
    input_hash,
    cache_key,
    evidence: frozen,
    rule_version: frozen.rule_version,
    model: { ...model },
    prompt_version: PROMPT_VERSION,
    created_at: new Date().toISOString(),
    text: response,
  };
}

export async function validAnalysis(value: unknown): Promise<boolean> {
  // A boolean validator is asynchronous because persisted hashes are rederived.
  if (
    !object(value) ||
    !closed(value, [
      'contract',
      'id',
      'input_hash',
      'cache_key',
      'evidence',
      'rule_version',
      'model',
      'prompt_version',
      'created_at',
      'text',
    ]) ||
    value.contract !== 'local-ai-analysis/v1' ||
    typeof value.id !== 'string' ||
    !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(value.id) ||
    !digest(value.input_hash) ||
    !digest(value.cache_key) ||
    !validEvidence(value.evidence) ||
    !validModel(value.model) ||
    value.rule_version !== value.evidence.rule_version ||
    value.prompt_version !== PROMPT_VERSION ||
    !utc(value.created_at) ||
    !text(value.text, MAX_ANALYSIS_CHARS)
  )
    return false;
  const input_hash = await sha256(canonical(value.evidence));
  return (
    input_hash === value.input_hash &&
    (await sha256(
      canonical({
        input_hash,
        rule_version: value.rule_version,
        model: value.model,
        prompt_version: PROMPT_VERSION,
      }),
    )) === value.cache_key
  );
}
