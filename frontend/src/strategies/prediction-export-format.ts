import type { PredictionRow } from './prediction-api';

const COLUMNS = [
  'prediction_id',
  'release_id',
  'instrument_id',
  'kind',
  'data_mode',
  'as_of',
  'start_date',
  'end_date',
  'direction',
  'target_weight',
  'cash_weight',
  'status',
  'evaluation_id',
  'evaluation_version',
  'realized_return',
  'matched',
  'use_review',
  'unit',
];
const UNIT = 'price_return=ratio;weights=ratio';
const invalid = () => {
  throw new Error('PREDICTION_EXPORT_INVALID');
};
/** Original JSON value identity; reject getters, cycles, sparse arrays and numeric substitution. */
export function predictionExportCanonical(
  value: unknown,
  seen = new Set<object>(),
  depth = 0,
): string {
  if (depth > 64) return invalid();
  if (value === null || typeof value === 'string' || typeof value === 'boolean')
    return JSON.stringify(value);
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value) || Object.is(value, -0)) return invalid();
    return JSON.stringify(value);
  }
  if (typeof value !== 'object' || seen.has(value) || Object.getOwnPropertySymbols(value).length)
    return invalid();
  const entries = Object.getOwnPropertyDescriptors(value);
  seen.add(value);
  try {
    if (Array.isArray(value)) {
      if (
        Object.keys(entries).length !== value.length + 1 ||
        Object.keys(value).length !== value.length
      )
        return invalid();
      return (
        '[' +
        Array.from({ length: value.length }, (_, i) => {
          if (!Object.hasOwn(entries[i], 'value')) return invalid();
          return predictionExportCanonical(entries[i].value, seen, depth + 1);
        }).join(',') +
        ']'
      );
    }
    if (![Object.prototype, null].includes(Object.getPrototypeOf(value))) return invalid();
    return (
      '{' +
      Object.keys(entries)
        .sort()
        .map((key) => {
          const entry = entries[key];
          if (!entry.enumerable || !Object.hasOwn(entry, 'value')) return invalid();
          return (
            JSON.stringify(key) + ':' + predictionExportCanonical(entry.value, seen, depth + 1)
          );
        })
        .join(',') +
      '}'
    );
  } finally {
    seen.delete(value);
  }
}
const ascii = (value: unknown) =>
  predictionExportCanonical(value).replace(
    /[\u007f-\uffff]/g,
    (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'),
  );
export function predictionExportCsv(row: PredictionRow, asOf: string): string {
  const e = row.evaluation;
  const values: unknown[] = [
    row.id,
    row.release_id,
    row.instrument_id,
    row.kind,
    row.data_mode,
    asOf,
    row.start_date,
    row.end_date,
    row.direction,
    row.target_weight,
    row.cash_weight,
    row.status,
    e?.id,
    e?.version,
    e?.realized_return,
    e?.hit,
    ascii(row.use_review),
    UNIT,
  ];
  const field = (value: unknown) => {
    const text =
      value == null ? '' : typeof value === 'boolean' ? (value ? 'True' : 'False') : String(value);
    return /[",\r\n]/.test(text) ? '"' + text.replaceAll('"', '""') + '"' : text;
  };
  return '\ufeff' + COLUMNS.join(',') + '\r\n' + values.map(field).join(',') + '\r\n';
}
function strictJson(text: string): unknown {
  const value: unknown = JSON.parse(text),
    stack: { object: boolean; keys: Set<string>; key: boolean }[] = [];
  for (let i = 0; i < text.length; i++) {
    const token = text[i];
    if (token === '"') {
      const start = i++;
      for (; i < text.length; i++) {
        if (text[i] === '\\') i++;
        else if (text[i] === '"') break;
      }
      const current = stack.at(-1);
      if (current?.object && current.key) {
        const key = JSON.parse(text.slice(start, i + 1)) as string;
        if (current.keys.has(key)) return invalid();
        current.keys.add(key);
        current.key = false;
      }
    } else if (token === '{' || token === '[')
      stack.push({ object: token === '{', keys: new Set(), key: token === '{' });
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.key = true;
  }
  return value;
}
export function validatePredictionExport(
  bytes: Uint8Array,
  row: PredictionRow,
  context: string,
  asOf: string,
  format: 'json' | 'csv',
) {
  if (!bytes.length || bytes.length > 8 * 1024 * 1024) return invalid();
  const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
  if (format === 'csv') {
    if (text !== predictionExportCsv(row, asOf)) return invalid();
  } else {
    const expected = { report_context: context, as_of: asOf, unit: UNIT, record: row };
    if (predictionExportCanonical(strictJson(text)) !== predictionExportCanonical(expected))
      return invalid();
  }
}
