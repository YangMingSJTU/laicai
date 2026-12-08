import { defineConfig } from '@playwright/test';

const run = process.env.LAICAI_PREDICTION_FIRSTFOLD_UI_RUN;
if (!run || !/^(?:red|green)-[a-f0-9]{32}$/.test(run))
  throw new Error('Fresh owned first-fold regression identity required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'prediction-firstfold-offline.spec.ts',
  outputDir: `../artifacts/prediction-firstfold-ui-${run}`,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 30_000,
  expect: { timeout: 6_000 },
  reporter: 'list',
  use: {
    baseURL: 'https://laicai.invalid',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
