import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { formatBytes } from '../format.js';
import { useEvents } from '../useEvents.js';
import { usePageTitle } from '../usePageTitle.js';
import RecentActivity from '../components/RecentActivity.jsx';

const FORMAT_LABELS = {
  ebook: 'eBooks',
  audiobook: 'Audiobooks',
  comic: 'Comics',
  magazine: 'Magazines',
};

const FORMAT_PATHS = {
  ebook: '/ebooks',
  audiobook: '/audiobooks',
  comic: '/comics',
  magazine: '/magazines',
};

export default function Dashboard() {
  usePageTitle('Dashboard');
  const [stats, setStats] = useState(null);
  const [health, setHealth] = useState(null);
  const [healthCheckedAt, setHealthCheckedAt] = useState(null);
  const [healthRefreshing, setHealthRefreshing] = useState(false);
  const [error, setError] = useState(null);

  // Each health probe hits the configured integration live, so a manual
  // refresh shows the current state rather than the cached one. Stamps
  // the checked-at timestamp on success so the card can show "checked
  // X ago" — useful right after fixing config in Settings.
  async function refreshHealth() {
    setHealthRefreshing(true);
    try {
      setHealth(await getJSON('/system/health'));
      setHealthCheckedAt(Date.now());
    } catch {
      /* card stays on its prior state — silent like the initial load */
    } finally {
      setHealthRefreshing(false);
    }
  }

  const refreshStats = useCallback(() => {
    getJSON('/system/stats')
      .then(setStats)
      .catch((e) => setError(e.message));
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

  if (error) return <p className="text-sm text-red-600 dark:text-red-400">{error}</p>;
  if (!stats) return <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</p>;

  return (
    <div className="space-y-8">
      <section>
        <div className="flex items-baseline justify-between mb-3">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            Library
          </h2>
          <Link
            to="/breakdowns"
            className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
          >
            See breakdowns →
          </Link>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          <StatCard label="Total" value={stats.totals.books} />
          <StatCard label="Downloaded" value={stats.status.downloaded || 0} accent={stats.status.downloaded > 0} />
          <StatCard label="Downloading" value={stats.status.downloading || 0} />
          <StatCard label="Wanted" value={stats.status.wanted || 0} link="/wanted" />
          <StatCard
            label="On disk"
            value={formatBytes(stats.library_size_bytes || 0)}
            link="/breakdowns"
          />
        </div>
      </section>

      {health && (
        <SystemHealth
          health={health}
          checkedAt={healthCheckedAt}
          refreshing={healthRefreshing}
          onRefresh={refreshHealth}
        />
      )}

      <section>
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-3">
          By format
        </h2>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {Object.entries(stats.formats).map(([kind, data]) => (
            <FormatCard key={kind} kind={kind} data={data} />
          ))}
        </div>
      </section>

      <RecentActivity limit={7} title="Recent library activity" />

      <section>
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-3">
          Activity
        </h2>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
          <StatCard label="Monitored books" value={stats.totals.monitored_books} />
          <StatCard label="Monitored authors" value={stats.totals.monitored_authors} link="/authors" />
          <StatCard label="Monitored series" value={stats.totals.monitored_series} link="/series" />
          <StatCard
            label="Active grabs"
            value={stats.grabs.active}
            link="/activity"
            accent={stats.grabs.active > 0}
          />
          <StatCard
            label="Imported last 7d"
            value={stats.grabs.imported_last_7d}
            accent={stats.grabs.imported_last_7d > 0}
          />
        </div>
        {stats.grabs.failed > 0 && (
          <p className="mt-3 text-xs">
            <Link to="/activity" className="text-red-600 dark:text-red-400 hover:underline">
              {stats.grabs.failed} failed grab{stats.grabs.failed === 1 ? '' : 's'} need attention →
            </Link>
          </p>
        )}
      </section>
    </div>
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

function SystemHealth({ health, checkedAt, refreshing, onRefresh }) {
  // Compact row of integration pills — operator-glance "is auto-grab
  // healthy?" Configured + ok renders teal; configured + error renders
  // red with the error inline so the operator can act without bouncing
  // to Settings to run a manual test. Not-configured stays neutral
  // since absence is a valid state for fresh installs.
  return (
    <section>
      <div className="flex items-baseline justify-between gap-3 mb-3">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          System health
        </h2>
        <div className="flex items-center gap-3 text-xs text-zinc-500 dark:text-zinc-400">
          {checkedAt && (
            <span>Checked {relativeTime(checkedAt)}</span>
          )}
          <button
            onClick={onRefresh}
            disabled={refreshing}
            className="text-teal-700 hover:text-teal-600 disabled:opacity-50 dark:text-teal-400 dark:hover:text-teal-300"
            title="Re-probe each integration now"
          >
            {refreshing ? 'Checking…' : 'Refresh'}
          </button>
        </div>
      </div>
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-2">
        <HealthRow label="Prowlarr (indexer)" probe={health.prowlarr} settingsHash="connections" />
        <HealthRow
          label={`${(health.download_client || health.qbittorrent)?.label || 'Download client'} (download client)`}
          probe={health.download_client || health.qbittorrent}
          settingsHash="connections"
        />
        {health.db_write && (
          <HealthRow
            label="Database write probe"
            probe={{
              configured: true,
              ok: health.db_write.ok,
              error: health.db_write.error,
            }}
          />
        )}
        {health.disk_space && (
          <HealthRow
            label="Library disk space"
            probe={{
              configured: true,
              ok: health.disk_space.ok && !health.disk_space.low_space,
              error: health.disk_space.low_space
                ? `Free space below 1 GB (${formatBytes(health.disk_space.free_bytes)} free)`
                : health.disk_space.error,
              version: health.disk_space.ok && !health.disk_space.low_space
                ? `${formatBytes(health.disk_space.free_bytes)} free`
                : undefined,
            }}
          />
        )}
      </div>
    </section>
  );
}

function relativeTime(then) {
  const ms = Date.now() - then;
  if (ms < 0 || Number.isNaN(ms)) return 'just now';
  const s = Math.floor(ms / 1000);
  if (s < 5) return 'just now';
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  return `${h}h ago`;
}

function HealthRow({ label, probe }) {
  let pillCls;
  let pillText;
  if (!probe.configured) {
    pillCls = 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400';
    pillText = 'Not configured';
  } else if (probe.ok) {
    pillCls = 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300';
    pillText = `✓ Connected${probe.version ? ` · ${probe.version}` : ''}`;
  } else {
    pillCls = 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300';
    pillText = `✗ ${probe.error || 'Error'}`;
  }
  return (
    <div className="flex items-center gap-3 flex-wrap">
      <span className="text-sm text-zinc-700 dark:text-zinc-300 flex-1 min-w-0 truncate">
        {label}
      </span>
      <span className={`text-xs px-2 py-0.5 rounded-sm ${pillCls}`}>
        {pillText}
      </span>
      {!probe.ok && (
        <Link
          to="/settings/connections"
          className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
        >
          {probe.configured ? 'Fix →' : 'Set up →'}
        </Link>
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
          have / {data.wanted} wanted
        </span>
      </div>
      {data.size_bytes > 0 && (
        <div className="mt-1 text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {formatBytes(data.size_bytes)} on disk
        </div>
      )}
    </Link>
  );
}
