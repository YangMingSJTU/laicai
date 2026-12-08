import { defineConfig } from '@playwright/test';
import chartConfig from './playwright.chart-isolation.config';

export default defineConfig({
  ...chartConfig,
  outputDir: '../artifacts/confirmation-alerts-charts-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/confirmation-alerts-charts-20261016.xml' }],
  ],
});
