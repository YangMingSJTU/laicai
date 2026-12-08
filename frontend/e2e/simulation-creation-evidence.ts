import { createHash } from 'node:crypto';
export const CREATION_ORIGIN = 'http://127.0.0.1:24186';
export const bodyHash = (value: Uint8Array | string) =>
  createHash('sha256').update(value).digest('hex');
export type CreationResponseEvidence = {
  id: number;
  phase: string;
  method: string;
  url: string;
  resource_type: string;
  request_body: string | null;
  started_at: string;
  finished_at: string | null;
  status: number | null;
  headers: { name: string; value: string }[];
  planned_status: number | null;
  planned_sha256: string | null;
  capture: 'pending' | 'actual_body' | 'failed';
  body_file: string | null;
  body_bytes: number | null;
  body_sha256: string | null;
};
/** Planned fixture hashes never substitute for an actual Playwright body. */
export function verifyCreationBody(
  row: CreationResponseEvidence,
  bytes: Buffer,
  assets: Record<string, string>,
) {
  const url = new URL(row.url);
  const headers = Object.fromEntries(
    row.headers.map((header) => [header.name.toLowerCase(), header.value]),
  );
  const require = (value: unknown) => {
    if (!value) throw new Error('INVALID_CREATION_BROWSER_BODY');
  };
  require(url.origin === CREATION_ORIGIN && !url.username && !url.password && !url.hash);
  require(Number.isSafeInteger(row.id) && row.id > 0 && row.body_file === `bodies/${row.id}.bin`);
  require(row.capture === 'actual_body' && row.finished_at !== null && row.body_file !== null);
  require(bytes.length > 0 && bytes.length <= 4 * 1024 * 1024 && row.body_bytes === bytes.length);
  require(
    row.body_sha256 === bodyHash(bytes) &&
      row.body_sha256 === row.planned_sha256 &&
      row.status === row.planned_status,
  );
  require(Date.parse(row.started_at) <= Date.parse(row.finished_at!));
  if (url.pathname.startsWith('/api/')) {
    require(
      [200, 201, 503].includes(row.status!) &&
        headers['cache-control'] === 'no-store' &&
        headers['x-content-type-options'] === 'nosniff',
    );
    require(/^application\/json(?:;\s*charset=utf-8)?$/i.test(headers['content-type'] ?? ''));
    JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  } else {
    require(row.method === 'GET' && row.status === 200 && assets[url.pathname] === row.body_sha256);
  }
}
