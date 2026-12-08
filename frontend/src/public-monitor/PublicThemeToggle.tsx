import { useSyncExternalStore } from 'react';
import { Moon, Sun } from 'lucide-react';
import { publicThemeStore } from './theme-store';

export function PublicThemeToggle() {
  const store = publicThemeStore();
  const theme = useSyncExternalStore(store.subscribe, store.snapshot, () => 'light' as const);
  const dark = theme === 'dark';
  const action = dark ? '切换到浅色模式' : '切换到深色模式';
  return (
    <button
      type="button"
      className="public-theme-toggle"
      aria-label={action}
      title={action}
      onClick={() => store.set(dark ? 'light' : 'dark')}
    >
      {dark ? <Sun size={18} aria-hidden="true" /> : <Moon size={18} aria-hidden="true" />}
      <span>{dark ? '浅色' : '深色'}</span>
    </button>
  );
}
