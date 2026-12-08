// Original Python public DTO formatter output, with synthetic prices only.
// This fixture proves protocol/interaction behavior, never a reviewed source chain.
import golden from './dataset-preparation.test-support.json';
import { backtestFixture } from './backtest.test-support';
import { parseDatasetPreparation, parseDatasetRegistration } from './dataset-preparation-api';

export function datasetPreparationFixture() {
  const release = structuredClone(backtestFixture().release);
  release.id = golden.ready.release_id;
  release.config.instrument_ids = ['XSHG:510300'];
  release.config.timing.delay_minutes = 180;
  return {
    release,
    ready: structuredClone(golden.ready),
    noInput: structuredClone(golden.no_input),
    registration: structuredClone(golden.registration),
    request: structuredClone(golden.request),
    purpose: golden.purpose,
  };
}
export function admittedPreparationFixture() {
  const values = datasetPreparationFixture();
  const preview = parseDatasetPreparation(values.ready, values.release);
  const registration = parseDatasetRegistration(values.registration, values.release, preview);
  return { ...values, preview, registration };
}
export function preparationResponse(value: unknown, status = 200, headers?: HeadersInit) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      ...Object.fromEntries(new Headers(headers)),
    },
  });
}
