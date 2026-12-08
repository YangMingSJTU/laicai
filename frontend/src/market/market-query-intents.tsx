import {
  createContext,
  useCallback,
  useContext,
  useState,
  useSyncExternalStore,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from 'react';

// A remembered UI request, never data, pagination state or permission to query.
const STORAGE_KEY = 'laicai.market-query-intents.v1';
const INTENTS = [
  'stock.distribution-history',
  'etf.collection-runs',
  'experiment.directory',
  'experiment.details',
  'strategy.directory',
] as const;
const MAX_IDENTITIES = 100;
type Intent = (typeof INTENTS)[number];
type Values = Partial<Record<Intent, boolean>>;
type Saved = { version: 1; items: Record<string, Values> };
type Store = {
  get: () => boolean;
  set: Dispatch<SetStateAction<boolean>>;
  subscribe: (listener: () => void) => () => void;
};
type Stores = Record<Intent, Store>;
const Context = createContext<Stores | null>(null);
const object = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value);
const knownIntent = (value: unknown): value is Intent =>
  typeof value === 'string' && INTENTS.some((intent) => intent === value);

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
    for (const [key, value] of Object.entries(parsed.items)) {
      if (!knownIdentity(key) || !object(value)) continue;
      const values: Values = {};
      for (const intent of INTENTS)
        if (typeof value[intent] === 'boolean') values[intent] = value[intent];
      if (Object.keys(values).length) empty.items[key] = values;
    }
    empty.items = Object.fromEntries(Object.entries(empty.items).slice(-MAX_IDENTITIES));
    return empty;
  } catch {
    return empty;
  }
}
function save(key: string, intent: Intent, open: boolean) {
  const saved = read();
  const values = { ...saved.items[key], [intent]: open };
  delete saved.items[key];
  saved.items[key] = values;
  saved.items = Object.fromEntries(Object.entries(saved.items).slice(-MAX_IDENTITIES));
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
  } catch {
    // A refused preference write never prevents a current-mount interaction.
  }
}
function createStore(key: string | null, intent: Intent, initial = false): Store {
  let open = initial;
  const listeners = new Set<() => void>();
  return {
    get: () => open,
    set: (action) => {
      const next = typeof action === 'function' ? action(open) : action;
      if (typeof next !== 'boolean' || next === open) return;
      open = next;
      // Save the event synchronously, before unmount or Activity effect cleanup.
      if (key) save(key, intent, open);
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
  const [stores] = useState(() => {
    const values = identityKey ? read().items[identityKey] : undefined;
    return Object.fromEntries(
      INTENTS.map((intent) => [
        intent,
        createStore(identityKey, intent, values?.[intent] ?? false),
      ]),
    ) as Stores;
  });
  return <Context value={stores}>{children}</Context>;
}
export function MarketQueryIntentProvider({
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

// eslint-disable-next-line react-refresh/only-export-components -- The paired context hook has no query effects.
export function useMarketQueryIntent(key: string): [boolean, Dispatch<SetStateAction<boolean>>] {
  const context = useContext(Context);
  const [local] = useState(() => createStore(null, INTENTS[0]));
  const store = context && knownIntent(key) ? context[key] : local;
  const open = useSyncExternalStore(store.subscribe, store.get, () => false);
  const setOpen = useCallback(
    (action: SetStateAction<boolean>) => {
      if (typeof key === 'string' && key.length <= 256) store.set(action);
    },
    [store, key],
  );
  return [open, setOpen];
}
