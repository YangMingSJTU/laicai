import { describe, expect, it } from 'vitest';
import {
  attachHostJournalRegistration,
  getHostJournalRegistration,
  readHostJournalRegistration,
} from './host-journal-export-registration';
const occurrence = 'a'.repeat(32);
describe('verified Blob metadata is separate from download bytes', () => {
  it.each([
    ['recorded', occurrence, { status: 'recorded', occurrence_id: occurrence }],
    ['unconfirmed', occurrence, { status: 'unconfirmed', occurrence_id: occurrence }],
    ['unconfirmed', null, { status: 'unconfirmed', occurrence_id: null }],
    ['disabled', null, { status: 'disabled', occurrence_id: null }],
  ] as const)('admits %s/%s without adding Blob properties', async (status, id, expected) => {
    const headers = new Headers({ 'X-Laicai-Host-Journal-Status': status });
    if (id) headers.set('X-Laicai-Host-Journal-ID', id);
    const blob = new Blob(['\ufefforiginal-body\r\n'], { type: 'text/csv' });
    expect(getHostJournalRegistration(blob)).toBeNull();
    expect(attachHostJournalRegistration(blob, headers)).toBe(blob);
    expect(getHostJournalRegistration(blob)).toEqual(expected);
    expect(Object.isFrozen(getHostJournalRegistration(blob))).toBe(true);
    expect(Object.keys(blob)).toEqual([]);
    expect([...new Uint8Array(await blob.arrayBuffer())]).toEqual([
      ...new TextEncoder().encode('\ufefforiginal-body\r\n'),
    ]);
    expect(getHostJournalRegistration(blob.slice())).toBeNull();
  });
  it.each([
    [null, null],
    ['recorded', null],
    ['disabled', occurrence],
    ['recorded', 'A'.repeat(32)],
    ['recorded', 'a'.repeat(31)],
    ['recorded', `${occurrence}, ${occurrence}`],
    ['recorded, recorded', occurrence],
    ['unknown', occurrence],
    ['unconfirmed', 'null'],
    [null, occurrence],
  ])('degrades missing/invalid %s/%s to unknown without exposing invalid text', (status, id) => {
    const headers = new Headers();
    if (status !== null) headers.set('X-Laicai-Host-Journal-Status', status);
    if (id !== null) headers.set('X-Laicai-Host-Journal-ID', id);
    expect(readHostJournalRegistration(headers)).toEqual({
      status: 'unconfirmed',
      occurrence_id: null,
    });
  });
});
