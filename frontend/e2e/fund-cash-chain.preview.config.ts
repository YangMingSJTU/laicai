import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import { resolveOfflineOrigin } from './offline-origin';

const api = process.env.LAICAI_FUND_CASH_CHAIN_API_BASE;
if (api !== 'http://127.0.0.1:8045') throw new Error('Exact owned fund cash API origin required');
const origin = new URL(resolveOfflineOrigin(process.env.LAICAI_OFFLINE_E2E_PORT ?? '4189'));

// Serve the existing build and proxy unmodified requests to the owned normal
// API. No production Vite config, source response, build or clock is rewritten.
export default defineConfig({
  root: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..'),
  preview: {
    host: '127.0.0.1',
    port: Number(origin.port),
    strictPort: true,
    proxy: { '/api': { target: api, changeOrigin: false } },
  },
});
