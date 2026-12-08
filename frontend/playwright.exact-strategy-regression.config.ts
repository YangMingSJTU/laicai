import { defineConfig } from '@playwright/test';
import previous from './playwright.monitor-regression.config';

// Existing preview only; preserve the previous exact synthetic ACK exception.
export default defineConfig({
  ...previous,
  testMatch: [...(previous.testMatch as string[]), 'incident-monitor.spec.ts'],
  outputDir: '../artifacts/exact-strategy-regression-browser-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/exact-strategy-regression-browser-20261016.xml' }],
  ],
});
