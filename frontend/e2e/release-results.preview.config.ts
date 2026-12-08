import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

if (
  process.env.LAICAI_RELEASE_RESULTS_LIVE_E2E !== '1' ||
  process.env.LAICAI_E2E_DATABASE_ISOLATED !== '1'
)
  throw new Error('Explicit isolated release-results preview required');

// Existing build only, unmodified normal HTTP proxy. No API DTO replacements,
// build, database, source collection or Worker hooks belong in this preview.
export default defineConfig({
  root: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..'),
  preview: {
    host: '127.0.0.1',
    port: 4187,
    strictPort: true,
    proxy: { '/api': { target: 'http://127.0.0.1:8048', changeOrigin: false } },
  },
});
