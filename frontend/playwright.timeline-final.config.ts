import { defineConfig } from '@playwright/test';
import timelineConfig from './playwright.incident-timeline.config';

// Existing frontend only. All business requests are strict mocks; the history
// suite alone permits its one exact synthetic acknowledgement route.
export default defineConfig({
  ...timelineConfig,
  testMatch: [
    'system-alerts.spec.ts',
    'confirmation-alerts.spec.ts',
    'account-job-alerts.spec.ts',
    'extended-alerts.spec.ts',
    'decision-window-alerts.spec.ts',
    'chart-failure-isolation.spec.ts',
    'incident-history.spec.ts',
    'incident-timeline.spec.ts',
  ],
  outputDir: '../artifacts/timeline-final-browser-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/timeline-final-browser-20261016.xml' }],
  ],
});
