import { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useTheme } from '../theme.js';
import { Link, NavLink, Outlet, useBlocker, useLocation, useNavigate } from 'react-router';
import { _refreshApiKey, del, getJSON, postJSON, putJSON } from '../api.js';
import { formatBytes, timeAgo } from '../format.js';
import { N, labels, t, tp } from '../i18n.js';
import { usePageTitle } from '../usePageTitle.js';
import ProwlarrIndexers from '../components/ProwlarrIndexers.jsx';
import { confirmAction, toast, toastError } from '../feedback.js';
import PathMappings from '../components/PathMappings.jsx';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { Check, Save, SlidersHorizontal, TriangleAlert, X } from 'lucide-react';

// Tabs that once reported through the context's setError: an error toast.
function reportError(e) {
  if (e) toastError(e);
}

// Shared context — each tab needs the same /settings view + save fn,
// and re-fetching on tab switch would be wasteful. The shell loads
// once and tabs read from context.
const SettingsContext = createContext(null);
export { SettingsContext as SettingsContextForTests };

export function useSettings() {
  const ctx = useContext(SettingsContext);
  if (!ctx) throw new Error('useSettings must be inside <Settings>');
  return ctx;
}

// In DESIGN-RULES B3.2 order: Bindarr's own pages, then Indexers, Download
// clients, lists, Connections, Notifications, Metadata, Users, then the
// general pages last. `summary` is the line on the Settings index.
export const TABS = [
  { to: 'folders', label: N('Library folders'), summary: N('Where books are kept, where new ones go, and scanning a folder you already have.') },
  { to: 'quality', label: N('Quality'), summary: N('Which formats to grab for each kind of book, sizes, and when a copy is good enough.') },
  { to: 'moving-over', label: N('Moving over'), summary: N('Bring your authors, books and files from Readarr, LazyLibrarian, Mylar3, Kapowarr or Calibre.') },
  { to: 'indexers', label: N('Indexers'), summary: N('Prowlarr, where Bindarr searches for books.') },
  { to: 'download-clients', label: N('Download clients'), summary: N('qBittorrent, SABnzbd and the others, and remote path mappings.') },
  { to: 'lists', label: N('Reading lists'), summary: N('Goodreads, Hardcover and other lists that add books by themselves.') },
  { to: 'connections', label: N('Connections'), summary: N('Kavita and Audiobookshelf, told about each new book.') },
  { to: 'notifications', label: N('Notifications'), summary: N('Discord, email and others when a book arrives or a download fails.') },
  { to: 'metadata', label: N('Metadata'), summary: N('Keys for Google Books, ComicVine and Hardcover, and book languages.') },
  { to: 'users', label: N('Users'), summary: N('Who can sign in, and whether they are an admin or a user.') },
  { to: 'host', label: N('Host'), summary: N('Address, port, URL base and how Bindarr runs.') },
  { to: 'security', label: N('Security'), summary: N('Sign-in and the API key.') },
  { to: 'maintenance', label: N('Maintenance'), summary: N('File names, the library audit, metadata rescans and the database.') },
];

// Settings opens on this index: every page with one line saying what it
// holds (DESIGN-RULES B3.1). On phones it is the list of settings pages.
export function SettingsIndex() {
  return (
    <div className="space-y-3">
    <p className="text-sm text-zinc-500 dark:text-zinc-400">
      {t('New here? The {checklist} walks through each connection.', {
        checklist: <Link to="/setup" className="text-teal-700 underline underline-offset-2 dark:text-teal-400">{t('setup checklist')}</Link>,
      })}
    </p>
    <ul className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
      {TABS.map((tab) => (
        <li key={tab.to}>
          <Link
            to={tab.to}
            className="block h-full rounded-lg border border-zinc-200 bg-white p-4 hover:border-teal-500 focus-visible:outline-2 focus-visible:outline-teal-600 dark:border-zinc-800 dark:bg-zinc-900 dark:hover:border-teal-400"
          >
            <span className="block font-medium text-zinc-900 dark:text-zinc-100">{t(tab.label)}</span>
            <span className="mt-1 block text-sm text-zinc-500 dark:text-zinc-400">{t(tab.summary)}</span>
          </Link>
        </li>
      ))}
    </ul>
    </div>
  );
}

export default function Settings() {
  return <SettingsShell base="/settings" title={t('Settings')} tabs={TABS} />;
}

// System (Status, Tasks, Backup, Updates, Events, Logs; DESIGN-RULES B4)
// shares the settings view and save model: Tasks and Backup save settings.
// The sidebar lists its pages, so there is no tab row; the save bar shows
// only on the pages that save.
// The System pages whose fields stage a change (Status: the daily update check) get the Save changes bar.
export const SYSTEM_SAVES = ['/system/status', '/system/tasks', '/system/backup'];
const SYSTEM_PAGES = labels({ status: N('Status'), tasks: N('Tasks'), backup: N('Backup'), updates: N('Updates'), events: N('Events'), logs: N('Logs') });
export function System() {
  const { pathname } = useLocation();
  const page = SYSTEM_PAGES[pathname.split('/')[2]];
  return <SettingsShell base="/system" title={page || t('System')} saves={SYSTEM_SAVES} />;
}

function SettingsShell({ base, title, tabs = null, saves = null }) {
  usePageTitle(title);
  const { pathname } = useLocation();
  const onIndex = tabs && (pathname === base || pathname === `${base}/`);
  const showSaveBar = !onIndex && (!saves || saves.some((p) => pathname === p || pathname.startsWith(`${p}/`)));
  const [serverView, setServerView] = useState(null);
  const [dirty, setDirty] = useState({});
  // Quality profiles save to /quality/<kind>, not /settings, so they
  // live in their own buffer. Flush walks both — one PUT per dirty
  // profile plus one PUT for the /settings batch.
  const [pendingProfiles, setPendingProfiles] = useState({});
  const [flushing, setFlushing] = useState(false);
  // The first /settings load: placeholders until it answers, the error
  // card (with Try again) if it fails. Save errors are toasts.
  const [loadError, setLoadError] = useState(null);
  const [loadTry, setLoadTry] = useState(0);
  const [showAdvanced, setShowAdvanced] = useState(() => loadShowAdvanced());

  useEffect(() => {
    let alive = true;
    getJSON('/settings')
      .then((v) => { if (alive) setServerView(v); })
      .catch((e) => { if (alive) setLoadError(e); });
    return () => { alive = false; };
  }, [loadTry]);

  function retryLoad() {
    setLoadError(null);
    setLoadTry((n) => n + 1);
  }

  // The view consumers see is the staged-over-server merge so typed
  // values stick even after a re-render. Field components don't have
  // to know about staging — they read view[key] like before.
  const staged = useMemo(
    () => Object.fromEntries(Object.entries(dirty).filter(([, v]) => v !== undefined)),
    [dirty],
  );
  const view = useMemo(
    () => (serverView ? { ...serverView, ...staged } : null),
    [serverView, staged],
  );

  // `save(updates)` keeps its old signature but now stages into the
  // dirty object instead of round-tripping immediately. Every existing
  // caller (TextField, SecretField, NumberKnobRow, IntervalRow, etc.)
  // works without changes.
  function save(updates) {
    setDirty((prev) => ({ ...prev, ...updates }));
  }

  function stageProfile(kind, profile) {
    setPendingProfiles((prev) => ({ ...prev, [kind]: profile }));
  }

  // A ref, not only the state: a fast double click sends its second click
  // before React draws the disabled button, and that would save twice.
  const flushingRef = useRef(false);
  async function flush() {
    if (dirtyCount === 0 || flushingRef.current) return;
    flushingRef.current = true;
    setFlushing(true);
    try {
      if (Object.keys(staged).length > 0) {
        const next = await putJSON('/settings', staged);
        setServerView(next);
      }
      for (const [kind, profile] of Object.entries(pendingProfiles)) {
        await putJSON(`/quality/${kind}`, profile);
      }
      setDirty({});
      setPendingProfiles({});
      toast(t('Saved'));
    } catch (e) {
      toastError(e);
    } finally {
      flushingRef.current = false;
      setFlushing(false);
    }
  }

  function discard() {
    setDirty({});
    setPendingProfiles({});
  }

  const dirtyCount = Object.keys(staged).length + Object.keys(pendingProfiles).length;

  useEffect(() => {
    persistShowAdvanced(showAdvanced);
  }, [showAdvanced]);

  // Browser-level guard: ask before unload when staged changes exist.
  // Covers close/reload + reload via location.assign.
  useEffect(() => {
    if (dirtyCount === 0) return undefined;
    function onBeforeUnload(e) {
      e.preventDefault();
      e.returnValue = '';
    }
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirtyCount]);

  // SPA route-change guard. Blocks navigations that LEAVE /settings
  // when there are staged changes; intra-/settings tab switches are
  // free because the staged state is preserved across them.
  // Requires the data router (router.jsx) — declarative <BrowserRouter>
  // doesn't expose the navigation context useBlocker reads.
  const blocker = useBlocker(({ nextLocation }) => {
    if (dirtyCount === 0) return false;
    const next = nextLocation.pathname;
    // Settings keeps changes across its tabs. On System only the page you
    // changed has a save bar, so leaving it asks too.
    if (saves) return next !== pathname;
    return !(next === base || next.startsWith(`${base}/`));
  });
  // One question per blocked navigation: a re-render while the dialog is
  // open must not ask again (a second ask would answer the first "no").
  const asking = useRef(false);
  const blockerRef = useRef(blocker);
  useEffect(() => {
    blockerRef.current = blocker;
  });
  useEffect(() => {
    if (blocker.state !== 'blocked' || asking.current) return;
    asking.current = true;
    confirmAction({
      title: t('Leave without saving?'),
      body: tp(dirtyCount, 'You have {n} unsaved change. Leaving throws it away.', 'You have {n} unsaved changes. Leaving throws them away.'),
      action: t('Leave and discard'),
    }).then((ok) => {
      asking.current = false;
      const b = blockerRef.current;
      if (b.state !== 'blocked') return;
      if (ok) b.proceed();
      else b.reset();
    });
  }, [blocker, dirtyCount]);

  if (!view) {
    if (loadError) return <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load your settings.')} />;
    return <Loading shape="form" count={6} label={t('Loading settings')} />;
  }

  return (
    <SettingsContext.Provider value={{ view, save, setError: reportError, showAdvanced, dirtyCount, stageProfile, pendingProfiles }}>
      <div className="space-y-6">
        {showSaveBar && (
          <SaveBar
            dirtyCount={dirtyCount}
            flushing={flushing}
            showAdvanced={showAdvanced}
            onToggleAdvanced={() => setShowAdvanced((v) => !v)}
            onSave={flush}
            onDiscard={discard}
          />
        )}

        {tabs && !onIndex && <TabMenu />}
        {tabs && !onIndex && <nav
          aria-label={t('Settings sections')}
          // One line, never wrapping. The grey line is a shadow so the active
          // tab's underline sits on it without spilling out of the row.
          className="hidden lg:flex overflow-x-auto shadow-[inset_0_-1px_0_rgb(228,228,231)] dark:shadow-[inset_0_-1px_0_rgb(39,39,42)]"
        >
          {TABS.map((tab) => (
            <NavLink
              key={tab.to}
              to={tab.to}
              className={({ isActive }) =>
                `shrink-0 whitespace-nowrap px-3 py-2 border-b-2 text-sm transition ${
                  isActive
                    ? 'border-teal-600 text-teal-700 dark:border-teal-400 dark:text-teal-300'
                    : 'border-transparent text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100'
                }`
              }
            >
              {t(tab.label)}
            </NavLink>
          ))}
        </nav>}

        <Outlet />
      </div>
    </SettingsContext.Provider>
  );
}

// Next to the sidebar the eight tabs need about 1024 px of window to fit on
// one line, so narrower screens get a drop-down instead.
export function TabMenu() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const current = TABS.find((tab) => pathname.split('/').includes(tab.to))?.to || TABS[0].to;
  return (
    <select
      aria-label={t('Settings section')}
      value={current}
      onChange={(e) => navigate(`/settings/${e.target.value}`)}
      className="lg:hidden w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
    >
      {TABS.map((tab) => (
        <option key={tab.to} value={tab.to}>{t(tab.label)}</option>
      ))}
    </select>
  );
}

const SHOW_ADVANCED_KEY = 'bindarr.settings.showAdvanced';

function loadShowAdvanced() {
  if (typeof window === 'undefined') return false;
  try {
    return window.localStorage.getItem(SHOW_ADVANCED_KEY) === 'true';
  } catch {
    return false;
  }
}

function persistShowAdvanced(value) {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(SHOW_ADVANCED_KEY, String(value));
  } catch {
    // Quota / private mode — ignore. The setting is non-critical.
  }
}

// The bar stays in view while the page scrolls, unless it would take more
// than a quarter of the visible page (a narrow window at a large text size,
// where the buttons stack): then it scrolls away as before. While it sticks,
// <main>'s scroll-padding-top is kept at its height, so a field reached with
// Tab (or scrolled to) stops below the bar, not under it. Also says whether
// the page has scrolled under the bar (for its edge).
function useStickyBar(ref) {
  const [sticky, setSticky] = useState(true);
  const [stuck, setStuck] = useState(false);
  useEffect(() => {
    const bar = ref.current;
    const main = bar?.closest('main');
    if (!bar || !main) return undefined;
    const measure = () => {
      const fits = bar.offsetHeight <= main.clientHeight / 4;
      setSticky(fits);
      main.style.scrollPaddingTop = fits ? `${bar.offsetHeight + 8}px` : '';
    };
    const onScroll = () => setStuck(main.scrollTop > 0);
    measure();
    onScroll();
    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null;
    ro?.observe(bar);
    ro?.observe(main);
    main.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      ro?.disconnect();
      main.removeEventListener('scroll', onScroll);
      main.style.scrollPaddingTop = '';
    };
  }, [ref]);
  return { sticky, stuck: sticky && stuck };
}

function SaveBar({ dirtyCount, flushing, showAdvanced, onToggleAdvanced, onSave, onDiscard }) {
  // Top of /settings, and it stays in view while the page scrolls (as
  // Radarr's toolbar does): Save / Discard / Advanced are always one click
  // away on a long page. Goes greyed when there's nothing to save.
  const hasChanges = dirtyCount > 0;
  const ref = useRef(null);
  const { sticky, stuck } = useStickyBar(ref);
  return (
    <div
      ref={ref}
      role="region"
      aria-label={t('Settings save bar')}
      className={`${sticky ? 'sticky -top-4 md:-top-6 z-20' : ''} -mx-4 md:-mx-6 px-4 md:px-6 py-2 -my-2 flex items-center gap-2 flex-wrap bg-zinc-50 dark:bg-zinc-950 border-b ${
        stuck ? 'border-zinc-200 dark:border-zinc-800' : 'border-transparent'
      }`}
    >
      <button
        type="button"
        onClick={onToggleAdvanced}
        aria-pressed={showAdvanced}
        className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-sm font-medium transition ${
          showAdvanced
            ? 'bg-amber-600 text-white hover:bg-amber-700 dark:bg-amber-500 dark:hover:bg-amber-400 dark:text-zinc-950'
            : 'bg-white text-zinc-700 border border-zinc-300 hover:bg-zinc-50 dark:bg-zinc-900 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
        }`}
      >
        <SlidersIcon />
        {showAdvanced ? t('Hide advanced') : t('Show advanced')}
      </button>

      <span className="ml-auto inline-flex items-center gap-2">
        {hasChanges && !flushing && (
          <button
            type="button"
            onClick={onDiscard}
            className="px-3 py-1.5 text-sm rounded-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            {t('Discard')}
          </button>
        )}
        <button
          type="button"
          onClick={hasChanges ? onSave : undefined}
          disabled={!hasChanges || flushing}
          aria-disabled={!hasChanges || flushing}
          className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-sm font-medium transition ${
            hasChanges && !flushing
              ? 'bg-teal-600 text-white hover:bg-teal-700 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950'
              : 'bg-zinc-200 text-zinc-500 cursor-not-allowed dark:bg-zinc-800 dark:text-zinc-400'
          }`}
        >
          <SaveIcon />
          {flushing ? t('Saving…') : hasChanges ? t('Save changes ({n})', { n: dirtyCount }) : t('No changes')}
        </button>
      </span>
    </div>
  );
}

function SlidersIcon() {
  return <SlidersHorizontal size={14} aria-hidden="true" />;
}

function SaveIcon() {
  return <Save size={14} aria-hidden="true" />;
}

// ---------------------------------------------------------------------------
// Tabs

// Settings > Metadata: the provider keys and book languages.
export function MetadataTab() {
  const { view, save } = useSettings();
  return (
    <div className="space-y-8">
      <Section title={t('Metadata providers')}>
        <SecretField
          label={t('Google Books API key')}
          isSet={view.google_books_api_key_set}
          help={t('Without a key you\'ll hit anonymous rate limits quickly. Get one at console.cloud.google.com → APIs & Services → Books API.')}
          onSave={(value) => save({ google_books_api_key: value })}
        />
        <KeyHealth site="google_books" name="Google Books" isSet={view.google_books_api_key_set} refused={view.metadata_keys_refused?.google_books} />
        <SecretField
          label={t('ComicVine API key')}
          isSet={view.comicvine_api_key_set}
          help={t('Optional. When set, the Comics tab searches ComicVine first (proper issue/volume metadata) before falling back to Google Books / OpenLibrary. Get one at comicvine.gamespot.com/api.')}
          onSave={(value) => save({ comicvine_api_key: value })}
        />
        <KeyHealth site="comicvine" name="ComicVine" isSet={view.comicvine_api_key_set} refused={view.metadata_keys_refused?.comicvine} />
        <SecretField
          label={t('Hardcover API key')}
          isSet={view.hardcover_api_key_set}
          help={`${t('Optional. When set, Hardcover.app sits ahead of Google Books / OpenLibrary in the search chain — smaller catalog with active community curation. Free token from hardcover.app/account/api.')} ${t('When Hardcover asks which permissions the key gets, give it read:catalog (searches), read:me:content and read:library (your shelves) and read:lists (lists). None of the write ones are needed. Paste the key as Hardcover shows it; Bindarr takes the word Bearer off.')}`}
          onSave={(value) => save({ hardcover_api_key: value })}
        />
        <KeyHealth site="hardcover" name="Hardcover" isSet={view.hardcover_api_key_set} refused={view.metadata_keys_refused?.hardcover} />
        <div>
          <TextField
            label={t('Book languages')}
            value={view.library_languages || 'en'}
            placeholder="en"
            onSave={(value) => save({ library_languages: value })}
          />
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {t('Language codes separated by commas, such as {one} or {two}; {all} for any. Following an author or series adds only books in these languages, so another country’s edition (a Hebrew or Korean title) isn’t added as a new book.', {
              one: <span className="font-mono">en</span>,
              two: <span className="font-mono">en, fr</span>,
              all: <span className="font-mono">all</span>,
            })}
          </p>
        </div>
      </Section>
    </div>
  );
}

// Settings > Indexers: Prowlarr, which holds the indexers themselves.
export function IndexersTab() {
  const { view, save } = useSettings();
  return (
    <div className="space-y-8">
      <Section title={t('Prowlarr (indexer)')}>
        <TextField
          label={t('Prowlarr URL')}
          value={view.prowlarr_url || ''}
          placeholder="http://localhost:9696"
          onSave={(value) => save({ prowlarr_url: value })}
        />
        <SecretField
          label={t('Prowlarr API key')}
          isSet={view.prowlarr_api_key_set}
          onSave={(value) => save({ prowlarr_api_key: value })}
        />
        <ProwlarrTestButton />
        {view.prowlarr_url && view.prowlarr_api_key_set && (
          <ProwlarrIndexers
            selected={view.prowlarr_indexer_ids || []}
            onSave={(ids) => save({ prowlarr_indexer_ids: ids })}
          />
        )}
        <NumberKnobRow
          label={t('Search timeout')}
          help={t('How long to wait for a Prowlarr search. It waits for its slowest indexer, so raise this if searches fail after this long, or leave the slow indexer out above.')}
          value={view.prowlarr_timeout_seconds}
          fallback={60}
          min={10}
          max={300}
          unit={t('seconds')}
          onSave={(v) => save({ prowlarr_timeout_seconds: v })}
        />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Bindarr remains usable without Prowlarr. Manual import will always be a fallback.')}
        </p>
      </Section>
    </div>
  );
}

// Settings > Download clients: which one Bindarr uses, path mappings, and
// each client's address and login.
export function DownloadClientsTab() {
  const { view, save } = useSettings();
  const clientList = useDownloadClientList();
  const clients = clientList.items || [];
  return (
    <div className="space-y-8">
      <Section title={t('Download client')}>
        <DownloadClientChoice view={view} onSave={save} clients={clients} />
      </Section>

      <Section title={t('Remote path mappings')}>
        <PathMappings
          value={view.remote_path_mappings || []}
          onSave={(rows) => save({ remote_path_mappings: rows })}
        />
      </Section>

      <Section title={t('qBittorrent (torrents)')}>
        <TextField
          label={t('qBittorrent URL')}
          value={view.qbittorrent_url || ''}
          placeholder="http://localhost:8080"
          onSave={(value) => save({ qbittorrent_url: value })}
        />
        <TextField
          label={t('Username')}
          value={view.qbittorrent_username || ''}
          placeholder={t('admin (leave empty if auth is disabled)')}
          onSave={(value) => save({ qbittorrent_username: value })}
        />
        <SecretField
          label={t('Password')}
          isSet={view.qbittorrent_password_set}
          onSave={(value) => save({ qbittorrent_password: value })}
        />
        <DownloadClientTestButton name="qbittorrent" label="qBittorrent" />
      </Section>

      <Section title={t('Deluge (torrents)')}>
        <TextField
          label={t('Deluge Web UI URL')}
          value={view.deluge_url || ''}
          placeholder="http://localhost:8112"
          onSave={(value) => save({ deluge_url: value })}
        />
        <SecretField
          label={t('Web UI password')}
          isSet={view.deluge_password_set}
          onSave={(value) => save({ deluge_password: value })}
        />
        <DownloadClientTestButton name="deluge" label="Deluge" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Turn on Deluge’s Label plugin to keep Bindarr’s downloads under a “bindarr” label. Seeding limits come from Deluge’s own settings.')}
        </p>
      </Section>

      <Section title={t('Transmission (torrents)')}>
        <TextField
          label={t('Transmission URL')}
          value={view.transmission_url || ''}
          placeholder="http://localhost:9091"
          onSave={(value) => save({ transmission_url: value })}
        />
        <TextField
          label={t('Username')}
          value={view.transmission_username || ''}
          placeholder={t('leave empty if auth is disabled')}
          onSave={(value) => save({ transmission_username: value })}
        />
        <SecretField
          label={t('Password')}
          isSet={view.transmission_password_set}
          onSave={(value) => save({ transmission_password: value })}
        />
        <DownloadClientTestButton name="transmission" label="Transmission" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Seeding limits come from Transmission’s own settings.')}
        </p>
      </Section>

      <Section title={t('SABnzbd (Usenet)')}>
        <TextField
          label={t('SABnzbd URL')}
          value={view.sabnzbd_url || ''}
          placeholder="http://localhost:8080"
          onSave={(value) => save({ sabnzbd_url: value })}
        />
        <SecretField
          label={t('API key')}
          isSet={view.sabnzbd_api_key_set}
          help={t('SABnzbd → Config → General → API Key.')}
          onSave={(value) => save({ sabnzbd_api_key: value })}
        />
        <DownloadClientTestButton name="sabnzbd" label="SABnzbd" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('When SABnzbd is the download client, Bindarr only grabs Usenet (NZB) results from Prowlarr. Add a “bindarr” category in SABnzbd to keep its downloads apart.')}
        </p>
      </Section>

      <MoreDownloadClients view={view} onSave={save} list={clientList} />
    </div>
  );
}

// Settings > Connections: the reading apps Bindarr tells about new books
// (indexers, download clients and metadata keys have their own pages).
export function ConnectionsTab() {
  const { view, save } = useSettings();
  return (
    <div className="space-y-8">
      <Section title={t('Kavita (comics, manga and magazines reader)')}>
        <TextField
          label={t('Kavita URL')}
          value={view.kavita_url || ''}
          placeholder="http://localhost:5000"
          onSave={(value) => save({ kavita_url: value })}
        />
        <SecretField
          label={t('Kavita API key')}
          isSet={view.kavita_api_key_set}
          help={t('Kavita → User settings → API Key / Auth keys. When set, Bindarr asks Kavita to scan the folder of each comic, manga or magazine it imports, like Sonarr and Radarr tell Plex.')}
          onSave={(value) => save({ kavita_api_key: value })}
        />
        <TextField
          label={t('Folder mapping (Bindarr path=Kavita path; separated by ;)')}
          value={view.kavita_path_map || ''}
          placeholder="/library/Comics=/comics;/library/Magazines=/magazines;/library/Manga=/manga"
          onSave={(value) => save({ kavita_path_map: value })}
        />
        <TestButton path="/blocklist/kavita-test" label="Kavita" />
      </Section>

      <Section title={t('Audiobookshelf (audiobooks and ebooks)')}>
        <TextField
          label={t('Audiobookshelf URL')}
          value={view.audiobookshelf_url || ''}
          placeholder="http://localhost:13378"
          onSave={(value) => save({ audiobookshelf_url: value })}
        />
        <SecretField
          label={t('Audiobookshelf API key')}
          isSet={view.audiobookshelf_api_key_set}
          help={t('Audiobookshelf → Settings → API Keys (or a user\'s API token). When set, Bindarr asks Audiobookshelf to scan the library that holds each file it imports.')}
          onSave={(value) => save({ audiobookshelf_api_key: value })}
        />
        <TextField
          label={t('Folder mapping, optional (Bindarr path=Audiobookshelf path; separated by ;)')}
          value={view.audiobookshelf_path_map || ''}
          placeholder="/library=/audiobooks"
          onSave={(value) => save({ audiobookshelf_path_map: value })}
        />
        <TestButton path="/blocklist/audiobookshelf-test" label="Audiobookshelf" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Leave the mapping empty when Audiobookshelf sees the library at the same path as Bindarr. Only libraries whose folder holds the new file are scanned.')}
        </p>
      </Section>
    </div>
  );
}

export function NotificationsTab() {
  const { view, save } = useSettings();
  const channels = useNotificationChannels();
  return (
    <>
    <Section title={t('Notifications')}>
      <SecretField
        label={t('Discord webhook URL')}
        isSet={view.discord_webhook_url_set}
        help={t('Paste a Discord channel webhook URL (channel settings → Integrations → Webhooks). Bindarr posts an embed for each enabled event.')}
        onSave={(value) => save({ discord_webhook_url: value })}
      />
      <SecretField
        label={t('Generic webhook URL')}
        isSet={view.notify_webhook_url_set}
        help={t('Optional second channel: any URL that accepts a JSON POST. Useful for ntfy / IFTTT / Slack-incoming / custom relays. Payload is flat JSON {event, title, summary, color_hex, image_url, fields, context}.')}
        onSave={(value) => save({ notify_webhook_url: value })}
      />
      <TextField
        label={t('ntfy URL')}
        value={view.ntfy_url || ''}
        placeholder="https://ntfy.sh/your-topic"
        onSave={(value) => save({ ntfy_url: value })}
      />
      <SecretField
        label={t('ntfy access token (optional)')}
        isSet={view.ntfy_token_set}
        help={t('Bearer token for protected topics — leave blank for public ntfy.sh topics.')}
        onSave={(value) => save({ ntfy_token: value })}
      />
      <TextField
        label={t('Pushover user key')}
        value={view.pushover_user_key || ''}
        placeholder="u..."
        onSave={(value) => save({ pushover_user_key: value })}
      />
      <SecretField
        label={t('Pushover application token')}
        isSet={view.pushover_app_token_set}
        help={t('Create an application at pushover.net → Your Applications. Bindarr posts via api.pushover.net.')}
        onSave={(value) => save({ pushover_app_token: value })}
      />
      <SecretField
        label={t('Slack incoming webhook URL')}
        isSet={view.slack_webhook_url_set}
        help={t('Slack-formatted blocks. Use api.slack.com/messaging/webhooks to create one if you\'d rather have a Slack-native render than the generic webhook.')}
        onSave={(value) => save({ slack_webhook_url: value })}
      />
      <SmtpFields view={view} save={save} />
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_imported}
          onChange={(e) => save({ notify_on_imported: e.target.checked })}
          className="accent-teal-600 dark:accent-teal-400"
        />
        {t('Notify on import success')}
      </label>
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_import_failed}
          onChange={(e) => save({ notify_on_import_failed: e.target.checked })}
          className="accent-teal-600 dark:accent-teal-400"
        />
        {t('Notify on import failure')}
      </label>
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_grab_failed}
          onChange={(e) => save({ notify_on_grab_failed: e.target.checked })}
          disabled={view.notify_grab_failed_digest_enabled}
          className="accent-teal-600 dark:accent-teal-400"
        />
        {t('Notify on grab failure (the download client rejected the release, or an indexer refused and is paused)')}
        {view.notify_grab_failed_digest_enabled && (
          <span className="text-xs text-zinc-500 dark:text-zinc-400">
            — {t('suppressed while digest mode is on')}
          </span>
        )}
      </label>
      <label className="flex items-start gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_grab_failed_digest_enabled}
          onChange={(e) => save({ notify_grab_failed_digest_enabled: e.target.checked })}
          className="accent-teal-600 dark:accent-teal-400 mt-1"
        />
        <span>
          {t('Digest grab failures every 24h')}
          <span className="block text-xs text-zinc-500 dark:text-zinc-400">
            {t('One rolled-up notification per day instead of per failure. Useful when many books fail upstream at once.')}
          </span>
        </span>
      </label>
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_discovered}
          onChange={(e) => save({ notify_on_discovered: e.target.checked })}
          className="accent-teal-600 dark:accent-teal-400"
        />
        {t('Notify on discovery additions (new books from monitored authors/series)')}
      </label>
      <label className="flex items-start gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_library_audit_alert}
          onChange={(e) => save({ notify_on_library_audit_alert: e.target.checked })}
          className="accent-teal-600 dark:accent-teal-400 mt-1"
        />
        <span>
          {t('Notify on library-audit issues')}
          <span className="block text-xs text-zinc-500 dark:text-zinc-400">
            {t('Fires when the daily rescan loop finds new missing files or new duplicate edition paths.')}
          </span>
        </span>
      </label>
      <div className="flex flex-col gap-2">
        {BUILTIN_CHANNELS.map(([name, label]) => (
          <TestButton key={name} path={`/notifications/${name}/test`} label={t(label)} />
        ))}
      </div>
      <LogRetentionInput
        value={view.notification_log_retention}
        onSave={(v) => save({ notification_log_retention: v })}
      />
      <NotificationLog />
    </Section>
    <MoreChannels view={view} onSave={save} channels={channels} />
    </>
  );
}

// The six channels drawn by hand above; the rest come from
// GET /api/notifications/channels with their own fields.
const BUILTIN_CHANNELS = [
  ['discord', 'Discord'],
  ['webhook', 'Webhook'],
  ['ntfy', 'ntfy'],
  ['pushover', 'Pushover'],
  ['slack', 'Slack'],
  ['smtp', N('Email')],
];

// A list the page draws extra cards from: { items (null until it
// answers), error (the first load's), retry }.
function useLoadedList(path, pick) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    let cancelled = false;
    getJSON(path)
      .then((data) => { if (!cancelled) setItems(pick(data)); })
      .catch((e) => { if (!cancelled) setError(e); });
    return () => { cancelled = true; };
    // pick is a fixed function per caller
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, tries]);
  return { items, error, retry: () => { setError(null); setTries((n) => n + 1); } };
}

function useNotificationChannels() {
  return useLoadedList('/notifications/channels', (data) => (Array.isArray(data) ? data : []));
}

// The cards for the channels beyond the six above: placeholders while
// the list loads, the error card if it can't.
function MoreChannels({ view, onSave, channels: { items, error, retry } }) {
  if (error) {
    return <ErrorCard error={error} onRetry={retry} title={t('Couldn’t load the other notification channels.')} />;
  }
  if (!items) return <Loading shape="form" count={3} label={t('Loading notification channels')} />;
  return items
    .filter((c) => (c.fields || []).length > 0)
    .map((c) => (
      <Section key={c.name} title={c.label}>
        {c.fields.map((f) => (
          <ClientField key={f.key} field={f} view={view} onSave={onSave} />
        ))}
        <TestButton path={`/notifications/${c.name}/test`} label={c.label} />
        {c.note && <p className="text-xs text-zinc-500 dark:text-zinc-400">{c.note}</p>}
      </Section>
    ));
}

function SmtpFields({ view, save }) {
  // Email is a heavier setup than the other channels (host, port,
  // auth, from, to) so we tuck it under a collapsible "Email"
  // header to keep the Notifications page calm. Once any field is
  // set, the section auto-expands.
  const anySet = !!(
    view.smtp_host || view.smtp_from || view.smtp_to || view.smtp_username
    || view.smtp_password_set
  );
  const [open, setOpen] = useState(anySet);
  return (
    <div className="rounded-md border border-zinc-200 dark:border-zinc-800">
      <button
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between px-3 py-2 text-sm text-zinc-700 hover:text-zinc-900 dark:text-zinc-300 dark:hover:text-zinc-100"
      >
        <span>{t('Email (SMTP)')}</span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400">
          {open ? '▾' : '▸'}
        </span>
      </button>
      {open && (
        <div className="px-3 pb-3 space-y-2 border-t border-zinc-200 dark:border-zinc-800 pt-2">
          <div className="grid grid-cols-2 gap-2">
            <TextField
              label={t('Host')}
              value={view.smtp_host || ''}
              placeholder="smtp.example.com"
              onSave={(v) => save({ smtp_host: v })}
            />
            <TextField
              label={t('Port')}
              value={view.smtp_port ? String(view.smtp_port) : ''}
              placeholder="587"
              onSave={(v) => save({ smtp_port: v ? parseInt(v, 10) : null })}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <TextField
              label={t('From address')}
              value={view.smtp_from || ''}
              placeholder="bindarr@example.com"
              onSave={(v) => save({ smtp_from: v })}
            />
            <TextField
              label={t('To address')}
              value={view.smtp_to || ''}
              placeholder="me@example.com"
              onSave={(v) => save({ smtp_to: v })}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <TextField
              label={t('Username (optional)')}
              value={view.smtp_username || ''}
              placeholder=""
              onSave={(v) => save({ smtp_username: v })}
            />
            <SecretField
              label={t('Password (optional)')}
              isSet={view.smtp_password_set}
              help=""
              onSave={(v) => save({ smtp_password: v })}
            />
          </div>
          <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
            <input
              type="checkbox"
              checked={view.smtp_use_tls}
              onChange={(e) => save({ smtp_use_tls: e.target.checked })}
              className="accent-teal-600 dark:accent-teal-400"
            />
            {t('Use STARTTLS (port 587 default; port 465 uses implicit SSL automatically)')}
          </label>
        </div>
      )}
    </div>
  );
}

function LogRetentionInput({ value: initial, onSave }) {
  const [value, setValue] = useState(String(initial ?? 200));
  useEffect(() => { setValue(String(initial ?? 200)); }, [initial]);
  function commit() {
    const n = parseInt(value, 10);
    if (Number.isNaN(n) || n === initial) {
      setValue(String(initial ?? 200));
      return;
    }
    onSave(Math.max(10, Math.min(10000, n)));
  }
  return (
    <div className="pt-2">
      <label className="block text-sm text-zinc-700 dark:text-zinc-300">
        {t('Notification log retention')}
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('({min}–{max} rows, default {fallback})', { min: 10, max: 10000, fallback: 200 })}
        </span>
      </label>
      <div className="mt-1 flex items-center gap-2">
        <input
          type="number"
          min={10}
          max={10000}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
          className="w-32 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <span className="text-xs text-zinc-500 dark:text-zinc-400">{t('rows')}</span>
      </div>
    </div>
  );
}

function NotificationLog() {
  // Recent dispatch attempts. Helps the operator debug a misconfigured
  // webhook ("did Discord actually get my last import notification?")
  // without tailing server logs. Pulls on mount + after each test
  // button click would be ideal, but the test buttons are tiny components
  // we don't want to plumb a refresh prop into; on-mount + a manual
  // Refresh link is the simplest honest path.
  const [rows, setRows] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);

  // A failed first load shows the error card; a failed Refresh keeps the
  // rows on screen and says so in a toast.
  async function load() {
    setLoading(true);
    try {
      setRows(await getJSON('/notifications/log?limit=20'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { load(); }, []);

  function retryLoad() {
    setLoadError(null);
    load();
  }

  return (
    <div className="pt-4 border-t border-zinc-200 dark:border-zinc-800 space-y-2">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          {t('Recent notifications')}
        </h3>
        <button
          onClick={load}
          disabled={loading}
          className="text-xs text-zinc-500 hover:text-zinc-900 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {loading ? t('Refreshing…') : t('Refresh')}
        </button>
      </div>
      {loadError ? (
        <ErrorCard compact error={loadError} onRetry={retryLoad} title={t('Couldn’t load the recent notifications.')} />
      ) : !rows ? (
        <Loading shape="rows" count={3} label={t('Loading recent notifications')} />
      ) : rows.length === 0 ? (
        <Empty compact title={t('No notifications sent yet.')}>
          {t('Use a Test button above, or wait for an import or other event.')}
        </Empty>
      ) : (
        <div className="overflow-x-auto rounded-md border border-zinc-200 dark:border-zinc-800">
          <table className="min-w-full text-xs">
            <thead className="bg-zinc-50 uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
              <tr>
                <th className="px-2 py-1.5 text-left">{t('When')}</th>
                <th className="px-2 py-1.5 text-left">{t('Channel')}</th>
                <th className="px-2 py-1.5 text-left">{t('Event')}</th>
                <th className="px-2 py-1.5 text-left">{t('Title')}</th>
                <th className="px-2 py-1.5 text-left">{t('Status')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className="px-2 py-1.5 text-zinc-500 dark:text-zinc-400 whitespace-nowrap" title={new Date(r.sent_at).toLocaleString()}>
                    {timeAgo(new Date(r.sent_at))}
                  </td>
                  <td className="px-2 py-1.5 text-zinc-700 dark:text-zinc-300 whitespace-nowrap">
                    {r.channel}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-zinc-700 dark:text-zinc-300 whitespace-nowrap">
                    {r.event}
                  </td>
                  <td className="px-2 py-1.5 text-zinc-700 dark:text-zinc-300 max-w-xs truncate" title={r.title || ''}>
                    {r.title || '—'}
                  </td>
                  <td className="px-2 py-1.5 whitespace-nowrap">
                    {r.ok ? (
                      <span className="inline-flex items-center gap-1 text-teal-700 dark:text-teal-400"><Check size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> {t('Sent')}</span>
                    ) : (
                      <span title={r.error || ''} className="text-red-600 dark:text-red-400">
                        <X size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> {r.error ? trimNotifError(r.error) : t('Failed')}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function trimNotifError(msg) {
  if (!msg) return t('failed');
  return msg.length > 50 ? msg.slice(0, 47) + '…' : msg;
}

export function QualityTab() {
  const { stageProfile, pendingProfiles } = useSettings();
  const [data, setData] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [tries, setTries] = useState(0);

  useEffect(() => {
    let alive = true;
    getJSON('/quality')
      .then((d) => { if (alive) setData(d); })
      .catch((e) => { if (alive) setLoadError(e); });
    return () => { alive = false; };
  }, [tries]);

  if (!data) {
    if (loadError) {
      return (
        <ErrorCard
          error={loadError}
          onRetry={() => { setLoadError(null); setTries((n) => n + 1); }}
          title={t('Couldn’t load the quality profiles.')}
        />
      );
    }
    return <Loading shape="form" count={5} label={t('Loading quality profiles')} />;
  }

  // Show staged profile if the operator has pending edits, else the
  // server's last-known profile. After flush, pendingProfiles clears
  // and we fall back to the next /quality fetch — but the visible
  // profile won't change because the staged value matched what we
  // just persisted.
  const view = (kind) => pendingProfiles[kind] ?? data[kind];

  return (
    <Section title={t('Quality profiles')}>
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('Auto-grab picks the highest-priority allowed format that fits the size bounds. Releases in disabled formats are rejected; releases without a detectable format are accepted but ranked last.')}
      </p>
      <ProfileEditor
        title={t('eBook')}
        kind="ebook"
        profile={view('ebook')}
        catalog={data.all_formats.ebook}
        onSave={(p) => stageProfile('ebook', p)}
      />
      <ProfileEditor
        title={t('Audiobook')}
        kind="audiobook"
        profile={view('audiobook')}
        catalog={data.all_formats.audiobook}
        onSave={(p) => stageProfile('audiobook', p)}
      />
      <ProfileEditor
        title={t('Comic')}
        kind="comic"
        profile={view('comic')}
        catalog={data.all_formats.comic}
        onSave={(p) => stageProfile('comic', p)}
      />
      <ProfileEditor
        title={t('Manga')}
        kind="manga"
        profile={view('manga')}
        catalog={data.all_formats.manga}
        onSave={(p) => stageProfile('manga', p)}
      />
      <ProfileEditor
        title={t('Magazine')}
        kind="magazine"
        profile={view('magazine')}
        catalog={data.all_formats.magazine}
        onSave={(p) => stageProfile('magazine', p)}
      />
    </Section>
  );
}

export function SchedulesTab() {
  const { view, save } = useSettings();
  return (
    <div className="space-y-8">
      <Intervals view={view} onSave={save} />
      <DownloadHandling view={view} onSave={save} />
    </div>
  );
}

export function MaintenanceTab() {
  return <Maintenance />;
}

export function SecurityTab() {
  return <SecurityPanel />;
}

export function HostTab() {
  const { view, save } = useSettings();
  return (
    <div className="space-y-8">
      <Appearance />

      <Section title={t('Bind')}>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('The HTTP bind is set at boot from {host} and {port} env vars. To change, update those and restart the container — the User Menu\'s Restart action does the second half for you.', {
            host: <code className="font-mono">BINDARR_HOST</code>,
            port: <code className="font-mono">BINDARR_PORT</code>,
          })}
        </p>
        <div className="grid grid-cols-2 gap-3">
          <ReadOnlyField label={t('Bind address')} value={view.bind_host} />
          <ReadOnlyField label={t('Bind port')} value={String(view.bind_port)} />
        </div>
      </Section>

      <Section title={t('Logging')}>
        <label className="block">
          <span className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">{t('Log level')}</span>
          <select
            value={view.log_level || 'INFO'}
            onChange={(e) => save({ log_level: e.target.value })}
            className="w-48 px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          >
            <option value="DEBUG">{t('Debug')}</option>
            <option value="INFO">{t('Info')}</option>
            <option value="WARNING">{t('Warning')}</option>
            <option value="ERROR">{t('Error')}</option>
            <option value="CRITICAL">{t('Critical')}</option>
          </select>
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {t('Applies on next start (uvicorn reads it at boot). Use the Restart action in the User Menu after saving.')}
          </p>
        </label>
      </Section>

      <Section title={t('Application URL')}>
        <TextField
          label={t('Application URL')}
          value={view.application_url || ''}
          placeholder="https://bindarr.example.com"
          onSave={(value) => save({ application_url: value })}
        />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Used as the base for backlinks in notifications (Discord, Slack, Pushover, etc.). Leave empty to fall back to the request\'s host.')}
        </p>
      </Section>

      <Section title={t('URL base')}>
        <TextField
          label={t('URL base')}
          value={view.url_base || ''}
          placeholder="/bindarr"
          onSave={(value) => save({ url_base: value })}
        />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Only for a reverse proxy that serves Bindarr under a sub-path, such as {example}: enter {base} and have the proxy pass the path on unchanged. Leave empty to serve at the root. Also settable with {setting}. Takes effect after a restart.', {
            example: <span className="font-mono">https://example.com/bindarr</span>,
            base: <span className="font-mono">/bindarr</span>,
            setting: <span className="font-mono">BINDARR_URL_BASE</span>,
          })}
        </p>
        <UrlBasePending view={view} />
      </Section>
    </div>
  );
}

// Saved URL base differs from the one this process serves under: offer the
// restart, then open the page at its new address.
function UrlBasePending({ view }) {
  const [state, setState] = useState('');
  const saved = view.url_base || '';
  const active = view.url_base_active || '';
  if (saved === active) return null;
  async function restart() {
    setState('restarting');
    try {
      await postJSON('/system/restart', {});
    } catch {
      // the server may drop the connection as it goes down
    }
    setTimeout(() => {
      window.location.href = `${saved}/settings/host`;
    }, 5000);
  }
  return (
    <div className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
      {t('Saved as {saved}; Bindarr is still serving under {active} until it restarts.', {
        saved: <span className="font-mono">{saved || '/'}</span>,
        active: <span className="font-mono">{active || '/'}</span>,
      })}
      <button
        type="button"
        onClick={restart}
        disabled={state === 'restarting'}
        className="ml-2 underline disabled:opacity-50"
      >
        {state === 'restarting' ? t('Restarting…') : t('Restart now')}
      </button>
    </div>
  );
}

const THEME_CHOICES = [
  { mode: 'system', label: N('System'), help: N('Follows your device') },
  { mode: 'light', label: N('Light') },
  { mode: 'dark', label: N('Dark') },
];

// Per browser, saved at once (no Save bar): theme.js keeps it in
// localStorage and the sidebar button cycles the same choice.
export function Appearance() {
  const { mode, setMode } = useTheme();
  return (
    <Section title={t('Appearance')}>
      <fieldset>
        <legend className="block text-sm text-zinc-700 dark:text-zinc-300 mb-2">{t('Theme')}</legend>
        <div className="inline-flex flex-wrap gap-2">
          {THEME_CHOICES.map((c) => (
            <label
              key={c.mode}
              className={`flex items-center gap-2 min-h-[44px] px-4 rounded-md border text-sm cursor-pointer ${
                mode === c.mode
                  ? 'border-teal-700 bg-teal-50 text-teal-900 dark:border-teal-400 dark:bg-teal-900/30 dark:text-teal-100'
                  : 'border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-900'
              }`}
            >
              <input
                type="radio"
                name="theme-mode"
                value={c.mode}
                checked={mode === c.mode}
                onChange={() => setMode(c.mode)}
                className="accent-teal-700 dark:accent-teal-400"
              />
              {t(c.label)}
              {c.help && <span className="text-xs text-zinc-500 dark:text-zinc-400">{t(c.help)}</span>}
            </label>
          ))}
        </div>
        <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('Saved in this browser only. System switches with your device\'s light or dark setting.')}
        </p>
      </fieldset>
    </Section>
  );
}

function ReadOnlyField({ label, value }) {
  return (
    <div>
      <span className="block text-sm text-zinc-500 dark:text-zinc-400 mb-1">{label}</span>
      <input
        readOnly
        value={value || ''}
        className="w-full px-3 py-2 rounded-md bg-zinc-100 border border-zinc-200 text-zinc-900 dark:bg-zinc-950 dark:border-zinc-800 dark:text-zinc-300 cursor-default"
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Internals

function Intervals({ view, onSave }) {
  const [loops, setLoops] = useState(null);
  const [loadingLoops, setLoadingLoops] = useState(false);

  async function loadLoops() {
    setLoadingLoops(true);
    try {
      setLoops(await getJSON('/system/loops'));
    } catch (e) {
      // The intervals stay editable; only the run status is missing.
      toastError(e);
    } finally {
      setLoadingLoops(false);
    }
  }

  useEffect(() => {
    loadLoops();
  }, []);

  const rows = [
    {
      name: 'watcher',
      key: 'watcher_interval_seconds',
      bounds: view.interval_bounds.watcher,
      label: t('Queue watcher'),
      help: t('How often Bindarr checks the download client for completed downloads to import.'),
    },
    {
      name: 'grab',
      key: 'grab_interval_seconds',
      bounds: view.interval_bounds.grab,
      label: t('Auto-grab sweep'),
      help: t('How often the picker searches Prowlarr for releases of monitored, wanted books.'),
    },
    {
      name: 'discovery',
      key: 'discovery_interval_seconds',
      bounds: view.interval_bounds.discovery,
      label: t('Discovery sweep'),
      help: t('How often monitored authors and series get refreshed from metadata providers.'),
    },
    {
      name: 'rescan',
      key: 'rescan_interval_seconds',
      bounds: view.interval_bounds.rescan,
      label: t('Metadata rescan'),
      help: t('How often books with missing fields get re-fetched from their original provider.'),
    },
    {
      name: 'lists',
      key: 'lists_interval_seconds',
      bounds: view.interval_bounds.lists,
      label: t('Reading lists'),
      help: t('How often followed reading lists (Settings > Reading lists) are checked for new books.'),
    },
  ];

  // "Pause all" is a single-click maintenance switch — pause-all when
  // any loop is running, resume-all when everything is paused. The
  // mixed state (some paused, some running) maps to "Pause all"
  // because that's the safer side: pausing has no destructive effect,
  // resuming might.
  const allPaused = loops && Object.values(loops).every((s) => s.paused);
  async function toggleAll() {
    const path = allPaused ? '/system/loops/resume-all' : '/system/loops/pause-all';
    try {
      await postJSON(path, {});
      toast(allPaused ? t('All schedules resumed') : t('All schedules paused'));
    } catch (e) {
      toastError(e);
      return;
    }
    await loadLoops();
  }

  return (
    <Section title={t('Schedules')}>
      <div className="flex items-baseline justify-between gap-3 flex-wrap">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Loop intervals in seconds. Changes take effect after the next tick — if you shorten an interval mid-cycle, the current sleep finishes first.')}
        </p>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            onClick={toggleAll}
            disabled={!loops}
            title={allPaused ? t('Resume every background loop') : t('Pause every background loop (Run-now still works per loop)')}
            className={`text-xs px-2.5 py-1 rounded-sm border ${
              allPaused
                ? 'border-amber-600 text-amber-800 hover:bg-amber-50 dark:border-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40'
                : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800'
            }`}
          >
            {allPaused ? t('Resume all') : t('Pause all')}
          </button>
          <button
            onClick={loadLoops}
            disabled={loadingLoops}
            className="text-xs text-zinc-500 hover:text-zinc-900 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            {loadingLoops ? t('Refreshing…') : t('Refresh status')}
          </button>
        </div>
      </div>
      <div className="space-y-3">
        {rows.map((r) => (
          <IntervalRow
            key={r.key}
            label={r.label}
            help={r.help}
            value={view[r.key]}
            bounds={r.bounds}
            status={loops?.[r.name]}
            loopName={r.name}
            onSave={(v) => onSave({ [r.key]: v })}
            onRunNow={loadLoops}
          />
        ))}
        <AutoRetryRow
          value={view.auto_retry_after_hours}
          onSave={(v) => onSave({ auto_retry_after_hours: v })}
        />
        <SearchCacheRow
          value={view.search_cache_ttl_seconds}
          onSave={(v) => onSave({ search_cache_ttl_seconds: v })}
        />
        <NumberKnobRow
          label={t('Minimum seeders')}
          help={t('Reject torrent releases with fewer seeders than this. 0 disables the filter (treats every torrent as eligible).')}
          value={view.min_seeders}
          fallback={1}
          min={0}
          max={1000}
          unit={t('seeders')}
          onSave={(v) => onSave({ min_seeders: v })}
        />
        <NumberKnobRow
          label={t('Books per sweep cap')}
          help={t('Maximum books each grab-sweep tick attempts. Keeps Prowlarr happy on bursty libraries; raise carefully.')}
          value={view.max_per_sweep}
          fallback={5}
          min={1}
          max={100}
          unit={t('books')}
          onSave={(v) => onSave({ max_per_sweep: v })}
        />
        <NumberKnobRow
          label={t('Library audit interval')}
          help={t('How often the rescan-loop tail re-walks Edition file_paths to detect missing / duplicate rows. 0 disables the audit (notifications stop firing).')}
          value={view.audit_interval_hours}
          fallback={24}
          min={0}
          max={720}
          unit={t('hours')}
          onSave={(v) => onSave({ audit_interval_hours: v })}
        />
      </div>
    </Section>
  );
}

function AutoRetryRow({ value: initial, onSave }) {
  // Operator-tunable retry-after for FAILED grabs. 0 = disabled (the
  // default). Lives next to the loop intervals because it's a related
  // schedule knob — when set, the next grab sweep tick re-picks
  // FAILED grabs older than this threshold.
  const [value, setValue] = useState(String(initial ?? 0));
  useEffect(() => { setValue(String(initial ?? 0)); }, [initial]);

  function commit() {
    const n = parseInt(value, 10);
    if (Number.isNaN(n) || n === initial) {
      setValue(String(initial ?? 0));
      return;
    }
    onSave(Math.max(0, Math.min(720, n)));
  }

  return (
    <div className="pt-3 border-t border-zinc-200 dark:border-zinc-800">
      <label className="block text-sm text-zinc-700 dark:text-zinc-300">
        {t('Auto-retry failed grabs after')}
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('({min}–{max} hours, 0 disables)', { min: 0, max: 720 })}
        </span>
      </label>
      <div className="mt-1 flex items-center gap-2 flex-wrap">
        <input
          type="number"
          min={0}
          max={720}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
          className="w-32 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <span className="text-xs text-zinc-500 dark:text-zinc-400">{t('hours')}</span>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
        {t('On each grab sweep tick, FAILED grabs older than this threshold get retired and the (book, format) becomes eligible for re-pick. Books whose only blocker was the FAILED row flip back to "wanted".')}
      </p>
    </div>
  );
}

function NumberKnobRow({ label, help, value: initial, fallback, min, max, unit, onSave }) {
  // Generic numeric-knob input row used for the operator-tunable
  // knobs we cluster on Schedules (min_seeders, max_per_sweep, etc).
  // Commit on blur or Enter; clamp into [min, max] on commit.
  const [value, setValue] = useState(String(initial ?? fallback));
  useEffect(() => { setValue(String(initial ?? fallback)); }, [initial, fallback]);
  function commit() {
    const n = parseInt(value, 10);
    if (Number.isNaN(n) || n === initial) {
      setValue(String(initial ?? fallback));
      return;
    }
    onSave(Math.max(min, Math.min(max, n)));
  }
  return (
    <div className="pt-3 border-t border-zinc-200 dark:border-zinc-800">
      <label className="block text-sm text-zinc-700 dark:text-zinc-300">
        {label}
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('({min}–{max} {unit}, default {fallback})', { min, max, unit, fallback })}
        </span>
      </label>
      <div className="mt-1 flex items-center gap-2 flex-wrap">
        <input
          type="number"
          min={min}
          max={max}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
          className="w-32 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <span className="text-xs text-zinc-500 dark:text-zinc-400">{unit}</span>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">{help}</p>
    </div>
  );
}

function SearchCacheRow({ value: initial, onSave }) {
  // TTL for the in-memory release-lookup cache. /releases short-
  // circuits to the cache when within TTL; expensive Prowlarr calls
  // skip on rapid format-tab switches.
  const [value, setValue] = useState(String(initial ?? 300));
  useEffect(() => { setValue(String(initial ?? 300)); }, [initial]);

  function commit() {
    const n = parseInt(value, 10);
    if (Number.isNaN(n) || n === initial) {
      setValue(String(initial ?? 300));
      return;
    }
    onSave(Math.max(0, Math.min(86400, n)));
  }

  return (
    <div className="pt-3 border-t border-zinc-200 dark:border-zinc-800">
      <label className="block text-sm text-zinc-700 dark:text-zinc-300">
        {t('Release-lookup cache TTL')}
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('({min}–{max} seconds, 0 disables)', { min: 0, max: 86400 })}
        </span>
      </label>
      <div className="mt-1 flex items-center gap-2 flex-wrap">
        <input
          type="number"
          min={0}
          max={86400}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
          className="w-32 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <span className="text-xs text-zinc-500 dark:text-zinc-400">{t('seconds')}</span>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
        {t('BookDetail and per-format release lookups cache results for this long so rapid format-tab switches don\'t re-hit Prowlarr. In-memory only — process restart clears the cache.')}
      </p>
    </div>
  );
}

function IntervalRow({ label, help, value: initial, bounds, status, loopName, onSave, onRunNow }) {
  const [value, setValue] = useState(String(initial));
  const [running, setRunning] = useState(false);

  useEffect(() => {
    setValue(String(initial));
  }, [initial]);

  function commit() {
    const n = parseInt(value, 10);
    if (Number.isNaN(n) || n === initial) {
      setValue(String(initial));
      return;
    }
    onSave(Math.max(bounds.min, Math.min(bounds.max, n)));
  }

  async function runNow() {
    setRunning(true);
    try {
      await postJSON(`/system/loops/${loopName}/run`, {});
      toast(t('{name} finished', { name: label }));
      await onRunNow?.();
    } catch (e) {
      toastError(e);
    } finally {
      setRunning(false);
    }
  }

  async function togglePause() {
    try {
      const action = status?.paused ? 'resume' : 'pause';
      await postJSON(`/system/loops/${loopName}/${action}`, {});
      toast(status?.paused ? t('{name} resumed', { name: label }) : t('{name} paused', { name: label }));
      await onRunNow?.();
    } catch (e) {
      toastError(e);
    }
  }

  const paused = status?.paused;

  return (
    <div>
      <label className="block text-sm text-zinc-700 dark:text-zinc-300">
        {label}
        {paused && (
          <span className="ml-2 text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200">
            {t('Paused')}
          </span>
        )}
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('({min}–{max}, default {fallback})', { min: fmtDuration(bounds.min), max: fmtDuration(bounds.max), fallback: fmtDuration(bounds.default) })}
        </span>
      </label>
      <div className="mt-1 flex items-center gap-2 flex-wrap">
        <input
          type="number"
          min={bounds.min}
          max={bounds.max}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
          disabled={paused}
          title={paused ? t('Resume the loop to change its interval') : ''}
          className="w-32 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 disabled:opacity-50 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <span className="text-xs text-zinc-500 dark:text-zinc-400">{t('seconds ({duration})', { duration: fmtDuration(initial) })}</span>
        <button
          onClick={runNow}
          disabled={running}
          title={paused ? t('Run-now bypasses pause — does one cycle right now') : t('Trigger one iteration of this loop right now')}
          className="text-xs px-2 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
        >
          {running ? t('Running…') : t('Run now')}
        </button>
        <button
          onClick={togglePause}
          title={paused ? t('Resume the auto-loop') : t('Pause the auto-loop (Run-now still works)')}
          className={`text-xs px-2 py-1 rounded-sm border ${
            paused
              ? 'border-amber-600 text-amber-800 hover:bg-amber-50 dark:border-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40'
              : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
          }`}
        >
          {paused ? t('Resume') : t('Pause')}
        </button>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">{help}</p>
      {status && <RunStatus loopName={loopName} status={status} />}
      {status?.history?.length > 0 && (
        <RunHistory loopName={loopName} history={status.history} />
      )}
    </div>
  );
}

function RunHistory({ loopName, history }) {
  // Collapsed by default — operators want one-line health, not a table.
  // When opened, shows the last 10 runs newest-first with the same
  // tone-coloring used in RunStatus so error/skipped jump out.
  const [expanded, setExpanded] = useState(false);
  if (!expanded) {
    return (
      <button
        onClick={() => setExpanded(true)}
        className="mt-1 text-[11px] text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
      >
        {tp(history.length, 'Show last {n} run', 'Show last {n} runs')}
      </button>
    );
  }
  return (
    <div className="mt-1.5 space-y-0.5">
      <button
        onClick={() => setExpanded(false)}
        className="text-[11px] text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
      >
        {t('Hide history')}
      </button>
      <ul className="text-[11px] space-y-0.5 font-mono">
        {history.map((entry, idx) => {
          const summary = summarizeResult(loopName, entry.result);
          const cls = summary
            ? {
                error: 'text-red-700 dark:text-red-400',
                skipped: 'text-amber-700 dark:text-amber-400',
                ok: 'text-zinc-700 dark:text-zinc-300',
              }[summary.tone]
            : 'text-zinc-700 dark:text-zinc-300';
          return (
            <li key={idx} className="flex gap-2">
              <span
                className="text-zinc-500 dark:text-zinc-400 whitespace-nowrap"
                title={new Date(entry.at).toLocaleString()}
              >
                {new Date(entry.at).toLocaleTimeString()}
              </span>
              <span className={`truncate ${cls}`}>
                {summary?.text || '—'}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function RunStatus({ loopName, status }) {
  const last = status.last_run_at ? new Date(status.last_run_at) : null;
  const next = status.next_run_at ? new Date(status.next_run_at) : null;
  const summary = status.last_result ? summarizeResult(loopName, status.last_result) : null;
  // Color the summary by tone: red for "error" (loop ran but the
  // integration failed), amber for "skipped" (loop had nothing to do
  // because something isn't configured), neutral otherwise. Surfaces
  // an unhealthy loop at a glance without forcing the operator to
  // hover/expand.
  const summaryCls = summary
    ? {
        error: 'text-red-700 dark:text-red-400',
        skipped: 'text-amber-700 dark:text-amber-400',
        ok: 'text-zinc-700 dark:text-zinc-300',
      }[summary.tone]
    : '';
  return (
    <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
      {last ? (
        <>
          {t('Last ran {when}', { when: <span className="text-zinc-700 dark:text-zinc-300">{relativeTime(last)}</span> })}
          {summary && (
            <> — <span className={summaryCls}>{summary.text}</span></>
          )}
          {next && (
            <>
              {' · '}
              {t('next {when}', { when: relativeTime(next, { future: true }) })}
            </>
          )}
        </>
      ) : (
        <span className="italic">{t('No runs recorded yet — first iteration runs on the loop\'s interval after startup.')}</span>
      )}
    </p>
  );
}

function summarizeResult(loopName, r) {
  if (!r) return null;
  // Error / skipped take priority over the loop-specific summary —
  // both watcher and grab_sweep return e.g. {checked: 0, error: "..."}
  // and the operator-facing signal is the error, not the (zero) count.
  if (r.error) return { tone: 'error', text: t('error: {error}', { error: r.error }) };
  if (r.skipped) return { tone: 'skipped', text: r.skipped };
  if (loopName === 'watcher') {
    return { tone: 'ok', text: t('checked {checked}, imported {imported}', { checked: r.checked ?? 0, imported: r.imported ?? 0 }) };
  }
  if (loopName === 'grab') {
    return { tone: 'ok', text: t('checked {checked}, grabbed {grabbed}', { checked: r.checked ?? 0, grabbed: r.grabbed ?? 0 }) };
  }
  if (loopName === 'discovery') {
    return {
      tone: 'ok',
      text: t('swept {authors} authors / {series} series, added {added}, linked {linked}', {
        authors: r.authors_swept ?? 0,
        series: r.series_swept ?? 0,
        added: r.added ?? 0,
        linked: r.linked ?? 0,
      }),
    };
  }
  if (loopName === 'lists') {
    const counts = { lists: r.lists ?? 0, added: r.added ?? 0, errors: r.errors };
    return {
      tone: r.errors ? 'error' : 'ok',
      text: r.errors
        ? t('checked {lists} lists, added {added} books, {errors} with errors', counts)
        : t('checked {lists} lists, added {added} books', counts),
    };
  }
  if (loopName === 'rescan') {
    return { tone: 'ok', text: t('scanned {scanned} of {eligible}, updated {updated}', { scanned: r.scanned ?? 0, eligible: r.eligible ?? 0, updated: r.updated ?? 0 }) };
  }
  return { tone: 'ok', text: JSON.stringify(r) };
}

function relativeTime(date, { future = false } = {}) {
  const ms = future ? date.getTime() - Date.now() : Date.now() - date.getTime();
  if (ms < 0) {
    return future ? t('now') : t('just now');
  }
  const s = Math.floor(ms / 1000);
  if (s < 60) return future ? t('in {n}s', { n: s }) : t('just now');
  const m = Math.floor(s / 60);
  if (m < 60) return future ? t('in {n}m', { n: m }) : t('{n}m ago', { n: m });
  const h = Math.floor(m / 60);
  if (h < 24) return future ? t('in {n}h', { n: h }) : t('{n}h ago', { n: h });
  const d = Math.floor(h / 24);
  return future ? t('in {n}d', { n: d }) : t('{n}d ago', { n: d });
}

function fmtDuration(seconds) {
  if (seconds < 60) return t('{n}s', { n: seconds });
  if (seconds < 3600) return t('{n}m', { n: Math.round(seconds / 60) });
  if (seconds < 86400) return t('{n}h', { n: Math.round(seconds / 3600) });
  return t('{n}d', { n: Math.round(seconds / 86400) });
}

function SecurityPanel() {
  return (
    <div className="space-y-8">
      <AuthenticationCard />
      <ApiKeyCard />
    </div>
  );
}

function AuthenticationCard() {
  const [auth, setAuth] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [busy, setBusy] = useState(false);
  const [draftUser, setDraftUser] = useState('');
  const [draftPass, setDraftPass] = useState('');

  // A failed first load shows the error card; a failed reload after an
  // action keeps the card and says so in a toast.
  async function refresh() {
    try {
      setAuth(await getJSON('/auth/status'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  function retryLoad() {
    setLoadError(null);
    refresh();
  }

  async function saveCredentials() {
    if (busy) return;
    setBusy(true);
    try {
      await postJSON('/auth/credentials', {
        username: draftUser,
        password: draftPass,
      });
      setDraftUser('');
      setDraftPass('');
      toast(t('Sign-in details saved'));
      await refresh();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function setMethod(method) {
    if (busy) return;
    setBusy(true);
    try {
      await putJSON('/auth/method', { method });
      toast(method === 'forms' ? t('Sign-in turned on') : t('Sign-in turned off'));
      await refresh();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    if (busy) return;
    setBusy(true);
    try {
      await postJSON('/auth/logout');
      // After logout the next API call would 401 — easiest UX is to
      // just reload so the AuthGate re-evaluates and renders Login.
      window.location.reload();
    } catch (e) {
      toastError(e);
      setBusy(false);
    }
  }

  if (!auth) {
    return (
      <Section title={t('Authentication')}>
        {loadError ? (
          <ErrorCard compact error={loadError} onRetry={retryLoad} title={t('Couldn’t load the sign-in settings.')} />
        ) : (
          <Loading shape="form" count={2} label={t('Loading sign-in settings')} />
        )}
      </Section>
    );
  }

  const isForms = auth.method === 'forms';
  const canEnableForms = auth.configured;

  return (
    <Section title={t('Authentication')}>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">
        {t('Browser-side login for the Bindarr UI. External integrations keep using the API key — {header} bypasses the login gate so Plex requesters / scripts don\'t need to handle a session cookie.', {
          header: <strong>X-Api-Key</strong>,
        })}
      </p>

      <div>
        <span className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">{t('Mode')}</span>
        <div className="inline-flex rounded-sm border border-zinc-300 dark:border-zinc-700 overflow-hidden">
          <ModeButton active={!isForms} onClick={() => setMethod('none')} disabled={busy}>
            {t('None')}
          </ModeButton>
          <ModeButton
            active={isForms}
            onClick={() => setMethod('forms')}
            disabled={busy || !canEnableForms}
            title={!canEnableForms ? t('Set a username + password first') : undefined}
          >
            {t('Forms (login)')}
          </ModeButton>
        </div>
        {!canEnableForms && (
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {t('Set a username + password below before enabling Forms.')}
          </p>
        )}
      </div>

      <div className="space-y-2">
        <span className="block text-sm text-zinc-700 dark:text-zinc-300">
          {auth.configured ? t('Your name and password') : t('Admin account')}
          {auth.configured && auth.username && (
            <span className="ml-2 text-xs text-teal-600 dark:text-teal-400">
              ● {auth.username}
            </span>
          )}
        </span>
        <div className="flex gap-2 flex-wrap">
          <input
            type="text"
            value={draftUser}
            onChange={(e) => setDraftUser(e.target.value)}
            placeholder={t('Username')}
            autoComplete="username"
            className="flex-1 min-w-[min(180px,100%)] px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
          <input
            type="password"
            value={draftPass}
            onChange={(e) => setDraftPass(e.target.value)}
            placeholder={auth.configured ? t('New password (8+ chars)') : t('Password (8+ chars)')}
            autoComplete="new-password"
            className="flex-1 min-w-[min(180px,100%)] px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
          <button
            type="button"
            onClick={saveCredentials}
            disabled={busy || !draftUser || draftPass.length < 8}
            className="px-3 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {t('Save')}
          </button>
        </div>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Add people and pick their role (Admin or User) under {users}. Forgot the password? Run {command} from the host; it removes every account and brings back the first-run screen.', {
            users: <Link to="/settings/users" className="text-teal-700 underline dark:text-teal-300">{t('Users')}</Link>,
            command: <code className="font-mono">bindarr reset-auth</code>,
          })}
        </p>
      </div>

      {isForms && auth.session_user && (
        <div className="flex items-center gap-2">
          <span className="text-xs text-zinc-500 dark:text-zinc-400">
            {t('Signed in as {name}', { name: <strong className="text-zinc-700 dark:text-zinc-300">{auth.session_user}</strong> })}
          </span>
          <button
            type="button"
            onClick={logout}
            disabled={busy}
            className="ml-auto px-3 py-1.5 text-sm rounded-sm text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
          >
            {t('Sign out')}
          </button>
        </div>
      )}

    </Section>
  );
}

function ModeButton({ active, onClick, disabled, title, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      aria-pressed={active}
      className={`px-3 py-1.5 text-sm transition disabled:opacity-50 disabled:cursor-not-allowed ${
        active
          ? 'bg-teal-600 text-white dark:bg-teal-600'
          : 'bg-white text-zinc-600 hover:bg-zinc-50 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800'
      }`}
    >
      {children}
    </button>
  );
}

function ApiKeyCard() {
  // Three states from the backend:
  //  - { configured: false, api_key: "" }: anonymous reads OK; everyone hits the API
  //  - { configured: true, api_key: "..." }: external clients must send X-Api-Key
  //  - null while loading
  const [state, setState] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [tries, setTries] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    getJSON('/security/api-key')
      .then((s) => { if (alive) setState(s); })
      .catch((e) => { if (alive) setLoadError(e); });
    return () => { alive = false; };
  }, [tries]);

  async function regenerate() {
    if (busy) return;
    if (state?.configured) {
      const ok = await confirmAction({
        title: t('Make a new API key?'),
        body: t('The old key stops working at once. Apps that use it (Requestarr, scripts) need the new one.'),
        action: t('Make new key'),
      });
      if (!ok) return;
    }
    setBusy(true);
    try {
      const next = await postJSON('/security/api-key/generate');
      setState(next);
      // After rotation, the meta tag in this page is stale; force a
      // re-pull so subsequent fetches use the new key. This affects
      // only this tab — production users typically reload anyway.
      const meta = document.querySelector('meta[name="bindarr-api-key"]');
      if (meta) meta.setAttribute('content', next.api_key);
      _refreshApiKey();
      setRevealed(true);
      toast(t('New API key made'));
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function revoke() {
    if (busy) return;
    const ok = await confirmAction({
      title: t('Revoke the API key?'),
      body: t('Apps that use it (Requestarr, scripts) stop working until you make a new key.'),
      action: t('Revoke key'),
    });
    if (!ok) return;
    setBusy(true);
    try {
      const next = await del('/security/api-key');
      setState(next);
      const meta = document.querySelector('meta[name="bindarr-api-key"]');
      if (meta) meta.setAttribute('content', '');
      _refreshApiKey();
      setRevealed(false);
      toast(t('API key revoked'));
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!state?.api_key) return;
    try {
      await navigator.clipboard.writeText(state.api_key);
      toast(t('API key copied'));
    } catch (e) {
      toastError(e);
    }
  }

  if (state === null) {
    return (
      <Section title={t('API key')}>
        {loadError ? (
          <ErrorCard
            compact
            error={loadError}
            onRetry={() => { setLoadError(null); setTries((n) => n + 1); }}
            title={t('Couldn’t load the API key.')}
          />
        ) : (
          <Loading shape="form" count={1} label={t('Loading the API key')} />
        )}
      </Section>
    );
  }

  return (
    <Section title={t('API key')}>
      <p className="text-sm text-zinc-600 dark:text-zinc-400 mb-4">
        {t('External integrations (download requesters, custom scripts, the qBittorrent webhook target, etc.) authenticate with this key. Send it as the {header} request header (or the {param} query parameter when headers aren\'t available). The bundled web UI keeps working without you doing anything — it reads the key from a meta tag the server injects.', {
          header: <code className="rounded-sm bg-zinc-200/60 dark:bg-zinc-800 px-1.5 py-0.5">X-Api-Key</code>,
          param: <code className="rounded-sm bg-zinc-200/60 dark:bg-zinc-800 px-1.5 py-0.5">api_key</code>,
        })}
      </p>

      {state?.configured ? (
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <input
              readOnly
              type={revealed ? 'text' : 'password'}
              value={state.api_key}
              className="flex-1 rounded-sm bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 px-3 py-2 font-mono text-sm"
              aria-label={t('API key')}
            />
            <button
              type="button"
              onClick={() => setRevealed((v) => !v)}
              className="px-3 py-2 text-sm rounded-sm bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-700"
            >
              {revealed ? t('Hide') : t('Show')}
            </button>
            <button
              type="button"
              onClick={copy}
              className="px-3 py-2 text-sm rounded-sm bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-700"
            >
              {t('Copy')}
            </button>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={regenerate}
              className="px-3 py-2 text-sm rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50"
            >
              {t('Regenerate')}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={revoke}
              className="px-3 py-2 text-sm rounded-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50"
            >
              {t('Revoke key')}
            </button>
          </div>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            {t('Regenerating breaks every external integration until each one is updated with the new value. Revoking returns Bindarr to disabled-auth mode — every {path} request is open.', {
              path: <code>/api/*</code>,
            })}
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            {t('Auth is currently {disabled} — anyone who can reach this server can call the API. Generate a key to require {header} on every external request.', {
              disabled: <strong>{t('disabled')}</strong>,
              header: <code className="rounded-sm bg-zinc-200/60 dark:bg-zinc-800 px-1.5 py-0.5">X-Api-Key</code>,
            })}
          </p>
          <button
            type="button"
            disabled={busy}
            onClick={regenerate}
            className="px-3 py-2 text-sm rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50"
          >
            {t('Generate API key')}
          </button>
        </div>
      )}

    </Section>
  );
}

function Maintenance() {
  return (
    <div className="space-y-6">
      <RecycleBinCard />
      <PathTemplatesCard />
      <CalibreImportCard />
      <MetadataRescanCard />
      <LibraryAuditCard />
      <DatabaseCard />
    </div>
  );
}

function CalibreImportCard() {
  // One-shot migration aid: scan a Calibre library, then import.
  // Files are not moved — Editions point at the Calibre library
  // paths directly. Operator can later use the per-edition rename
  // action to pull files into Bindarr's templated layout.
  const [path, setPath] = useState('');
  const [scanResult, setScanResult] = useState(null);
  const [busy, setBusy] = useState(null); // 'scan' | 'import'

  async function scan() {
    setBusy('scan');
    try {
      setScanResult(
        await postJSON(`/system/calibre/scan?path=${encodeURIComponent(path)}`, {}),
      );
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(null);
    }
  }

  async function runImport() {
    setBusy('import');
    try {
      const r = await postJSON(`/system/calibre/import?path=${encodeURIComponent(path)}`, {});
      setScanResult(null);
      toast(
        r.skipped > 0
          ? tp(r.imported, 'Imported {n} book, skipped {skipped}', 'Imported {n} books, skipped {skipped}', { skipped: r.skipped })
          : tp(r.imported, 'Imported {n} book', 'Imported {n} books'),
      );
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Section title={t('Calibre import')} advanced>
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Point Bindarr at a Calibre library directory (one with {file} in it). Scan first to confirm the count + sample, then Import to register every resolvable book as an Author / Book / Edition. Files are not moved — Bindarr\'s editions point at the Calibre library paths directly.', {
            file: <span className="font-mono">metadata.db</span>,
          })}
        </p>
        <div className="flex gap-2 flex-wrap">
          <input
            type="text"
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="/path/to/calibre/library"
            aria-label={t('Calibre library folder')}
            className="flex-1 min-w-[min(260px,100%)] px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
          />
          <button
            onClick={scan}
            disabled={!!busy || !path.trim()}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {busy === 'scan' ? t('Scanning…') : t('Scan')}
          </button>
          <button
            onClick={runImport}
            disabled={!!busy || !scanResult}
            title={scanResult ? t('Import every book from the scanned library') : t('Scan first')}
            className="text-xs px-3 py-1.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {busy === 'import' ? t('Importing…') : t('Import')}
          </button>
        </div>
        {scanResult && (
          <div className="text-sm text-zinc-700 dark:text-zinc-300">
            {tp(scanResult.total, 'Found {n} book.', 'Found {n} books.')}
            {scanResult.sample.length > 0 && (
              <ul className="mt-1 ml-4 text-xs text-zinc-500 dark:text-zinc-400 list-disc">
                {scanResult.sample.map((b) => (
                  <li key={b.calibre_id}>
                    {b.title} — {b.authors.join(', ') || t('Unknown')} ({b.formats.join(', ')})
                  </li>
                ))}
                {scanResult.total > scanResult.sample.length && (
                  <li>{t('…and {n} more', { n: scanResult.total - scanResult.sample.length })}</li>
                )}
              </ul>
            )}
          </div>
        )}
      </div>
    </Section>
  );
}

const PATH_FORMATS = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'];
const PATH_FORMAT_LABELS = labels({
  ebook: N('eBook'),
  audiobook: N('Audiobook'),
  comic: N('Comic'),
  manga: N('Manga'),
  magazine: N('Magazine'),
});
// The reset question, one whole sentence per format.
const RESET_TEMPLATE = {
  ebook: N('Reset the ebook template?'),
  audiobook: N('Reset the audiobook template?'),
  comic: N('Reset the comic template?'),
  manga: N('Reset the manga template?'),
  magazine: N('Reset the magazine template?'),
};

function PathTemplatesCard() {
  // Per-format templates with named placeholders. Empty value = use
  // default (server reads runtime_config and falls back to
  // DEFAULT_TEMPLATES). The UI shows the default as a placeholder
  // and offers "Reset" to clear the override.
  const { view, save } = useSettings();

  return (
    <Section title={t('Library path templates')}>
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Each per-format template is rendered against named placeholders: {list}. Path separators are {separator}; segment characters are sanitized so a placeholder value can\'t smuggle a separator. Leave blank to use the default.', {
            list: (
              <>
                <span className="font-mono">{'{author}'}</span>,{' '}
                <span className="font-mono">{'{title}'}</span>,{' '}
                <span className="font-mono">{'{series}'}</span>,{' '}
                <span className="font-mono">{'{series_position}'}</span>,{' '}
                <span className="font-mono">{'{series_prefix}'}</span>,{' '}
                <span className="font-mono">{'{book_folder}'}</span>,{' '}
                <span className="font-mono">{'{ext}'}</span>,{' '}
                <span className="font-mono">{'{format}'}</span>
              </>
            ),
            separator: <span className="font-mono">/</span>,
          })}
        </p>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Bad templates (unknown placeholder, malformed format spec) silently fall back to the default at render time — operator can iterate without breaking the import pipeline.')}
        </p>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('{placeholder} is the book’s own folder: {example}, or just {title} outside a series. One book is one folder, which is what Audiobookshelf expects. Whatever the template, a book already in the library keeps its folder: an upgrade or another format goes next to the copy that is there.', {
            placeholder: <span className="font-mono">{'{book_folder}'}</span>,
            example: <span className="font-mono">Series/Book 2 - Title</span>,
            title: <span className="font-mono">Title</span>,
          })}
        </p>
        {PATH_FORMATS.map((fmt) => (
          <PathTemplateRow
            key={fmt}
            format={fmt}
            value={view[`path_template_${fmt}`] || ''}
            defaultTemplate={view.path_template_defaults?.[fmt] || ''}
            onSave={(template) => save({ [`path_template_${fmt}`]: template })}
          />
        ))}
        <label className="flex items-start gap-2 text-sm text-zinc-700 dark:text-zinc-300 pt-2 border-t border-zinc-200 dark:border-zinc-800 mt-2">
          <input
            type="checkbox"
            checked={view.emit_folder_metadata}
            onChange={(e) => save({ emit_folder_metadata: e.target.checked })}
            className="accent-teal-600 dark:accent-teal-400 mt-1"
          />
          <span>
            {t('Emit folder metadata at import')}
            <span className="block text-xs text-zinc-500 dark:text-zinc-400">
              {t('Writes {cover}, {nfo} and {opf} next to each imported edition, so Audiobookshelf / Calibre / Plex / Kobo scanners pick up clean titles and authors instead of what’s inside the file. Off by default; existing files in the destination are never overwritten.', {
                cover: <span className="font-mono">cover.jpg</span>,
                nfo: <span className="font-mono">book.nfo</span>,
                opf: <span className="font-mono">metadata.opf</span>,
              })}
            </span>
          </span>
        </label>
        <BulkRenameAction />
      </div>
    </Section>
  );
}

function BulkRenameAction() {
  // Walks every Edition with a file_path and moves the file to the
  // canonical position under the current templates. Useful after
  // changing a template — existing files don't move on their own.
  //
  // Gates on dirtyCount so the operator can't trigger a rename
  // against the SERVER's templates while their template edits are
  // still staged in the SettingsContext buffer (would silently
  // rename to the old templates instead of the just-typed ones).
  const { dirtyCount } = useSettings();
  const blocked = dirtyCount > 0;
  const [busy, setBusy] = useState(false);

  async function run() {
    const ok = await confirmAction({
      title: t('Rename the library to the current templates?'),
      body: t('Every file that isn’t where the templates put it moves there. A different file already at the new place is left alone.'),
      action: t('Rename files'),
      danger: false,
    });
    if (!ok) return;
    setBusy(true);
    try {
      const r = await postJSON('/system/library/rename-to-template', {});
      const extra = [
        r.already_canonical > 0 && t('{n} already in place', { n: r.already_canonical }),
        r.target_exists > 0 && t('{n} skipped (a file was already there)', { n: r.target_exists }),
        r.source_missing > 0 && t('{n} skipped (missing on disk)', { n: r.source_missing }),
      ].filter(Boolean);
      const moved = t('Moved {moved} of {total} files', { moved: r.moved, total: r.total });
      toast(extra.length ? `${moved}. ${extra.join(', ')}.` : moved);
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800 mt-2 space-y-2">
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('Apply the current templates to existing files: every Edition\'s file moves to the canonical position. Refuses to overwrite if a different file exists at the target. Idempotent — already-canonical files stay put.')}
      </p>
      <div className="flex items-center gap-2 flex-wrap">
        <button
          onClick={run}
          disabled={blocked || busy}
          title={
            blocked
              ? t('Save your changes first: the rename uses the saved templates, not the ones you are editing.')
              : undefined
          }
          className="text-xs px-3 py-1.5 rounded-sm border border-amber-600 text-amber-800 hover:bg-amber-50 disabled:opacity-50 disabled:cursor-not-allowed dark:border-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40"
        >
          {busy ? t('Renaming…') : t('Rename library to current templates…')}
        </button>
        {blocked && (
          <span className="text-xs text-amber-700 dark:text-amber-400">{t('Save changes first')}</span>
        )}
      </div>
    </div>
  );
}

function PathTemplateRow({ format, value, defaultTemplate, onSave }) {
  const [draft, setDraft] = useState(value);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setDraft(value); }, [value]);

  async function commit(next) {
    if (next === value) return;
    setBusy(true);
    try {
      await onSave(next);
    } finally {
      setBusy(false);
    }
  }

  async function reset() {
    const ok = await confirmAction({
      title: t(RESET_TEMPLATE[format]),
      body: t('Your template is cleared and the default is used once you save.'),
      detail: value,
      action: t('Reset template'),
    });
    if (ok) commit('');
  }

  return (
    <div className="grid grid-cols-[max-content_minmax(0,1fr)_max-content] items-center gap-2 text-sm">
      <span className="text-zinc-700 dark:text-zinc-300 w-24">{PATH_FORMAT_LABELS[format]}</span>
      <input
        type="text"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => commit(draft)}
        onKeyDown={(e) => { if (e.key === 'Enter') commit(draft); }}
        placeholder={defaultTemplate}
        disabled={busy}
        aria-label={t('{format} path template', { format: PATH_FORMAT_LABELS[format] })}
        className="w-full min-w-0 px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm font-mono text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-600 dark:focus:border-teal-400"
      />
      <button
        onClick={reset}
        disabled={busy || !value}
        title={t('Clear your template and use the default')}
        className="text-xs text-zinc-500 hover:text-teal-700 disabled:opacity-40 dark:text-zinc-400 dark:hover:text-teal-300"
      >
        {t('Reset')}
      </button>
    </div>
  );
}

function LibraryAuditCard() {
  // Cross-references each Edition's file_path against the filesystem;
  // surfaces any whose file has gone missing. The audit itself never
  // mutates anything — Cleanup is a separate, confirmable action that
  // re-verifies missing-ness server-side before deleting db rows.
  const [audit, setAudit] = useState(null);
  const [running, setRunning] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [cleanupBusy, setCleanupBusy] = useState(false);

  async function run() {
    setRunning(true);
    try {
      setAudit(await getJSON('/system/library/audit'));
    } catch (e) {
      toastError(e);
    } finally {
      setRunning(false);
    }
  }

  async function cleanup() {
    const n = audit.missing_count;
    const ok = await confirmAction({
      title: tp(n, 'Remove {n} missing edition?', 'Remove {n} missing editions?'),
      body: t('Bindarr forgets the editions whose file is gone. Files on disk aren’t touched.'),
      action: t('Remove editions'),
    });
    if (!ok) return;
    setCleanupBusy(true);
    try {
      const r = await postJSON('/system/library/audit/cleanup', {});
      toast(
        `${tp(r.removed, 'Removed {n} edition', 'Removed {n} editions')}, ${tp(r.books_recomputed, 'updated {n} book', 'updated {n} books')}`,
      );
      // Rerun the audit so the table updates without a manual refresh.
      setAudit(await getJSON('/system/library/audit'));
    } catch (e) {
      toastError(e);
    } finally {
      setCleanupBusy(false);
    }
  }

  return (
    <Section title={t('Library audit')}>
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Walks each Edition row and checks that the recorded file is still on disk. Flags rows whose file has gone away — usually because the operator moved or deleted content outside Bindarr. Read-only: the audit never deletes or rewrites rows itself.')}
        </p>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            onClick={run}
            disabled={running}
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {running ? t('Auditing…') : t('Run audit')}
          </button>
          {audit && (
            audit.missing_count > 0 || audit.duplicate_count > 0 ? (
              <span className="text-sm text-red-700 dark:text-red-400">
                <X size={14} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> {auditSummary(audit)}
              </span>
            ) : (
              <span className="text-sm text-teal-700 dark:text-teal-400">
                <Check size={14} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" />{' '}
                {tp(audit.total_editions, 'All {n} edition present and unique', 'All {n} editions present and unique')}
              </span>
            )
          )}
        </div>

        {audit && audit.missing_count > 0 && (
          <div className="pt-2 space-y-2">
            <div className="flex items-center gap-3 flex-wrap">
              <button
                onClick={() => setExpanded((v) => !v)}
                className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
              >
                {expanded ? t('Hide details ({n})', { n: audit.missing.length }) : t('Show details ({n})', { n: audit.missing.length })}
              </button>
              <button
                onClick={cleanup}
                disabled={cleanupBusy}
                className="text-xs text-red-600 hover:text-red-700 disabled:opacity-50 dark:text-red-400 dark:hover:text-red-300"
                title={t('Forget the editions whose file is missing — files on disk are never touched')}
              >
                {cleanupBusy ? t('Removing…') : t('Remove missing editions')}
              </button>
            </div>
            {expanded && (
              <ul className="space-y-1">
                {audit.missing.map((row) => (
                  <li
                    key={row.edition_id}
                    className="text-xs flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3"
                  >
                    <Link
                      to={`/books/${row.book_id}`}
                      className="text-teal-700 underline underline-offset-2 dark:text-teal-400 truncate min-w-0"
                    >
                      {row.book_title || t('Book {id}', { id: row.book_id })}
                    </Link>
                    <span className="text-zinc-500 dark:text-zinc-400">
                      {row.book_author && `${row.book_author} · `}{row.format}
                    </span>
                    <span
                      className="font-mono text-zinc-500 dark:text-zinc-400 truncate min-w-0 flex-1"
                      title={row.file_path}
                    >
                      {row.file_path}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {audit && audit.duplicate_count > 0 && (
          <div className="pt-2 space-y-2">
            <p className="text-xs text-zinc-700 dark:text-zinc-300">
              {tp(audit.duplicate_count,
                '{n} file path is shared across multiple editions — usually a botched manual import. Pick which row really owns each path and remove the rest from the affected book pages.',
                '{n} file paths are shared across multiple editions — usually a botched manual import. Pick which row really owns each path and remove the rest from the affected book pages.')}
            </p>
            <ul className="space-y-2">
              {audit.duplicates.map((group) => (
                <li
                  key={group.file_path}
                  className="rounded-md border border-amber-300/60 bg-amber-50/40 p-2 text-xs dark:border-amber-900/60 dark:bg-amber-950/20"
                >
                  <div
                    className="font-mono text-zinc-700 dark:text-zinc-200 truncate"
                    title={group.file_path}
                  >
                    {group.file_path}
                  </div>
                  <ul className="mt-1 space-y-0.5">
                    {group.editions.map((row) => (
                      <li
                        key={row.edition_id}
                        className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3"
                      >
                        <Link
                          to={`/books/${row.book_id}`}
                          className="text-teal-700 underline underline-offset-2 dark:text-teal-400 truncate min-w-0"
                        >
                          {row.book_title || t('Book {id}', { id: row.book_id })}
                        </Link>
                        <span className="text-zinc-500 dark:text-zinc-400">
                          {row.book_author && `${row.book_author} · `}{row.format}
                        </span>
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Section>
  );
}

function auditSummary(audit) {
  const parts = [];
  if (audit.missing_count > 0) {
    parts.push(
      tp(audit.missing_count, '{n} edition missing', '{n} editions missing'),
    );
  }
  if (audit.duplicate_count > 0) {
    parts.push(
      tp(audit.duplicate_count, '{n} duplicate path', '{n} duplicate paths'),
    );
  }
  return tp(audit.total_editions, '{parts} of {n} edition', '{parts} of {n} editions', { parts: parts.join(' · ') });
}

function MetadataRescanCard() {
  // Provider keys (Google Books / ComicVine / Hardcover) are read
  // from runtime_config when the rescan runs — so triggering with
  // a staged-but-unsaved key change would rescan with the old
  // credentials. Gate on dirtyCount the same way TestButton +
  // BulkRenameAction do.
  const { dirtyCount } = useSettings();
  const blocked = dirtyCount > 0;
  const [running, setRunning] = useState(false);
  const [force, setForce] = useState(false);

  async function run() {
    setRunning(true);
    try {
      const params = new URLSearchParams();
      if (force) {
        params.set('force', 'true');
        params.set('only_missing', 'false');
      }
      const r = await postJSON(`/system/metadata/rescan?${params.toString()}`, {});
      toast(t('Rescanned {scanned} of {eligible} books, updated {updated}', { scanned: r.scanned, eligible: r.eligible, updated: r.updated }));
    } catch (e) {
      toastError(e);
    } finally {
      setRunning(false);
    }
  }

  return (
    <Section title={t('Metadata rescan')}>
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Re-fetches missing cover, description, publish date, ISBN, publisher, language, and page count for books in your library from their original provider. Bindarr also runs this automatically every 24 hours; this button is for "fix it right now" or "force overwrite from the provider." Capped at 500 books per call; half-second pacing per request.')}
        </p>
        <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
          <input
            type="checkbox"
            checked={force}
            onChange={(e) => setForce(e.target.checked)}
            className="accent-teal-600 dark:accent-teal-400"
          />
          {t('Force overwrite existing values (otherwise only fills nulls)')}
        </label>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            onClick={run}
            disabled={running || blocked}
            title={
              blocked
                ? t('Save your changes first: the rescan uses the saved provider keys, not the ones you are editing.')
                : undefined
            }
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {running ? t('Rescanning…') : t('Rescan metadata')}
          </button>
          {blocked && (
            <span className="text-xs text-amber-700 dark:text-amber-400">{t('Save changes first')}</span>
          )}
        </div>
      </div>
    </Section>
  );
}

function DatabaseCard() {
  // Surfaces SQLite file size + a one-click VACUUM. Heavy churn (Grab
  // rows from failed/imported history, Edition rows from upgrades)
  // accumulates free pages over months; the operator can compact when
  // they notice the file is bigger than expected.
  const [info, setInfo] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [running, setRunning] = useState(false);

  async function loadInfo() {
    try {
      setInfo(await getJSON('/system/db/info'));
      setLoadError(null);
    } catch (e) {
      setLoadError(e);
    }
  }

  useEffect(() => {
    loadInfo();
  }, []);

  async function compact() {
    setRunning(true);
    try {
      const r = await postJSON('/system/db/vacuum', {});
      setInfo((i) => (i ? { ...i, size_bytes: r.size_after_bytes } : i));
      toast(
        r.reclaimed_bytes === 0
          ? t('The database was already compact')
          : t('Reclaimed {size} in {seconds}s', { size: formatBytes(r.reclaimed_bytes), seconds: r.duration_seconds }),
      );
    } catch (e) {
      toastError(e);
    } finally {
      setRunning(false);
    }
  }

  return (
    <Section title={t('Database')}>
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Compacts the SQLite file (VACUUM) to reclaim space from deleted rows, then runs PRAGMA optimize so the query planner has fresh statistics. Safe to run anytime; briefly locks the DB while it runs. Bindarr\'s DB is small even for big libraries — you\'ll typically reclaim a few MB at most.')}
        </p>
        {loadError ? (
          <ErrorCard
            compact
            error={loadError}
            onRetry={() => { setLoadError(null); loadInfo(); }}
            title={t('Couldn’t read the database size.')}
          />
        ) : info ? (
          <div className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-xs">
            <span className="text-zinc-500 dark:text-zinc-400">{t('Size on disk')}</span>
            <span className="font-mono text-zinc-700 dark:text-zinc-300 tabular-nums">
              {formatBytes(info.size_bytes)}
            </span>
            <span className="text-zinc-500 dark:text-zinc-400">{t('Path')}</span>
            <span className="font-mono text-zinc-500 dark:text-zinc-400 break-all">
              {info.path}
            </span>
          </div>
        ) : (
          <Loading shape="rows" count={2} label={t('Loading the database size')} />
        )}
        <div className="flex items-center gap-3 flex-wrap pt-1">
          <button
            onClick={compact}
            disabled={running}
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {running ? t('Compacting…') : t('Compact database')}
          </button>
          <Link
            to="/system/backup"
            className="text-sm text-teal-700 underline underline-offset-2 dark:text-teal-400"
          >
            {t('Backups and restore')}
          </Link>
        </div>
      </div>
    </Section>
  );
}

function ProfileEditor({ title, profile, catalog, onSave }) {
  const order = profile.format_order;
  const disabled = catalog.filter((f) => !order.includes(f));
  const [minStr, setMinStr] = useState(String(profile.min_size_mb));
  const [maxStr, setMaxStr] = useState(String(profile.max_size_mb));

  useEffect(() => {
    setMinStr(String(profile.min_size_mb));
    setMaxStr(String(profile.max_size_mb));
  }, [profile.min_size_mb, profile.max_size_mb]);

  function move(idx, dir) {
    const next = [...order];
    const swap = idx + dir;
    if (swap < 0 || swap >= next.length) return;
    [next[idx], next[swap]] = [next[swap], next[idx]];
    onSave({ ...profile, format_order: next });
  }

  function disableFmt(fmt) {
    onSave({ ...profile, format_order: order.filter((f) => f !== fmt) });
  }

  function enableFmt(fmt) {
    onSave({ ...profile, format_order: [...order, fmt] });
  }

  function saveSizes() {
    const min = parseFloat(minStr);
    const max = parseFloat(maxStr);
    if (Number.isNaN(min) || Number.isNaN(max)) return;
    if (min === profile.min_size_mb && max === profile.max_size_mb) return;
    onSave({ ...profile, min_size_mb: min, max_size_mb: max });
  }

  return (
    <div className="rounded-md border border-zinc-200 bg-zinc-50 p-3 dark:border-zinc-800 dark:bg-zinc-950/40">
      <div className="text-sm font-medium text-zinc-800 dark:text-zinc-200 mb-2">{title}</div>

      <div className="space-y-1">
        {order.length === 0 && (
          <p className="text-xs text-zinc-500 dark:text-zinc-400">{t('No formats enabled — auto-grab will reject everything.')}</p>
        )}
        {order.map((fmt, idx) => (
          <div key={fmt} className="flex items-center gap-2 text-sm">
            <span className="w-6 text-right text-zinc-500 dark:text-zinc-400 tabular-nums">{idx + 1}.</span>
            <span className="flex-1 font-mono text-zinc-900 dark:text-zinc-100 uppercase">{fmt}</span>
            <button
              onClick={() => move(idx, -1)}
              disabled={idx === 0}
              className="p-1 text-zinc-500 dark:text-zinc-400 hover:text-zinc-900 disabled:opacity-30 dark:hover:text-zinc-100"
              title={t('Move up')}
            >
              ↑
            </button>
            <button
              onClick={() => move(idx, 1)}
              disabled={idx === order.length - 1}
              className="p-1 text-zinc-500 dark:text-zinc-400 hover:text-zinc-900 disabled:opacity-30 dark:hover:text-zinc-100"
              title={t('Move down')}
            >
              ↓
            </button>
            <button
              onClick={() => disableFmt(fmt)}
              className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
            >
              {t('Remove')}
            </button>
          </div>
        ))}
      </div>

      {disabled.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-xs text-zinc-500 dark:text-zinc-400">{t('Add:')}</span>
          {disabled.map((fmt) => (
            <button
              key={fmt}
              onClick={() => enableFmt(fmt)}
              className="text-xs px-2 py-0.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-white font-mono uppercase dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-900"
            >
              + {fmt}
            </button>
          ))}
        </div>
      )}

      <div className="mt-3 grid grid-cols-2 gap-2">
        <SizeInput
          label={t('Min size (MB)')}
          value={minStr}
          onChange={setMinStr}
          onCommit={saveSizes}
        />
        <SizeInput
          label={t('Max size (MB)')}
          value={maxStr}
          onChange={setMaxStr}
          onCommit={saveSizes}
        />
      </div>

      <div className="mt-3">
        <label className="block">
          <span className="block text-xs text-zinc-500 dark:text-zinc-400 mb-0.5">
            {t('Upgrade cutoff')}
          </span>
          <select
            value={profile.cutoff || ''}
            onChange={(e) => onSave({ ...profile, cutoff: e.target.value || null })}
            className="w-full px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
          >
            <option value="">{t('Disabled — never upgrade')}</option>
            {order.map((fmt) => (
              <option key={fmt} value={fmt}>{fmt.toUpperCase()}</option>
            ))}
          </select>
        </label>
        <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
          {t('When set, books acquired below this quality are auto-upgraded the next time a strictly-better release is available. The old library file is replaced after the new copy succeeds.')}
        </p>
      </div>

      <RegexListField
        label={t('Reject patterns')}
        help={t('One regex per line; case-insensitive. Any release whose title matches drops out of the candidate set entirely. Invalid patterns are skipped.')}
        value={profile.reject_regex || []}
        onSave={(next) => onSave({ ...profile, reject_regex: next })}
      />
      <RegexListField
        label={t('Prefer patterns')}
        help={t('One regex per line; case-insensitive. Releases whose title matches sort above non-matching ones at the same format priority.')}
        value={profile.prefer_regex || []}
        onSave={(next) => onSave({ ...profile, prefer_regex: next })}
      />
    </div>
  );
}

function RegexListField({ label, help, value, onSave }) {
  // Stored as list[str] on the profile; rendered as one pattern per
  // line in a textarea. Commit on blur so each keystroke doesn't
  // round-trip through PATCH.
  const [draft, setDraft] = useState((value || []).join('\n'));
  useEffect(() => {
    setDraft((value || []).join('\n'));
  }, [value]);

  function commit() {
    const lines = draft.split('\n').map((s) => s.trim()).filter(Boolean);
    if (JSON.stringify(lines) === JSON.stringify(value || [])) return;
    onSave(lines);
  }

  return (
    <div className="mt-3">
      <label className="block">
        <span className="block text-xs text-zinc-500 dark:text-zinc-400 mb-0.5">{label}</span>
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          rows={3}
          placeholder={t('(no patterns)')}
          className="w-full px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 text-xs font-mono focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
      </label>
      <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">{help}</p>
    </div>
  );
}

function SizeInput({ label, value, onChange, onCommit }) {
  return (
    <label className="block">
      <span className="block text-xs text-zinc-500 dark:text-zinc-400 mb-0.5">{label}</span>
      <input
        type="number"
        min="0"
        step="0.1"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onBlur={onCommit}
        onKeyDown={(e) => { if (e.key === 'Enter') onCommit(); }}
        className="w-full px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
      />
    </label>
  );
}

// A failed test as an error card: a plain sentence, with the raw text
// (sockets, status codes) under Show details.
const TECHNICAL = /errno|traceback|exception|https?:\/\/|\[|\bstatus\b|\d{3}\b/i;

function testFailure(label, raw) {
  if (raw && typeof raw === 'object') return raw; // an ApiError from the call itself
  const text = String(raw || '').trim();
  const plain = text && text.length <= 90 && !TECHNICAL.test(text);
  return {
    message: plain ? text : t('Check the {name} address and key, save, then test again.', { name: label }),
    details: plain ? '' : text,
  };
}

function TestButton({ path, label, integration, onDone }) {
  // Initial state bootstraps from the persisted result on mount when an
  // integration key is supplied, so reloading Settings shows "tested X
  // ago" for the prior outcome rather than blanking back to idle.
  // Discord / webhook tests don't persist (transient one-shots) — they
  // pass no integration key and stay session-local.
  // A pass is a toast; a failure stays next to the card until the next test.
  const [state, setState] = useState({ status: 'idle' });
  // The Test endpoints read config from the server (DB / runtime_config),
  // so testing right after typing a new URL — but before clicking Save
  // Changes — would hit the stale committed value. Gate the button when
  // any settings field is staged.
  const ctx = useContext(SettingsContext);
  const blocked = (ctx?.dirtyCount ?? 0) > 0;

  useEffect(() => {
    if (!integration) return;
    let cancelled = false;
    getJSON('/system/connection-tests')
      .then((all) => {
        if (cancelled) return;
        const stored = all?.[integration];
        if (!stored) return;
        setState({
          status: stored.ok ? 'ok' : 'fail',
          ...stored,
        });
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [integration]);

  async function run() {
    setState({ status: 'testing' });
    try {
      const data = await postJSON(path, {});
      setState({ status: data.ok ? 'ok' : 'fail', ...data });
      onDone?.(data);
      if (data.ok) {
        toast(data.version
          ? t('{name} answered (version {version})', { name: label, version: data.version })
          : t('{name} answered', { name: label }));
      }
    } catch (e) {
      setState({ status: 'fail', error: e });
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3 flex-wrap">
        <button
          onClick={run}
          disabled={state.status === 'testing' || blocked}
          title={
            blocked
              ? t('Save your changes first: the test uses the saved settings, so testing now would try the old ones.')
              : undefined
          }
          className="px-3 py-1.5 rounded-md text-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 disabled:cursor-not-allowed dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
        >
          {state.status === 'testing' ? t('Testing…') : t('Test connection')}
        </button>
        {blocked && (
          <span className="text-xs text-amber-700 dark:text-amber-400">
            {t('Save changes first')}
          </span>
        )}
        {!blocked && state.status === 'ok' && integration && state.tested_at && (
          <span className="text-xs text-zinc-600 dark:text-zinc-400">{t('Last test passed')}</span>
        )}
        {!blocked && integration && state.tested_at && state.status !== 'testing' && (
          <TestedAt iso={state.tested_at} />
        )}
      </div>
      {/* A refused key isn't "couldn't reach": the warning beside it says it. */}
      {!blocked && state.status === 'fail' && !state.refused && (
        <ErrorCard
          compact
          error={testFailure(label, state.error)}
          title={t('Couldn’t reach {name}.', { name: label })}
          onRetry={run}
        />
      )}
    </div>
  );
}

function TestedAt({ iso }) {
  // Renders amber when the test is older than 7 days — the operator
  // hasn't verified this integration in a while, and a quiet failure
  // since then would otherwise go unnoticed. Within 7 days the line
  // stays neutral so it's just an information ping.
  const ms = Date.now() - new Date(iso).getTime();
  const stale = !Number.isNaN(ms) && ms >= 7 * 86400_000;
  return (
    <span
      className={`text-xs ${stale
        ? 'text-amber-700 dark:text-amber-400'
        : 'text-zinc-500 dark:text-zinc-400'}`}
      title={new Date(iso).toLocaleString()}
    >
      {' · '}{t('tested {when}', { when: testedRelative(iso) })}
      {stale && ` — ${t('re-test recommended')}`}
    </span>
  );
}

function testedRelative(iso) {
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) return t('just now');
  const s = Math.floor(ms / 1000);
  if (s < 60) return t('just now');
  const m = Math.floor(s / 60);
  if (m < 60) return t('{n}m ago', { n: m });
  const h = Math.floor(m / 60);
  if (h < 24) return t('{n}h ago', { n: h });
  const d = Math.floor(h / 24);
  return t('{n}d ago', { n: d });
}

function ProwlarrTestButton() {
  return <TestButton path="/indexers/prowlarr/test" label="Prowlarr" integration="prowlarr" />;
}

function DownloadClientTestButton({ name, label }) {
  return <TestButton path={`/download-clients/${name}/test`} label={label} integration={name} />;
}

// The first four clients, whose sections are drawn by hand above; the rest
// come from GET /api/download-clients with their own fields.
const DOWNLOAD_CLIENT_LABELS = {
  qbittorrent: 'qBittorrent',
  deluge: 'Deluge',
  transmission: 'Transmission',
  sabnzbd: 'SABnzbd',
};

function useDownloadClientList() {
  return useLoadedList('/download-clients', (data) => data?.clients || []);
}

// Just the clients ([] until they load), for callers that only need names.
export function useDownloadClients() {
  return useDownloadClientList().items || [];
}

export function clientLabel(clients, name) {
  return clients.find((c) => c.name === name)?.label || DOWNLOAD_CLIENT_LABELS[name] || name;
}

function DownloadClientChoice({ view, onSave, clients = [] }) {
  // Staged like every other field: `view` already includes unsaved changes.
  const choice = view.download_client || 'auto';
  const active = view.download_client_active;
  const options = clients.length
    ? clients.map((c) => [c.name, c.label])
    : Object.entries(DOWNLOAD_CLIENT_LABELS);
  return (
    <div>
      <label htmlFor="download-client-choice" className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">
        {t('Send downloads to')}
      </label>
      <select
        id="download-client-choice"
        value={choice}
        onChange={(e) => onSave({ download_client: e.target.value })}
        className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
      >
        <option value="auto">{t('Automatic (the first one set up below)')}</option>
        {options.map(([name, label]) => (
          <option key={name} value={name}>{label}</option>
        ))}
      </select>
      <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
        {active
          ? t('Using {name}.', { name: clientLabel(clients, active) })
          : t('No download client is set up yet.')}{' '}
        {t('Bindarr uses one download client at a time. SABnzbd, NZBGet and the Usenet Blackhole take Usenet (NZB) downloads; the others take torrents, so searches only pick results the chosen one can use. Automatic picks qBittorrent, then Deluge, Transmission, SABnzbd, then the others. Only qBittorrent takes Bindarr’s seeding rules.')}
      </p>
    </div>
  );
}

// The cards for the clients beyond the four above: placeholders while
// the list loads, the error card if it can't.
function MoreDownloadClients({ view, onSave, list: { items, error, retry } }) {
  if (error) {
    return <ErrorCard error={error} onRetry={retry} title={t('Couldn’t load the other download clients.')} />;
  }
  if (!items) return <Loading shape="form" count={3} label={t('Loading download clients')} />;
  return items
    .filter((c) => (c.fields || []).length > 0)
    .map((c) => (
      <Section key={c.name} title={c.protocol === 'usenet' ? t('{name} (Usenet)', { name: c.label }) : t('{name} (torrents)', { name: c.label })}>
        {c.fields.map((f) => (
          <ClientField key={f.key} field={f} view={view} onSave={onSave} />
        ))}
        <DownloadClientTestButton name={c.name} label={c.label} />
        {c.note && <p className="text-xs text-zinc-500 dark:text-zinc-400">{c.note}</p>}
      </Section>
    ));
}

function ClientField({ field, view, onSave }) {
  if (field.secret) {
    return (
      <SecretField
        label={field.label}
        isSet={!!view[`${field.key}_set`]}
        help={field.help}
        onSave={(value) => onSave({ [field.key]: value })}
      />
    );
  }
  if (field.kind === 'bool') {
    const raw = view[field.key];
    const checked = raw === null || raw === undefined ? field.default === 'true' : !!raw;
    return (
      <div>
        <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
          <input
            type="checkbox"
            checked={checked}
            onChange={(e) => onSave({ [field.key]: e.target.checked })}
            className="accent-teal-600 dark:accent-teal-400"
          />
          {field.label}
        </label>
        {field.help && <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">{field.help}</p>}
      </div>
    );
  }
  return (
    <div>
      <TextField
        label={field.label}
        value={view[field.key] || ''}
        placeholder={field.placeholder}
        onSave={(value) => onSave({ [field.key]: value })}
      />
      {field.help && <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">{field.help}</p>}
    </div>
  );
}

export function Section({ title, advanced = false, children }) {
  // `advanced` sections only render when the Settings shell's
  // Show-Advanced toggle is on. Useful for rare-tweak knobs (interval
  // bounds, log level, etc.) that clutter the common path.
  const { showAdvanced } = useSettings();
  if (advanced && !showAdvanced) return null;
  return (
    <section>
      <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-3 flex items-center gap-2">
        {title}
        {advanced && (
          <span className="text-[10px] font-normal normal-case px-1.5 py-0.5 rounded-sm bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300">
            {t('advanced')}
          </span>
        )}
      </h2>
      <div className="space-y-4 rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
        {children}
      </div>
    </section>
  );
}

// A text setting. What you type is staged at once; the page's Save changes
// saves it with everything else (DESIGN-RULES B3.4, no per-field Save).
function TextField({ label, value: initial, placeholder, onSave }) {
  const [value, setValue] = useState(initial);
  const id = useId();

  return (
    <div>
      <label htmlFor={id} className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">{label}</label>
      <div className="flex gap-2">
        <input
          id={id}
          value={value}
          onChange={(e) => { setValue(e.target.value); onSave(e.target.value); }}
          placeholder={placeholder}
          className="flex-1 px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
        />
      </div>
    </div>
  );
}

// A key or password: never shown. A new value is staged as you type (empty
// again un-stages it); Clear stages removing the saved one. Both are saved
// by the page's Save changes.
function SecretField({ label, isSet, help, onSave }) {
  const [value, setValue] = useState('');
  const [clearing, setClearing] = useState(false);
  const id = useId();

  function type(next) {
    setValue(next);
    setClearing(false);
    onSave(next ? next : undefined);
  }

  return (
    <div>
      <label htmlFor={id} className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">
        {label}{' '}
        <span className={`ml-2 text-xs ${isSet && !clearing ? 'text-teal-600 dark:text-teal-400' : 'text-zinc-500 dark:text-zinc-400'}`}>
          {clearing ? `○ ${t('cleared when you save')}` : isSet ? `● ${t('set')}` : `○ ${t('not set')}`}
        </span>
      </label>
      <div className="flex gap-2">
        <input
          id={id}
          type="password"
          autoComplete="new-password"
          value={value}
          onChange={(e) => type(e.target.value)}
          placeholder={isSet ? `••••••••  ${t('(leave empty to keep current)')}` : t('Paste key…')}
          className="flex-1 px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
        />
        {isSet && !clearing && (
          <button
            onClick={async () => {
              const ok = await confirmAction({
                title: t('Clear the {name}?', { name: label.replace(/\s*\(optional\)$/i, '') }),
                body: t('The saved value is removed once you save. To use it again you paste it again.'),
                action: t('Clear'),
              });
              if (ok) { setValue(''); setClearing(true); onSave(''); }
            }}
            className="px-3 py-2 rounded-md text-sm text-zinc-600 border border-zinc-300 hover:bg-zinc-50 dark:text-zinc-300 dark:border-zinc-700 dark:hover:bg-zinc-800"
          >
            {t('Clear')}
          </button>
        )}
      </div>
      {help && <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">{help}</p>}
    </div>
  );
}


// Under a metadata key: a warning while the site refuses it, and Test.
export function KeyHealth({ site, name, isSet, refused }) {
  // A Test answer replaces what the page loaded with: a pass clears the
  // warning, a refusal shows it.
  const [tested, setTested] = useState(null);
  // What a working key can't do (Hardcover's key permissions), from Test.
  const [notes, setNotes] = useState([]);
  if (!isSet) return null;
  const shown = tested === null ? refused !== undefined : tested;
  return (
    <div className="-mt-2 space-y-2">
      {shown && (
        <p role="alert" className="flex items-start gap-1.5 text-sm text-amber-800 dark:text-amber-300">
          <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>
            {t('{site} refused the API key. Paste a new one in Settings > Metadata.', { site: name })}{' '}
            {t('Bindarr stops asking {site} with it, and tries again when you save a new key, test it, or once a day.', { site: name })}
          </span>
        </p>
      )}
      <TestButton
        path={`/settings/metadata/${site}/test`}
        label={name}
        integration={site}
        onDone={(data) => {
          setTested(data.ok ? false : data.refused ? true : shown);
          setNotes(data.ok ? data.notes || [] : []);
        }}
      />
      {notes.map((note) => (
        <p key={note} className="flex items-start gap-1.5 text-sm text-amber-800 dark:text-amber-300">
          <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{note}</span>
        </p>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sonarr/Radarr-style download handling.

function DownloadHandling({ view, onSave }) {
  return (
    <Section title={t('Download handling')}>
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('How Bindarr searches, seeds and cleans up, like Sonarr and Radarr. Private trackers (as Prowlarr marks them) always seed with no limit and are never removed by Bindarr.')}
      </p>
      <div className="space-y-3">
        <NumberKnobRow
          label={t('Longest wait between searches for a missing book')}
          help={t('Books that keep coming up empty are searched less often: after 1, 3, 6, 12 and then this many hours. Never-searched books go first. 0 searches every sweep (old behaviour). Searches you start by hand ignore the wait.')}
          value={view.search_backoff_max_hours}
          fallback={24}
          min={0}
          max={720}
          unit={t('hours')}
          onSave={(v) => onSave({ search_backoff_max_hours: v })}
        />
        <ToggleKnobRow
          label={t('Prefer private trackers')}
          help={t('When a private tracker has an acceptable copy, take it over public ones, even with fewer seeders. Prowlarr\'s per-site grab limits still apply.')}
          value={view.prefer_private_indexers}
          onSave={(v) => onSave({ prefer_private_indexers: v })}
        />
        <ToggleKnobRow
          label={t('Set seeding limits per site')}
          help={t('Private trackers: seed with no limit. Public sites: the ratio and time below. Off leaves qBittorrent\'s own limits alone.')}
          value={view.seed_rules_enabled}
          onSave={(v) => onSave({ seed_rules_enabled: v })}
        />
        <DecimalKnobRow
          label={t('Public sites: stop seeding at ratio')}
          help={t('qBittorrent stops a public torrent at this ratio or the time below, whichever comes first. Default 0.01.')}
          value={view.public_seed_ratio}
          fallback={0.01}
          min={0}
          max={100}
          onSave={(v) => onSave({ public_seed_ratio: v })}
        />
        <NumberKnobRow
          label={t('Public sites: stop seeding after')}
          help={t('Minutes of seeding before a finished public torrent stops.')}
          value={view.public_seed_minutes}
          fallback={1}
          min={0}
          max={525600}
          unit={t('minutes')}
          onSave={(v) => onSave({ public_seed_minutes: v })}
        />
        <NumberKnobRow
          label={t('Give up on a download with no progress after')}
          help={t('Public: marked failed, blocklisted, removed with its files, and the book is searched again. Private: only flagged on the Activity page, never removed. Paused or queued time doesn\'t count. 0 turns this off.')}
          value={view.stalled_download_hours}
          fallback={6}
          min={0}
          max={720}
          unit={t('hours')}
          onSave={(v) => onSave({ stalled_download_hours: v })}
        />
        <ToggleKnobRow
          label={t('Remove finished public downloads')}
          help={t('After import, once a public torrent has reached its seeding goal, remove it and its files from the download client. Private-tracker torrents are never removed.')}
          value={view.remove_completed_public}
          onSave={(v) => onSave({ remove_completed_public: v })}
        />
      </div>
    </Section>
  );
}

function ToggleKnobRow({ label, help, value, onSave }) {
  return (
    <div className="pt-3 border-t border-zinc-200 dark:border-zinc-800">
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={!!value}
          onChange={(e) => onSave(e.target.checked)}
          className="h-4 w-4 accent-teal-600"
        />
        {label}
      </label>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">{help}</p>
    </div>
  );
}

function DecimalKnobRow({ label, help, value: initial, fallback, min, max, onSave }) {
  const [value, setValue] = useState(String(initial ?? fallback));
  useEffect(() => { setValue(String(initial ?? fallback)); }, [initial, fallback]);
  function commit() {
    const n = parseFloat(value);
    if (Number.isNaN(n) || n === initial) {
      setValue(String(initial ?? fallback));
      return;
    }
    onSave(Math.max(min, Math.min(max, n)));
  }
  return (
    <div className="pt-3 border-t border-zinc-200 dark:border-zinc-800">
      <label className="block text-sm text-zinc-700 dark:text-zinc-300">
        {label}
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('({min}–{max}, default {fallback})', { min, max, fallback })}
        </span>
      </label>
      <div className="mt-1 flex items-center gap-2 flex-wrap">
        <input
          type="number"
          step="0.01"
          min={min}
          max={max}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
          className="w-32 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">{help}</p>
    </div>
  );
}

function RecycleBinCard() {
  const { view, save } = useSettings();
  return (
    <Section title={t('Recycle bin')}>
      <TextField
        label={t('Recycle bin folder (as Bindarr sees it)')}
        value={view.recycle_bin_path || ''}
        placeholder="/recycle"
        onSave={(value) => save({ recycle_bin_path: value })}
      />
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('Books replaced by a better copy, and files of books or editions you delete with "delete files", are moved here (into a dated "Bindarr" folder, logged in {log}) instead of being deleted. Bindarr never empties it. Leave empty to delete as before.', { log: '_moves_log.csv' })}
      </p>
    </Section>
  );
}
