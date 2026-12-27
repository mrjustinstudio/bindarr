import { useEffect, useRef, useState } from 'react';
import { postJSON } from '../api.js';

// User-menu surface, in two shapes:
//   - <UserMenu /> (default export) — top-right header dropdown for
//     desktop. Mirrors the *arr person-icon menu without Logout
//     (Bindarr is single-operator).
//   - <MobileUserActions /> — flat row layout for the mobile drawer
//     where vertical space is plentiful and a dropdown would be
//     awkward inside another overlay.
// Both share the action logic via the useUserActions hook so
// shortcuts, restart, and shutdown behave identically on both.
//
// The "?" item opens the global ShortcutsModal by dispatching a
// synthetic `?` keystroke — the modal's own handler picks it up,
// keeping ShortcutsModal self-contained.

function useUserActions(onAfterFire) {
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const [confirm, setConfirm] = useState(null);

  function openShortcuts() {
    onAfterFire?.();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '?' }));
  }

  async function fire(kind) {
    setBusy(kind);
    setError(null);
    try {
      await postJSON(`/system/${kind}`);
      setConfirm(null);
      onAfterFire?.();
      window.alert(
        kind === 'restart'
          ? 'Restart signaled. The container will come back up if your restart policy allows; reload the page once it returns.'
          : 'Shutdown signaled. If your container has --restart=unless-stopped or always, it will come back up — `docker stop` from the host to keep it down.',
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(null);
    }
  }

  return { busy, error, confirm, setConfirm, openShortcuts, fire };
}

export default function UserMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const actions = useUserActions(() => setOpen(false));

  useEffect(() => {
    if (!open) return undefined;
    function onClick(e) {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    }
    function onKey(e) {
      if (e.key === 'Escape') setOpen(false);
    }
    document.addEventListener('mousedown', onClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const { busy, error, confirm, setConfirm, openShortcuts, fire } = actions;

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="User menu"
        className="p-2 rounded-md text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-white"
      >
        <PersonCircleIcon />
      </button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 mt-2 w-56 z-40 rounded-md border border-zinc-200 bg-white shadow-lg dark:border-zinc-800 dark:bg-zinc-900 overflow-hidden"
        >
          <MenuItem onClick={openShortcuts} icon={<KeyIcon />}>
            Keyboard Shortcuts
          </MenuItem>
          <div className="border-t border-zinc-200 dark:border-zinc-800" />
          <MenuItem
            onClick={() => setConfirm({ kind: 'restart' })}
            icon={<RefreshIcon />}
            disabled={busy !== null}
          >
            Restart
          </MenuItem>
          <MenuItem
            onClick={() => setConfirm({ kind: 'shutdown' })}
            icon={<PowerIcon />}
            danger
            disabled={busy !== null}
          >
            Shutdown
          </MenuItem>
          {error && (
            <p className="px-3 py-2 text-xs text-red-600 dark:text-red-400 border-t border-zinc-200 dark:border-zinc-800">
              {error}
            </p>
          )}
        </div>
      )}

      {confirm && (
        <ConfirmDialog
          kind={confirm.kind}
          busy={busy === confirm.kind}
          onCancel={() => setConfirm(null)}
          onConfirm={() => fire(confirm.kind)}
        />
      )}
    </div>
  );
}

export function MobileUserActions() {
  // Flat-row variant for the mobile drawer. Uses the same action
  // logic as UserMenu (shortcuts / restart / shutdown + confirm
  // dialog) but skips the dropdown wrapper since the drawer itself
  // is the container.
  const { busy, error, confirm, setConfirm, openShortcuts, fire } = useUserActions();

  return (
    <>
      <button
        type="button"
        onClick={openShortcuts}
        data-closes-menu
        className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-zinc-700 hover:bg-zinc-100 dark:text-zinc-200 dark:hover:bg-zinc-800"
      >
        <KeyIcon /> Keyboard Shortcuts
      </button>
      <button
        type="button"
        onClick={() => setConfirm({ kind: 'restart' })}
        disabled={busy !== null}
        className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:text-zinc-200 dark:hover:bg-zinc-800"
      >
        <RefreshIcon /> Restart
      </button>
      <button
        type="button"
        onClick={() => setConfirm({ kind: 'shutdown' })}
        disabled={busy !== null}
        className="flex items-center gap-3 w-full px-3 py-2 rounded-md text-sm text-red-600 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/40"
      >
        <PowerIcon /> Shutdown
      </button>
      {error && (
        <p className="px-3 py-1 text-xs text-red-600 dark:text-red-400">{error}</p>
      )}
      {confirm && (
        <ConfirmDialog
          kind={confirm.kind}
          busy={busy === confirm.kind}
          onCancel={() => setConfirm(null)}
          onConfirm={() => fire(confirm.kind)}
        />
      )}
    </>
  );
}

function MenuItem({ onClick, icon, danger, disabled, children }) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      disabled={disabled}
      className={`flex items-center gap-2 w-full px-3 py-2 text-sm text-left transition disabled:opacity-50 ${
        danger
          ? 'text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40'
          : 'text-zinc-700 hover:bg-zinc-100 dark:text-zinc-200 dark:hover:bg-zinc-800'
      }`}
    >
      <span className="opacity-80">{icon}</span>
      {children}
    </button>
  );
}

function ConfirmDialog({ kind, busy, onCancel, onConfirm }) {
  const isShutdown = kind === 'shutdown';
  return (
    <div
      role="dialog"
      aria-modal="true"
      onClick={onCancel}
      className="fixed inset-0 z-50 flex items-center justify-center p-3 bg-black/50 backdrop-blur-xs"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-sm rounded-lg max-h-full overflow-y-auto border border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900"
      >
        <div className="px-5 py-3 border-b border-zinc-200 dark:border-zinc-800">
          <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            {isShutdown ? 'Shutdown Bindarr?' : 'Restart Bindarr?'}
          </h2>
        </div>
        <p className="px-5 py-3 text-sm text-zinc-600 dark:text-zinc-400">
          {isShutdown
            ? 'The daemon will exit. Your container/orchestrator may bring it back up automatically — `docker stop` from the host is the supported way to keep it down.'
            : 'The daemon exits and your container/orchestrator restarts it. The UI will be unreachable for a few seconds.'}
        </p>
        <div className="px-5 pb-4 pt-1 flex items-center gap-2 justify-end">
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="px-3 py-1.5 text-sm rounded-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={busy}
            className={`px-3 py-1.5 text-sm rounded-sm font-medium text-white transition disabled:opacity-50 ${
              isShutdown ? 'bg-red-600 hover:bg-red-700' : 'bg-teal-600 hover:bg-teal-700'
            }`}
          >
            {busy ? '…' : isShutdown ? 'Shutdown' : 'Restart'}
          </button>
        </div>
      </div>
    </div>
  );
}

function PersonCircleIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <circle cx="12" cy="10" r="3" />
      <path d="M6.6 18.4a7 7 0 0 1 10.8 0" />
    </svg>
  );
}

function KeyIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21 2l-2 2m-7.6 7.6a5 5 0 1 1-7.07 7.07 5 5 0 0 1 7.07-7.07zM15.5 7.5l1.5 1.5L19 7l-1.5-1.5z" />
    </svg>
  );
}

function RefreshIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polyline points="23 4 23 10 17 10" />
      <polyline points="1 20 1 14 7 14" />
      <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
    </svg>
  );
}

function PowerIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M18.36 6.64a9 9 0 1 1-12.73 0" />
      <line x1="12" y1="2" x2="12" y2="12" />
    </svg>
  );
}
