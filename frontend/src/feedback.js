import { useEffect, useState, useSyncExternalStore } from 'react';
import { t } from './i18n.js';

// Shared pieces behind the states kit (components/states.jsx), the toasts
// (components/Toasts.jsx) and the confirm dialog (components/ConfirmDialog.jsx).
// Kept out of the component files so fast refresh keeps working.

// --- Error text --------------------------------------------------------------

// A raw browser, socket or status-code message never shows on its own
// (DESIGN-RULES A3.4): it goes under "Show details".
const RAW = /^(failed to fetch|networkerror|load failed|typeerror|\d{3}\b|err_|econn|socket)/i;

export function errorText(error) {
  if (!error) return '';
  const msg = typeof error === 'string' ? error : error.message || String(error);
  if (RAW.test(msg.trim())) return t('Something went wrong. Try again, or look in Logs for the reason.');
  return msg;
}

export function errorDetails(error) {
  if (!error) return '';
  if (typeof error === 'string') return RAW.test(error.trim()) ? error : '';
  if (error.details) return error.details;
  const msg = error.message || '';
  return RAW.test(msg.trim()) ? msg : '';
}

export function isNotSetUp(error) {
  return !!error && typeof error === 'object' && error.kind === 'not_set_up';
}

// true once a load has taken ms (5 s): pages add "Still working…".
export function useSlow(active, ms = 5000) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!active) return undefined;
    const timer = setTimeout(() => setSlow(true), ms);
    return () => {
      clearTimeout(timer);
      setSlow(false);
    };
  }, [active, ms]);
  return active && slow;
}

// --- A tiny store ---------------------------------------------------------

function store(initial) {
  let value = initial;
  const subs = new Set();
  return {
    get: () => value,
    set(next) {
      value = typeof next === 'function' ? next(value) : next;
      for (const fn of [...subs]) fn();
    },
    subscribe(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}

// --- Toasts (DESIGN-RULES A3.8) -------------------------------------------

// toast('Saved') / toast.error('Couldn't save') / toast('Removed', { undo })
// Done toasts go after 5 seconds; errors stay until closed.
export const TOAST_MS = 5000;
const toasts = store([]);
let nextId = 1;

function push(kind, message, opts = {}) {
  const id = nextId++;
  toasts.set((list) => [...list.slice(-3), { id, kind, message, undo: opts.undo, details: opts.details }]);
  if (kind !== 'error') setTimeout(() => dismissToast(id), opts.ms ?? TOAST_MS);
  return id;
}

export function toast(message, opts) {
  return push('done', message, opts);
}
toast.error = (message, opts) => push('error', message, opts);
toast.info = (message, opts) => push('info', message, opts);

export function dismissToast(id) {
  toasts.set((list) => list.filter((item) => item.id !== id));
}

export function useToasts() {
  return useSyncExternalStore(toasts.subscribe, toasts.get, toasts.get);
}

export function _resetToasts() {
  toasts.set([]);
}

// --- Confirm (DESIGN-RULES A4) --------------------------------------------

// const ok = await confirmAction({ title: 'Delete this backup?',
//   body: 'The file is deleted for good.', action: 'Delete' });
// Resolves true for the red button, false for Cancel or Esc. Replaces the
// browser's own confirm(); the one <ConfirmHost/> in App draws it.
const confirms = store(null);

// detail: extra lines in a code box (file paths), shown under the sentence.
export function confirmAction({ title, body = '', detail = '', action = t('Delete'), danger = true }) {
  return new Promise((resolve) => {
    // A second ask while one is open answers the first with Cancel.
    confirms.get()?.resolve(false);
    confirms.set({ title, body, detail, action, danger, resolve });
  });
}

export function answerConfirm(ok) {
  const open = confirms.get();
  if (!open) return;
  confirms.set(null);
  open.resolve(ok);
}

export function useConfirmState() {
  return useSyncExternalStore(confirms.subscribe, confirms.get, confirms.get);
}

// An action's error as a toast that stays until closed, technical text
// under Show details.
export function toastError(error) {
  return toast.error(errorText(error), { details: errorDetails(error) });
}
