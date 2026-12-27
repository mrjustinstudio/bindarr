import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useBlocker, useLocation, useNavigate } from 'react-router';
import { _refreshApiKey, del, getJSON, postJSON, putJSON } from '../api.js';
import { formatBytes, timeAgo } from '../format.js';
import { usePageTitle } from '../usePageTitle.js';
import ProwlarrIndexers from '../components/ProwlarrIndexers.jsx';

// Shared context — each tab needs the same /settings view + save fn,
// and re-fetching on tab switch would be wasteful. The shell loads
// once and tabs read from context.
const SettingsContext = createContext(null);

function useSettings() {
  const ctx = useContext(SettingsContext);
  if (!ctx) throw new Error('useSettings must be inside <Settings>');
  return ctx;
}

const TABS = [
  { to: 'host', label: 'Host' },
  { to: 'connections', label: 'Connections' },
  { to: 'notifications', label: 'Notifications' },
  { to: 'quality', label: 'Quality' },
  { to: 'lists', label: 'Reading lists' },
  { to: 'schedules', label: 'Schedules' },
  { to: 'security', label: 'Security' },
  { to: 'maintenance', label: 'Maintenance' },
];

export default function Settings() {
  usePageTitle('Settings');
  const [serverView, setServerView] = useState(null);
  const [dirty, setDirty] = useState({});
  // Quality profiles save to /quality/<kind>, not /settings, so they
  // live in their own buffer. Flush walks both — one PUT per dirty
  // profile plus one PUT for the /settings batch.
  const [pendingProfiles, setPendingProfiles] = useState({});
  const [flushing, setFlushing] = useState(false);
  const [error, setError] = useState(null);
  const [showAdvanced, setShowAdvanced] = useState(() => loadShowAdvanced());

  useEffect(() => {
    getJSON('/settings').then(setServerView).catch((e) => setError(e.message));
  }, []);

  // The view consumers see is the staged-over-server merge so typed
  // values stick even after a re-render. Field components don't have
  // to know about staging — they read view[key] like before.
  const view = useMemo(
    () => (serverView ? { ...serverView, ...dirty } : null),
    [serverView, dirty],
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

  async function flush() {
    if (dirtyCount === 0) return;
    setFlushing(true);
    try {
      if (Object.keys(dirty).length > 0) {
        const next = await putJSON('/settings', dirty);
        setServerView(next);
      }
      for (const [kind, profile] of Object.entries(pendingProfiles)) {
        await putJSON(`/quality/${kind}`, profile);
      }
      setDirty({});
      setPendingProfiles({});
      setError(null);
    } catch (e) {
      setError(e.message);
    } finally {
      setFlushing(false);
    }
  }

  function discard() {
    setDirty({});
    setPendingProfiles({});
    setError(null);
  }

  const dirtyCount = Object.keys(dirty).length + Object.keys(pendingProfiles).length;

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
    return !nextLocation.pathname.startsWith('/settings');
  });
  useEffect(() => {
    if (blocker.state !== 'blocked') return;
    const ok = window.confirm(
      `You have ${dirtyCount} unsaved change${dirtyCount === 1 ? '' : 's'}. Leave anyway and discard?`,
    );
    if (ok) blocker.proceed();
    else blocker.reset();
  }, [blocker, dirtyCount]);

  if (!view) {
    if (error) return <p className="text-sm text-red-600 dark:text-red-400">{error}</p>;
    return <p className="text-zinc-500 dark:text-zinc-400">Loading…</p>;
  }

  return (
    <SettingsContext.Provider value={{ view, save, setError, showAdvanced, dirtyCount, stageProfile, pendingProfiles }}>
      <div className="space-y-6">
        <SaveBar
          dirtyCount={dirtyCount}
          flushing={flushing}
          showAdvanced={showAdvanced}
          onToggleAdvanced={() => setShowAdvanced((v) => !v)}
          onSave={flush}
          onDiscard={discard}
        />

        <TabMenu />
        <nav
          aria-label="Settings sections"
          // One line, never wrapping. The grey line is a shadow so the active
          // tab's underline sits on it without spilling out of the row.
          className="hidden lg:flex overflow-x-auto shadow-[inset_0_-1px_0_rgb(228,228,231)] dark:shadow-[inset_0_-1px_0_rgb(39,39,42)]"
        >
          {TABS.map((t) => (
            <NavLink
              key={t.to}
              to={t.to}
              className={({ isActive }) =>
                `shrink-0 whitespace-nowrap px-3 py-2 border-b-2 text-sm transition ${
                  isActive
                    ? 'border-teal-600 text-teal-700 dark:border-teal-400 dark:text-teal-300'
                    : 'border-transparent text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100'
                }`
              }
            >
              {t.label}
            </NavLink>
          ))}
        </nav>

        <Outlet />

        {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
      </div>
    </SettingsContext.Provider>
  );
}

// Next to the sidebar the eight tabs need about 1024 px of window to fit on
// one line, so narrower screens get a drop-down instead.
export function TabMenu() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const current = TABS.find((t) => pathname.split('/').includes(t.to))?.to || TABS[0].to;
  return (
    <select
      aria-label="Settings section"
      value={current}
      onChange={(e) => navigate(`/settings/${e.target.value}`)}
      className="lg:hidden w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
    >
      {TABS.map((t) => (
        <option key={t.to} value={t.to}>{t.label}</option>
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

function SaveBar({ dirtyCount, flushing, showAdvanced, onToggleAdvanced, onSave, onDiscard }) {
  // Top of /settings — operators see the Save / Advanced affordances
  // before they've scrolled past any tab content. Goes greyed when
  // there's nothing to save.
  const hasChanges = dirtyCount > 0;
  return (
    <div
      role="region"
      aria-label="Settings save bar"
      className="flex items-center gap-2 flex-wrap"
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
        {showAdvanced ? 'Hide Advanced' : 'Show Advanced'}
      </button>

      <span className="ml-auto inline-flex items-center gap-2">
        {hasChanges && !flushing && (
          <button
            type="button"
            onClick={onDiscard}
            className="px-3 py-1.5 text-sm rounded-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            Discard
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
              : 'bg-zinc-200 text-zinc-500 cursor-not-allowed dark:bg-zinc-800 dark:text-zinc-500'
          }`}
        >
          <SaveIcon />
          {flushing ? 'Saving…' : hasChanges ? `Save Changes (${dirtyCount})` : 'No Changes'}
        </button>
      </span>
    </div>
  );
}

function SlidersIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="4" y1="21" x2="4" y2="14" />
      <line x1="4" y1="10" x2="4" y2="3" />
      <line x1="12" y1="21" x2="12" y2="12" />
      <line x1="12" y1="8" x2="12" y2="3" />
      <line x1="20" y1="21" x2="20" y2="16" />
      <line x1="20" y1="12" x2="20" y2="3" />
      <line x1="1" y1="14" x2="7" y2="14" />
      <line x1="9" y1="8" x2="15" y2="8" />
      <line x1="17" y1="16" x2="23" y2="16" />
    </svg>
  );
}

function SaveIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z" />
      <polyline points="17 21 17 13 7 13 7 21" />
      <polyline points="7 3 7 8 15 8" />
    </svg>
  );
}

// ---------------------------------------------------------------------------
// Tabs

export function ConnectionsTab() {
  const { view, save } = useSettings();
  const clients = useDownloadClients();
  return (
    <div className="space-y-8">
      <Section title="Metadata providers">
        <SecretField
          label="Google Books API key"
          isSet={view.google_books_api_key_set}
          help="Without a key you'll hit anonymous rate limits quickly. Get one at console.cloud.google.com → APIs & Services → Books API."
          onSave={(value) => save({ google_books_api_key: value })}
        />
        <SecretField
          label="ComicVine API key"
          isSet={view.comicvine_api_key_set}
          help="Optional. When set, the Comics tab searches ComicVine first (proper issue/volume metadata) before falling back to Google Books / OpenLibrary. Get one at comicvine.gamespot.com/api."
          onSave={(value) => save({ comicvine_api_key: value })}
        />
        <SecretField
          label="Hardcover API key"
          isSet={view.hardcover_api_key_set}
          help="Optional. When set, Hardcover.app sits ahead of Google Books / OpenLibrary in the search chain — smaller catalog with active community curation. Free token from hardcover.app/account/api."
          onSave={(value) => save({ hardcover_api_key: value })}
        />
        <div>
          <TextField
            label="Book languages"
            value={view.library_languages || 'en'}
            placeholder="en"
            onSave={(value) => save({ library_languages: value })}
          />
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            Language codes separated by commas, such as <span className="font-mono">en</span> or{' '}
            <span className="font-mono">en, fr</span>; <span className="font-mono">all</span> for any.
            Following an author or series adds only books in these languages, so another
            country&rsquo;s edition (a Hebrew or Korean title) isn&rsquo;t added as a new book.
          </p>
        </div>
      </Section>

      <Section title="Prowlarr (indexer)">
        <TextField
          label="Prowlarr URL"
          value={view.prowlarr_url || ''}
          placeholder="http://localhost:9696"
          onSave={(value) => save({ prowlarr_url: value })}
        />
        <SecretField
          label="Prowlarr API key"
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
          label="Search timeout"
          help="How long to wait for a Prowlarr search. It waits for its slowest indexer, so raise this if searches fail after this long, or leave the slow indexer out above."
          value={view.prowlarr_timeout_seconds}
          fallback={60}
          min={10}
          max={300}
          unit="seconds"
          onSave={(v) => save({ prowlarr_timeout_seconds: v })}
        />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Bindarr remains usable without Prowlarr. Manual import will always be a fallback.
        </p>
      </Section>

      <Section title="Download client">
        <DownloadClientChoice view={view} onSave={save} clients={clients} />
      </Section>

      <Section title="qBittorrent (torrents)">
        <TextField
          label="qBittorrent URL"
          value={view.qbittorrent_url || ''}
          placeholder="http://localhost:8080"
          onSave={(value) => save({ qbittorrent_url: value })}
        />
        <TextField
          label="Username"
          value={view.qbittorrent_username || ''}
          placeholder="admin (leave empty if auth is disabled)"
          onSave={(value) => save({ qbittorrent_username: value })}
        />
        <SecretField
          label="Password"
          isSet={view.qbittorrent_password_set}
          onSave={(value) => save({ qbittorrent_password: value })}
        />
        <DownloadClientTestButton name="qbittorrent" label="qBittorrent" />
      </Section>

      <Section title="Deluge (torrents)">
        <TextField
          label="Deluge Web UI URL"
          value={view.deluge_url || ''}
          placeholder="http://localhost:8112"
          onSave={(value) => save({ deluge_url: value })}
        />
        <SecretField
          label="Web UI password"
          isSet={view.deluge_password_set}
          onSave={(value) => save({ deluge_password: value })}
        />
        <DownloadClientTestButton name="deluge" label="Deluge" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Turn on Deluge&rsquo;s Label plugin to keep Bindarr&rsquo;s downloads under a
          &ldquo;bindarr&rdquo; label. Seeding limits come from Deluge&rsquo;s own settings.
        </p>
      </Section>

      <Section title="Transmission (torrents)">
        <TextField
          label="Transmission URL"
          value={view.transmission_url || ''}
          placeholder="http://localhost:9091"
          onSave={(value) => save({ transmission_url: value })}
        />
        <TextField
          label="Username"
          value={view.transmission_username || ''}
          placeholder="leave empty if auth is disabled"
          onSave={(value) => save({ transmission_username: value })}
        />
        <SecretField
          label="Password"
          isSet={view.transmission_password_set}
          onSave={(value) => save({ transmission_password: value })}
        />
        <DownloadClientTestButton name="transmission" label="Transmission" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Seeding limits come from Transmission&rsquo;s own settings.
        </p>
      </Section>

      <Section title="SABnzbd (Usenet)">
        <TextField
          label="SABnzbd URL"
          value={view.sabnzbd_url || ''}
          placeholder="http://localhost:8080"
          onSave={(value) => save({ sabnzbd_url: value })}
        />
        <SecretField
          label="API key"
          isSet={view.sabnzbd_api_key_set}
          help="SABnzbd → Config → General → API Key."
          onSave={(value) => save({ sabnzbd_api_key: value })}
        />
        <DownloadClientTestButton name="sabnzbd" label="SABnzbd" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          When SABnzbd is the download client, Bindarr only grabs Usenet (NZB) results from
          Prowlarr. Add a &ldquo;bindarr&rdquo; category in SABnzbd to keep its downloads apart.
        </p>
      </Section>

      <MoreDownloadClients view={view} onSave={save} clients={clients} />

      <Section title="Kavita (comics and magazines reader)">
        <TextField
          label="Kavita URL"
          value={view.kavita_url || ''}
          placeholder="http://localhost:5000"
          onSave={(value) => save({ kavita_url: value })}
        />
        <SecretField
          label="Kavita API key"
          isSet={view.kavita_api_key_set}
          help="Kavita → User settings → API Key / Auth keys. When set, Bindarr asks Kavita to scan the folder of each comic or magazine it imports, like Sonarr and Radarr tell Plex."
          onSave={(value) => save({ kavita_api_key: value })}
        />
        <TextField
          label="Folder mapping (Bindarr path=Kavita path; separated by ;)"
          value={view.kavita_path_map || ''}
          placeholder="/library/Comics=/comics;/library/Magazines=/magazines"
          onSave={(value) => save({ kavita_path_map: value })}
        />
        <TestButton path="/blocklist/kavita-test" label="Kavita" />
      </Section>

      <Section title="Audiobookshelf (audiobooks and ebooks)">
        <TextField
          label="Audiobookshelf URL"
          value={view.audiobookshelf_url || ''}
          placeholder="http://localhost:13378"
          onSave={(value) => save({ audiobookshelf_url: value })}
        />
        <SecretField
          label="Audiobookshelf API key"
          isSet={view.audiobookshelf_api_key_set}
          help="Audiobookshelf → Settings → API Keys (or a user's API token). When set, Bindarr asks Audiobookshelf to scan the library that holds each file it imports."
          onSave={(value) => save({ audiobookshelf_api_key: value })}
        />
        <TextField
          label="Folder mapping, optional (Bindarr path=Audiobookshelf path; separated by ;)"
          value={view.audiobookshelf_path_map || ''}
          placeholder="/library=/audiobooks"
          onSave={(value) => save({ audiobookshelf_path_map: value })}
        />
        <TestButton path="/blocklist/audiobookshelf-test" label="Audiobookshelf" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Leave the mapping empty when Audiobookshelf sees the library at the same path as Bindarr.
          Only libraries whose folder holds the new file are scanned.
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
    <Section title="Notifications">
      <SecretField
        label="Discord webhook URL"
        isSet={view.discord_webhook_url_set}
        help="Paste a Discord channel webhook URL (channel settings → Integrations → Webhooks). Bindarr posts an embed for each enabled event."
        onSave={(value) => save({ discord_webhook_url: value })}
      />
      <SecretField
        label="Generic webhook URL"
        isSet={view.notify_webhook_url_set}
        help="Optional second channel: any URL that accepts a JSON POST. Useful for ntfy / IFTTT / Slack-incoming / custom relays. Payload is flat JSON {event, title, summary, color_hex, image_url, fields, context}."
        onSave={(value) => save({ notify_webhook_url: value })}
      />
      <TextField
        label="ntfy URL"
        value={view.ntfy_url || ''}
        placeholder="https://ntfy.sh/your-topic"
        onSave={(value) => save({ ntfy_url: value })}
      />
      <SecretField
        label="ntfy access token (optional)"
        isSet={view.ntfy_token_set}
        help="Bearer token for protected topics — leave blank for public ntfy.sh topics."
        onSave={(value) => save({ ntfy_token: value })}
      />
      <TextField
        label="Pushover user key"
        value={view.pushover_user_key || ''}
        placeholder="u..."
        onSave={(value) => save({ pushover_user_key: value })}
      />
      <SecretField
        label="Pushover application token"
        isSet={view.pushover_app_token_set}
        help="Create an application at pushover.net → Your Applications. Bindarr posts via api.pushover.net."
        onSave={(value) => save({ pushover_app_token: value })}
      />
      <SecretField
        label="Slack incoming webhook URL"
        isSet={view.slack_webhook_url_set}
        help="Slack-formatted blocks. Use api.slack.com/messaging/webhooks to create one if you'd rather have a Slack-native render than the generic webhook."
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
        Notify on import success
      </label>
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_import_failed}
          onChange={(e) => save({ notify_on_import_failed: e.target.checked })}
          className="accent-teal-600 dark:accent-teal-400"
        />
        Notify on import failure
      </label>
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_grab_failed}
          onChange={(e) => save({ notify_on_grab_failed: e.target.checked })}
          disabled={view.notify_grab_failed_digest_enabled}
          className="accent-teal-600 dark:accent-teal-400"
        />
        Notify on grab failure (the download client rejected the release)
        {view.notify_grab_failed_digest_enabled && (
          <span className="text-xs text-zinc-500 dark:text-zinc-400">
            — suppressed while digest mode is on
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
          Digest grab failures every 24h
          <span className="block text-xs text-zinc-500 dark:text-zinc-400">
            One rolled-up notification per day instead of per failure. Useful when many books fail upstream at once.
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
        Notify on discovery additions (new books from monitored authors/series)
      </label>
      <label className="flex items-start gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={view.notify_on_library_audit_alert}
          onChange={(e) => save({ notify_on_library_audit_alert: e.target.checked })}
          className="accent-teal-600 dark:accent-teal-400 mt-1"
        />
        <span>
          Notify on library-audit issues
          <span className="block text-xs text-zinc-500 dark:text-zinc-400">
            Fires when the daily rescan loop finds new missing files or new duplicate edition paths.
          </span>
        </span>
      </label>
      <div className="flex flex-col gap-2">
        {BUILTIN_CHANNELS.map(([name, label]) => (
          <TestButton key={name} path={`/notifications/${name}/test`} label={label} />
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
  ['smtp', 'Email'],
];

function useNotificationChannels() {
  const [channels, setChannels] = useState([]);
  useEffect(() => {
    let cancelled = false;
    getJSON('/notifications/channels')
      .then((data) => { if (!cancelled) setChannels(Array.isArray(data) ? data : []); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, []);
  return channels;
}

function MoreChannels({ view, onSave, channels }) {
  return channels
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
        <span>Email (SMTP)</span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400">
          {open ? '▾' : '▸'}
        </span>
      </button>
      {open && (
        <div className="px-3 pb-3 space-y-2 border-t border-zinc-200 dark:border-zinc-800 pt-2">
          <div className="grid grid-cols-2 gap-2">
            <TextField
              label="Host"
              value={view.smtp_host || ''}
              placeholder="smtp.example.com"
              onSave={(v) => save({ smtp_host: v })}
            />
            <TextField
              label="Port"
              value={view.smtp_port ? String(view.smtp_port) : ''}
              placeholder="587"
              onSave={(v) => save({ smtp_port: v ? parseInt(v, 10) : null })}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <TextField
              label="From address"
              value={view.smtp_from || ''}
              placeholder="bindarr@example.com"
              onSave={(v) => save({ smtp_from: v })}
            />
            <TextField
              label="To address"
              value={view.smtp_to || ''}
              placeholder="me@example.com"
              onSave={(v) => save({ smtp_to: v })}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <TextField
              label="Username (optional)"
              value={view.smtp_username || ''}
              placeholder=""
              onSave={(v) => save({ smtp_username: v })}
            />
            <SecretField
              label="Password (optional)"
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
            Use STARTTLS (port 587 default; port 465 uses implicit SSL automatically)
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
        Notification log retention
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          (10–10000 rows, default 200)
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
        <span className="text-xs text-zinc-500 dark:text-zinc-400">rows</span>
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

  async function load() {
    setLoading(true);
    try {
      setRows(await getJSON('/notifications/log?limit=20'));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { load(); }, []);

  return (
    <div className="pt-4 border-t border-zinc-200 dark:border-zinc-800 space-y-2">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          Recent dispatches
        </h3>
        <button
          onClick={load}
          disabled={loading}
          className="text-xs text-zinc-500 hover:text-zinc-900 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {loading ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>
      {!rows ? (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">Loading…</p>
      ) : rows.length === 0 ? (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          No notifications fired yet. Use the test buttons above or wait for an event to trigger.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-md border border-zinc-200 dark:border-zinc-800">
          <table className="min-w-full text-xs">
            <thead className="bg-zinc-50 uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
              <tr>
                <th className="px-2 py-1.5 text-left">When</th>
                <th className="px-2 py-1.5 text-left">Channel</th>
                <th className="px-2 py-1.5 text-left">Event</th>
                <th className="px-2 py-1.5 text-left">Title</th>
                <th className="px-2 py-1.5 text-left">Status</th>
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
                      <span className="text-teal-700 dark:text-teal-400">✓ Sent</span>
                    ) : (
                      <span title={r.error || ''} className="text-red-600 dark:text-red-400">
                        ✗ {r.error ? trimNotifError(r.error) : 'Failed'}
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
  if (!msg) return 'failed';
  return msg.length > 50 ? msg.slice(0, 47) + '…' : msg;
}

export function QualityTab() {
  const { stageProfile, pendingProfiles } = useSettings();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    getJSON('/quality').then(setData).catch((e) => setError(e.message));
  }, []);

  if (!data) {
    if (error) return <p className="text-sm text-red-600 dark:text-red-400">{error}</p>;
    return <p className="text-zinc-500 dark:text-zinc-400">Loading…</p>;
  }

  // Show staged profile if the operator has pending edits, else the
  // server's last-known profile. After flush, pendingProfiles clears
  // and we fall back to the next /quality fetch — but the visible
  // profile won't change because the staged value matched what we
  // just persisted.
  const view = (kind) => pendingProfiles[kind] ?? data[kind];

  return (
    <Section title="Quality profiles">
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        Auto-grab picks the highest-priority allowed format that fits the size bounds. Releases in disabled formats are rejected; releases without a detectable format are accepted but ranked last.
      </p>
      <ProfileEditor
        title="eBook"
        kind="ebook"
        profile={view('ebook')}
        catalog={data.all_formats.ebook}
        onSave={(p) => stageProfile('ebook', p)}
      />
      <ProfileEditor
        title="Audiobook"
        kind="audiobook"
        profile={view('audiobook')}
        catalog={data.all_formats.audiobook}
        onSave={(p) => stageProfile('audiobook', p)}
      />
      <ProfileEditor
        title="Comic"
        kind="comic"
        profile={view('comic')}
        catalog={data.all_formats.comic}
        onSave={(p) => stageProfile('comic', p)}
      />
      <ProfileEditor
        title="Magazine"
        kind="magazine"
        profile={view('magazine')}
        catalog={data.all_formats.magazine}
        onSave={(p) => stageProfile('magazine', p)}
      />
      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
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
      <Section title="Bind">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          The HTTP bind is set at boot from <code className="font-mono">BINDARR_HOST</code> and
          <code className="font-mono"> BINDARR_PORT</code> env vars. To change, update those and restart the
          container — the User Menu's Restart action does the second half for you.
        </p>
        <div className="grid grid-cols-2 gap-3">
          <ReadOnlyField label="Bind address" value={view.bind_host} />
          <ReadOnlyField label="Bind port" value={String(view.bind_port)} />
        </div>
      </Section>

      <Section title="Logging">
        <label className="block">
          <span className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">Log level</span>
          <select
            value={view.log_level || 'INFO'}
            onChange={(e) => save({ log_level: e.target.value })}
            className="w-48 px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          >
            <option value="DEBUG">Debug</option>
            <option value="INFO">Info</option>
            <option value="WARNING">Warning</option>
            <option value="ERROR">Error</option>
            <option value="CRITICAL">Critical</option>
          </select>
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            Applies on next start (uvicorn reads it at boot). Use the Restart action in the User Menu after saving.
          </p>
        </label>
      </Section>

      <Section title="Application URL">
        <TextField
          label="Application URL"
          value={view.application_url || ''}
          placeholder="https://bindarr.example.com"
          onSave={(value) => save({ application_url: value })}
        />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Used as the base for backlinks in notifications (Discord, Slack, Pushover, etc.). Leave empty to
          fall back to the request's host.
        </p>
      </Section>
    </div>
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
      label: 'Queue watcher',
      help: 'How often Bindarr checks the download client for completed downloads to import.',
    },
    {
      name: 'grab',
      key: 'grab_interval_seconds',
      bounds: view.interval_bounds.grab,
      label: 'Auto-grab sweep',
      help: 'How often the picker searches Prowlarr for releases of monitored, wanted books.',
    },
    {
      name: 'discovery',
      key: 'discovery_interval_seconds',
      bounds: view.interval_bounds.discovery,
      label: 'Discovery sweep',
      help: "How often monitored authors and series get refreshed from metadata providers.",
    },
    {
      name: 'rescan',
      key: 'rescan_interval_seconds',
      bounds: view.interval_bounds.rescan,
      label: 'Metadata rescan',
      help: 'How often books with missing fields get re-fetched from their original provider.',
    },
    {
      name: 'lists',
      key: 'lists_interval_seconds',
      bounds: view.interval_bounds.lists,
      label: 'Reading lists',
      help: 'How often followed reading lists (Settings > Reading lists) are checked for new books.',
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
    await postJSON(path, {});
    await loadLoops();
  }

  return (
    <Section title="Schedules">
      <div className="flex items-baseline justify-between gap-3 flex-wrap">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Loop intervals in seconds. Changes take effect after the next tick — if you shorten an
          interval mid-cycle, the current sleep finishes first.
        </p>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            onClick={toggleAll}
            disabled={!loops}
            title={allPaused ? 'Resume every background loop' : 'Pause every background loop (Run-now still works per loop)'}
            className={`text-xs px-2.5 py-1 rounded-sm border ${
              allPaused
                ? 'border-amber-600 text-amber-800 hover:bg-amber-50 dark:border-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40'
                : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800'
            }`}
          >
            {allPaused ? 'Resume all' : 'Pause all'}
          </button>
          <button
            onClick={loadLoops}
            disabled={loadingLoops}
            className="text-xs text-zinc-500 hover:text-zinc-900 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            {loadingLoops ? 'Refreshing…' : 'Refresh status'}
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
          label="Minimum seeders"
          help="Reject torrent releases with fewer seeders than this. 0 disables the filter (treats every torrent as eligible)."
          value={view.min_seeders}
          fallback={1}
          min={0}
          max={1000}
          unit="seeders"
          onSave={(v) => onSave({ min_seeders: v })}
        />
        <NumberKnobRow
          label="Books per sweep cap"
          help="Maximum books each grab-sweep tick attempts. Keeps Prowlarr happy on bursty libraries; raise carefully."
          value={view.max_per_sweep}
          fallback={5}
          min={1}
          max={100}
          unit="books"
          onSave={(v) => onSave({ max_per_sweep: v })}
        />
        <NumberKnobRow
          label="Library audit interval"
          help="How often the rescan-loop tail re-walks Edition file_paths to detect missing / duplicate rows. 0 disables the audit (notifications stop firing)."
          value={view.audit_interval_hours}
          fallback={24}
          min={0}
          max={720}
          unit="hours"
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
        Auto-retry failed grabs after
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          (0–720 hours, 0 disables)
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
        <span className="text-xs text-zinc-500 dark:text-zinc-400">hours</span>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
        On each grab sweep tick, FAILED grabs older than this threshold get
        retired and the (book, format) becomes eligible for re-pick. Books
        whose only blocker was the FAILED row flip back to "wanted".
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
          ({min}–{max} {unit}, default {fallback})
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
        Release-lookup cache TTL
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          (0–86400 seconds, 0 disables)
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
        <span className="text-xs text-zinc-500 dark:text-zinc-400">seconds</span>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
        BookDetail and per-format release lookups cache results for this long
        so rapid format-tab switches don't re-hit Prowlarr. In-memory only —
        process restart clears the cache.
      </p>
    </div>
  );
}

function IntervalRow({ label, help, value: initial, bounds, status, loopName, onSave, onRunNow }) {
  const [value, setValue] = useState(String(initial));
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState(null);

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
    setRunError(null);
    try {
      await postJSON(`/system/loops/${loopName}/run`, {});
      await onRunNow?.();
    } catch (e) {
      setRunError(e.message);
    } finally {
      setRunning(false);
    }
  }

  async function togglePause() {
    setRunError(null);
    try {
      const action = status?.paused ? 'resume' : 'pause';
      await postJSON(`/system/loops/${loopName}/${action}`, {});
      await onRunNow?.();
    } catch (e) {
      setRunError(e.message);
    }
  }

  const paused = status?.paused;

  return (
    <div>
      <label className="block text-sm text-zinc-700 dark:text-zinc-300">
        {label}
        {paused && (
          <span className="ml-2 text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200">
            Paused
          </span>
        )}
        <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">
          ({fmtDuration(bounds.min)}–{fmtDuration(bounds.max)}, default {fmtDuration(bounds.default)})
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
          title={paused ? 'Resume the loop to change its interval' : ''}
          className="w-32 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 disabled:opacity-50 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <span className="text-xs text-zinc-500 dark:text-zinc-400">seconds ({fmtDuration(initial)})</span>
        <button
          onClick={runNow}
          disabled={running}
          title={paused ? 'Run-now bypasses pause — does one cycle right now' : 'Trigger one iteration of this loop right now'}
          className="text-xs px-2 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
        >
          {running ? 'Running…' : 'Run now'}
        </button>
        <button
          onClick={togglePause}
          title={paused ? 'Resume the auto-loop' : 'Pause the auto-loop (Run-now still works)'}
          className={`text-xs px-2 py-1 rounded-sm border ${
            paused
              ? 'border-amber-600 text-amber-800 hover:bg-amber-50 dark:border-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40'
              : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
          }`}
        >
          {paused ? 'Resume' : 'Pause'}
        </button>
        {runError && <span className="text-xs text-red-600 dark:text-red-400">✗ {runError}</span>}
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
        Show last {history.length} run{history.length === 1 ? '' : 's'}
      </button>
    );
  }
  return (
    <div className="mt-1.5 space-y-0.5">
      <button
        onClick={() => setExpanded(false)}
        className="text-[11px] text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
      >
        Hide history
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
          Last ran <span className="text-zinc-700 dark:text-zinc-300">{relativeTime(last)}</span>
          {summary && (
            <> — <span className={summaryCls}>{summary.text}</span></>
          )}
          {next && (
            <>
              {' · '}
              next {relativeTime(next, { future: true })}
            </>
          )}
        </>
      ) : (
        <span className="italic">No runs recorded yet — first iteration runs on the loop's interval after startup.</span>
      )}
    </p>
  );
}

function summarizeResult(loopName, r) {
  if (!r) return null;
  // Error / skipped take priority over the loop-specific summary —
  // both watcher and grab_sweep return e.g. {checked: 0, error: "..."}
  // and the operator-facing signal is the error, not the (zero) count.
  if (r.error) return { tone: 'error', text: `error: ${r.error}` };
  if (r.skipped) return { tone: 'skipped', text: r.skipped };
  if (loopName === 'watcher') {
    return { tone: 'ok', text: `checked ${r.checked ?? 0}, imported ${r.imported ?? 0}` };
  }
  if (loopName === 'grab') {
    return { tone: 'ok', text: `checked ${r.checked ?? 0}, grabbed ${r.grabbed ?? 0}` };
  }
  if (loopName === 'discovery') {
    return {
      tone: 'ok',
      text: `swept ${r.authors_swept ?? 0} authors / ${r.series_swept ?? 0} series, added ${r.added ?? 0}, linked ${r.linked ?? 0}`,
    };
  }
  if (loopName === 'lists') {
    const errs = r.errors ? `, ${r.errors} with errors` : '';
    return { tone: r.errors ? 'error' : 'ok', text: `checked ${r.lists ?? 0} lists, added ${r.added ?? 0} books${errs}` };
  }
  if (loopName === 'rescan') {
    return { tone: 'ok', text: `scanned ${r.scanned ?? 0} of ${r.eligible ?? 0}, updated ${r.updated ?? 0}` };
  }
  return { tone: 'ok', text: JSON.stringify(r) };
}

function relativeTime(date, { future = false } = {}) {
  const ms = future ? date.getTime() - Date.now() : Date.now() - date.getTime();
  if (ms < 0) {
    return future ? 'now' : 'just now';
  }
  const s = Math.floor(ms / 1000);
  if (s < 60) return future ? `in ${s}s` : 'just now';
  const m = Math.floor(s / 60);
  if (m < 60) return future ? `in ${m}m` : `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return future ? `in ${h}h` : `${h}h ago`;
  const d = Math.floor(h / 24);
  return future ? `in ${d}d` : `${d}d ago`;
}

function fmtDuration(seconds) {
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h`;
  return `${Math.round(seconds / 86400)}d`;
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
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [draftUser, setDraftUser] = useState('');
  const [draftPass, setDraftPass] = useState('');

  async function refresh() {
    try {
      setAuth(await getJSON('/auth/status'));
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function saveCredentials() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await postJSON('/auth/credentials', {
        username: draftUser,
        password: draftPass,
      });
      setDraftUser('');
      setDraftPass('');
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function setMethod(method) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await putJSON('/auth/method', { method });
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await postJSON('/auth/logout');
      // After logout the next API call would 401 — easiest UX is to
      // just reload so the AuthGate re-evaluates and renders Login.
      window.location.reload();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  }

  if (!auth) {
    return (
      <Section title="Authentication">
        <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</p>
      </Section>
    );
  }

  const isForms = auth.method === 'forms';
  const canEnableForms = auth.configured;

  return (
    <Section title="Authentication">
      <p className="text-sm text-zinc-600 dark:text-zinc-400">
        Browser-side login for the Bindarr UI. External integrations keep using the API key —{' '}
        <strong>X-Api-Key</strong> bypasses the login gate so Plex requesters / scripts don&apos;t
        need to handle a session cookie.
      </p>

      <div>
        <span className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">Mode</span>
        <div className="inline-flex rounded-sm border border-zinc-300 dark:border-zinc-700 overflow-hidden">
          <ModeButton active={!isForms} onClick={() => setMethod('none')} disabled={busy}>
            None
          </ModeButton>
          <ModeButton
            active={isForms}
            onClick={() => setMethod('forms')}
            disabled={busy || !canEnableForms}
            title={!canEnableForms ? 'Set a username + password first' : undefined}
          >
            Forms (login)
          </ModeButton>
        </div>
        {!canEnableForms && (
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            Set a username + password below before enabling Forms.
          </p>
        )}
      </div>

      <div className="space-y-2">
        <span className="block text-sm text-zinc-700 dark:text-zinc-300">
          Credentials
          {auth.configured && (
            <span className="ml-2 text-xs text-teal-600 dark:text-teal-400">
              ● username: {auth.username}
            </span>
          )}
        </span>
        <div className="flex gap-2 flex-wrap">
          <input
            type="text"
            value={draftUser}
            onChange={(e) => setDraftUser(e.target.value)}
            placeholder="Username"
            autoComplete="username"
            className="flex-1 min-w-[min(180px,100%)] px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
          <input
            type="password"
            value={draftPass}
            onChange={(e) => setDraftPass(e.target.value)}
            placeholder={auth.configured ? 'New password (8+ chars)' : 'Password (8+ chars)'}
            autoComplete="new-password"
            className="flex-1 min-w-[min(180px,100%)] px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
          <button
            type="button"
            onClick={saveCredentials}
            disabled={busy || !draftUser || draftPass.length < 8}
            className="px-3 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {auth.configured ? 'Update' : 'Save'}
          </button>
        </div>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Forgot the password? Run <code className="font-mono">bindarr reset-auth</code> from the host
          to clear forms auth and recover access.
        </p>
      </div>

      {isForms && auth.session_user && (
        <div className="flex items-center gap-2">
          <span className="text-xs text-zinc-500 dark:text-zinc-400">
            Signed in as <strong className="text-zinc-700 dark:text-zinc-300">{auth.session_user}</strong>
          </span>
          <button
            type="button"
            onClick={logout}
            disabled={busy}
            className="ml-auto px-3 py-1.5 text-sm rounded-sm text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
          >
            Log out
          </button>
        </div>
      )}

      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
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
          ? 'bg-teal-600 text-white dark:bg-teal-500'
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
  const [error, setError] = useState(null);
  const [revealed, setRevealed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    getJSON('/security/api-key')
      .then(setState)
      .catch((e) => setError(e.message));
  }, []);

  async function regenerate() {
    if (busy) return;
    setBusy(true);
    setError(null);
    setCopied(false);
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
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function revoke() {
    if (busy) return;
    if (!window.confirm('Revoke the API key? External integrations will stop working until a new key is generated.'))
      return;
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      const next = await del('/security/api-key');
      setState(next);
      const meta = document.querySelector('meta[name="bindarr-api-key"]');
      if (meta) meta.setAttribute('content', '');
      _refreshApiKey();
      setRevealed(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!state?.api_key) return;
    try {
      await navigator.clipboard.writeText(state.api_key);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {}
  }

  if (state === null && !error) return <p className="text-zinc-500 dark:text-zinc-400">Loading…</p>;

  return (
    <Section title="API key">
      <p className="text-sm text-zinc-600 dark:text-zinc-400 mb-4">
        External integrations (download requesters, custom scripts, the qBittorrent webhook target, etc.) authenticate
        with this key. Send it as the <code className="rounded-sm bg-zinc-200/60 dark:bg-zinc-800 px-1.5 py-0.5">X-Api-Key</code> request header (or
        the <code className="rounded-sm bg-zinc-200/60 dark:bg-zinc-800 px-1.5 py-0.5">api_key</code> query parameter when headers aren&apos;t available).
        The bundled web UI keeps working without you doing anything — it reads the key from a meta tag the server injects.
      </p>

      {state?.configured ? (
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <input
              readOnly
              type={revealed ? 'text' : 'password'}
              value={state.api_key}
              className="flex-1 rounded-sm bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 px-3 py-2 font-mono text-sm"
              aria-label="API key"
            />
            <button
              type="button"
              onClick={() => setRevealed((v) => !v)}
              className="px-3 py-2 text-sm rounded-sm bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-700"
            >
              {revealed ? 'Hide' : 'Show'}
            </button>
            <button
              type="button"
              onClick={copy}
              className="px-3 py-2 text-sm rounded-sm bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-700"
            >
              {copied ? 'Copied!' : 'Copy'}
            </button>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={regenerate}
              className="px-3 py-2 text-sm rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50"
            >
              Regenerate
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={revoke}
              className="px-3 py-2 text-sm rounded-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50"
            >
              Revoke (disable auth)
            </button>
          </div>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            Regenerating breaks every external integration until each one is updated with the new value. Revoking
            returns Bindarr to disabled-auth mode — every <code>/api/*</code> request is open.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            Auth is currently <strong>disabled</strong> — anyone who can reach this server can call the API.
            Generate a key to require <code className="rounded-sm bg-zinc-200/60 dark:bg-zinc-800 px-1.5 py-0.5">X-Api-Key</code> on every external request.
          </p>
          <button
            type="button"
            disabled={busy}
            onClick={regenerate}
            className="px-3 py-2 text-sm rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50"
          >
            Generate API key
          </button>
        </div>
      )}

      {error && <p className="mt-3 text-sm text-red-600 dark:text-red-400">{error}</p>}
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
  const [importResult, setImportResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function scan() {
    setBusy(true);
    setError(null);
    setImportResult(null);
    try {
      setScanResult(
        await postJSON(`/system/calibre/scan?path=${encodeURIComponent(path)}`, {}),
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function runImport() {
    setBusy(true);
    setError(null);
    try {
      setImportResult(
        await postJSON(`/system/calibre/import?path=${encodeURIComponent(path)}`, {}),
      );
      setScanResult(null);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="Calibre import" advanced>
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Point Bindarr at a Calibre library directory (one with{' '}
          <span className="font-mono">metadata.db</span> in it). Scan first to
          confirm the count + sample, then Import to register every resolvable
          book as an Author / Book / Edition. Files are not moved — Bindarr's
          editions point at the Calibre library paths directly.
        </p>
        <div className="flex gap-2 flex-wrap">
          <input
            type="text"
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="/path/to/calibre/library"
            className="flex-1 min-w-[min(260px,100%)] px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
          />
          <button
            onClick={scan}
            disabled={busy || !path.trim()}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {busy ? 'Scanning…' : 'Scan'}
          </button>
          <button
            onClick={runImport}
            disabled={busy || !scanResult}
            title={scanResult ? 'Import every book from the scanned library' : 'Scan first'}
            className="text-xs px-3 py-1.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {busy ? 'Importing…' : 'Import'}
          </button>
        </div>
        {scanResult && (
          <div className="text-sm text-zinc-700 dark:text-zinc-300">
            ✓ Found {scanResult.total} book{scanResult.total === 1 ? '' : 's'}.
            {scanResult.sample.length > 0 && (
              <ul className="mt-1 ml-4 text-xs text-zinc-500 dark:text-zinc-400 list-disc">
                {scanResult.sample.map((b) => (
                  <li key={b.calibre_id}>
                    {b.title} — {b.authors.join(', ') || 'Unknown'} ({b.formats.join(', ')})
                  </li>
                ))}
                {scanResult.total > scanResult.sample.length && (
                  <li>…and {scanResult.total - scanResult.sample.length} more</li>
                )}
              </ul>
            )}
          </div>
        )}
        {importResult && (
          <p className="text-sm text-teal-700 dark:text-teal-400">
            ✓ Imported {importResult.imported} book
            {importResult.imported === 1 ? '' : 's'}
            {importResult.skipped > 0 && ` · skipped ${importResult.skipped}`}.
          </p>
        )}
        {error && <p className="text-sm text-red-600 dark:text-red-400">✗ {error}</p>}
      </div>
    </Section>
  );
}

const PATH_FORMATS = ['ebook', 'audiobook', 'comic', 'magazine'];
const PATH_FORMAT_LABELS = {
  ebook: 'eBook',
  audiobook: 'Audiobook',
  comic: 'Comic',
  magazine: 'Magazine',
};

function PathTemplatesCard() {
  // Per-format templates with named placeholders. Empty value = use
  // default (server reads runtime_config and falls back to
  // DEFAULT_TEMPLATES). The UI shows the default as a placeholder
  // and offers "Reset" to clear the override.
  const { view, save } = useSettings();

  return (
    <Section title="Library path templates">
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Each per-format template is rendered against named placeholders:{' '}
          <span className="font-mono">{'{author}'}</span>,{' '}
          <span className="font-mono">{'{title}'}</span>,{' '}
          <span className="font-mono">{'{series}'}</span>,{' '}
          <span className="font-mono">{'{series_position}'}</span>,{' '}
          <span className="font-mono">{'{series_prefix}'}</span>,{' '}
          <span className="font-mono">{'{book_folder}'}</span>,{' '}
          <span className="font-mono">{'{ext}'}</span>,{' '}
          <span className="font-mono">{'{format}'}</span>. Path separators
          are <span className="font-mono">/</span>; segment characters are
          sanitized so a placeholder value can't smuggle a separator.
          Leave blank to use the default.
        </p>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Bad templates (unknown placeholder, malformed format spec) silently
          fall back to the default at render time — operator can iterate
          without breaking the import pipeline.
        </p>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          <span className="font-mono">{'{book_folder}'}</span> is the book&rsquo;s own folder:{' '}
          <span className="font-mono">Series/Book 2 - Title</span>, or just{' '}
          <span className="font-mono">Title</span> outside a series. One book is one folder, which
          is what Audiobookshelf expects. Whatever the template, a book already in the library
          keeps its folder: an upgrade or another format goes next to the copy that is there.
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
            Emit folder metadata at import
            <span className="block text-xs text-zinc-500 dark:text-zinc-400">
              Writes <span className="font-mono">cover.jpg</span>,{' '}
              <span className="font-mono">book.nfo</span> and{' '}
              <span className="font-mono">metadata.opf</span> next to each imported edition,
              so Audiobookshelf / Calibre / Plex / Kobo scanners pick up clean titles and
              authors instead of what&rsquo;s inside the file. Off by default; existing
              files in the destination are never overwritten.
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
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      setResult(await postJSON('/system/library/rename-to-template', {}));
      setConfirming(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800 mt-2 space-y-2">
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        Apply the current templates to existing files: every Edition's file
        moves to the canonical position. Refuses to overwrite if a different
        file exists at the target. Idempotent — already-canonical files stay put.
      </p>
      {!confirming ? (
        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => { setResult(null); setConfirming(true); }}
            disabled={blocked}
            title={
              blocked
                ? 'Save Changes first — the rename uses the SERVER\'s current templates, not your staged edits.'
                : undefined
            }
            className="text-xs px-3 py-1.5 rounded-sm border border-amber-600 text-amber-800 hover:bg-amber-50 disabled:opacity-50 disabled:cursor-not-allowed dark:border-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40"
          >
            Rename library to current templates…
          </button>
          {blocked && (
            <span className="text-xs text-amber-700 dark:text-amber-400">Save changes first</span>
          )}
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-zinc-700 dark:text-zinc-300">
            Move every misnamed file to its canonical path?
          </span>
          <button
            onClick={run}
            disabled={busy}
            className="text-xs px-2.5 py-1 rounded-sm bg-amber-600 text-white hover:bg-amber-700 disabled:opacity-50"
          >
            {busy ? 'Renaming…' : 'Confirm rename'}
          </button>
          <button
            onClick={() => setConfirming(false)}
            disabled={busy}
            className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            Cancel
          </button>
        </div>
      )}
      {result && (
        <p className="text-sm text-teal-700 dark:text-teal-400">
          ✓ Moved {result.moved} of {result.total} editions.
          {result.already_canonical > 0 && ` ${result.already_canonical} already canonical.`}
          {result.target_exists > 0 && ` ${result.target_exists} skipped (target file already existed).`}
          {result.source_missing > 0 && ` ${result.source_missing} skipped (source missing on disk).`}
        </p>
      )}
      {error && <p className="text-sm text-red-600 dark:text-red-400">✗ {error}</p>}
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
        className="w-full min-w-0 px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm font-mono text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-600 dark:focus:border-teal-400"
      />
      <button
        onClick={() => commit('')}
        disabled={busy || !value}
        title="Clear override and use the default template"
        className="text-xs text-zinc-500 hover:text-teal-700 disabled:opacity-40 dark:text-zinc-400 dark:hover:text-teal-300"
      >
        Reset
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
  const [error, setError] = useState(null);
  const [expanded, setExpanded] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [cleanupBusy, setCleanupBusy] = useState(false);
  const [cleanupResult, setCleanupResult] = useState(null);

  async function run() {
    setRunning(true);
    setError(null);
    setCleanupResult(null);
    setConfirming(false);
    try {
      setAudit(await getJSON('/system/library/audit'));
    } catch (e) {
      setError(e.message);
    } finally {
      setRunning(false);
    }
  }

  async function cleanup() {
    setCleanupBusy(true);
    setError(null);
    try {
      const result = await postJSON('/system/library/audit/cleanup', {});
      setCleanupResult(result);
      setConfirming(false);
      // Rerun the audit so the table updates without a manual refresh.
      setAudit(await getJSON('/system/library/audit'));
    } catch (e) {
      setError(e.message);
    } finally {
      setCleanupBusy(false);
    }
  }

  return (
    <Section title="Library audit">
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Walks each Edition row and checks that the recorded file is still on disk.
          Flags rows whose file has gone away — usually because the operator moved or
          deleted content outside Bindarr. Read-only: the audit never deletes or rewrites
          rows itself.
        </p>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            onClick={run}
            disabled={running}
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {running ? 'Auditing…' : 'Run audit'}
          </button>
          {audit && (
            audit.missing_count > 0 || audit.duplicate_count > 0 ? (
              <span className="text-sm text-red-700 dark:text-red-400">
                ✗ {auditSummary(audit)}
              </span>
            ) : (
              <span className="text-sm text-teal-700 dark:text-teal-400">
                ✓ All {audit.total_editions} edition
                {audit.total_editions === 1 ? '' : 's'} present and unique
              </span>
            )
          )}
          {error && <span className="text-sm text-red-600 dark:text-red-400">✗ {error}</span>}
        </div>

        {audit && audit.missing_count > 0 && (
          <div className="pt-2 space-y-2">
            <div className="flex items-center gap-3 flex-wrap">
              <button
                onClick={() => setExpanded((v) => !v)}
                className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
              >
                {expanded ? 'Hide details' : 'Show details'} ({audit.missing.length})
              </button>
              {!confirming ? (
                <button
                  onClick={() => setConfirming(true)}
                  className="text-xs text-red-600 hover:text-red-700 dark:text-red-400 dark:hover:text-red-300"
                  title="Delete the Edition rows whose file is missing — files on disk are never touched"
                >
                  Cleanup missing rows
                </button>
              ) : (
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-xs text-zinc-700 dark:text-zinc-300">
                    Remove {audit.missing_count} edition row
                    {audit.missing_count === 1 ? '' : 's'}? Files on disk aren't touched.
                  </span>
                  <button
                    onClick={cleanup}
                    disabled={cleanupBusy}
                    className="text-xs px-2.5 py-1 rounded-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50"
                  >
                    {cleanupBusy ? 'Removing…' : 'Confirm cleanup'}
                  </button>
                  <button
                    onClick={() => setConfirming(false)}
                    disabled={cleanupBusy}
                    className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
                  >
                    Cancel
                  </button>
                </div>
              )}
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
                      className="text-teal-700 hover:underline dark:text-teal-400 truncate min-w-0"
                    >
                      {row.book_title || `Book ${row.book_id}`}
                    </Link>
                    <span className="text-zinc-400 dark:text-zinc-500">
                      {row.book_author && `${row.book_author} · `}{row.format}
                    </span>
                    <span
                      className="font-mono text-zinc-500 dark:text-zinc-500 truncate min-w-0 flex-1"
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
              {audit.duplicate_count} file path
              {audit.duplicate_count === 1 ? ' is' : 's are'} shared across multiple
              editions — usually a botched manual import. Pick which row really owns
              each path and remove the rest from the affected book pages.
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
                          className="text-teal-700 hover:underline dark:text-teal-400 truncate min-w-0"
                        >
                          {row.book_title || `Book ${row.book_id}`}
                        </Link>
                        <span className="text-zinc-400 dark:text-zinc-500">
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

        {cleanupResult && (
          <p className="text-sm text-teal-700 dark:text-teal-400">
            ✓ Removed {cleanupResult.removed} edition row
            {cleanupResult.removed === 1 ? '' : 's'} · recomputed{' '}
            {cleanupResult.books_recomputed} book
            {cleanupResult.books_recomputed === 1 ? '' : 's'}
          </p>
        )}
      </div>
    </Section>
  );
}

function auditSummary(audit) {
  const parts = [];
  if (audit.missing_count > 0) {
    parts.push(
      `${audit.missing_count} edition${audit.missing_count === 1 ? '' : 's'} missing`,
    );
  }
  if (audit.duplicate_count > 0) {
    parts.push(
      `${audit.duplicate_count} duplicate path${audit.duplicate_count === 1 ? '' : 's'}`,
    );
  }
  return `${parts.join(' · ')} of ${audit.total_editions} edition${audit.total_editions === 1 ? '' : 's'}`;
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
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [force, setForce] = useState(false);

  async function run() {
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      const params = new URLSearchParams();
      if (force) {
        params.set('force', 'true');
        params.set('only_missing', 'false');
      }
      const data = await postJSON(`/system/metadata/rescan?${params.toString()}`, {});
      setResult(data);
    } catch (e) {
      setError(e.message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <Section title="Metadata rescan">
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Re-fetches missing cover, description, publish date, ISBN, publisher, language, and
          page count for books in your library from their original provider. Bindarr also runs
          this automatically every 24 hours; this button is for "fix it right now" or "force
          overwrite from the provider." Capped at 500 books per call; half-second pacing per
          request.
        </p>
        <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
          <input
            type="checkbox"
            checked={force}
            onChange={(e) => setForce(e.target.checked)}
            className="accent-teal-600 dark:accent-teal-400"
          />
          Force overwrite existing values (otherwise only fills nulls)
        </label>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            onClick={run}
            disabled={running || blocked}
            title={
              blocked
                ? 'Save Changes first — the rescan uses the SERVER\'s provider config, not your staged edits.'
                : undefined
            }
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {running ? 'Running…' : 'Rescan metadata'}
          </button>
          {blocked && (
            <span className="text-xs text-amber-700 dark:text-amber-400">Save changes first</span>
          )}
          {!blocked && result && (
            <span className="text-sm text-teal-700 dark:text-teal-400">
              ✓ Scanned {result.scanned} of {result.eligible} eligible · updated {result.updated}
            </span>
          )}
          {!blocked && error && <span className="text-sm text-red-600 dark:text-red-400">✗ {error}</span>}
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
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);

  async function loadInfo() {
    try {
      setInfo(await getJSON('/system/db/info'));
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    loadInfo();
  }, []);

  async function compact() {
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      const data = await postJSON('/system/db/vacuum', {});
      setResult(data);
      setInfo({ ...info, size_bytes: data.size_after_bytes });
    } catch (e) {
      setError(e.message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <Section title="Database">
      <div className="space-y-2">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          Compacts the SQLite file (VACUUM) to reclaim space from deleted rows, then runs
          PRAGMA optimize so the query planner has fresh statistics. Safe to run anytime;
          briefly locks the DB while it runs. Bindarr's DB is small even for big libraries —
          you'll typically reclaim a few MB at most.
        </p>
        {info && (
          <div className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-xs">
            <span className="text-zinc-500 dark:text-zinc-400">Size on disk</span>
            <span className="font-mono text-zinc-700 dark:text-zinc-300 tabular-nums">
              {formatBytes(info.size_bytes)}
            </span>
            <span className="text-zinc-500 dark:text-zinc-400">Path</span>
            <span className="font-mono text-zinc-500 dark:text-zinc-500 break-all">
              {info.path}
            </span>
          </div>
        )}
        <div className="flex items-center gap-3 flex-wrap pt-1">
          <button
            onClick={compact}
            disabled={running}
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {running ? 'Compacting…' : 'Compact database'}
          </button>
          <a
            href="/api/system/db/backup"
            className="px-4 py-2 rounded-md text-sm font-medium border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
            title="Download a snapshot of the SQLite file. WAL is checkpointed first so the dump is consistent."
          >
            Download backup
          </a>
          <RestoreBackup />
          {result && (
            <span className="text-sm text-teal-700 dark:text-teal-400">
              ✓ Reclaimed {formatBytes(result.reclaimed_bytes)} in {result.duration_seconds}s
              {result.reclaimed_bytes === 0 && ' (already compact)'}
            </span>
          )}
          {error && <span className="text-sm text-red-600 dark:text-red-400">✗ {error}</span>}
        </div>
        <BackupsPanel />
      </div>
    </Section>
  );
}

function BackupsPanel() {
  // Auto-rotated snapshots in <data_dir>/backups/. Surfaces the
  // toggle + retention count + a Run-now button + a table of what's
  // on disk with per-row Download / Restore / Delete. Lives inside
  // the Database card since it shares the same operator concerns.
  const { view, save } = useSettings();
  const [info, setInfo] = useState(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState(null);
  const [keepDraft, setKeepDraft] = useState(String(view.auto_backup_keep_count));
  const [confirmRestore, setConfirmRestore] = useState(null); // filename | null

  useEffect(() => { setKeepDraft(String(view.auto_backup_keep_count)); }, [view.auto_backup_keep_count]);

  async function load() {
    setLoading(true);
    try {
      setInfo(await getJSON('/system/db/backups'));
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { load(); }, []);

  async function runNow() {
    setRunning(true);
    setError(null);
    try {
      await postJSON('/system/db/backups/run', {});
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setRunning(false);
    }
  }

  async function deleteOne(filename) {
    setError(null);
    try {
      await fetch(`/api/system/db/backups/${encodeURIComponent(filename)}`, { method: 'DELETE' });
      await load();
    } catch (e) {
      setError(e.message);
    }
  }

  async function restoreOne(filename) {
    setError(null);
    try {
      await postJSON(`/system/db/backups/${encodeURIComponent(filename)}/restore`, {});
      setConfirmRestore({ filename, staged: true });
    } catch (e) {
      setError(e.message);
    }
  }

  function commitKeepCount() {
    const n = parseInt(keepDraft, 10);
    if (Number.isNaN(n) || n === view.auto_backup_keep_count) {
      setKeepDraft(String(view.auto_backup_keep_count));
      return;
    }
    save({ auto_backup_keep_count: Math.max(1, Math.min(365, n)) });
  }

  return (
    <div className="pt-4 mt-2 border-t border-zinc-200 dark:border-zinc-800 space-y-3">
      <div className="flex items-baseline justify-between gap-3 flex-wrap">
        <h3 className="text-sm font-semibold text-zinc-700 dark:text-zinc-300">Backups</h3>
        <span className="text-xs text-zinc-500 dark:text-zinc-400">
          Daily snapshots in <span className="font-mono">&lt;data_dir&gt;/backups/</span> · pruned to keep count
        </span>
      </div>
      <div className="flex items-center gap-3 flex-wrap text-sm">
        <label className="flex items-center gap-2 text-zinc-700 dark:text-zinc-300">
          <input
            type="checkbox"
            checked={view.auto_backup_enabled}
            onChange={(e) => save({ auto_backup_enabled: e.target.checked })}
            className="accent-teal-600 dark:accent-teal-400"
          />
          Auto-backup
        </label>
        <label className="flex items-center gap-2 text-zinc-700 dark:text-zinc-300">
          Keep last
          <input
            type="number"
            min={1}
            max={365}
            value={keepDraft}
            onChange={(e) => setKeepDraft(e.target.value)}
            onBlur={commitKeepCount}
            onKeyDown={(e) => { if (e.key === 'Enter') commitKeepCount(); }}
            className="w-20 px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
          />
          <span className="text-xs text-zinc-500 dark:text-zinc-400">snapshots</span>
        </label>
        <button
          onClick={runNow}
          disabled={running}
          title="Take a snapshot now (bypasses the 24h cooldown)"
          className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
        >
          {running ? 'Running…' : 'Backup now'}
        </button>
        {info?.last_auto_run_at && (
          <span className="text-xs text-zinc-500 dark:text-zinc-400">
            Last auto-run: {new Date(info.last_auto_run_at).toLocaleString()}
          </span>
        )}
      </div>
      {confirmRestore?.staged && (
        <p className="text-sm text-amber-700 dark:text-amber-400">
          ✓ Restore staged from {confirmRestore.filename}. Restart Bindarr to apply.
        </p>
      )}
      {loading ? (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">Loading…</p>
      ) : !info?.backups?.length ? (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          No snapshots yet. Either auto-backup hasn't fired (default 24h cadence) or none have been retained.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-md border border-zinc-200 dark:border-zinc-800">
          <table className="min-w-full text-xs">
            <thead className="bg-zinc-50 text-[10px] uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
              <tr>
                <th className="px-3 py-2 text-left">Snapshot</th>
                <th className="px-3 py-2 text-right">Size</th>
                <th className="px-3 py-2 text-right">Created</th>
                <th className="px-3 py-2"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
              {info.backups.map((b) => (
                <tr key={b.filename}>
                  <td className="px-3 py-2 font-mono text-zinc-700 dark:text-zinc-300 truncate" title={b.filename}>
                    {b.filename}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-zinc-700 dark:text-zinc-300 whitespace-nowrap">
                    {formatBytes(b.size_bytes)}
                  </td>
                  <td className="px-3 py-2 text-right text-zinc-500 dark:text-zinc-400 whitespace-nowrap">
                    {new Date(b.created_at).toLocaleString()}
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    <a
                      href={`/api/system/db/backups/${encodeURIComponent(b.filename)}/download`}
                      className="text-teal-700 hover:underline dark:text-teal-400 mr-3"
                    >
                      Download
                    </a>
                    <button
                      onClick={() => restoreOne(b.filename)}
                      className="text-amber-700 hover:underline dark:text-amber-300 mr-3"
                      title="Stage this snapshot for next-startup restore"
                    >
                      Restore
                    </button>
                    <button
                      onClick={() => deleteOne(b.filename)}
                      className="text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {error && <p className="text-sm text-red-600 dark:text-red-400">✗ {error}</p>}
    </div>
  );
}

function RestoreBackup() {
  // Two-step UX. The first click opens a file picker + a clear note
  // that restart is required. Upload validates magic bytes server-side
  // and stages the file as bindarr.db.restore-pending; lifespan on
  // next process startup applies it (rotating the live DB to a .bak).
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [staged, setStaged] = useState(null);
  const [error, setError] = useState(null);
  const fileRef = useRef(null);

  async function upload() {
    const file = fileRef.current?.files?.[0];
    if (!file) {
      setError('Pick a SQLite file first.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const form = new FormData();
      form.append('file', file);
      const r = await fetch('/api/system/db/restore', { method: 'POST', body: form });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) {
        throw new Error(body.detail || `${r.status} ${r.statusText}`);
      }
      setStaged(body);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (staged) {
    return (
      <span className="text-sm text-amber-700 dark:text-amber-400">
        ✓ Restore staged ({formatBytes(staged.size_bytes)}). Restart Bindarr to apply.
      </span>
    );
  }

  if (!open) {
    return (
      <button
        onClick={() => setOpen(true)}
        className="px-4 py-2 rounded-md text-sm font-medium border border-amber-600 text-amber-800 hover:bg-amber-50 dark:border-amber-400 dark:text-amber-300 dark:hover:bg-amber-950/40"
        title="Replace the live SQLite database with an uploaded backup. Requires a restart."
      >
        Restore from backup…
      </button>
    );
  }

  return (
    <div className="rounded-md border border-amber-300 bg-amber-50/40 p-3 text-xs space-y-2 dark:border-amber-900/60 dark:bg-amber-950/20 w-full">
      <p className="text-amber-900 dark:text-amber-200">
        Upload a Bindarr SQLite backup. The current DB will be rotated to{' '}
        <span className="font-mono">bindarr.db.bak-&lt;timestamp&gt;</span> and the new
        file applied on the next Bindarr restart.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={fileRef}
          type="file"
          accept=".db,application/octet-stream"
          className="text-xs text-zinc-700 dark:text-zinc-300 file:mr-2 file:px-2 file:py-1 file:rounded-sm file:border file:border-zinc-300 file:text-xs file:bg-white dark:file:bg-zinc-900 dark:file:border-zinc-700 dark:file:text-zinc-200"
        />
        <button
          onClick={upload}
          disabled={busy}
          className="text-xs px-3 py-1.5 rounded-sm bg-amber-600 text-white hover:bg-amber-700 disabled:opacity-50"
        >
          {busy ? 'Uploading…' : 'Stage restore'}
        </button>
        <button
          onClick={() => { setOpen(false); setError(null); }}
          disabled={busy}
          className="text-xs text-zinc-600 hover:text-zinc-900 dark:text-zinc-300 dark:hover:text-zinc-100"
        >
          Cancel
        </button>
      </div>
      {error && <p className="text-red-600 dark:text-red-400">{error}</p>}
    </div>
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
          <p className="text-xs text-zinc-500 dark:text-zinc-400">No formats enabled — auto-grab will reject everything.</p>
        )}
        {order.map((fmt, idx) => (
          <div key={fmt} className="flex items-center gap-2 text-sm">
            <span className="w-6 text-right text-zinc-400 tabular-nums">{idx + 1}.</span>
            <span className="flex-1 font-mono text-zinc-900 dark:text-zinc-100 uppercase">{fmt}</span>
            <button
              onClick={() => move(idx, -1)}
              disabled={idx === 0}
              className="p-1 text-zinc-500 hover:text-zinc-900 disabled:opacity-30 dark:hover:text-zinc-100"
              title="Move up"
            >
              ↑
            </button>
            <button
              onClick={() => move(idx, 1)}
              disabled={idx === order.length - 1}
              className="p-1 text-zinc-500 hover:text-zinc-900 disabled:opacity-30 dark:hover:text-zinc-100"
              title="Move down"
            >
              ↓
            </button>
            <button
              onClick={() => disableFmt(fmt)}
              className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
            >
              Remove
            </button>
          </div>
        ))}
      </div>

      {disabled.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-xs text-zinc-500 dark:text-zinc-400">Add:</span>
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
          label="Min size (MB)"
          value={minStr}
          onChange={setMinStr}
          onCommit={saveSizes}
        />
        <SizeInput
          label="Max size (MB)"
          value={maxStr}
          onChange={setMaxStr}
          onCommit={saveSizes}
        />
      </div>

      <div className="mt-3">
        <label className="block">
          <span className="block text-xs text-zinc-500 dark:text-zinc-400 mb-0.5">
            Upgrade cutoff
          </span>
          <select
            value={profile.cutoff || ''}
            onChange={(e) => onSave({ ...profile, cutoff: e.target.value || null })}
            className="w-full px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
          >
            <option value="">Disabled — never upgrade</option>
            {order.map((fmt) => (
              <option key={fmt} value={fmt}>{fmt.toUpperCase()}</option>
            ))}
          </select>
        </label>
        <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
          When set, books acquired below this quality are auto-upgraded the next
          time a strictly-better release is available. The old library file is
          replaced after the new copy succeeds.
        </p>
      </div>

      <RegexListField
        label="Reject patterns"
        help="One regex per line; case-insensitive. Any release whose title matches drops out of the candidate set entirely. Invalid patterns are skipped."
        value={profile.reject_regex || []}
        onSave={(next) => onSave({ ...profile, reject_regex: next })}
      />
      <RegexListField
        label="Prefer patterns"
        help="One regex per line; case-insensitive. Releases whose title matches sort above non-matching ones at the same format priority."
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
          placeholder="(no patterns)"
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

function TestButton({ path, label, integration }) {
  // Initial state bootstraps from the persisted result on mount when an
  // integration key is supplied, so reloading Settings shows "tested X
  // ago" for the prior outcome rather than blanking back to idle.
  // Discord / webhook tests don't persist (transient one-shots) — they
  // pass no integration key and stay session-local.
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
    } catch (e) {
      setState({ status: 'fail', error: e.message });
    }
  }

  return (
    <div className="flex items-center gap-3 flex-wrap">
      <button
        onClick={run}
        disabled={state.status === 'testing' || blocked}
        title={
          blocked
            ? 'Save Changes first — the test endpoint reads the committed config, so testing now would hit the old value.'
            : undefined
        }
        className="px-3 py-1.5 rounded-md text-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 disabled:cursor-not-allowed dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
      >
        {state.status === 'testing' ? 'Testing…' : 'Test connection'}
      </button>
      {blocked && (
        <span className="text-xs text-amber-700 dark:text-amber-400">
          Save changes first
        </span>
      )}
      {!blocked && state.status === 'ok' && (
        <span className="text-sm text-teal-700 dark:text-teal-400">
          ✓ Connected{state.version ? ` — ${label} ${state.version}` : ''}
        </span>
      )}
      {!blocked && state.status === 'fail' && (
        <span className="text-sm text-red-600 dark:text-red-400">✗ {state.error}</span>
      )}
      {!blocked && integration && state.tested_at && state.status !== 'testing' && (
        <TestedAt iso={state.tested_at} />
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
      {' · '}tested {testedRelative(iso)}
      {stale && ' — re-test recommended'}
    </span>
  );
}

function testedRelative(iso) {
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) return 'just now';
  const s = Math.floor(ms / 1000);
  if (s < 60) return 'just now';
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.floor(h / 24);
  return `${d}d ago`;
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

export function useDownloadClients() {
  const [clients, setClients] = useState([]);
  useEffect(() => {
    let cancelled = false;
    getJSON('/download-clients')
      .then((data) => { if (!cancelled) setClients(data?.clients || []); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, []);
  return clients;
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
        Send downloads to
      </label>
      <select
        id="download-client-choice"
        value={choice}
        onChange={(e) => onSave({ download_client: e.target.value })}
        className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
      >
        <option value="auto">Automatic (the first one set up below)</option>
        {options.map(([name, label]) => (
          <option key={name} value={name}>{label}</option>
        ))}
      </select>
      <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
        {active
          ? `Using ${clientLabel(clients, active)}. `
          : 'No download client is set up yet. '}
        Bindarr uses one download client at a time. SABnzbd, NZBGet and the Usenet Blackhole take
        Usenet (NZB) downloads; the others take torrents, so searches only pick results the chosen
        one can use. Automatic picks qBittorrent, then Deluge, Transmission, SABnzbd, then the
        others. Only qBittorrent takes Bindarr&rsquo;s seeding rules.
      </p>
    </div>
  );
}

function MoreDownloadClients({ view, onSave, clients }) {
  return clients
    .filter((c) => (c.fields || []).length > 0)
    .map((c) => (
      <Section key={c.name} title={`${c.label} (${c.protocol === 'usenet' ? 'Usenet' : 'torrents'})`}>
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

function Section({ title, advanced = false, children }) {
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
            advanced
          </span>
        )}
      </h2>
      <div className="space-y-4 rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
        {children}
      </div>
    </section>
  );
}

function TextField({ label, value: initial, placeholder, onSave }) {
  const [value, setValue] = useState(initial);
  const [saving, setSaving] = useState(false);
  const dirty = value !== initial;

  async function save() {
    setSaving(true);
    try {
      await onSave(value);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <label className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">{label}</label>
      <div className="flex gap-2">
        <input
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={placeholder}
          className="flex-1 px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
        />
        <button
          onClick={save}
          disabled={!dirty || saving}
          className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
    </div>
  );
}

function SecretField({ label, isSet, help, onSave }) {
  const [value, setValue] = useState('');
  const [saving, setSaving] = useState(false);

  async function save(next) {
    setSaving(true);
    try {
      await onSave(next);
      setValue('');
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <label className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">
        {label}{' '}
        <span className={`ml-2 text-xs ${isSet ? 'text-teal-600 dark:text-teal-400' : 'text-zinc-400 dark:text-zinc-500'}`}>
          {isSet ? '● set' : '○ not set'}
        </span>
      </label>
      <div className="flex gap-2">
        <input
          type="password"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={isSet ? '••••••••  (leave empty to keep current)' : 'Paste key…'}
          className="flex-1 px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
        />
        <button
          onClick={() => save(value)}
          disabled={!value || saving}
          className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
        {isSet && (
          <button
            onClick={() => save('')}
            disabled={saving}
            className="px-3 py-2 rounded-md text-sm text-zinc-600 border border-zinc-300 hover:bg-zinc-50 dark:text-zinc-300 dark:border-zinc-700 dark:hover:bg-zinc-800"
          >
            Clear
          </button>
        )}
      </div>
      {help && <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">{help}</p>}
    </div>
  );
}


// ---------------------------------------------------------------------------
// Sonarr/Radarr-style download handling.

function DownloadHandling({ view, onSave }) {
  return (
    <Section title="Download handling">
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        How Bindarr searches, seeds and cleans up, like Sonarr and Radarr. Private trackers
        (as Prowlarr marks them) always seed with no limit and are never removed by Bindarr.
      </p>
      <div className="space-y-3">
        <NumberKnobRow
          label="Longest wait between searches for a missing book"
          help="Books that keep coming up empty are searched less often: after 1, 3, 6, 12 and then this many hours. Never-searched books go first. 0 searches every sweep (old behaviour). Searches you start by hand ignore the wait."
          value={view.search_backoff_max_hours}
          fallback={24}
          min={0}
          max={720}
          unit="hours"
          onSave={(v) => onSave({ search_backoff_max_hours: v })}
        />
        <ToggleKnobRow
          label="Prefer private trackers"
          help="When a private tracker has an acceptable copy, take it over public ones, even with fewer seeders. Prowlarr's per-site grab limits still apply."
          value={view.prefer_private_indexers}
          onSave={(v) => onSave({ prefer_private_indexers: v })}
        />
        <ToggleKnobRow
          label="Set seeding limits per site"
          help="Private trackers: seed with no limit. Public sites: the ratio and time below. Off leaves qBittorrent's own limits alone."
          value={view.seed_rules_enabled}
          onSave={(v) => onSave({ seed_rules_enabled: v })}
        />
        <DecimalKnobRow
          label="Public sites: stop seeding at ratio"
          help="qBittorrent stops a public torrent at this ratio or the time below, whichever comes first. Default 0.01."
          value={view.public_seed_ratio}
          fallback={0.01}
          min={0}
          max={100}
          onSave={(v) => onSave({ public_seed_ratio: v })}
        />
        <NumberKnobRow
          label="Public sites: stop seeding after"
          help="Minutes of seeding before a finished public torrent stops."
          value={view.public_seed_minutes}
          fallback={1}
          min={0}
          max={525600}
          unit="minutes"
          onSave={(v) => onSave({ public_seed_minutes: v })}
        />
        <NumberKnobRow
          label="Give up on a download with no progress after"
          help="Public: marked failed, blocklisted, removed with its files, and the book is searched again. Private: only flagged on the Activity page, never removed. Paused or queued time doesn't count. 0 turns this off."
          value={view.stalled_download_hours}
          fallback={6}
          min={0}
          max={720}
          unit="hours"
          onSave={(v) => onSave({ stalled_download_hours: v })}
        />
        <ToggleKnobRow
          label="Remove finished public downloads"
          help="After import, once a public torrent has reached its seeding goal, remove it and its files from the download client. Private-tracker torrents are never removed."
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
          ({min}–{max}, default {fallback})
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
    <Section title="Recycle bin">
      <TextField
        label="Recycle bin folder (as Bindarr sees it)"
        value={view.recycle_bin_path || ''}
        placeholder="/recycle"
        onSave={(value) => save({ recycle_bin_path: value })}
      />
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        Books replaced by a better copy, and files of books or editions you delete with
        "delete files", are moved here (into a dated "Bindarr" folder, logged in
        _moves_log.csv) instead of being deleted. Bindarr never empties it. Leave empty to
        delete as before.
      </p>
    </Section>
  );
}
