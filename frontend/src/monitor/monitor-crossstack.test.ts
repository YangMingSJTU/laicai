import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';
import { parseMonitorReceipt, parseMonitorSnapshot, validMonitorCommand } from './monitor-api';

// Explicit opt-in: the supplied artifact must contain actual backend-generated public bodies.
// Closed UI fixtures and this file's default skip are not normal HTTP acceptance evidence.
it.skipIf(!process.env.LAICAI_MONITOR_CROSSSTACK_FILE)(
  'admits collected backend public monitor and command bodies through the production boundary',
  () => {
    const artifact = JSON.parse(
      readFileSync(process.env.LAICAI_MONITOR_CROSSSTACK_FILE!, 'utf8'),
    ) as {
      snapshots: unknown[];
      commands: { request: unknown; receipt: unknown }[];
    };
    expect(artifact.snapshots.length).toBeGreaterThan(0);
    for (const snapshot of artifact.snapshots) parseMonitorSnapshot(snapshot);
    expect(artifact.commands.length).toBeGreaterThan(0);
    for (const entry of artifact.commands) {
      expect(validMonitorCommand(entry.request)).toBe(true);
      if (!validMonitorCommand(entry.request)) throw new Error('Collected command is invalid');
      parseMonitorReceipt(entry.receipt, entry.request);
    }
  },
);
