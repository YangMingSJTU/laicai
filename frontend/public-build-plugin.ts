import type { Plugin } from 'vite';
import type { PublicMonitorConfig } from './src/public-monitor/config.ts';

export function publicBuildBoundary(config: PublicMonitorConfig): Plugin {
  return {
    name: 'laicai-public-read-only-boundary',
    generateBundle(_options, bundle) {
      for (const output of Object.values(bundle)) {
        if (output.type !== 'chunk') continue;
        for (const id of Object.keys(output.modules)) {
          const normalized = id.replaceAll('\\', '/');
          if (
            /\/src\/(?:App\.tsx|platform\/|execution\/|strategies\/|monitor\/(?:monitor-api|monitor-command|use-monitor|MonitorWorkspace)\.)/.test(
              normalized,
            )
          )
            throw new Error('PUBLIC_MONITOR_PRIVATE_MODULE_REJECTED');
        }
      }
      this.emitFile({
        type: 'asset',
        fileName: 'public-monitor-config.json',
        source: JSON.stringify(config, null, 2) + '\n',
      });
    },
  };
}
