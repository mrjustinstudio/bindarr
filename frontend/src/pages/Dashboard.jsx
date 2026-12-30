import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { toastError } from '../feedback.js';
import { Bone, ErrorCard, Loading } from '../components/states.jsx';
import { formatBytes, formatUntil } from '../format.js';
import { useEvents } from '../useEvents.js';
import { usePageTitle } from '../usePageTitle.js';
import RecentActivity from '../components/RecentActivity.jsx';
import { Check, Pause, X } from 'lucide-react';
import { N, labels, t, tp } from '../i18n.js';

const FORMAT_LABELS = labels({
  ebook: N('eBooks'),
  audiobook: N('Audiobooks'),
  comic: N('Comics'),
  magazine: N('Magazines'),
  manga: N('Manga'),
});

const FORMAT_PATHS = {
  ebook: '/ebooks',
  audiobook: '/audiobooks',
  comic: '/comics',
  magazine: '/magazines',
  manga: '/manga',
};

// The checks the health card always runs, in its order: one "Checking…"
// row each until the answer lands.
const HEALTH_CHECKS = [
  { key: 'prowlarr', label: N('Prowlarr (indexer)') },
  { key: 'download_client', label: N('Download client') },
  { key: 'db_write', label: N('Database') },
  { key: 'disk_space', label: N('Library disk space') },
];

// A probe's raw error ("Connection failed: [Errno 111] ...", "HTTP 502")
// as a plain sentence; the raw text goes under Show details.
function healthSentence(name, error) {
  const e = (error || '').toLowerCase();
  if (!e) return t('{name} isn’t answering.', { name });
  if (/authentication|401|403|api key|unauthori/.test(e)) return t('{name} refused the sign-in. Check its API key or password in Settings.', { name });
  if (/connection|refused|timed out|timeout|resolve|dns|ssl|tls|unreachable|http \d{3}/.test(e)) {
    return t('Can’t reach {name}. Check its address in Settings and that it’s running.', { name });
  }
  return null; // already a readable sentence: show it as is
}

export default function Dashboard() {
  usePageTitle(t('Dashboard'));
  const [stats, setStats] = useState(null);
  const [statsError, setStatsError] = useState(null);
  const statsLoaded = useRef(false);
  const [health, setHealth] = useState(null);
  const [healthError, setHealthError] = useState(null);
  const [healthCheckedAt, setHealthCheckedAt] = useState(null);
  const [healthRefreshing, setHealthRefreshing] = useState(false);
  const healthLoaded = useRef(false);

  // Each health probe hits the configured integration live, so a manual
  // refresh shows the current state rather than the cached one. Stamps
  // the checked-at timestamp on success so the card can show "checked
  // X ago" — useful right after fixing config in Settings. A failed
  // refresh keeps the last answer and says so in a toast.
  async function refreshHealth() {
    setHealthRefreshing(true);
    setHealthError(null);
    try {
      setHealth(await getJSON('/system/health'));
      setHealthCheckedAt(Date.now());
      healthLoaded.current = true;
    } catch (e) {
      if (healthLoaded.current) toastError(e);
      else setHealthError(e);
    } finally {
      setHealthRefreshing(false);
    }
  }

  const refreshStats = useCallback(() => {
    getJSON('/system/stats')
      .then((s) => {
        setStats(s);
        statsLoaded.current = true;
        setStatsError(null);
      })
      .catch((e) => {
        if (!statsLoaded.current) setStatsError(e);
        else if (e?.kind !== 'offline') toastError(e);
      });
  }, []);

  useEffect(() => {
    refreshStats();
    refreshHealth();
  }, [refreshStats]);

  // Real-time: any event that changes the library shape (imported,
  // discovered, etc.) refreshes stats. Health and audit alerts also
  // bring stats into the conversation, so we listen broadly.
  useEvents(
    ['imported', 'import_failed', 'grab_failed', 'discovered', 'audit_alert'],
    () => { refreshStats(); },
  );

  const healthCard = (
    <SystemHealth
      health={health}
      error={healthError}
      checkedAt={healthCheckedAt}
      refreshing={healthRefreshing}
      onRefresh={refreshHealth}
    />
  );

  if (statsError || !stats) {
    return (
      <div className="space-y-8">
        <section>
          <SectionTitle>{t('Library')}</SectionTitle>
          {statsError ? (
            <ErrorCard
              error={statsError}
              onRetry={() => { setStatsError(null); refreshStats(); }}
              title={t('Couldn’t load the library numbers.')}
            />
          ) : (
            <Loading shape="tiles" count={5} label={t('Loading the library numbers')} />
          )}
        </section>
        {healthCard}
        <RecentActivity limit={7} title={t('Recent library activity')} showEmpty />
      </div>
    );
  }

  return (
    <div className="space-y-8">
      <section>
        <div className="flex items-baseline justify-between mb-3">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            {t('Library')}
          </h2>
          <Link
            to="/breakdowns"
            className="text-xs text-teal-700 underline underline-offset-2 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
          >
            {t('See breakdowns →')}
          </Link>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          <StatCard label={t('Total')} value={stats.totals.books} />
          <StatCard label={t('Downloaded')} value={stats.status.downloaded || 0} accent={stats.status.downloaded > 0} />
          <StatCard label={t('Downloading')} value={stats.status.downloading || 0} />
          <StatCard label={t('Wanted')} value={stats.status.wanted || 0} link="/wanted" />
          <StatCard
            label={t('On disk')}
            value={formatBytes(stats.library_size_bytes || 0)}
            link="/breakdowns"
          />
        </div>
      </section>

      {healthCard}

      <section>
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-3">
          {t('By format')}
        </h2>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {Object.entries(stats.formats).map(([kind, data]) => (
            <FormatCard key={kind} kind={kind} data={data} />
          ))}
        </div>
      </section>

      <RecentActivity limit={7} title={t('Recent library activity')} showEmpty />

      <section>
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-3">
          {t('Activity')}
        </h2>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
          <StatCard label={t('Monitored books')} value={stats.totals.monitored_books} />
          <StatCard label={t('Monitored authors')} value={stats.totals.monitored_authors} link="/authors" />
          <StatCard label={t('Monitored series')} value={stats.totals.monitored_series} link="/series" />
          <StatCard
            label={t('Active grabs')}
            value={stats.grabs.active}
            link="/activity"
            accent={stats.grabs.active > 0}
          />
          <StatCard
            label={t('Imported last 7d')}
            value={stats.grabs.imported_last_7d}
            accent={stats.grabs.imported_last_7d > 0}
          />
        </div>
        {stats.grabs.failed > 0 && (
          <p className="mt-3 text-xs">
            <Link to="/activity" className="text-red-600 dark:text-red-400 underline underline-offset-2">
              {tp(stats.grabs.failed, '{n} failed grab needs attention →', '{n} failed grabs need attention →')}
            </Link>
          </p>
        )}
      </section>
    </div>
  );
}

function SectionTitle({ children }) {
  return (
    <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-3">
      {children}
    </h2>
  );
}

function StatCard({ label, value, link, accent }) {
  const cls = accent
    ? 'border-teal-300 dark:border-teal-700/60 bg-teal-50/60 dark:bg-teal-950/30'
    : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900';
  const valueCls = accent ? 'text-teal-700 dark:text-teal-300' : 'text-zinc-900 dark:text-zinc-100';
  const inner = (
    <div className={`rounded-lg border p-4 ${cls}`}>
      <div className={`text-3xl font-semibold tabular-nums ${valueCls}`}>{value}</div>
      <div className="mt-1 text-xs uppercase tracking-wide text-zinc-500 dark:text-zinc-400">
        {label}
      </div>
    </div>
  );
  if (link) {
    return <Link to={link} className="block hover:opacity-80 transition">{inner}</Link>;
  }
  return inner;
}

function SystemHealth({ health, error, checkedAt, refreshing, onRefresh }) {
  // Compact row per check — operator-glance "is auto-grab healthy?"
  // Shown at once: a "Checking…" row per check until the answer lands.
  // Configured + ok is teal; configured + failing is red with a plain
  // sentence (technical text under Show details); not set up is grey
  // with a Set up link, since absence is a valid state for fresh installs.
  const client = health && (health.download_client || health.qbittorrent);
  return (
    <section>
      <div className="flex items-baseline justify-between gap-3 mb-3">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          {t('System health')}
        </h2>
        <div className="flex items-center gap-3 text-xs text-zinc-500 dark:text-zinc-400">
          {checkedAt && (
            <span>{t('Checked {when}', { when: relativeTime(checkedAt) })}</span>
          )}
          <button
            onClick={onRefresh}
            disabled={refreshing}
            className="text-teal-700 hover:text-teal-600 disabled:opacity-50 dark:text-teal-400 dark:hover:text-teal-300"
            title={t('Check each connection again now')}
          >
            {refreshing ? t('Checking…') : t('Refresh')}
          </button>
        </div>
      </div>
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-2">
        {error && !health ? (
          <ErrorCard compact error={error} onRetry={onRefresh} title={t('Couldn’t run the health checks.')} />
        ) : !health ? (
          HEALTH_CHECKS.map((c) => <CheckingRow key={c.key} label={t(c.label)} />)
        ) : (
          <>
            <HealthRow label={t('Prowlarr (indexer)')} name="Prowlarr" probe={health.prowlarr} to="/settings/indexers" />
            <HealthRow
              label={t('{name} (download client)', { name: client?.label || t('Download client') })}
              name={client?.label || t('the download client')}
              probe={client || { configured: false }}
              to="/settings/download-clients"
            />
            {health.db_write && (
              <HealthRow
                label={t('Database')}
                to="/system/status"
                probe={{
                  configured: true,
                  ok: health.db_write.ok,
                  error: health.db_write.error,
                }}
                plain={t('Bindarr can’t save to its database. Check the data folder isn’t full or read-only.')}
              />
            )}
            {health.disk_space && (
              <HealthRow
                label={t('Library disk space')}
                to="/settings/folders"
                probe={{
                  configured: true,
                  ok: health.disk_space.ok && !health.disk_space.low_space,
                  error: health.disk_space.low_space
                    ? t('Less than 1 GB free ({size} left)', { size: formatBytes(health.disk_space.free_bytes) })
                    : health.disk_space.error,
                  version: health.disk_space.ok && !health.disk_space.low_space
                    ? t('{size} free', { size: formatBytes(health.disk_space.free_bytes) })
                    : undefined,
                }}
                plain={health.disk_space.low_space ? null : t('Bindarr can’t read the library folder’s disk.')}
              />
            )}
            {(health.indexers?.paused || []).map((ix) => (
              <HealthRow
                key={ix.name}
                label={t('Indexer {name}', { name: ix.name })}
                to="/settings/indexers"
                probe={{
                  configured: true,
                  ok: false,
                  paused: true,
                  error: tp(ix.failures, 'Paused until {when} · {n} refusal in a row', 'Paused until {when} · {n} refusals in a row', { when: formatUntil(ix.paused_until) }),
                }}
                title={ix.last_error || ''}
              />
            ))}
          </>
        )}
      </div>
    </section>
  );
}

function CheckingRow({ label }) {
  return (
    <div className="flex items-center gap-3 flex-wrap" role="status">
      <span className="text-sm text-zinc-700 dark:text-zinc-300 flex-1 min-w-0 truncate">{label}</span>
      <span className="flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
        <Bone className="h-4 w-20" />
        {t('Checking…')}
      </span>
    </div>
  );
}

function relativeTime(then) {
  const ms = Date.now() - then;
  if (ms < 0 || Number.isNaN(ms)) return t('just now');
  const s = Math.floor(ms / 1000);
  if (s < 5) return t('just now');
  if (s < 60) return t('{s}s ago', { s });
  const m = Math.floor(s / 60);
  if (m < 60) return t('{m}m ago', { m });
  const h = Math.floor(m / 60);
  return t('{h}h ago', { h });
}

function HealthRow({ label, name, probe, title, plain, to = '/settings' }) {
  let pillCls;
  let pillText;
  let PillIcon = null;
  let sentence = null;
  let details = '';
  if (!probe.configured) {
    pillCls = 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400';
    pillText = t('Not set up');
  } else if (probe.ok) {
    pillCls = 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300';
    PillIcon = Check;
    pillText = probe.version ? t('Connected · {version}', { version: probe.version }) : t('Connected');
  } else if (probe.paused) {
    pillCls = 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300';
    PillIcon = Pause;
    pillText = probe.error;
  } else {
    pillCls = 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300';
    PillIcon = X;
    pillText = t('Problem');
    // A plain sentence; the raw probe text only under Show details.
    const said = plain !== undefined ? plain : healthSentence(name || label, probe.error);
    sentence = said || probe.error || t('{name} isn’t working.', { name: name || label });
    details = said && probe.error ? probe.error : '';
  }
  return (
    <div>
      <div className="flex items-center gap-3 flex-wrap">
        <span className="text-sm text-zinc-700 dark:text-zinc-300 flex-1 min-w-0 truncate">
          {label}
        </span>
        <span className={`inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-sm ${pillCls}`} title={title || undefined}>
          {PillIcon && <PillIcon size={12} aria-hidden="true" className="shrink-0" />}
          {pillText}
        </span>
        {!probe.ok && (
          <Link
            to={to}
            className="text-xs text-teal-700 underline underline-offset-2 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
          >
            {probe.paused ? t('See →') : probe.configured ? t('Fix →') : t('Set up →')}
          </Link>
        )}
      </div>
      {sentence && (
        <div className="mt-1 text-xs">
          <p className="text-red-700 dark:text-red-300">{sentence}</p>
          {details && (
            <details className="mt-0.5">
              <summary className="cursor-pointer select-none text-zinc-500 dark:text-zinc-400">{t('Show details')}</summary>
              <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-zinc-600 dark:text-zinc-400">{details}</pre>
            </details>
          )}
        </div>
      )}
    </div>
  );
}

function FormatCard({ kind, data }) {
  const path = FORMAT_PATHS[kind];
  const label = FORMAT_LABELS[kind];
  return (
    <Link
      to={path}
      className="block rounded-lg border border-zinc-200 bg-white p-4 hover:border-teal-500 dark:border-zinc-800 dark:bg-zinc-900 dark:hover:border-teal-400 transition"
    >
      <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{label}</div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-teal-700 dark:text-teal-400">
          {data.have}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('have / {wanted} wanted', { wanted: data.wanted })}
        </span>
      </div>
      {data.size_bytes > 0 && (
        <div className="mt-1 text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {t('{size} on disk', { size: formatBytes(data.size_bytes) })}
        </div>
      )}
    </Link>
  );
}
