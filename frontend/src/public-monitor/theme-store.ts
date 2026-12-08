export type PublicTheme = 'light' | 'dark';
export const PUBLIC_THEME_STORAGE_KEY = 'laicai.appearance.theme.v1';

const admittedTheme = (value: string | null): PublicTheme | null =>
  value === 'light' || value === 'dark' ? value : null;

/** One appearance preference for this document. No facts, forms or data readers live here. */
export function createPublicThemeStore(browser: Window, page: Document) {
  let selected: PublicTheme | null = null;
  try {
    selected = admittedTheme(browser.localStorage.getItem(PUBLIC_THEME_STORAGE_KEY));
  } catch {
    // Storage can be disabled; the in-memory selection remains usable.
  }
  let media: MediaQueryList | undefined;
  try {
    media = browser.matchMedia('(prefers-color-scheme: dark)');
  } catch {
    // An unavailable system preference starts with the ordinary light appearance.
  }
  const resolve = (): PublicTheme => selected ?? (media?.matches ? 'dark' : 'light');
  let current = resolve();
  let initialized = false;
  const listeners = new Set<() => void>();

  const apply = () => {
    const next = resolve();
    page.documentElement.dataset.theme = next;
    if (current !== next) {
      current = next;
      listeners.forEach((listener) => listener());
    }
  };
  const systemChanged = () => {
    if (selected === null) apply();
  };
  const storageChanged = (event: StorageEvent) => {
    if (event.key !== PUBLIC_THEME_STORAGE_KEY && event.key !== null) return;
    if (event.storageArea !== null) {
      try {
        if (event.storageArea !== browser.localStorage) return;
      } catch {
        return;
      }
    }
    selected = admittedTheme(event.newValue);
    apply();
  };
  const initialize = () => {
    if (!initialized) {
      initialized = true;
      browser.addEventListener('storage', storageChanged);
      if (media?.addEventListener) media.addEventListener('change', systemChanged);
      else media?.addListener?.(systemChanged);
    }
    apply();
  };

  return {
    initialize,
    snapshot: () => current,
    subscribe(listener: () => void) {
      initialize();
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    set(theme: PublicTheme) {
      if (theme !== 'light' && theme !== 'dark') throw new Error('PUBLIC_THEME_INVALID');
      initialize();
      selected = theme;
      try {
        browser.localStorage.setItem(PUBLIC_THEME_STORAGE_KEY, theme);
      } catch {
        // Applying a theme never depends on a successful persistent write.
      }
      apply();
    },
    dispose() {
      if (initialized) {
        browser.removeEventListener('storage', storageChanged);
        if (media?.removeEventListener) media.removeEventListener('change', systemChanged);
        else media?.removeListener?.(systemChanged);
      }
      initialized = false;
      listeners.clear();
    },
  };
}

let store: ReturnType<typeof createPublicThemeStore> | undefined;
export function publicThemeStore() {
  store ??= createPublicThemeStore(window, document);
  return store;
}

/** Called by the public entry before React creates/renders the page. */
export function initializePublicTheme() {
  publicThemeStore().initialize();
}
