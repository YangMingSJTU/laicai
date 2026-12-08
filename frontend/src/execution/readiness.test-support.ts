// Isolated wire-contract fixtures only; no live source, approval, account or persistence.
import type { Instrument } from '../market/api';
import { jsonResponse, TEST_INSTRUMENT } from '../market/api.test-support';
import { CATEGORIES, type Readiness } from './readiness-api';
import { sourceInventoryFixture } from './source-inventory.test-support';

export const READINESS_INSTRUMENT: Instrument = {
  ...structuredClone(TEST_INSTRUMENT),
  id: 'XTEST:READINESS',
  symbol: 'READINESS',
  venue: 'XTEST',
  name: '就绪核验合同夹具',
  verification_status: 'verified',
};
export const OTHER_INSTRUMENT: Instrument = {
  ...structuredClone(READINESS_INSTRUMENT),
  id: 'XTEST:OTHER',
  symbol: 'OTHER',
  name: '第二品种合同夹具',
};

export function readinessFixture(
  instrument: Instrument = READINESS_INSTRUMENT,
  ready = false,
): Readiness {
  const validUntil = '2026-09-20T08:00:00Z';
  return {
    instrument_id: instrument.id,
    venue: instrument.venue,
    currency: instrument.currency,
    timezone: instrument.timezone,
    verification_status: instrument.verification_status as 'verified' | 'unverified',
    status: ready ? 'data_ready' : 'blocked',
    data_mode: ready ? 'real' : 'unavailable',
    formal_data_ready: ready,
    fixture_data_ready: false,
    simulation_enabled: false,
    checked_at: '2026-09-19T08:00:00Z',
    valid_until: ready ? validUntil : null,
    next_session: ready
      ? { opens_at: '2026-09-20T01:00:00Z', closes_at: '2026-09-20T07:00:00Z' }
      : null,
    capabilities: CATEGORIES.map((category) => ({
      category,
      status: ready ? 'ready' : 'blocked',
      evidence_id: ready ? `${category}-proof` : null,
      valid_until: ready ? validUntil : null,
    })),
    reasons: ready
      ? []
      : CATEGORIES.map((category) => ({
          category,
          code: 'EVIDENCE_MISSING',
          evidence_id: null,
        })),
    limits: [
      'DATA_PREREQUISITES_ONLY_NOT_ACCOUNT_ACTIVATION',
      'SIMULATION_NOT_IMPLEMENTED',
      'RECHECK_BEFORE_EACH_ORDER',
      'FREE_AUTOMATIC_SOURCES_ONLY',
      'SINGLE_CURRENCY_CASH_LONG_ONLY',
    ],
    execution_code_hash: 'a'.repeat(64),
  };
}

export function deferredResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

export function createReadinessTestService(instruments = [READINESS_INSTRUMENT]) {
  const state = {
    instruments: structuredClone(instruments),
    catalogStatus: 200,
    catalogGate: null as Promise<Response> | null,
    responses: new Map<string, unknown>(
      instruments.map((instrument) => [instrument.id, readinessFixture(instrument)]),
    ),
    statuses: new Map<string, number>(),
    gates: new Map<string, Promise<Response>>(),
    inventories: new Map<string, unknown>(
      instruments.map((instrument) => [instrument.id, sourceInventoryFixture(instrument, false)]),
    ),
    inventoryStatuses: new Map<string, number>(),
    inventoryGates: new Map<string, Promise<Response>>(),
  };
  const calls: { path: string; instrumentId: string | null; init?: RequestInit }[] = [];
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = new URL(String(input), 'http://localhost');
    const instrumentId = url.searchParams.get('instrument_id');
    calls.push({ path: url.pathname, instrumentId, init });
    if (url.pathname === '/api/v1/instruments')
      return (
        state.catalogGate ??
        jsonResponse(
          state.catalogStatus === 200
            ? { items: state.instruments, catalog_source: 'configured_candidate' }
            : { detail: { code: 'STORAGE_UNAVAILABLE', message: 'secret-diagnostics' } },
          state.catalogStatus,
        )
      );
    if (url.pathname === '/api/v1/simulations/readiness' && instrumentId) {
      const status = state.statuses.get(instrumentId) ?? 200;
      return (
        state.gates.get(instrumentId) ??
        jsonResponse(
          status === 200
            ? state.responses.get(instrumentId)
            : { detail: { code: 'READINESS_UNAVAILABLE', message: 'secret-diagnostics' } },
          status,
        )
      );
    }
    if (url.pathname === '/api/v1/simulations/sources' && instrumentId) {
      const status = state.inventoryStatuses.get(instrumentId) ?? 200;
      return (
        state.inventoryGates.get(instrumentId) ??
        jsonResponse(
          status === 200
            ? state.inventories.get(instrumentId)
            : { detail: { message: 'secret-diagnostics' } },
          status,
        )
      );
    }
    throw new Error(`Unexpected test request: ${url.pathname}`);
  };
  return { state, calls, fetch };
}
