// Restart and Shut down from the user menu (DESIGN-RULES B1.4): after
// Restart the page shows "Restarting…" and reloads by itself once a new
// Bindarr answers; after Shut down it says Bindarr has stopped.
//
// The state lives here, not in the menu, because the menu closes (and the
// phone menu unmounts) while the overlay must stay up. LifecycleOverlay in
// App.jsx shows it.
import { useSyncExternalStore } from 'react';
import { getJSON, postJSON } from './api.js';

export const POLL_MS = 2000;
export const GIVE_UP_MS = 3 * 60 * 1000;

let state = { phase: null }; // null | 'restarting' | 'slow' | 'stopped'
const listeners = new Set();

function set(next) {
  state = next;
  listeners.forEach((l) => l());
}

export function useLifecycle() {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => state,
    () => state,
  );
}

// Stays in the module so tests can swap it.
export const io = { reload: () => window.location.reload() };

export async function restart() {
  let before = null;
  try {
    before = (await getJSON('/system/lifecycle')).started;
  } catch { /* an older Bindarr: wait for it to go away and come back */ }
  await postJSON('/system/restart');
  set({ phase: 'restarting' });
  const t0 = Date.now();
  let wentAway = false;
  for (;;) {
    await new Promise((r) => setTimeout(r, POLL_MS));
    if (Date.now() - t0 > GIVE_UP_MS && state.phase === 'restarting') set({ phase: 'slow' });
    try {
      const { started } = await getJSON('/system/lifecycle');
      if ((before && started !== before) || (!before && wentAway)) {
        io.reload();
        return;
      }
    } catch {
      wentAway = true;
    }
  }
}

export async function shutDown() {
  await postJSON('/system/shutdown');
  set({ phase: 'stopped' });
}

export function _reset() {
  set({ phase: null });
}
