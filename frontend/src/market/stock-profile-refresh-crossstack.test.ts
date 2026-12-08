import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';
import { STOCK_PROFILE_ID } from './stock-profile-api';
import { parseStockProfileRefresh } from './stock-profile-refresh-api';

// An old successful capture is not evidence for the current collection epoch.
it.skipIf(process.env.LAICAI_STOCK_PROFILE_REFRESH_CROSSSTACK !== '1')(
  'rejects the frozen historical refresh namespace instead of presenting it as current',
  () => {
    const xml = new DOMParser().parseFromString(
      readFileSync(
        resolve(process.cwd(), '../artifacts/stock-profile-refresh-pg-final-20261020.xml'),
        'utf8',
      ),
      'application/xml',
    );
    expect(xml.querySelector('parsererror')).toBeNull();
    for (const suite of xml.querySelectorAll('testsuite'))
      for (const key of ['failures', 'errors', 'skipped'])
        expect(Number(suite.getAttribute(key))).toBe(0);
    const records = Array.from(
      xml.querySelectorAll('property[name="stock_profile_refresh_public_dto"]'),
    ).map((node) => JSON.parse(node.getAttribute('value')!) as { payload: unknown });
    expect(records.length).toBeGreaterThanOrEqual(7);
    for (const record of records)
      expect(() => parseStockProfileRefresh(record.payload, STOCK_PROFILE_ID)).toThrow(
        'INVALID_RESPONSE',
      );
  },
);
