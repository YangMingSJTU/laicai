import { defineConfig } from '@playwright/test';
import attentionConfig from './playwright.alert-attention.config';

// Existing frontend only; business routes are mocked. The history suite alone
// allows its exact synthetic ACK route. No seed, database or service hooks.
export default defineConfig({
  ...attentionConfig,
  testMatch: [
    'system-alerts.spec.ts',
    'confirmation-alerts.spec.ts',
    'account-job-alerts.spec.ts',
    'extended-alerts.spec.ts',
    'decision-window-alerts.spec.ts',
    'chart-failure-isolation.spec.ts',
    'incident-history.spec.ts',
    'incident-timeline.spec.ts',
    'valuation-incident.spec.ts',
    'financial-checks.spec.ts',
  ],
  outputDir: '../artifacts/attention-regression-browser-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/attention-regression-browser-20261016.xml' }],
  ],
});
