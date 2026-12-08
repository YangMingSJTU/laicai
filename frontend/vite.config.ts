import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { defineConfig } from 'vitest/config';
import { publicMonitorConfig } from './src/public-monitor/config.ts';
import { publicBuildBoundary } from './public-build-plugin.ts';

const frontendRoot = fileURLToPath(new URL('.', import.meta.url));
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  ...(mode === 'public'
    ? (() => {
        const config = publicMonitorConfig({
          VITE_LAICAI_PUBLIC_API_ORIGIN: process.env.VITE_LAICAI_PUBLIC_API_ORIGIN,
          VITE_LAICAI_PUBLIC_API_HOST: process.env.VITE_LAICAI_PUBLIC_API_HOST,
          VITE_LAICAI_PUBLIC_BASE_PATH: process.env.VITE_LAICAI_PUBLIC_BASE_PATH,
        });
        return {
          root: resolve(frontendRoot, 'public-monitor'),
          envDir: false,
          envPrefix: [],
          define: { __LAICAI_PUBLIC_CONFIG__: JSON.stringify(config) },
          publicDir: false,
          base: config.base_path,
          plugins: [react(), publicBuildBoundary(config)],
          build: {
            outDir: resolve(frontendRoot, 'dist-public'),
            emptyOutDir: false,
            sourcemap: false,
          },
        };
      })()
    : {}),
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    ...(mode === 'public' ? {} : { proxy: { '/api': 'http://127.0.0.1:8000' } }),
  },
  test: {
    environment: 'jsdom',
    // Large DOM suites must not compete for every available CPU at once.
    maxWorkers: 2,
    setupFiles: ['./src/test-setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    css: false,
  },
}));
