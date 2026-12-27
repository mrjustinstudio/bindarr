import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router';
import { getJSON } from './api.js';
import { useEvents } from './useEvents.js';
import { useTheme } from './theme.js';
import ShortcutsModal from './components/ShortcutsModal.jsx';
import UserMenu, { MobileUserActions } from './components/UserMenu.jsx';
import Login from './components/Login.jsx';
import VersionLabel from './components/VersionLabel.jsx';
import NavDrawer, { CloseIcon, FoldIcon, MENU_ID, MenuIcon, useSidebarCollapsed } from './components/NavDrawer.jsx';

// Route definitions live in router.jsx — App is just the layout that
// hosts the matched route's element via <Outlet />. This is the data-
// router shape (createBrowserRouter + RouterProvider), required by
// useBlocker for the Settings SPA route guard.

const TABS = [
  { to: '/ebooks', label: 'eBooks' },
  { to: '/audiobooks', label: 'AudioBooks' },
  { to: '/comics', label: 'Comics' },
  { to: '/magazines', label: 'Magazines' },
];

const SIDEBAR_GROUPS = [
  {
    label: 'Library',
    items: [
      { to: '/wanted', icon: BookmarkIcon, label: 'Wanted', attentionKey: 'wanted' },
      { to: '/calendar', icon: CalendarIcon, label: 'Calendar' },
    ],
  },
  {
    label: 'Catalog',
    items: [
      { to: '/authors', icon: PersonIcon, label: 'Authors' },
      { to: '/series', icon: StackIcon, label: 'Series' },
    ],
  },
  {
    label: 'Tools',
    items: [
      { to: '/import', icon: FolderIcon, label: 'Manual import' },
      { to: '/activity', icon: ActivityIcon, label: 'Activity', attentionKey: 'activity' },
      { to: '/history', icon: ClockIcon, label: 'History' },
      { to: '/logs', icon: LogsIcon, label: 'Logs' },
      { to: '/breakdowns', icon: ChartIcon, label: 'Breakdowns' },
    ],
  },
];

// Refresh cadence for the sidebar attention poll. 30s is fast enough
// to feel responsive after a grab fails, but slow enough that the poll
// disappears into the noise on the API side.
const ATTENTION_POLL_MS = 30_000;

function useAttention() {
  const [attention, setAttention] = useState(null);
  const tickRef = useRef(null);

  useEffect(() => {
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
  }, []);

  // Real-time path: any event that affects queue counts
  // (failed/stuck/wanted) prompts an immediate refetch. Polling
  // continues as the fallback so the badge stays accurate even if
  // the WebSocket is unreachable.
  useEvents(
    ['imported', 'import_failed', 'grab_failed', 'discovered', 'audit_alert'],
    () => { tickRef.current?.(); },
  );

  return attention;
}

function AuthGate({ children }) {
  // Bootstraps from /api/auth/status which is in the always-open
  // path list, so it works regardless of method/state. Returns null
  // while loading so we don't flash logged-out UI to a logged-in user.
  const [status, setStatus] = useState(null);

  async function refresh() {
    try {
      const next = await getJSON('/auth/status');
      setStatus(next);
    } catch {
      // On error (network, 5xx) fail open — operator can still reach
      // the UI; individual API calls will report their own errors.
      setStatus({ method: 'none', logged_in: true });
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  if (!status) return null;
  if (status.method === 'forms' && !status.logged_in) {
    return <Login setup={!!status.setup_required} onLoggedIn={refresh} />;
  }
  return children;
}

export default function App() {
  const [theme, toggleTheme] = useTheme();
  const attention = useAttention();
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
          theme={theme}
          toggleTheme={toggleTheme}
          attention={attention}
          folded={folded}
          onFold={() => setFolded((f) => !f)}
        />
      </div>

      {/* Under 768 px: the menu button slides the same sidebar in from
          the left (components/NavDrawer.jsx: backdrop tap, Esc, a link or
          the close button closes it; focus stays inside). */}
      <NavDrawer open={menuOpen} onClose={closeMenu} label="Menu" className="bg-white dark:bg-zinc-900">
        <Sidebar
          theme={theme}
          toggleTheme={toggleTheme}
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
            header is the menu button and the name; the book tabs are in the
            menu. */}
        <header className="h-14 border-b border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shrink-0">
          <div className="pl-1 pr-3 md:px-6 h-full flex items-center gap-2">
            <button
              type="button"
              onClick={() => setMenuOpen(true)}
              aria-label="Open menu"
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
              <BookOpenIcon />
              <span className="text-lg font-semibold tracking-tight">Bindarr</span>
            </Link>
            <nav aria-label="Books" className="hidden md:flex min-w-0 items-center gap-2 overflow-x-auto">
              {TABS.map((t) => (
                <NavLink
                  key={t.to}
                  to={t.to}
                  className={({ isActive }) =>
                    `px-3 py-1.5 rounded-md text-sm whitespace-nowrap transition ${
                      isActive
                        ? 'bg-teal-600 text-white dark:bg-teal-500'
                        : 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-white'
                    }`
                  }
                >
                  {t.label}
                </NavLink>
              ))}
            </nav>
            <div className="ml-auto pl-2 shrink-0 hidden md:block">
              <UserMenu />
            </div>
          </div>
        </header>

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
    </div>
    </AuthGate>
  );
}

function PageLoading() {
  // Minimal placeholder while the route chunk loads — sub-frame on
  // a fast connection, perceptible on a cold load + slow link.
  return (
    <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</p>
  );
}

// The book tabs live in the header from 768 px; the phone menu lists them.
const BOOK_GROUP = {
  label: 'Books',
  items: TABS.map((t) => ({ ...t, icon: BookOpenIcon })),
};

function Sidebar({ theme, toggleTheme, attention, folded = false, onFold, inMenu = false, onClose }) {
  // inMenu: the phone menu, always full width with every label, the
  // book tabs, a close button and the user actions. Otherwise the
  // sidebar from 768 px, which folds to an icon rail (folded): names stay
  // as tooltips and for screen readers.
  const rail = folded && !inMenu;
  const widthCls = inMenu ? 'w-full flex-1' : rail ? 'w-14' : 'w-56';
  const groups = inMenu ? [BOOK_GROUP, ...SIDEBAR_GROUPS] : SIDEBAR_GROUPS;
  const foldLabel = folded ? 'Expand sidebar' : 'Collapse sidebar';
  return (
    <aside className={`${widthCls} shrink-0 border-r border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex flex-col min-h-0`}>
      <div className={`h-14 shrink-0 flex items-center border-b border-zinc-200 dark:border-zinc-800 ${rail ? 'justify-center' : 'pl-4 pr-1'}`}>
        <Link
          to="/dashboard"
          title={rail ? 'Bindarr' : undefined}
          className="flex items-center gap-2 text-teal-700 dark:text-teal-300 hover:text-teal-600 dark:hover:text-teal-200"
        >
          <BookOpenIcon />
          <span className={`${rail ? 'sr-only' : ''} text-xl font-semibold tracking-tight`}>Bindarr</span>
        </Link>
        {inMenu && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close menu"
            className="ml-auto flex h-11 w-11 items-center justify-center rounded-md text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            <CloseIcon />
          </button>
        )}
      </div>

      <nav aria-label="Main" className="flex-1 overflow-y-auto py-3">
        {groups.map((group) => (
          <SidebarGroup key={group.label} group={group} attention={attention} rail={rail} />
        ))}
      </nav>

      <div className="shrink-0 border-t border-zinc-200 dark:border-zinc-800 p-2 space-y-1">
        <button
          type="button"
          onClick={toggleTheme}
          title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
          className={`flex items-center gap-3 w-full min-h-[44px] rounded-md text-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800 ${rail ? 'justify-center' : 'px-3'}`}
        >
          {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
          <span className={rail ? 'sr-only' : ''}>{theme === 'dark' ? 'Light mode' : 'Dark mode'}</span>
        </button>
        <SidebarLink to="/settings" icon={GearIcon} label="Settings" rail={rail} />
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

function SidebarGroup({ group, attention, rail }) {
  return (
    <div className="mb-4">
      <div className={`${rail ? 'sr-only' : ''} px-4 mb-1 text-[10px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-500`}>
        {group.label}
      </div>
      <div className="px-2 space-y-0.5">
        {group.items.map((item) => (
          <SidebarLink key={item.to} {...item} attention={attention} rail={rail} />
        ))}
      </div>
    </div>
  );
}

function SidebarLink({ to, icon: Icon, label, attentionKey, attention, rail = false }) {
  // Each badged link has its own renderer — activity is alerting (red,
  // counts failed+stuck), wanted is informational (neutral, count of
  // monitored books still in progress). Other links pass through
  // unchanged. On the folded rail the label is for screen readers only
  // and an alerting badge shrinks to a dot on the icon.
  const badge = attention
    ? attentionKey === 'activity' ? activityBadge(attention)
    : attentionKey === 'wanted' ? wantedBadge(attention)
    : null
    : null;
  const titleAttr = badge?.tooltip || label;
  return (
    <NavLink
      to={to}
      title={titleAttr}
      className={({ isActive }) =>
        `flex items-center gap-3 min-h-[44px] rounded-md text-sm relative ${rail ? 'justify-center' : 'px-3'} ${
          isActive
            ? 'bg-teal-600 text-white dark:bg-teal-500'
            : 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-white'
        }`
      }
    >
      <Icon />
      <span className={rail ? 'sr-only' : ''}>{label}</span>
      {badge && rail && badge.tone === 'alert' && (
        <span
          aria-label={badge.tooltip}
          className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-red-500"
        />
      )}
      {badge && !rail && (
        <span
          aria-label={badge.tooltip}
          className={`ml-auto inline-flex items-center justify-center min-w-[1.25rem] h-5 px-1.5 rounded-full text-[11px] font-semibold tabular-nums ${
            badge.tone === 'alert'
              ? 'bg-red-100 text-red-700 dark:bg-red-900/60 dark:text-red-200'
              : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300'
          }`}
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
  if (failed > 0) parts.push(`${failed} failed`);
  if (stuck > 0) parts.push(`${stuck} stuck`);
  return {
    tone: 'alert',
    label: total > 99 ? '99+' : String(total),
    tooltip: `Activity: ${parts.join(', ')}`,
  };
}

export function wantedBadge(attention) {
  const wanted = attention.wanted || 0;
  if (wanted === 0) return null;
  return {
    tone: 'neutral',
    label: wanted > 999 ? '999+' : String(wanted),
    tooltip: `${wanted} monitored book${wanted === 1 ? '' : 's'} still wanted`,
  };
}

function BookOpenIcon() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
      <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
    </svg>
  );
}

function SunIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
    </svg>
  );
}

function BookmarkIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
    </svg>
  );
}

function CalendarIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
      <line x1="16" y1="2" x2="16" y2="6" />
      <line x1="8" y1="2" x2="8" y2="6" />
      <line x1="3" y1="10" x2="21" y2="10" />
    </svg>
  );
}

function StackIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polygon points="12 2 2 7 12 12 22 7 12 2" />
      <polyline points="2 17 12 22 22 17" />
      <polyline points="2 12 12 17 22 12" />
    </svg>
  );
}

function FolderIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
    </svg>
  );
}

function PersonIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
      <circle cx="12" cy="7" r="4" />
    </svg>
  );
}

function ActivityIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polyline points="22 12 18 12 15 21 9 3 6 12 2 12" />
    </svg>
  );
}

function ClockIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <polyline points="12 6 12 12 16 14" />
    </svg>
  );
}

function LogsIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <polyline points="14 2 14 8 20 8" />
      <line x1="8" y1="13" x2="16" y2="13" />
      <line x1="8" y1="17" x2="13" y2="17" />
    </svg>
  );
}

function ChartIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="20" x2="18" y2="10" />
      <line x1="12" y1="20" x2="12" y2="4" />
      <line x1="6" y1="20" x2="6" y2="14" />
    </svg>
  );
}

function GearIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h0a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h0a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v0a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
    </svg>
  );
}
