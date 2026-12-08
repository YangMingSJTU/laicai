import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import { OFFLINE_ORIGIN } from './e2e/offline-origin';

const enabled = process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_E2E === '1';
const group = process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_GROUP;
const output = process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_OUTPUT;
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
if (
  !enabled ||
  !['workspace', 'focus'].includes(group ?? '') ||
  process.env.LAICAI_OFFLINE_E2E_PORT !== '4184' ||
  !output ||
  !path.isAbsolute(output) ||
  !path.resolve(output).startsWith(artifacts + path.sep) ||
  (!process.env.TEST_WORKER_INDEX && existsSync(output))
)
  throw new Error('Explicit regression group and fresh owned4184 output required');

// Two invocations preserve old 30s workspace/account and 45s exact-focus limits.
// Existing tests explicitly selecting their own viewport still do so unchanged.
const focus = group === 'focus';
export default defineConfig({
  testDir: './e2e',
  testMatch: focus
    ? ['exact-strategy-focus.spec.ts', 'extended-alerts.spec.ts']
    : [
        'strategy-workspace.spec.ts',
        'simulation-accounts.spec.ts',
        'market-account-navigation.spec.ts',
      ],
  grep: focus
    ? /GET-only account → archived exact release A → original account context|GET-only market → fixed MA old context → selected instrument, not latent account|strict GET fixtures: dual-head diagnostics, evaluation revisions and exact focus/
    : /策略完整生命周期|并发修订保留|模板服务故障|策略工作区 \d+ 同页布局|账户历史分页|账户现金与单页订单|恢复检查与等待后台|GET-only exact later-page account, independent current report and market round trip/,
  outputDir: path.join(output, 'browser'),
  globalTimeout: 410_000,
  timeout: focus ? 45_000 : 30_000,
  expect: { timeout: 5_000 },
  workers: 2,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  reporter: [
    ['list'],
    ['json', { outputFile: path.join(output, 'results.json') }],
    ['junit', { outputFile: path.join(output, 'junit.xml') }],
  ],
  use: {
    baseURL: OFFLINE_ORIGIN,
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'engineering-305', use: { viewport: { width: 305, height: 844 } } },
  ],
  webServer: {
    command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port ${new URL(OFFLINE_ORIGIN).port} --strictPort`,
    url: OFFLINE_ORIGIN,
    reuseExistingServer: false,
    timeout: 15_000,
    stdout: 'pipe',
    stderr: 'pipe',
  },
});
