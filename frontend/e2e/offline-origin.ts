export function resolveOfflineOrigin(value = process.env.LAICAI_OFFLINE_E2E_PORT): string {
  if (value === undefined) return 'http://127.0.0.1:4174';
  if (typeof value !== 'string' || !/^41[0-9]{2}$/.test(value))
    throw new Error('INVALID_OFFLINE_E2E_PORT');
  return `http://127.0.0.1:${value}`;
}

export const OFFLINE_ORIGIN = resolveOfflineOrigin();
