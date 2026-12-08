import { closed, instrumentId, object, text, utc, type LocalFavorite } from '../local-ai/contract';
import { validRuntime, type RuntimeId } from '../ai-connection/provider-preference';

export const CONFIG_FILE_LIMIT = 128 * 1024;
export const CONFIG_WATCHLIST_LIMIT = 100;
export type ThemePreference = 'system' | 'light' | 'dark';
export type PersonalConfig = {
  format: 'laicai-personal-config';
  version: 1 | 2;
  exported_at: string;
  appearance: { theme: ThemePreference };
  watchlist: LocalFavorite[];
  ai?: { runtime: RuntimeId };
};
export class PersonalConfigError extends Error {
  constructor(public code: 'format' | 'version' | 'size' | 'encoding') {
    super('PERSONAL_CONFIG_INVALID');
  }
}
function invalid(): never {
  throw new PersonalConfigError('format');
}

/** This allowlist is also the export boundary: runtime credentials and cached facts never enter it. */
export function validatePersonalConfig(value: unknown): PersonalConfig {
  if (!object(value) || value.format !== 'laicai-personal-config') invalid();
  if (value.version !== 1 && value.version !== 2) throw new PersonalConfigError('version');
  if (
    !closed(value, [
      'format',
      'version',
      'exported_at',
      'appearance',
      'watchlist',
      ...(value.version === 2 ? ['ai'] : []),
    ])
  )
    invalid();
  let ai: { runtime: RuntimeId } | undefined;
  if (value.version === 2) {
    if (!object(value.ai) || !closed(value.ai, ['runtime']) || !validRuntime(value.ai.runtime))
      invalid();
    ai = { runtime: value.ai.runtime };
  }
  if (
    !utc(value.exported_at) ||
    !object(value.appearance) ||
    !closed(value.appearance, ['theme']) ||
    !['system', 'light', 'dark'].includes(value.appearance.theme as string) ||
    !Array.isArray(value.watchlist) ||
    value.watchlist.length > CONFIG_WATCHLIST_LIMIT
  )
    invalid();
  const rows = value.watchlist;
  if (
    !rows.every(
      (row: unknown) =>
        object(row) &&
        closed(row, ['instrument_id', 'name', 'added_at']) &&
        instrumentId(row.instrument_id) &&
        text(row.name, 120) &&
        utc(row.added_at),
    ) ||
    new Set(rows.map((row) => row.instrument_id)).size !== rows.length
  )
    invalid();
  return {
    format: 'laicai-personal-config',
    version: value.version,
    exported_at: value.exported_at as string,
    appearance: { theme: value.appearance.theme as ThemePreference },
    watchlist: rows.map((row) => ({
      instrument_id: row.instrument_id,
      name: row.name,
      added_at: row.added_at,
    })),
    ...(ai ? { ai } : {}),
  };
}

export function parsePersonalConfig(source: string): PersonalConfig {
  if (new TextEncoder().encode(source).byteLength > CONFIG_FILE_LIMIT)
    throw new PersonalConfigError('size');
  let value: unknown;
  try {
    value = JSON.parse(source);
  } catch {
    return invalid();
  }
  // JSON.parse silently accepts duplicate keys, even when their spellings use escapes.
  const stack: { object: boolean; keys: Set<string>; expectingKey: boolean }[] = [];
  for (let i = 0; i < source.length; i++) {
    const token = source[i];
    if (token === '"') {
      const start = i++;
      for (; i < source.length; i++) {
        if (source[i] === '\\') i++;
        else if (source[i] === '"') break;
      }
      const current = stack.at(-1);
      if (current?.object && current.expectingKey) {
        const key = JSON.parse(source.slice(start, i + 1)) as string;
        if (current.keys.has(key)) invalid();
        current.keys.add(key);
        current.expectingKey = false;
      }
    } else if (token === '{' || token === '[') {
      stack.push({ object: token === '{', keys: new Set(), expectingKey: token === '{' });
      if (stack.length > 8) invalid();
    } else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.expectingKey = true;
  }
  return validatePersonalConfig(value);
}

export async function readPersonalConfigFile(file: File): Promise<PersonalConfig> {
  if (file.size > CONFIG_FILE_LIMIT) throw new PersonalConfigError('size');
  const bytes = await file.arrayBuffer();
  if (bytes.byteLength > CONFIG_FILE_LIMIT) throw new PersonalConfigError('size');
  let source: string;
  try {
    source = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    throw new PersonalConfigError('encoding');
  }
  return parsePersonalConfig(source);
}

export function serializePersonalConfig(
  theme: ThemePreference,
  watchlist: LocalFavorite[],
  now = new Date(),
  runtime: RuntimeId = 'codex',
): string {
  const config = validatePersonalConfig({
    format: 'laicai-personal-config',
    version: 2,
    exported_at: now.toISOString(),
    appearance: { theme },
    watchlist,
    ai: { runtime },
  });
  const source = JSON.stringify(config, null, 2) + '\n';
  if (new TextEncoder().encode(source).byteLength > CONFIG_FILE_LIMIT)
    throw new PersonalConfigError('size');
  return source;
}

export function configErrorMessage(error: unknown): string {
  if (!(error instanceof PersonalConfigError)) return '无法读取配置文件，请重新选择文件。';
  return {
    format: '配置内容不完整或包含不支持的字段，请使用来财导出的 JSON 文件。',
    version: '暂不支持这个配置版本，现有配置未修改。',
    size: '配置文件不能超过 128 KiB，观察列表最多支持 100 个标的。',
    encoding: '文件不是有效的 UTF-8 JSON，请重新导出。',
  }[error.code];
}
