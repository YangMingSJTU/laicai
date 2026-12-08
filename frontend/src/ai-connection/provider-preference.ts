export const RUNTIME_PREFERENCE_KEY = 'laicai.ai-runtime-preference.v1';
export const RUNTIMES = ['codex', 'antigravity', 'qoder'] as const;
export type RuntimeId = (typeof RUNTIMES)[number];
export const runtimeNames: Record<RuntimeId, string> = {
  codex: 'Codex',
  antigravity: 'Antigravity',
  qoder: 'Qoder',
};
export const validRuntime = (value: unknown): value is RuntimeId =>
  typeof value === 'string' && RUNTIMES.includes(value as RuntimeId);
const listeners = new Set<() => void>();
const notify = () => {
  for (const listener of listeners) {
    try {
      listener();
    } catch {
      /* A view cannot change a saved preference outcome. */
    }
  }
};
const changed = (event: StorageEvent) => {
  if (event.key !== RUNTIME_PREFERENCE_KEY && event.key !== null) return;
  try {
    if (event.storageArea !== null && event.storageArea !== window.localStorage) return;
  } catch {
    return;
  }
  notify();
};
/** Passive, non-secret preference only; never reads the connector's session/ticket key. */
export function runtimeSnapshot(): RuntimeId {
  try {
    const value = window.localStorage.getItem(RUNTIME_PREFERENCE_KEY);
    return validRuntime(value) ? value : 'codex';
  } catch {
    return 'codex';
  }
}
/** Exports must distinguish an absent preference from storage that cannot be read. */
export function readRuntimePreference(): RuntimeId {
  let value: string | null;
  try {
    value = window.localStorage.getItem(RUNTIME_PREFERENCE_KEY);
  } catch {
    throw new Error('AI_RUNTIME_PREFERENCE_READ_UNCONFIRMED');
  }
  if (value === null) return 'codex';
  if (!validRuntime(value)) throw new Error('AI_RUNTIME_PREFERENCE_INVALID');
  return value;
}
export function setRuntimePreference(value: RuntimeId) {
  if (!validRuntime(value)) throw new Error('AI_RUNTIME_INVALID');
  try {
    window.localStorage.setItem(RUNTIME_PREFERENCE_KEY, value);
  } catch {
    throw new Error('AI_RUNTIME_PREFERENCE_SAVE_UNCONFIRMED');
  }
  notify();
}
export function subscribeRuntimePreference(listener: () => void) {
  if (!listeners.size) window.addEventListener('storage', changed);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) window.removeEventListener('storage', changed);
  };
}
