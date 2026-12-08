import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';
import { parseMonitorSnapshot } from './monitor-contract';

// Backend projector/model dumps only; not normal TCP, PG or live-source evidence.
it.skipIf(!process.env.LAICAI_MONITOR_V2_MODEL_SAMPLES)(
  'admits actual backend v2 projector/model samples without renewing their clocks',
  () => {
    const samples = JSON.parse(
      readFileSync(process.env.LAICAI_MONITOR_V2_MODEL_SAMPLES!, 'utf8'),
    ) as Record<string, unknown>;
    expect(Object.keys(samples).sort()).toEqual([
      'all_closed',
      'between',
      'empty',
      'failed',
      'fresh',
      'overdue',
    ]);
    for (const [name, value] of Object.entries(samples)) {
      const original = JSON.stringify(value);
      expect(parseMonitorSnapshot(value).contract, name).toBe('intraday-monitor/v2');
      expect(JSON.stringify(value), name).toBe(original);
    }
  },
);
