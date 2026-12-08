import type { StrategyConfig } from './api';

export type DraftStartingPoint = 'template' | 'reviewed-history';

// A configuration convenience, never evidence of data availability or permission.
export function draftStartingConfig(
  defaults: StrategyConfig,
  startingPoint: DraftStartingPoint,
): StrategyConfig | null {
  if (startingPoint === 'reviewed-history' && defaults.timing.deadline_minutes <= 180) return null;
  const config = structuredClone(defaults);
  if (startingPoint === 'reviewed-history') {
    config.instrument_ids = ['XSHG:510300'];
    config.timing.delay_minutes = 180;
  }
  return config;
}
