import { defineConfig } from '@playwright/test';

// Existing frontend only, with strict synthetic GETs. No server, seed or Worker hook.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'incident-timeline.spec.ts',
  outputDir: '../artifacts/incident-timeline-browser-20261016',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/incident-timeline-browser-20261016.xml' }],
  ],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
