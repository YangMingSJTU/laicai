import { defineConfig } from '@playwright/test';
import attentionConfig from './playwright.alert-attention.config';

// Existing frontend only. Strict business mocks; only the history suite allows
// its exact synthetic ACK. No seed, database, Worker or service startup hooks.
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
    'alert-attention.spec.ts',
  ],
  outputDir: '../artifacts/monitor-regression-browser-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/monitor-regression-browser-20261016.xml' }],
  ],
});
