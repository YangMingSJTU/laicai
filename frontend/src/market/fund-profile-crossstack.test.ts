import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';
import { FUND_PROFILE_ID, parseFundProfile, type FundProfileBatch } from './fund-profile-api';

function capture(file: string, name: string): unknown[] {
  const xml = new DOMParser().parseFromString(
    readFileSync(resolve(process.cwd(), '../artifacts', file), 'utf8'),
    'application/xml',
  );
  expect(xml.querySelector('parsererror')).toBeNull();
  for (const suite of xml.querySelectorAll('testsuite')) {
    for (const key of ['failures', 'errors', 'skipped'])
      expect(Number(suite.getAttribute(key))).toBe(0);
  }
  return Array.from(xml.querySelectorAll(`property[name="${name}"]`)).map((node) =>
    JSON.parse(node.getAttribute('value')!),
  );
}
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value !== null && typeof value === 'object')
    return `{${Object.entries(value)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([key, item]) => `${JSON.stringify(key)}:${canonical(item)}`)
      .join(',')}}`;
  return JSON.stringify(value);
}

it.skipIf(process.env.LAICAI_FUND_PROFILE_CROSSSTACK !== '1')(
  'parses four normal-writer PG profile DTOs and preserves the actual official source batch',
  () => {
    const records = capture(
      'fund-profiles-decimal-owned-pg-20261019.xml',
      'fund_profile_public_dto',
    ) as {
      path: string;
      query: Record<string, string>;
      payload: unknown;
    }[];
    const sources = capture(
      'fund-profile-source-live-v3-20261019.xml',
      'fund_profile_source_batch',
    ) as FundProfileBatch[];
    expect(records).toHaveLength(4);
    expect(sources).toHaveLength(1);
    const source = sources[0];
    expect(source.report.received_at).toMatch(/^2026-10-19T\d{2}:\d{2}:\d{2}\.\d{6}Z$/);
    expect(source.contract).toBe('fund-profile/v1');
    expect(source.report.document_sha256).toBe(
      'c58a800bd564014e2d49826a0e9ccd965fdee8333a37f138e41442ad71dfe0ad',
    );
    let unavailable = 0,
      real = 0,
      exactCapturedSource = 0;
    for (const record of records) {
      expect(record.path).toBe(`/api/v1/instruments/${FUND_PROFILE_ID}/profile`);
      expect(record.query).toEqual({});
      const result = parseFundProfile(record.payload, FUND_PROFILE_ID);
      if (result.data_mode === 'unavailable') {
        unavailable++;
        expect(result.quality.reason_code).toBe('PROFILE_NOT_COLLECTED');
        continue;
      }
      real++;
      const { snapshot_id, ...batch } = result.summary;
      expect(snapshot_id).toBe(createHash('sha256').update(canonical(batch), 'utf8').digest('hex'));
      expect(batch.report.received_at.slice(0, 10)).toBe('2026-10-19');
      expect({
        ...batch,
        report: { ...batch.report, received_at: source.report.received_at },
      }).toEqual(source);
      if (batch.report.received_at === source.report.received_at) exactCapturedSource++;
      expect(result.as_of).toBe('2026-06-30');
      expect(result.summary).toHaveProperty('fee_effective_from', null);
      expect(batch.net_assets_cny).toBe('94872183996.40');
    }
    expect({ unavailable, real, exactCapturedSource }).toEqual({
      unavailable: 1,
      real: 3,
      exactCapturedSource: 1,
    });
  },
);
