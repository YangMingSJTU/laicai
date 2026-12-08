import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';
import { parseStockProfile, STOCK_PROFILE_ID } from './stock-profile-api';

// Frozen historical HTTP bytes remain evidence of their original run. They are
// deliberately rejected by the current reader, never upgraded into v3 facts.
it.skipIf(process.env.LAICAI_STOCK_PROFILE_CROSSSTACK !== '1')(
  'rejects captured historical profile DTOs without rewriting their original evidence',
  () => {
    const xml = new DOMParser().parseFromString(
      readFileSync(
        resolve(process.cwd(), '../artifacts/stock-profile-semantics-http-pg-20261020.xml'),
        'utf8',
      ),
      'application/xml',
    );
    expect(xml.querySelector('parsererror')).toBeNull();
    for (const suite of xml.querySelectorAll('testsuite'))
      for (const key of ['failures', 'errors', 'skipped'])
        expect(Number(suite.getAttribute(key))).toBe(0);
    const records = Array.from(
      xml.querySelectorAll('property[name="stock_profile_public_dto"]'),
    ).map(
      (node) =>
        JSON.parse(node.getAttribute('value')!) as {
          path: string;
          query: object;
          payload: unknown;
        },
    );
    expect(records.length).toBeGreaterThanOrEqual(4);
    for (const record of records) {
      expect(record.path).toBe(`/api/v1/instruments/${STOCK_PROFILE_ID}/stock-profile`);
      expect(record.query).toEqual({});
      expect(() => parseStockProfile(record.payload, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    }
  },
);
