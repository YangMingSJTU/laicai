import {
  createContext,
  useCallback,
  useContext,
  useState,
  useSyncExternalStore,
  type ComponentProps,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from 'react';

const STORAGE_KEY = 'laicai.market-disclosures.v1';
const MAX_KEYS = 64;
const MAX_IDENTITIES = 100;
const staticKeys = new Set([
  'stock.company-notes',
  'stock.financial-raw',
  'stock.distribution-notes',
  'stock.latest-evidence',
  'stock.original-evidence',
  'stock.daily-evidence',
  'stock.daily-refresh-evidence',
  'stock.profile-refresh-evidence',
  'experiment.data-gates',
  'fund.profile-evidence',
  'fund.profile-refresh-evidence',
  'fund.distribution-coverage',
  'chart.price-comparison-evidence',
]);
type Values = Record<string, boolean>;
type Saved = { version: 1; items: Record<string, Values> };
type Store = {
  get: (key: string) => boolean;
  set: (key: string, action: SetStateAction<boolean>) => void;
  subscribe: (listener: () => void) => () => void;
};
const DisclosureContext = createContext<Store | null>(null);
const object = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value);

function knownKey(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  if (staticKeys.has(value)) return true;
  for (const prefix of [
    'fund.distribution-record:',
    'etf.observation:',
    'experiment.report-points:',
    'strategy.observation:',
  ]) {
    if (!value.startsWith(prefix)) continue;
    const id = value.slice(prefix.length);
    return id.length === 64 && /^[0-9a-f]{64}$/.test(id);
  }
  if (value.startsWith('stock.query-')) {
    return (
      !/\s/.test(value) &&
      (/^stock\.query-row:[0-9a-f]{64}:(?:[1-9]|[1-3][0-9]|40)$/.test(value) ||
        /^stock\.query-evidence:[0-9a-f]{64}:[0-9a-f]{64}$/.test(value) ||
        /^stock\.query-page:[0-9a-f]{64}:[12]:[1-8]$/.test(value))
    );
  }
  for (const history of ['strategy.history-expanded:', 'strategy.history-context:']) {
    if (!value.startsWith(history)) continue;
    const parts = value.slice(history.length).split(':');
    return (
      parts.length === 2 &&
      parts[0].length === 36 &&
      /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(parts[0]) &&
      (parts[1] === '0' || parts[1] === '1')
    );
  }
  const provenance = 'experiment.account-provenance:';
  if (value.startsWith(provenance)) {
    const ids = value.slice(provenance.length).split(':');
    return (
      ids.length === 2 &&
      ids.every(
        (id) => id.length === 36 && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(id),
      )
    );
  }
  return false;
}
function identity(scope: unknown, instrumentId: unknown): string | null {
  return (scope === 'real' || scope === 'fixture') &&
    typeof instrumentId === 'string' &&
    instrumentId.length <= 80 &&
    (scope === 'fixture') === instrumentId.startsWith('TEST:') &&
    !/\s/.test(instrumentId) &&
    /^[A-Z0-9]+:[A-Z0-9._-]+$/.test(instrumentId)
    ? `${scope}:${instrumentId}`
    : null;
}
function knownIdentity(value: string) {
  const colon = value.indexOf(':');
  return identity(value.slice(0, colon), value.slice(colon + 1)) === value;
}
function read(): Saved {
  const empty: Saved = { version: 1, items: {} };
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (typeof raw !== 'string' || raw.length > 1_000_000) return empty;
    const parsed: unknown = JSON.parse(raw);
    if (
      !object(parsed) ||
      Object.keys(parsed).length !== 2 ||
      parsed.version !== 1 ||
      !object(parsed.items)
    )
      return empty;
    for (const [key, candidate] of Object.entries(parsed.items)) {
      if (!knownIdentity(key) || !object(candidate)) continue;
      const values = Object.fromEntries(
        Object.entries(candidate)
          .filter(([name, value]) => knownKey(name) && typeof value === 'boolean')
          .slice(-MAX_KEYS),
      ) as Values;
      empty.items[key] = values;
    }
    empty.items = Object.fromEntries(Object.entries(empty.items).slice(-MAX_IDENTITIES));
    return empty;
  } catch {
    return empty;
  }
}
function save(key: string, values: Map<string, boolean>) {
  const saved = read();
  delete saved.items[key];
  saved.items[key] = Object.fromEntries(values);
  saved.items = Object.fromEntries(Object.entries(saved.items).slice(-MAX_IDENTITIES));
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
  } catch {
    // The current mounted page remains usable when session storage is unavailable.
  }
}
function createStore(key: string | null): Store {
  const values = new Map<string, boolean>(Object.entries(key ? (read().items[key] ?? {}) : {}));
  const listeners = new Set<() => void>();
  return {
    get: (name) => values.get(name) ?? false,
    set: (name, action) => {
      if (typeof name !== 'string' || name.length > 256 || (key && !knownKey(name))) return;
      const previous = values.get(name) ?? false;
      const next = typeof action === 'function' ? action(previous) : action;
      if (typeof next !== 'boolean' || next === previous) return;
      values.delete(name);
      values.set(name, next);
      while (values.size > MAX_KEYS) values.delete(values.keys().next().value!);
      // Persist inside the event, before navigation or Activity cleanup can occur.
      if (key) save(key, values);
      listeners.forEach((listener) => listener());
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
function IdentityProvider({
  identityKey,
  children,
}: {
  identityKey: string | null;
  children: ReactNode;
}) {
  const [store] = useState(() => createStore(identityKey));
  return <DisclosureContext value={store}>{children}</DisclosureContext>;
}
export function MarketDisclosureProvider({
  scope,
  instrumentId,
  children,
}: {
  scope: 'real' | 'fixture';
  instrumentId: string;
  children: ReactNode;
}) {
  const identityKey = identity(scope, instrumentId);
  return (
    <IdentityProvider key={identityKey ?? 'unpersisted'} identityKey={identityKey}>
      {children}
    </IdentityProvider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components -- This is the paired context hook.
export function useMarketDisclosure(key: string): [boolean, Dispatch<SetStateAction<boolean>>] {
  const context = useContext(DisclosureContext);
  const [local] = useState(() => createStore(null));
  const store = context && knownKey(key) ? context : local;
  const open = useSyncExternalStore(
    store.subscribe,
    () => store.get(key),
    () => false,
  );
  const setOpen = useCallback(
    (action: SetStateAction<boolean>) => store.set(key, action),
    [store, key],
  );
  return [open, setOpen];
}

export function RememberedMarketDetails({
  disclosureKey,
  ...props
}: Omit<ComponentProps<'details'>, 'open' | 'onToggle'> & { disclosureKey: string }) {
  const [open, setOpen] = useMarketDisclosure(disclosureKey);
  return <details {...props} open={open} onToggle={(event) => setOpen(event.currentTarget.open)} />;
}
