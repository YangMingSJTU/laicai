import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';
import { FUND_PROFILE_ID } from './fund-profile-api';
import { parseFundProfileRefresh } from './fund-profile-refresh-api';
import { parseScansResponse } from '../platform/scans-api';
import { validScanEvidence } from '../platform/incident-api';
import { createHash } from 'node:crypto';

it.skipIf(process.env.LAICAI_FUND_PROFILE_REFRESH_CROSSSTACK !== '1')(
  'parses every captured owned-PG refresh HTTP DTO without turning old scans into collection success',
  () => {
    const path =
      process.env.LAICAI_FUND_PROFILE_REFRESH_JUNIT ??
      'profile-refresh-owned-pg-final-20261019.xml';
    if (!/^[a-z0-9-]+\.xml$/.test(path)) throw new Error('INVALID_CAPTURE_NAME');
    const xml = new DOMParser().parseFromString(
      readFileSync(resolve(process.cwd(), '../artifacts', path), 'utf8'),
      'application/xml',
    );
    expect(xml.querySelector('parsererror')).toBeNull();
    for (const suite of xml.querySelectorAll('testsuite'))
      for (const key of ['failures', 'errors', 'skipped'])
        expect(Number(suite.getAttribute(key))).toBe(0);
    const values = [
      ...xml.querySelectorAll('property[name="fund_profile_refresh_public_dto"]'),
    ].map((node) =>
      parseFundProfileRefresh(JSON.parse(node.getAttribute('value')!), FUND_PROFILE_ID),
    );
    expect(values).toHaveLength(8);
    expect(values.map((v) => [v.state, v.outcome])).toEqual([
      ['not_recorded', null],
      ['overdue', 'published'],
      ['overdue', 'unchanged'],
      ['overdue', 'failed'],
      ['disabled', 'failed'],
      ['scheduled', 'published'],
      ['retry_wait', 'failed'],
      ['in_progress', 'in_progress'],
    ]);
    expect(values[2].snapshot_id).toBe(values[1].snapshot_id);
    expect(values[3].last_success_at).toBe(values[2].last_success_at);
    expect(values[4].last_success_at).toBe(values[2].last_success_at);
    expect(values[2].last_success_at).not.toBe(values[1].last_success_at);
    expect(values[3].reason_code).toBe('PROFILE_SOURCE_REJECTED');
    expect(values[4].collection_enabled).toBe(false);
    expect(values[7].consecutive_failures).toBe(0);
    const captured = (name: string) =>
      [...xml.querySelectorAll(`property[name="${name}"]`)].map((node) =>
        JSON.parse(node.getAttribute('value')!),
      );
    const scanDtos = captured('fund_profile_refresh_scan_dto');
    expect(scanDtos).toHaveLength(1);
    const scanned = parseScansResponse(scanDtos[0], 'real');
    expect(scanned.coverage).toHaveLength(12);
    expect(scanned.worker_mode).toBe('research_only');
    const item = scanned.items.find((entry) => entry.key === 'fund_profiles')!;
    expect(item).toMatchObject({ state: 'fresh', outcome: 'returned', execution_scope: 'real' });
    expect(scanned.items.find((entry) => entry.key === 'fund_distributions')).toMatchObject({
      state: 'disabled',
      last_scan: null,
    });
    const findings = captured('fund_profile_refresh_scan_finding');
    expect(findings).toHaveLength(1);
    const finding = findings[0];
    expect(Object.keys(finding).sort()).toEqual([
      'binding',
      'snapshot',
      'source_occurred_at',
      'state',
    ]);
    expect(finding.binding).toEqual({
      source_scope: 'real',
      source_type: 'scan',
      source_key: 'fund_profiles',
      source_id: createHash('sha256').update('incident-source/v1:scan:fund_profiles').digest('hex'),
      instrument_id: null,
    });
    expect(finding.state).toBe('recovered');
    expect(Object.keys(finding.snapshot).sort()).toEqual(['monitor', 'scan', 'task']);
    expect(finding.snapshot.task).toBeNull();
    expect(finding.snapshot.monitor).toBeNull();
    expect(validScanEvidence(finding.snapshot.scan, scanned.checked_at)).toBe(true);
    expect(finding.snapshot.scan.item).toEqual(item);
    expect(finding.snapshot.scan.record_fingerprint).toMatch(/^[a-f0-9]{64}$/);
    expect(finding.source_occurred_at).toBe(item.last_scan);
    // This is a source Finding, not a persisted incident/event or continuous Worker proof.
  },
);
