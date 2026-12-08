export type HostJournalRegistration = Readonly<{
  occurrence_id: string | null;
  status: 'recorded' | 'unconfirmed' | 'disabled';
}>;

// Metadata belongs to this verified Blob only; it never changes its bytes or survives a document.
const registrations = new WeakMap<Blob, HostJournalRegistration>();
export function readHostJournalRegistration(headers: Headers): HostJournalRegistration {
  const id = headers.get('x-laicai-host-journal-id');
  const status = headers.get('x-laicai-host-journal-status');
  const validId = id !== null && /^[0-9a-f]{32}$/.test(id);
  if (status === 'recorded' && validId) return Object.freeze({ occurrence_id: id, status });
  if (status === 'disabled' && id === null) return Object.freeze({ occurrence_id: null, status });
  if (status === 'unconfirmed' && (id === null || validId))
    return Object.freeze({ occurrence_id: id, status });
  return Object.freeze({ occurrence_id: null, status: 'unconfirmed' });
}
/** Call only after the complete body and original identity/access/abort checks pass. */
export function attachHostJournalRegistration(blob: Blob, headers: Headers): Blob {
  registrations.set(blob, readHostJournalRegistration(headers));
  return blob;
}
export function getHostJournalRegistration(blob: Blob): HostJournalRegistration | null {
  return registrations.get(blob) ?? null;
}
