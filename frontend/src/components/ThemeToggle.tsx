import { useLayoutEffect, useState } from 'react';
import { Moon, Sun } from 'lucide-react';

type Theme = 'light' | 'dark';
const storageKey = 'aiin-theme';
const systemTheme = '(prefers-color-scheme: dark)';

function readPreference(): Theme | null {
  try {
    const value = localStorage.getItem(storageKey);
    return value === 'light' || value === 'dark' ? value : null;
  } catch {
    return null;
  }
}

export default function ThemeToggle() {
  const [preference, setPreference] = useState(readPreference);
  const [systemDark, setSystemDark] = useState(() => window.matchMedia(systemTheme).matches);
  const theme = preference ?? (systemDark ? 'dark' : 'light');
  const next = theme === 'dark' ? 'light' : 'dark';

  useLayoutEffect(() => {
    const query = window.matchMedia(systemTheme);
    const update = (event: MediaQueryListEvent) => setSystemDark(event.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const Icon = next === 'dark' ? Moon : Sun;
  return <button className="icon-control" type="button" aria-label={`Switch to ${next} mode`}
    title={`Switch to ${next} mode`} onClick={() => {
      setPreference(next);
      try { localStorage.setItem(storageKey, next); } catch { /* The preference still applies in this tab. */ }
    }}>
    <Icon size={19} strokeWidth={1.8} aria-hidden="true" />
  </button>;
}
