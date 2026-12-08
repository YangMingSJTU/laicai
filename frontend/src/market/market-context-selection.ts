import {
  activateMarketExperimentInstrument,
  clearMarketExperimentLocation,
} from './experiment-selection';
import {
  activateMarketStrategyInstrument,
  clearMarketStrategyLocation,
} from './market-strategy-selection';
import { validStrategyInstrument } from '../strategies/strategy-links';
import type { MarketReadingIdentity } from './market-reading-position';

export const MARKET_INSTRUMENT_CHANGE_EVENT = 'laicai:market-instrument-change';
export type MarketInstrumentChange = {
  phase: 'before' | 'after';
  token: string;
  target: MarketReadingIdentity | null;
};
function change(target: MarketReadingIdentity | null, operation: (clearFragment: boolean) => void) {
  const token = crypto.randomUUID();
  const root = document.querySelector<HTMLElement>('.real-market [data-market-reading-instrument]');
  const params = new URLSearchParams(window.location.search);
  const currentId =
    root?.dataset.marketReadingInstrument ?? params.get('market_experiment_instrument');
  const currentScope = root?.dataset.marketReadingScope ?? params.get('market_experiment_scope');
  const clearFragment =
    !target || target.instrumentId !== currentId || target.scope !== currentScope;
  const announce = (phase: MarketInstrumentChange['phase']) =>
    window.dispatchEvent(
      new CustomEvent(MARKET_INSTRUMENT_CHANGE_EVENT, { detail: { phase, token, target } }),
    );
  announce('before');
  try {
    operation(clearFragment);
  } finally {
    announce('after');
  }
}

// A user selects one instrument, not two independent browser-history entries.
// Replace only if the first namespace actually pushed an entry; either one may
// already match the requested instrument, including explicit malformed links.
export function activateMarketInstrument(scope: 'real' | 'fixture', instrumentId: string) {
  if (
    (scope !== 'real' && scope !== 'fixture') ||
    !validStrategyInstrument(instrumentId) ||
    (scope === 'fixture') !== instrumentId.startsWith('TEST:')
  )
    return;
  change({ scope, instrumentId }, (clearFragment) => {
    const before = window.location.href;
    activateMarketExperimentInstrument(scope, instrumentId, { clearFragment });
    activateMarketStrategyInstrument(scope, instrumentId, {
      replace: window.location.href !== before,
      clearFragment,
    });
  });
}
export function clearMarketInstrumentLocation() {
  change(null, (clearFragment) => {
    const before = window.location.href;
    clearMarketExperimentLocation({ clearFragment });
    clearMarketStrategyLocation({ replace: window.location.href !== before, clearFragment });
  });
}
