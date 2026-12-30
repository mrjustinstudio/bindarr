import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router';
import { getJSON } from './api.js';
import { useEvents } from './useEvents.js';
import { useTheme, MODES } from './theme.js';

const MODE_LABEL = { system: N('System'), light: N('Light'), dark: N('Dark') };
const nextMode = (m) => MODES[(MODES.indexOf(m) + 1) % MODES.length];
import ShortcutsModal from './components/ShortcutsModal.jsx';
import UserMenu, { MobileUserActions } from './components/UserMenu.jsx';
import LifecycleOverlay from './components/LifecycleOverlay.jsx';
import Login from './components/Login.jsx';
import VersionLabel from './components/VersionLabel.jsx';
import UpdateBanner from './components/UpdateBanner.jsx';
import SchemaAheadBanner from './components/SchemaAheadBanner.jsx';
import SetupStrip from './components/SetupStrip.jsx';
import { setMe, useIsAdmin, useMe } from './me.js';
import ConnectionBanner from './components/ConnectionBanner.jsx';
import Toasts from './components/Toasts.jsx';
import ConfirmHost from './components/ConfirmDialog.jsx';
import { Loading } from './components/states.jsx';
import NavDrawer, { CloseIcon, FoldIcon, MENU_ID, MenuIcon, useSidebarCollapsed } from './components/NavDrawer.jsx';
import { BookOpen, Monitor, Moon, Sun } from 'lucide-react';
import { navFor } from './nav.js';
import { N, currentLanguage, fileFor, setLanguage, t, tp } from './i18n.js';

// Route definitions live in router.jsx — App is just the layout that
// hosts the matched route's element via <Outlet />. This is the data-
// router shape (createBrowserRouter + RouterProvider), required by
// useBlocker for the Settings SPA route guard.

// Refresh cadence for the sidebar attention poll. 30s is fast enough
// to feel responsive after a grab fails, but slow enough that the poll
// disappears into the noise on the API side.
const ATTENTION_POLL_MS = 30_000;

function useAttention() {
  const [attention, setAttention] = useState(null);
  const tickRef = useRef(null);
  // The badges count downloads, which only admins can see; wait until we
  // know who is signed in.
  const me = useMe();
  const admin = me.known && me.role === 'admin';

  useEffect(() => {
    if (!admin) return undefined;
    let cancelled = false;
    async function tick() {
      try {
        const a = await getJSON('/queue/attention');
        if (!cancelled) setAttention(a);
      } catch {
        // Silent — sidebar attention is purely advisory; an API hiccup
        // shouldn't blank out an otherwise-valid badge state. Keep the
        // last known value.
      }
    }
    tickRef.current = tick;
    tick();
    const handle = setInterval(tick, ATTENTION_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(handle);
    };
  }, [admin]);

  // Real-time path: any event that affects queue counts
  // (failed/stuck/wanted) prompts an immediate refetch. Polling
  // continues as the fallback so the badge stays accurate even if
  // the WebSocket is unreachable.
  useEvents(
    ['imported', 'import_failed', 'grab_failed', 'discovered', 'audit_alert'],
    () => { tickRef.current?.(); },
    admin,
  );

  return attention;
}

function AuthGate({ children }) {
  // Bootstraps from /api/auth/status which is in the always-open
  // path list, so it works regardless of method/state. Returns null
  // while loading so we don't flash logged-out UI to a logged-in user.
  const [status, setStatus] = useState(null);
  const navigate = useNavigate();

  async function refresh() {
    try {
      const next = await getJSON('/auth/status');
      setMe(next);
      // Signed in: the pages come in the language kept on the account.
      if (next.language && (fileFor(next.language) || 'en') !== currentLanguage()) {
        await setLanguage(next.language);
      }
      setStatus(next);
    } catch {
      // On error (network, 5xx) fail open — operator can still reach
      // the UI; individual API calls will report their own errors (the
      // server still checks each one, so this shows nothing extra).
      setMe({ method: 'none', role: 'admin' });
      setStatus({ method: 'none', logged_in: true });
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  if (!status) return null;
  if (status.method === 'forms' && !status.logged_in) {
    // A new install goes from the account form to the setup checklist.
    const first = !!status.setup_required;
    return <Login setup={first} onLoggedIn={() => refresh().then(() => { if (first) navigate('/setup'); })} />;
  }
  return children;
}

export default function App() {
  const { mode: themeMode, setMode: setThemeMode } = useTheme();
  const cycleTheme = useCallback(() => setThemeMode(nextMode(themeMode)), [themeMode, setThemeMode]);
  const attention = useAttention();
  const admin = useIsAdmin();
  const [menuOpen, setMenuOpen] = useState(false);
  const [folded, setFolded] = useSidebarCollapsed('bindarr-sidebar-collapsed');
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  const { pathname } = useLocation();

  // Back/forward or a redirect also closes the phone menu.
  useEffect(() => {
    setMenuOpen(false);
  }, [pathname]);

  return (
    <AuthGate>
    {/* h-screen + overflow-hidden on the outer wrapper makes the sidebar a
        viewport-locked column. Without this the layout grows to its tallest
        child (e.g. Settings) and the sidebar's bottom-pinned theme/Settings
        controls slide below the fold. */}
    <div className="h-screen flex overflow-hidden">
      {/* From 768 px: the sidebar, which folds to an icon rail. */}
      <div className="hidden md:flex">
        <Sidebar
          themeMode={themeMode}
          cycleTheme={cycleTheme}
          attention={attention}
          folded={folded}
          onFold={() => setFolded((f) => !f)}
        />
      </div>

      {/* Under 768 px: the menu button slides the same sidebar in from
          the left (components/NavDrawer.jsx: backdrop tap, Esc, a link or
          the close button closes it; focus stays inside). */}
      <NavDrawer open={menuOpen} onClose={closeMenu} label={t('Menu')} className="bg-white dark:bg-zinc-900">
        <Sidebar
          themeMode={themeMode}
          cycleTheme={cycleTheme}
          attention={attention}
          inMenu
          onClose={closeMenu}
        />
      </NavDrawer>

      <div className="flex-1 flex flex-col min-w-0">
        {/* h-14 fixes the header height so its bottom border lines up exactly
            with the sidebar logo's bottom border (which is also h-14). Without
            an explicit height the two boxes pick up slightly different content
            heights and the borders don't meet at the corner. On a phone the
            header is the menu button and the name. */}
        <header className="h-14 border-b border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shrink-0">
          <div className="pl-1 pr-3 md:px-6 h-full flex items-center gap-2">
            <button
              type="button"
              onClick={() => setMenuOpen(true)}
              aria-label={t('Open menu')}
              data-menu-opener
              aria-expanded={menuOpen}
              aria-controls={menuOpen ? MENU_ID : undefined}
              className="md:hidden relative flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-zinc-700 hover:bg-zinc-100 dark:text-zinc-200 dark:hover:bg-zinc-800"
            >
              <MenuIcon />
              {attention && activityBadge(attention) && (
                <span className="absolute right-2 top-2 h-2 w-2 rounded-full bg-red-500" aria-hidden="true" />
              )}
            </button>
            <Link
              to="/dashboard"
              className="md:hidden flex items-center gap-2 text-teal-700 dark:text-teal-300 shrink-0"
            >
              <BookOpen size={22} aria-hidden="true" />
              <span className="text-lg font-semibold tracking-tight">Bindarr</span>
            </Link>
            <div className="ml-auto pl-2 shrink-0 hidden md:block">
              <UserMenu />
            </div>
          </div>
        </header>

        <ConnectionBanner />
        {admin && <SchemaAheadBanner />}
        {admin && <UpdateBanner />}
        {admin && <SetupStrip />}

        <main className="flex-1 min-w-0 px-4 md:px-6 py-4 md:py-6 overflow-y-auto">
          {/* Suspense fallback covers the brief gap while a route's
              chunk loads. Most chunks are small enough that the
              fallback flicker is sub-frame on a fast connection. */}
          <Suspense fallback={<PageLoading />}>
            <Outlet />
          </Suspense>
        </main>
      </div>

      {/* Global help — listens for `?` (when focus isn't in an input). */}
      <ShortcutsModal />
      <Toasts />
      <LifecycleOverlay />
      <ConfirmHost />
    </div>
    </AuthGate>
  );
}

function PageLoading() {
  // Minimal placeholder while the route chunk loads — sub-frame on
  // a fast connection, perceptible on a cold load + slow link.
  return <Loading shape="rows" />;
}

function Sidebar({ themeMode, cycleTheme, attention, folded = false, onFold, inMenu = false, onClose }) {
  // inMenu: the phone menu, always full width with every label, a close
  // button and the user actions. Otherwise the sidebar from 768 px, which
  // folds to an icon rail (folded): names stay as tooltips and for screen
  // readers, and children show only when unfolded.
  const rail = folded && !inMenu;
  const widthCls = inMenu ? 'w-full flex-1' : rail ? 'w-14' : 'w-56';
  const admin = useIsAdmin();
  const { pathname } = useLocation();
  const items = navFor(admin, pathname);
  const foldLabel = folded ? t('Expand sidebar') : t('Collapse sidebar');
  return (
    <aside className={`${widthCls} shrink-0 border-r border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex flex-col min-h-0`}>
      <div className={`h-14 shrink-0 flex items-center border-b border-zinc-200 dark:border-zinc-800 ${rail ? 'justify-center' : 'pl-4 pr-1'}`}>
        <Link
          to="/dashboard"
          title={rail ? 'Bindarr' : undefined}
          className="flex items-center gap-2 text-teal-700 dark:text-teal-300 hover:text-teal-600 dark:hover:text-teal-200"
        >
          <BookOpen size={22} aria-hidden="true" />
          <span className={`${rail ? 'sr-only' : ''} text-xl font-semibold tracking-tight`}>Bindarr</span>
        </Link>
        {inMenu && (
          <button
            type="button"
            onClick={onClose}
            aria-label={t('Close menu')}
            className="ml-auto flex h-11 w-11 items-center justify-center rounded-md text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            <CloseIcon />
          </button>
        )}
      </div>

      <nav aria-label={t('Main')} className="flex-1 overflow-y-auto py-3">
        <ul className="px-2 space-y-0.5">
          {items.map((item) => (
            <li key={item.label}>
              <SidebarLink {...item} attention={attention} rail={rail} end={!item.children?.length} />
              {item.open && !rail && item.children?.length > 0 && (
                <ul className="mt-0.5 mb-1 space-y-0.5" aria-label={t(item.label)}>
                  {item.children.map((c) => (
                    <li key={c.to}>
                      <SidebarLink {...c} child end />
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      </nav>

      <div className="shrink-0 border-t border-zinc-200 dark:border-zinc-800 p-2 space-y-1">
        <button
          type="button"
          onClick={cycleTheme}
          title={t('Theme: {mode}. Click for {next}. Also on My account.', { mode: t(MODE_LABEL[themeMode]), next: t(MODE_LABEL[nextMode(themeMode)]) })}
          aria-label={t('Theme: {mode}. Switch to {next}', { mode: t(MODE_LABEL[themeMode]), next: t(MODE_LABEL[nextMode(themeMode)]) })}
          className={`flex items-center gap-3 w-full min-h-[44px] rounded-md text-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800 ${rail ? 'justify-center' : 'px-3'}`}
        >
          {themeMode === 'dark' ? <Moon size={18} aria-hidden="true" /> : themeMode === 'light' ? <Sun size={18} aria-hidden="true" /> : <Monitor size={18} aria-hidden="true" />}
          <span className={rail ? 'sr-only' : ''}>{t('Theme: {mode}', { mode: t(MODE_LABEL[themeMode]) })}</span>
        </button>
        {/* The user actions are in the phone menu only; from 768 px the
            header has the UserMenu dropdown instead. */}
        {inMenu && <MobileUserActions />}
        {!inMenu && (
          <button
            type="button"
            onClick={onFold}
            aria-label={foldLabel}
            aria-expanded={!folded}
            title={foldLabel}
            className={`flex items-center w-full min-h-[44px] rounded-md text-zinc-500 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800 ${rail ? 'justify-center' : 'px-3'}`}
          >
            <FoldIcon folded={folded} />
          </button>
        )}
        {!rail && <VersionLabel className="px-3 pt-1" />}
      </div>
    </aside>
  );
}

function SidebarLink({ to, icon: Icon, label, attentionKey, attention, rail = false, child = false, end = false, open = false }) {
  // Activity's badge is alerting (red, counts failed+stuck); the design
  // keeps count badges to Activity and System (B1.3). On the folded rail
  // the label is for screen readers only and the badge shrinks to a dot.
  // A parent whose part of the app is open stays highlighted (open).
  const badge = attention && attentionKey === 'activity' ? activityBadge(attention) : null;
  const titleAttr = badge?.tooltip || t(label);
  const tone = (active) =>
    active
      ? child
        ? 'bg-teal-50 text-teal-800 font-medium dark:bg-teal-900/40 dark:text-teal-200'
        : 'bg-teal-600 text-white dark:bg-teal-600'
      : 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-white';
  return (
    <NavLink
      to={to}
      end={end}
      title={titleAttr}
      className={({ isActive }) =>
        `flex items-center gap-3 rounded-md text-sm relative ${child ? 'min-h-[36px] pl-9 pr-3' : `min-h-[44px] ${rail ? 'justify-center' : 'px-3'}`} ${tone(child ? isActive : isActive || open)}`
      }
    >
      <Icon size={child ? 16 : 18} aria-hidden="true" className="shrink-0" />
      <span className={rail ? 'sr-only' : ''}>{t(label)}</span>
      {badge && rail && (
        <span
          aria-label={badge.tooltip}
          className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-red-500"
        />
      )}
      {badge && !rail && (
        <span
          aria-label={badge.tooltip}
          className="ml-auto inline-flex items-center justify-center min-w-[1.25rem] h-5 px-1.5 rounded-full text-[11px] font-semibold tabular-nums bg-red-100 text-red-700 dark:bg-red-900/60 dark:text-red-200"
        >
          {badge.label}
        </span>
      )}
    </NavLink>
  );
}

export function activityBadge(attention) {
  const failed = attention.failed || 0;
  const stuck = attention.stuck || 0;
  const total = failed + stuck;
  if (total === 0) return null;
  const parts = [];
  if (failed > 0) parts.push(tp(failed, '{n} failed', '{n} failed'));
  if (stuck > 0) parts.push(tp(stuck, '{n} stuck', '{n} stuck'));
  return {
    tone: 'alert',
    label: total > 99 ? '99+' : String(total),
    tooltip: t('Activity: {counts}', { counts: parts.join(', ') }),
  };
}


