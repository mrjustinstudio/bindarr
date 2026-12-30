import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import { getJSON, postJSON } from '../api.js';
import { useMe } from '../me.js';
import { confirmAction } from '../feedback.js';
import { restart, shutDown } from '../lifecycle.js';
import { MODES, useTheme } from '../theme.js';
import { CircleUser, Keyboard, LogOut, Monitor, Moon, Power, RefreshCw, Sun } from 'lucide-react';
import { N, t } from '../i18n.js';
import LanguagePicker from './LanguagePicker.jsx';

// The user menu (DESIGN-RULES B1.4), in two shapes:
//   - <UserMenu /> (default export): the round person icon at top right
//     on desktop, opening a menu in this order: My account, Theme;
//     Keyboard shortcuts; Restart and Shut down (admins); Sign out.
//     Arrows move, Home/End jump, Esc closes and returns to the icon.
//   - <MobileUserActions />: the same items as rows in the phone menu.
// Both share useUserActions, so the confirm dialogs and what follows
// (the "Restarting…" overlay, lifecycle.js) are the same.
//
// Shut down shows only where Bindarr runs on its own: in Docker the
// container would start it again (restart: unless-stopped), so there it's
// Restart only. Language joins Theme with the five languages.

const MODE_LABEL = { system: N('System'), light: N('Light'), dark: N('Dark') };
const MODE_ICON = { system: Monitor, light: Sun, dark: Moon };

function useUserActions(onAfterFire) {
  const me = useMe();
  const admin = me.role === 'admin';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  // Until /system/lifecycle answers, offer Restart only (the safe guess).
  const [canShutDown, setCanShutDown] = useState(false);

  useEffect(() => {
    if (!admin) return undefined;
    let live = true;
    getJSON('/system/lifecycle')
      .then((r) => { if (live) setCanShutDown(!!r.can_shut_down); })
      .catch(() => {});
    return () => { live = false; };
  }, [admin]);

  function openShortcuts() {
    onAfterFire?.();
    // ShortcutsModal listens for "?" itself.
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '?' }));
  }

  async function signOut() {
    try {
      await postJSON('/auth/logout');
    } finally {
      // The sign-in screen comes back on reload (AuthGate re-checks).
      window.location.reload();
    }
  }

  async function ask(kind) {
    const shut = kind === 'shutdown';
    onAfterFire?.();
    const ok = await confirmAction({
      title: shut ? t('Shut down Bindarr?') : t('Restart Bindarr?'),
      body: shut
        ? t('Bindarr stops, and nothing is searched, downloaded or imported until you start it again. A scan or import that’s running finishes its current item first.')
        : t('Bindarr stops and starts again. Pages can’t reach it for a few seconds; a scan or import that’s running finishes its current item first.'),
      action: shut ? t('Shut down') : t('Restart'),
      danger: shut,
    });
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      await (shut ? shutDown() : restart());
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return { me, admin, busy, error, canShutDown, ask, openShortcuts, signOut };
}

function ThemeChoices({ itemRole, className }) {
  const { mode, setMode } = useTheme();
  return (
    <div role="group" aria-label={t('Theme')} className={className}>
      {MODES.map((m) => {
        const Icon = MODE_ICON[m];
        const on = mode === m;
        return (
          <button
            key={m}
            type="button"
            role={itemRole}
            aria-checked={on}
            onClick={() => setMode(m)}
            className={`flex flex-1 items-center justify-center gap-1 min-h-[32px] rounded px-2 text-xs ${on
              ? 'bg-teal-50 text-teal-800 ring-1 ring-teal-600 dark:bg-teal-900/30 dark:text-teal-200 dark:ring-teal-500'
              : 'text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800'}`}
          >
            <Icon size={13} aria-hidden="true" />
            {t(MODE_LABEL[m])}
          </button>
        );
      })}
    </div>
  );
}

export default function UserMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const buttonRef = useRef(null);
  const menuRef = useRef(null);
  const close = (refocus = false) => {
    setOpen(false);
    if (refocus) buttonRef.current?.focus();
  };
  const { me, admin, busy, error, canShutDown, ask, openShortcuts, signOut } = useUserActions(() => setOpen(false));
  const navigate = useNavigate();
  const signedIn = me.method === 'forms' && !!me.username;

  const items = () => [...(menuRef.current?.querySelectorAll('[role^="menuitem"]:not([disabled])') ?? [])];

  useEffect(() => {
    if (!open) return undefined;
    items()[0]?.focus();
    function onClick(e) {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    }
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [open]);

  function onKeyDown(e) {
    const list = items();
    const at = list.indexOf(document.activeElement);
    const go = (i) => { e.preventDefault(); list[(i + list.length) % list.length]?.focus(); };
    if (e.key === 'Escape') { e.preventDefault(); close(true); }
    else if (e.key === 'ArrowDown' || (e.key === 'ArrowRight' && at >= 0)) go(at + 1);
    else if (e.key === 'ArrowUp' || (e.key === 'ArrowLeft' && at >= 0)) go(at - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(list.length - 1);
    else if (e.key === 'Tab') setOpen(false);
  }

  return (
    <div className="relative" ref={ref}>
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => { if (e.key === 'ArrowDown' && !open) { e.preventDefault(); setOpen(true); } }}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t('User menu')}
        className="p-2 rounded-full text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-white"
      >
        <CircleUser size={22} aria-hidden="true" />
      </button>

      {open && (
        <div
          ref={menuRef}
          role="menu"
          aria-label={t('User menu')}
          onKeyDown={onKeyDown}
          className="absolute right-0 mt-2 w-64 z-40 rounded-md border border-zinc-200 bg-white shadow-lg dark:border-zinc-800 dark:bg-zinc-900 overflow-hidden"
        >
          {signedIn && (
            <p className="px-3 py-2 text-xs text-zinc-500 dark:text-zinc-400 border-b border-zinc-200 dark:border-zinc-800">
              {t('Signed in as {name}', { name: <span className="font-medium text-zinc-800 dark:text-zinc-200">{me.username}</span> })}
              {' · '}{admin ? t('Admin') : t('User')}
            </p>
          )}
          <MenuItem onClick={() => { setOpen(false); navigate('/account'); }} icon={<CircleUser size={14} aria-hidden="true" />}>
            {t('My account')}
          </MenuItem>
          <div className="px-3 pt-2 pb-2">
            <p className="mb-1 text-xs text-zinc-500 dark:text-zinc-400">{t('Theme')}</p>
            <ThemeChoices itemRole="menuitemradio" className="flex gap-1" />
          </div>
          <div className="px-3 pb-3">
            <label htmlFor="menu-language" className="mb-1 block text-xs text-zinc-500 dark:text-zinc-400">{t('Language')}</label>
            <LanguagePicker id="menu-language" />
          </div>
          <div className="border-t border-zinc-200 dark:border-zinc-800" />
          <MenuItem onClick={openShortcuts} icon={<Keyboard size={14} aria-hidden="true" />} hint="?">
            {t('Keyboard shortcuts')}
          </MenuItem>
          {admin && (
            <>
              <div className="border-t border-zinc-200 dark:border-zinc-800" />
              <MenuItem onClick={() => ask('restart')} icon={<RefreshCw size={14} aria-hidden="true" />} disabled={busy}>
                {t('Restart')}
              </MenuItem>
              {canShutDown && (
                <MenuItem onClick={() => ask('shutdown')} icon={<Power size={14} aria-hidden="true" />} danger disabled={busy}>
                  {t('Shut down')}
                </MenuItem>
              )}
            </>
          )}
          {signedIn && (
            <>
              <div className="border-t border-zinc-200 dark:border-zinc-800" />
              <MenuItem onClick={signOut} icon={<LogOut size={14} aria-hidden="true" />}>
                {t('Sign out')}
              </MenuItem>
            </>
          )}
        </div>
      )}
      {error && !open && (
        <p role="alert" className="absolute right-0 mt-2 w-64 z-40 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
          {error}
        </p>
      )}
    </div>
  );
}

export function MobileUserActions() {
  const { me, admin, busy, error, canShutDown, ask, openShortcuts, signOut } = useUserActions();
  const navigate = useNavigate();
  const signedIn = me.method === 'forms' && !!me.username;
  const row = 'flex items-center gap-3 w-full min-h-[44px] px-3 rounded-md text-sm text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:text-zinc-200 dark:hover:bg-zinc-800';

  return (
    <>
      {signedIn && (
        <p className="px-3 pt-1 text-xs text-zinc-500 dark:text-zinc-400">
          {t('Signed in as {name} · {role}', { name: me.username, role: admin ? t('Admin') : t('User') })}
        </p>
      )}
      <button type="button" onClick={() => navigate('/account')} data-closes-menu className={row}>
        <CircleUser size={14} aria-hidden="true" /> {t('My account')}
      </button>
      <div className="px-3 py-1">
        <label htmlFor="phone-language" className="mb-1 block text-xs text-zinc-500 dark:text-zinc-400">{t('Language')}</label>
        <LanguagePicker id="phone-language" />
      </div>
      <button type="button" onClick={openShortcuts} data-closes-menu className={row}>
        <Keyboard size={14} aria-hidden="true" /> {t('Keyboard shortcuts')}
      </button>
      {admin && (
        <>
          <button type="button" onClick={() => ask('restart')} disabled={busy} data-closes-menu className={row}>
            <RefreshCw size={14} aria-hidden="true" /> {t('Restart')}
          </button>
          {canShutDown && (
            <button
              type="button"
              onClick={() => ask('shutdown')}
              disabled={busy}
              data-closes-menu
              className="flex items-center gap-3 w-full min-h-[44px] px-3 rounded-md text-sm text-red-700 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/40"
            >
              <Power size={14} aria-hidden="true" /> {t('Shut down')}
            </button>
          )}
        </>
      )}
      {signedIn && (
        <button type="button" onClick={signOut} className={row}>
          <LogOut size={14} aria-hidden="true" /> {t('Sign out')}
        </button>
      )}
      {error && <p role="alert" className="px-3 py-1 text-xs text-red-600 dark:text-red-400">{error}</p>}
    </>
  );
}

function MenuItem({ onClick, icon, danger, disabled, hint, children }) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      disabled={disabled}
      className={`flex items-center gap-2 w-full px-3 py-2 text-sm text-left transition disabled:opacity-50 focus:outline-none focus-visible:bg-zinc-100 dark:focus-visible:bg-zinc-800 ${
        danger
          ? 'text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40'
          : 'text-zinc-700 hover:bg-zinc-100 dark:text-zinc-200 dark:hover:bg-zinc-800'
      }`}
    >
      <span className="opacity-80">{icon}</span>
      <span className="flex-1">{children}</span>
      {hint && <kbd className="text-xs text-zinc-400">{hint}</kbd>}
    </button>
  );
}
