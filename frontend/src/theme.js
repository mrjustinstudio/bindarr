import { useEffect, useSyncExternalStore } from 'react';

// The theme choice is per browser: 'system' (the default) follows the
// operating system's light/dark setting and changes with it; 'light' and
// 'dark' fix it. index.html applies the same rule before first paint.
//
// The key is new: the old `bindarr.theme` was written on every visit, so
// it can't tell a choice from whatever the system was at the time.
export const MODE_KEY = 'bindarr.theme-mode';
export const MODES = ['system', 'light', 'dark'];

const listeners = new Set();

function readMode() {
  try {
    const stored = localStorage.getItem(MODE_KEY);
    return MODES.includes(stored) ? stored : 'system';
  } catch {
    return 'system';
  }
}

function systemQuery() {
  if (typeof window === 'undefined' || !window.matchMedia) return null;
  return window.matchMedia('(prefers-color-scheme: dark)');
}

export function resolve(mode, systemDark) {
  if (mode === 'light' || mode === 'dark') return mode;
  return systemDark ? 'dark' : 'light';
}

let state = { mode: 'system', theme: 'dark' };

function compute() {
  const mode = readMode();
  const theme = resolve(mode, !!systemQuery()?.matches);
  if (mode !== state.mode || theme !== state.theme) state = { mode, theme };
  return state;
}

function apply() {
  const { theme } = compute();
  const root = document.documentElement;
  root.classList.toggle('dark', theme === 'dark');
  root.style.colorScheme = theme;
  listeners.forEach((fn) => fn());
}

export function setThemeMode(mode) {
  if (!MODES.includes(mode)) return;
  try {
    if (mode === 'system') localStorage.removeItem(MODE_KEY);
    else localStorage.setItem(MODE_KEY, mode);
    localStorage.removeItem('bindarr.theme');
  } catch {}
  apply();
}

function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function getSnapshot() {
  return compute();
}

// Returns { mode, theme, setMode }: `mode` is the choice, `theme` what
// is showing ('light' or 'dark').
export function useTheme() {
  const { mode, theme } = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);

  useEffect(() => {
    const mq = systemQuery();
    if (!mq) return undefined;
    // Follow the system while the choice is 'system'; another tab
    // changing the choice applies here too.
    const onChange = () => apply();
    mq.addEventListener?.('change', onChange);
    window.addEventListener('storage', onChange);
    return () => {
      mq.removeEventListener?.('change', onChange);
      window.removeEventListener('storage', onChange);
    };
  }, []);

  return { mode, theme, setMode: setThemeMode };
}
