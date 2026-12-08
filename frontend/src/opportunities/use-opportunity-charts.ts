import { useEffect, useMemo, useState } from 'react';
import type { Opportunity, OpportunityAnalysis } from './contract';
import type { PublicMonitorConfig } from '../public-monitor/config';
import { readPublic } from './use-opportunities';
import {
  bindOpportunityCharts,
  parseOpportunityCharts,
  type OpportunityCharts,
} from './charts-contract';

export async function getOpportunityCharts(
  config: PublicMonitorConfig,
  analysis: OpportunityAnalysis,
  candidates: readonly Opportunity[],
  signal: AbortSignal,
) {
  if (!/^[a-f0-9]{64}$/.test(analysis.id)) throw new Error('OPPORTUNITY_CHARTS_INVALID');
  const value = await readPublic(config, `/api/v1/opportunities/${analysis.id}/charts`, signal);
  if (signal.aborted) throw new DOMException('Cancelled', 'AbortError');
  return bindOpportunityCharts(parseOpportunityCharts(value), analysis, candidates);
}

/** One fresh, bounded batch per admitted identity; quote polls do not re-read daily prices. */
export function useOpportunityCharts(
  config: PublicMonitorConfig,
  analysis: OpportunityAnalysis | null,
  candidates: readonly Opportunity[],
  enabled = true,
  onRead?: (data: OpportunityCharts) => void,
  onWithdraw?: () => void,
) {
  const [generation, setGeneration] = useState(0);
  const [state, setState] = useState<{
    key: string;
    data?: OpportunityCharts;
    pending: boolean;
    error: boolean;
  }>({ key: '', pending: false, error: false });
  const identity =
    analysis && analysis.public_eligible && candidates.length
      ? JSON.stringify({
          analysis,
          candidates: candidates.map(({ id, instrument_id, name, reference_close, metrics }) => ({
            id,
            instrument_id,
            name,
            reference_close,
            metrics,
          })),
        })
      : '';
  // Stable input identity deliberately excludes checked_at, quotes and their expiry.
  const binding = useMemo(
    () =>
      identity
        ? (JSON.parse(identity) as { analysis: OpportunityAnalysis; candidates: Opportunity[] })
        : null,
    [identity],
  );
  const key = enabled ? identity + '\0' + generation : '';
  useEffect(() => {
    if (!enabled || !binding) {
      onWithdraw?.();
      return;
    }
    const controller = new AbortController();
    let active = true;
    const timer = setTimeout(() => {
      controller.abort();
      if (active) setState({ key, pending: false, error: true });
      if (active) onWithdraw?.();
    }, 10000);
    void getOpportunityCharts(config, binding.analysis, binding.candidates, controller.signal)
      .then((data) => {
        if (active && !controller.signal.aborted) {
          setState({ key, data, pending: false, error: false });
          onRead?.(data);
        }
      })
      .catch(() => {
        if (active && !controller.signal.aborted) {
          setState({ key, pending: false, error: true });
          onWithdraw?.();
        }
      })
      .finally(() => clearTimeout(timer));
    return () => {
      active = false;
      controller.abort();
      clearTimeout(timer);
      // Replacing a read is not withdrawal of an admitted historical version.
      // Only a denied/invalid/failed read or unavailable family clears open details.
    };
  }, [config, binding, enabled, key, onRead, onWithdraw]);
  return {
    data: state.key === key && enabled ? state.data : undefined,
    pending: !!binding && enabled && (state.key !== key || state.pending),
    error: state.key === key && state.error,
    refresh: () => setGeneration((value) => value + 1),
  };
}
