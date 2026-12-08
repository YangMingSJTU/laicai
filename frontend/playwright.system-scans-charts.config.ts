import { defineConfig } from '@playwright/test';
import chartConfig from './playwright.chart-isolation.config';

// Reuse the strict GET-only renderer suite without overwriting its prior report.
export default defineConfig({
  ...chartConfig,
  outputDir: '../artifacts/system-scans-chart-regression-20261013',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/system-scans-chart-regression-20261013.xml' }],
  ],
});
