import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { parseMonitorSnapshot } from './monitor-contract';

const directory = process.env.LAICAI_MONITOR_CLOCK_SKEW_SAMPLES;
it.skipIf(!directory)(
  'admits the actual backend v3 model dumps without changing original values',
  () => {
    for (const name of ['fresh', 'expired', 'clock-failure', 'denied']) {
      const original: unknown = JSON.parse(readFileSync(join(directory!, `${name}.body`), 'utf8'));
      expect(parseMonitorSnapshot(original)).toEqual(original);
    }
  },
);
