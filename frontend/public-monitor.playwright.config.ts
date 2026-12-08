import { defineConfig } from '@playwright/test';
import base from './playwright.config';

const output = process.env.LAICAI_PUBLIC_SMOKE_ARTIFACTS;
const build = process.env.LAICAI_PUBLIC_SMOKE_BUILD;
if (!output || !build || !/^[A-Za-z]:[\\/][A-Za-z0-9_.\\/-]+$/.test(build))
  throw new Error('An explicit fresh public build and artifact directory are required');
export default defineConfig({
  ...base,
  testMatch: '**/public-monitor.smoke.spec.ts',
  outputDir: output,
  use: { ...base.use, baseURL: 'http://127.0.0.1:4186' },
  webServer: {
    ...base.webServer,
    command: `node node_modules/vite/bin/vite.js preview --mode public --host 127.0.0.1 --port 4186 --strictPort --outDir ${build}`,
    url: 'http://127.0.0.1:4186/laicai/',
    reuseExistingServer: false,
  },
});
