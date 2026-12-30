import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { del, getJSON, postJSON, imageSrc } from '../api.js';
import { confirmAction, toast, toastError } from '../feedback.js';
import { timeAgo } from '../format.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useEvents } from '../useEvents.js';
import { usePageTitle } from '../usePageTitle.js';
import PageToolbar, { ToolbarAction } from '../components/PageToolbar.jsx';
import { PackageCheck, RefreshCw } from 'lucide-react';
import { N, labels, t, tp } from '../i18n.js';

const REFRESH_MS = 5000;
// Threshold for the "stuck" section. A grab that's been GRABBED or
// IMPORTING for over a day has almost certainly hit a real problem
// (no seeders, hash mismatch, watcher crash) — qBittorrent's
// resolution windows are minutes-to-hours, not days.
const STUCK_THRESHOLD_MS = 24 * 60 * 60 * 1000;

// What a failed poll does. Before the first answer: the error card. After
// it: keep the rows and toast once per outage (not every 5 seconds), and
// never for "offline", which the connection banner already says.
function pollFailure(state, error) {
  if (!state.loaded) return { ...state, showError: true, toast: false };
  if (error?.kind === 'offline' || state.toasted) return { ...state, showError: false, toast: false };
  return { ...state, toasted: true, showError: false, toast: true };
}

export default function Activity() {
  usePageTitle(t('Activity'));
  // null until the first answer: placeholders, not "Nothing downloading".
  const [lists, setLists] = useState(null); // { active, imported, failed }
  const [loadError, setLoadError] = useState(null);
  const poll = useRef({ loaded: false, toasted: false });
  const [client, setClient] = useState(null); // { url, label } of the active download client
  const [processing, setProcessing] = useState(false);
  // Active failure-bucket filter ('auth', 'timeout', etc., or null
  // for "all"). Set by clicking a chip in FailureSummary; the rendered
  // list narrows to only that bucket. Reset whenever the failed list
  // refreshes — sticky filtering through poll updates would be
  // confusing if the bucket the operator picked stops existing.
  const [failureBucket, setFailureBucket] = useState(null);

  const load = useCallback(async () => {
    try {
      const [a, i, f] = await Promise.all([
        getJSON('/queue/active'),
        getJSON('/queue?status=imported&limit=20'),
        // Oldest-first surfaces the actually-stuck failures rather than
        // the just-failed ones (which qBittorrent may still self-resolve).
        getJSON('/queue?status=failed&limit=20&order=oldest'),
      ]);
      setLists({ active: a, imported: i, failed: f });
      poll.current = { loaded: true, toasted: false };
      setLoadError(null);
    } catch (e) {
      const next = pollFailure(poll.current, e);
      poll.current = { loaded: next.loaded, toasted: next.toasted };
      if (next.showError) setLoadError(e);
      if (next.toast) toastError(e);
    }
  }, []);

  useEffect(() => {
    load();
    const handle = setInterval(load, REFRESH_MS);
    return () => clearInterval(handle);
  }, [load]);

  function retryLoad() {
    setLoadError(null);
    load();
  }

  // Real-time refresh: any event that changes the active/imported/
  // failed lists prompts an immediate reload. Polling keeps running
  // as the fallback so a dropped WebSocket doesn't stall the page.
  useEvents(
    ['imported', 'import_failed', 'grab_failed', 'discovered'],
    () => { load(); },
  );

  // The active download client's URL is fetched once on mount so we can offer a click-out
  // link from each active grab. Failure here is silent — Activity still
  // works when Settings is unreachable, just without the link.
  useEffect(() => {
    getJSON('/settings')
      .then((s) => {
        const name = s?.download_client_active;
        const label = CLIENT_LABELS[name];
        const url = name ? s?.[`${name}_url`] : null;
        setClient(url && label ? { url, label } : null);
      })
      .catch(() => {});
  }, []);

  async function processNow() {
    setProcessing(true);
    try {
      const out = await postJSON('/queue/process', {});
      if (out?.skipped) toast.info(t('No download client is set up yet.'));
      else if (out?.error) toast.error(t('Couldn’t check the download client: {error}', { error: out.error }));
      else toast(t('Checked {checked}, imported {imported}', { checked: out?.checked ?? 0, imported: out?.imported ?? 0 }));
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setProcessing(false);
    }
  }

  async function removeGrab(grab) {
    const ok = await confirmAction({
      title: t('Remove this download?'),
      body: t('Bindarr stops tracking it and the book can be grabbed again. The download client keeps its files.'),
      detail: grab.release_title || '',
      action: t('Remove'),
    });
    if (!ok) return;
    try {
      await del(`/queue/${grab.id}`);
      toast(t('Removed'));
      await load();
    } catch (e) {
      toastError(e);
    }
  }

  async function retryGrab(id) {
    try {
      const out = await postJSON(`/queue/${id}/retry`, {});
      if (out?.ok === false) toast.error(t('The import failed again. The reason is on its row.'));
      else toast(t('Imported'));
      await load();
    } catch (e) {
      toastError(e);
    }
  }

  if (loadError) {
    return (
      <div className="max-w-4xl">
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load activity.')} />
      </div>
    );
  }

  if (lists === null) {
    return (
      <div className="space-y-8 max-w-4xl">
        <Section title={t('Active')}><Loading shape="rows" count={3} label={t('Loading activity')} /></Section>
        <Section title={t('Recently imported')}><Loading shape="rows" count={3} label={t('Loading imports')} /></Section>
      </div>
    );
  }

  const { active, imported, failed } = lists;

  return (
    <div className="space-y-8 max-w-4xl">
      <PageToolbar
        label={t('Queue actions')}
        actions={<>
          <ToolbarAction icon={RefreshCw} label={t('Refresh')} onClick={load} title={t('Read the queue again')} />
          <ToolbarAction
            icon={PackageCheck}
            label={t('Process now')}
            onClick={processNow}
            busy={processing}
            title={t('Import finished downloads now instead of waiting for the next check')}
          />
        </>}
      />
      <Section title={t('Active ({n})', { n: active.length })}>
        {active.length === 0 ? (
          <Empty compact title={t('Nothing downloading.')} action={{ to: '/wanted', label: t('Go to Wanted') }}>
            {t('Downloads show here with their progress once Bindarr grabs a wanted book.')}
          </Empty>
        ) : (
          <div className="space-y-2">
            {active.map((g) => <ActiveRow key={g.id} grab={g} client={client} />)}
          </div>
        )}
      </Section>

      <Section title={t('Recently imported ({n})', { n: imported.length })}>
        {imported.length === 0 ? (
          <Empty compact title={t('No imports yet.')}>
            {t('Finished downloads show here once they’re in your library.')}
          </Empty>
        ) : (
          <div className="space-y-2">
            {imported.map((g) => <ImportedRow key={g.id} grab={g} />)}
          </div>
        )}
      </Section>

      <StuckSection active={active} onRemove={removeGrab} onReload={load} />

      <Section
        title={t('Failed ({n})', { n: failed.length })}
        subtitle={failed.length > 0 ? t('Oldest first — these are the actually-stuck ones') : null}
      >
        {failed.length === 0 ? (
          <Empty compact title={t('No failures.')} />
        ) : (
          <FailedList
            failed={failed}
            bucket={failureBucket}
            setBucket={setFailureBucket}
            onRemove={removeGrab}
            onRetry={retryGrab}
          />
        )}
      </Section>
    </div>
  );
}

// Activity > Blocklist, its own page beside Queue and History (DESIGN-RULES
// fix list B4: Queue / History / Blocklist).
export function Blocklist() {
  usePageTitle(t('Blocklist'));
  return (
    <div className="max-w-4xl">
      <BlocklistSection />
    </div>
  );
}

// Sonarr/Radarr-style blocklist. Releases here are never
// grabbed again for that book and format; removing one allows it again.
function BlocklistSection() {
  const [rows, setRows] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const poll = useRef({ loaded: false, toasted: false });
  const load = useCallback(async () => {
    try {
      setRows(await getJSON('/blocklist'));
      poll.current = { loaded: true, toasted: false };
      setLoadError(null);
    } catch (e) {
      const next = pollFailure(poll.current, e);
      poll.current = { loaded: next.loaded, toasted: next.toasted };
      if (next.showError) setLoadError(e);
      if (next.toast) toastError(e);
    }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEvents(['grab_failed'], () => { load(); });

  async function remove(r) {
    const ok = await confirmAction({
      title: t('Remove from the blocklist?'),
      body: t('Bindarr may grab this release again for this book.'),
      detail: r.release_title || '',
      action: t('Remove'),
    });
    if (!ok) return;
    try {
      await del(`/blocklist/${r.id}`);
      toast(t('Removed from the blocklist'));
      await load();
    } catch (e) {
      toastError(e);
    }
  }

  return (
    <Section
      title={rows ? t('Blocklist ({n})', { n: rows.length }) : t('Blocklist')}
      subtitle={t('Releases that failed; Bindarr picks another copy instead')}
    >
      {loadError ? (
        <ErrorCard compact error={loadError} onRetry={() => { setLoadError(null); load(); }} title={t('Couldn’t load the blocklist.')} />
      ) : rows === null ? (
        <Loading shape="rows" count={2} label={t('Loading the blocklist')} />
      ) : rows.length === 0 ? (
        <Empty compact title={t('Nothing blocklisted.')} />
      ) : (
        <div className="space-y-2">
          {rows.map((r) => (
            <div key={r.id} className="rounded-md border border-zinc-200 bg-white p-3 text-xs dark:border-zinc-800 dark:bg-zinc-900">
              <div className="flex items-baseline justify-between gap-3">
                <Link to={`/books/${r.book_id}`} className="text-sm text-zinc-900 hover:underline dark:text-zinc-100 truncate">
                  {r.book_title || t('Book {id}', { id: r.book_id })}
                  <span className="ml-2 text-xs text-zinc-500 dark:text-zinc-400">{r.format}</span>
                </Link>
                <button
                  onClick={() => remove(r)}
                  title={t('Allow this release to be grabbed again')}
                  className="text-xs text-red-600 hover:underline dark:text-red-400 whitespace-nowrap"
                >
                  {t('Remove')}
                </button>
              </div>
              <div className="mt-1 text-zinc-500 dark:text-zinc-400 truncate" title={r.release_title}>
                {r.release_title}{r.indexer ? ` · ${r.indexer}` : ''}{r.created_at ? ` · ${timeAgo(r.created_at)}` : ''}
              </div>
              {r.reason && <div className="mt-1 text-zinc-500 dark:text-zinc-400 line-clamp-2">{r.reason}</div>}
            </div>
          ))}
        </div>
      )}
    </Section>
  );
}

function Section({ title, subtitle, action, children }) {
  return (
    <section>
      <div className="flex items-center justify-between mb-3 gap-3 flex-wrap">
        <div>
          <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            {title}
          </h2>
          {subtitle && (
            <p className="text-xs text-zinc-500 dark:text-zinc-400 mt-0.5">{subtitle}</p>
          )}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

function ActiveRow({ grab, client }) {
  const pct = grab.progress != null ? Math.round(grab.progress * 100) : null;
  const stateLabel = describeState(grab);
  const speedLabel = formatSpeed(grab.download_speed_bytes_sec);
  const etaLabel = formatEta(grab.eta_seconds);
  // Concatenate available telemetry. qBit's `dlspeed` is 0 when paused/seeding,
  // and `eta_seconds` is None for completed/paused — both render as null and
  // are filtered out so we don't show stale "0 B/s · —" lines.
  const telemetry = [speedLabel, etaLabel].filter(Boolean).join(' · ');
  return (
    <div className="rounded-md border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex gap-3">
        <Cover url={grab.book_cover_url} />
        <div className="flex-1 min-w-0">
          <div className="flex items-baseline justify-between gap-3">
            <div className="min-w-0">
              <BookTitle grab={grab} />
              <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">{grab.book_author}</div>
            </div>
            <span className="text-xs text-zinc-500 dark:text-zinc-400 whitespace-nowrap">{stateLabel}</span>
          </div>
          <div className="mt-2 text-xs text-zinc-500 dark:text-zinc-400 truncate" title={grab.release_title}>
            {grab.release_title}{grab.indexer ? ` · ${grab.indexer}` : ''}
          </div>
          {grab.error && grab.error.startsWith('Flagged: ') && (
            <div className="mt-1 text-xs text-amber-700 dark:text-amber-400">{grab.error}</div>
          )}
          <div className="mt-2 h-1.5 rounded-full bg-zinc-100 dark:bg-zinc-800 overflow-hidden">
            <div
              className="h-full bg-teal-500 transition-all"
              style={{ width: pct != null ? `${pct}%` : '0%' }}
            />
          </div>
          <div className="mt-1 flex items-center justify-between gap-3 text-[11px] text-zinc-500 dark:text-zinc-400">
            <span className="truncate">{telemetry || (pct != null ? '' : t('awaiting client info'))}</span>
            <div className="flex items-center gap-2 whitespace-nowrap">
              {client && (
                <a
                  href={client.url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="text-teal-700 underline underline-offset-2 dark:text-teal-400"
                  title={t('Open the {client} Web UI', { client: client.label })}
                >
                  {t('Open in {client} ↗', { client: client.label })}
                </a>
              )}
              <span>{pct != null ? `${pct}%` : ''}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

export function formatSpeed(bytesPerSec) {
  if (!bytesPerSec || bytesPerSec <= 0) return null;
  const units = ['B/s', 'KB/s', 'MB/s', 'GB/s'];
  let v = bytesPerSec;
  let u = 0;
  while (v >= 1024 && u < units.length - 1) {
    v /= 1024;
    u += 1;
  }
  const formatted = v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2);
  return `${formatted} ${units[u]}`;
}

export function formatEta(seconds) {
  if (seconds == null || seconds < 0) return null;
  if (seconds < 60) return t('{n}s left', { n: seconds });
  const m = Math.floor(seconds / 60);
  if (m < 60) return t('{n}m left', { n: m });
  const h = Math.floor(m / 60);
  const remM = m % 60;
  if (h < 24) return remM ? t('{h}h {m}m left', { h, m: remM }) : t('{n}h left', { n: h });
  const d = Math.floor(h / 24);
  return t('{n}d left', { n: d });
}

function ImportedRow({ grab }) {
  return (
    <div className="rounded-md border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex gap-3 items-center">
        <Cover url={grab.book_cover_url} small />
        <div className="flex-1 min-w-0">
          <BookTitle grab={grab} small />
          <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">{grab.book_author}</div>
        </div>
        <div className="text-xs text-zinc-500 dark:text-zinc-400 whitespace-nowrap">
          {timeAgo(grab.imported_at)}
        </div>
      </div>
    </div>
  );
}

function BookTitle({ grab, small }) {
  // Activity rows render the book title across 4 contexts (active, imported,
  // stuck, failed). Centralizing the linking keeps them consistent — link
  // when book_id is present, plain text when not (deleted books, edge
  // cases). truncate + min-w-0 inherits from the parent flex column.
  const text = grab.book_title || t('Unknown book');
  const cls = `${small ? 'text-sm' : ''} text-zinc-900 dark:text-zinc-100 truncate`;
  if (grab.book_id) {
    return (
      <Link
        to={`/books/${grab.book_id}`}
        className={`${cls} hover:text-teal-700 dark:hover:text-teal-300`}
        title={text}
      >
        {text}
      </Link>
    );
  }
  return <div className={cls} title={text}>{text}</div>;
}

function StuckSection({ active, onRemove, onReload }) {
  // Filters the live Active list to grabs older than the stuck threshold,
  // sorted oldest-first. Hidden entirely when no stuck grabs — most
  // libraries will never see this section, which is the point: when it
  // appears, it's a signal the operator should act on.
  const stuck = active
    .filter((g) => {
      if (!g.created_at) return false;
      const ms = Date.now() - new Date(g.created_at).getTime();
      return Number.isFinite(ms) && ms >= STUCK_THRESHOLD_MS;
    })
    .sort((a, b) => new Date(a.created_at) - new Date(b.created_at));

  const [selected, setSelected] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);

  // Drop selections that no longer exist (auto-poll prunes the active
  // list when grabs complete or get removed). Keeps the toolbar from
  // referencing ghost ids after a refresh.
  useEffect(() => {
    const live = new Set(stuck.map((g) => g.id));
    setSelected((prev) => {
      const next = new Set([...prev].filter((id) => live.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [stuck]);

  if (stuck.length === 0) return null;

  function toggleSelected(id) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function bulkRemove() {
    if (selected.size === 0) return;
    const n = selected.size;
    const ok = await confirmAction({
      title: tp(n, 'Remove {n} stuck download?', 'Remove {n} stuck downloads?'),
      body: t('Bindarr stops tracking them and auto-grab can try again. The download client keeps their files.'),
      action: t('Remove {n}', { n }),
    });
    if (!ok) return;
    setBulkBusy(true);
    try {
      const out = await postJSON('/queue/bulk/delete', { grab_ids: [...selected] });
      setSelected(new Set());
      toast(t('Removed {n}', { n: out?.deleted ?? n }));
      await onReload?.();
    } catch (e) {
      toastError(e);
    } finally {
      setBulkBusy(false);
    }
  }

  return (
    <Section
      title={t('Stuck ({n})', { n: stuck.length })}
      subtitle={t("In-flight for over a day — the download client isn't resolving these. Remove to release the slot and let auto-grab try again.")}
    >
      {selected.size > 0 && (
        <div className="mb-2 rounded-md border border-amber-300 bg-amber-50/80 backdrop-blur-sm p-2 flex items-center gap-3 flex-wrap dark:border-amber-700/60 dark:bg-amber-950/60">
          <span className="text-sm text-amber-900 dark:text-amber-100">
            {t('{n} selected', { n: selected.size })}
          </span>
          <button
            onClick={() => setSelected(new Set(stuck.map((g) => g.id)))}
            className="text-xs text-amber-800 hover:text-amber-950 dark:text-amber-200 dark:hover:text-amber-50"
          >
            {t('Select all')}
          </button>
          <button
            onClick={() => setSelected(new Set())}
            className="text-xs text-amber-800 hover:text-amber-950 dark:text-amber-200 dark:hover:text-amber-50"
          >
            {t('Clear')}
          </button>
          <span className="flex-1" />
          <button
            onClick={bulkRemove}
            disabled={bulkBusy}
            className="text-xs px-3 py-1.5 rounded-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50"
          >
            {bulkBusy ? t('Removing…') : t('Remove {n}', { n: selected.size })}
          </button>
        </div>
      )}
      <div className="space-y-2">
        {stuck.map((g) => (
          <StuckRow
            key={g.id}
            grab={g}
            onRemove={() => onRemove(g)}
            selected={selected.has(g.id)}
            onToggleSelect={() => toggleSelected(g.id)}
          />
        ))}
      </div>
    </Section>
  );
}

function StuckRow({ grab, onRemove, selected, onToggleSelect }) {
  const age = ageBadge(grab.created_at);
  const stateLabel = describeState(grab);
  return (
    <div className={`rounded-md border p-3 ${
      selected
        ? 'border-amber-500 bg-amber-100/60 dark:border-amber-500 dark:bg-amber-950/40'
        : 'border-amber-300/60 bg-amber-50/40 dark:border-amber-900/60 dark:bg-amber-950/20'
    }`}>
      <div className="flex gap-3">
        {onToggleSelect && (
          <label className="tap-area self-start mt-2">
            <input
              type="checkbox"
              aria-label={t('Select this stuck grab')}
              checked={selected}
              onChange={onToggleSelect}
              className="accent-amber-600 dark:accent-amber-400"
            />
          </label>
        )}
        <Cover url={grab.book_cover_url} />
        <div className="flex-1 min-w-0">
          <div className="flex items-baseline justify-between gap-2 flex-wrap">
            <div className="min-w-0 flex-1">
              <BookTitle grab={grab} />
            </div>
            {age && (
              <span
                className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm whitespace-nowrap ${age.className}`}
                title={t('Started at {time}', { time: new Date(grab.created_at).toLocaleString() })}
              >
                {age.label}
              </span>
            )}
          </div>
          <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
            {grab.book_author ? `${grab.book_author} · ` : ''}{grab.release_title}
          </div>
          <div className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {stateLabel}
            {grab.indexer ? ` · ${grab.indexer}` : ''}
          </div>
        </div>
        <div className="flex flex-col gap-1.5">
          <button
            onClick={onRemove}
            className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {t('Remove')}
          </button>
        </div>
      </div>
    </div>
  );
}

function FailedList({ failed, bucket, setBucket, onRemove, onRetry }) {
  // Filtering happens in the parent so the visible list and the
  // summary chips stay in sync; rows render through the existing
  // FailedRow component below.
  const visible = bucket
    ? failed.filter((g) => classifyError(g.error || '') === bucket)
    : failed;
  return (
    <div className="space-y-3">
      <FailureSummary failed={failed} bucket={bucket} setBucket={setBucket} />
      {visible.length === 0 ? (
        <Empty
          compact
          title={t('No failures match the {cause} filter.', { cause: ERROR_CATEGORY_LABEL[bucket] })}
          action={{ label: t('Clear the filter'), onClick: () => setBucket(null) }}
        />
      ) : (
        <div className="space-y-2">
          {visible.map((g) => (
            <FailedRow
              key={g.id}
              grab={g}
              onRemove={() => onRemove(g)}
              onRetry={() => onRetry(g.id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function FailureSummary({ failed, bucket, setBucket }) {
  // Buckets each failed grab's error string into one of a few common
  // categories so the operator can spot systemic vs one-off at a glance.
  // Pattern matching is heuristic — designed to surface signal cheaply,
  // not to be exhaustive. Anything we can't classify lands in "other"
  // and stays addressable through the per-row error display below.
  const buckets = {};
  for (const g of failed) {
    const cat = classifyError(g.error || '');
    buckets[cat] = (buckets[cat] || 0) + 1;
  }
  const ordered = Object.entries(buckets).sort((a, b) => b[1] - a[1]);
  if (ordered.length <= 1 && ordered[0]?.[0] === 'other') {
    // Pure noise — every error fell into "other". Skip the summary
    // because it would just say "N other" without adding signal.
    return null;
  }
  return (
    <div className="rounded-md border border-zinc-200 bg-zinc-50/60 p-2 dark:border-zinc-800 dark:bg-zinc-900/50">
      <div className="text-xs text-zinc-500 dark:text-zinc-400 mb-1.5 flex items-center gap-2">
        <span>{t('By cause')}</span>
        {bucket && (
          <button
            onClick={() => setBucket(null)}
            className="text-zinc-500 hover:text-zinc-900 underline dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            {t('Clear filter')}
          </button>
        )}
      </div>
      <div className="flex flex-wrap gap-1.5">
        {ordered.map(([cat, count]) => {
          const active = bucket === cat;
          return (
            <button
              key={cat}
              onClick={() => setBucket(active ? null : cat)}
              className={`text-[11px] px-2 py-0.5 rounded-sm transition ${ERROR_CATEGORY_CLS[cat] || ERROR_CATEGORY_CLS.other} ${active ? 'ring-2 ring-offset-1 ring-zinc-500 dark:ring-zinc-400 dark:ring-offset-zinc-950' : 'hover:opacity-80'}`}
              title={`${ERROR_CATEGORY_HELP[cat]}\n${t('Click to filter')}`}
            >
              <span className="tabular-nums">{count}</span> {ERROR_CATEGORY_LABEL[cat]}
            </button>
          );
        })}
      </div>
    </div>
  );
}

const ERROR_CATEGORY_LABEL = labels({
  auth: N('auth (401/403)'),
  timeout: N('timeout'),
  network: N('network'),
  not_found: N('release missing'),
  download_client: N('download client'),
  pipeline: N('import pipeline'),
  other: N('other'),
});

const ERROR_CATEGORY_HELP = labels({
  auth: N('Indexer or download client rejected credentials — check API keys / login'),
  timeout: N('Provider response timed out — usually transient'),
  network: N('Connection refused / DNS / TLS — check the integration is reachable'),
  not_found: N('Release URL or magnet returned 404 — gone from indexer'),
  download_client: N('The download client (qBittorrent, SABnzbd, ...) rejected or lost the download'),
  pipeline: N('Import pipeline failure (file move/copy/permissions)'),
  other: N('Errors that didn\'t match a known pattern'),
});

const ERROR_CATEGORY_CLS = {
  auth: 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-200',
  timeout: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200',
  network: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200',
  not_found: 'bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300',
  download_client: 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-200',
  pipeline: 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-200',
  other: 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300',
};

// Download clients with a web page to link to (aria2 and the blackhole folders have none).
export const CLIENT_LABELS = {
  qbittorrent: 'qBittorrent',
  deluge: 'Deluge',
  transmission: 'Transmission',
  sabnzbd: 'SABnzbd',
  nzbget: 'NZBGet',
  rtorrent: 'rTorrent',
  flood: 'Flood',
  download_station: 'Download Station',
};

export function classifyError(err) {
  const e = (err || '').toLowerCase();
  if (!e) return 'other';
  if (/\b(401|403)\b|unauthori[sz]ed|authentication failed|api key/.test(e)) return 'auth';
  if (/timeout|timed out/.test(e)) return 'timeout';
  if (/connection (refused|reset|aborted)|name resolution|ssl|tls|dns/.test(e)) return 'network';
  if (/\b404\b|not found|gone/.test(e)) return 'not_found';
  if (/qbittorrent|deluge|transmission|sabnzbd|nzbget|rtorrent|flood|download station|aria2|blackhole|download client/.test(e)) return 'download_client';
  if (/import|hardlink|copy|move|permission|disk/.test(e)) return 'pipeline';
  return 'other';
}

function FailedRow({ grab, onRemove, onRetry }) {
  const canRetry = !!grab.info_hash;
  const age = ageBadge(grab.created_at);
  return (
    <div className="rounded-md border border-red-300/60 bg-red-50/40 p-3 dark:border-red-900/60 dark:bg-red-950/20">
      <div className="flex gap-3">
        <Cover url={grab.book_cover_url} />
        <div className="flex-1 min-w-0">
          <div className="flex items-baseline justify-between gap-2 flex-wrap">
            <div className="min-w-0 flex-1">
              <BookTitle grab={grab} />
            </div>
            {age && (
              <span
                className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm whitespace-nowrap ${age.className}`}
                title={t('Failed at {time}', { time: new Date(grab.created_at).toLocaleString() })}
              >
                {age.label}
              </span>
            )}
          </div>
          <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
            {grab.book_author ? `${grab.book_author} · ` : ''}{grab.release_title}
          </div>
          <div className="mt-1 text-xs text-red-700 dark:text-red-300 break-words">{grab.error}</div>
        </div>
        <div className="flex flex-col gap-1.5">
          <button
            onClick={onRetry}
            disabled={!canRetry}
            title={canRetry ? t('Re-attempt import via the download client') : t('No info_hash — use Manual import')}
            className="text-xs px-2 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
          >
            {t('Retry')}
          </button>
          <button
            onClick={onRemove}
            className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {t('Remove')}
          </button>
        </div>
      </div>
    </div>
  );
}

// Age badge with a heat scale: <1d neutral, 1d-1w amber, >1w red. Picks
// the most actionable failures out of the list at a glance.
function ageBadge(iso) {
  if (!iso) return null;
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) return null;
  const s = Math.floor(ms / 1000);
  let label;
  if (s < 60) label = t('just now');
  else if (s < 3600) label = t('{n}m', { n: Math.floor(s / 60) });
  else if (s < 86400) label = t('{n}h', { n: Math.floor(s / 3600) });
  else label = t('{n}d', { n: Math.floor(s / 86400) });
  let className = 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300';
  if (s >= 7 * 86400) {
    className = 'bg-red-200 text-red-800 dark:bg-red-900/60 dark:text-red-200';
  } else if (s >= 86400) {
    className = 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200';
  }
  return { label, className };
}

function Cover({ url, small }) {
  const cls = small ? 'w-8 h-12' : 'w-12 h-16';
  if (url) return <img src={imageSrc(url)} alt="" className={`${cls} object-cover rounded-xs shrink-0`} />;
  return <div className={`${cls} bg-zinc-100 dark:bg-zinc-800 rounded-xs shrink-0`} />;
}

function describeState(grab) {
  if (grab.status === 'importing') return t('Importing…');
  if (!grab.client_state) return t('Awaiting client');
  // qBittorrent state strings → friendly labels
  const map = {
    downloading: t('Downloading'),
    stalledDL: t('Stalled'),
    pausedDL: t('Paused'),
    stoppedDL: t('Stopped'),
    queuedDL: t('Queued'),
    metaDL: t('Fetching metadata'),
    checkingDL: t('Checking'),
    forcedDL: t('Downloading'),
    uploading: t('Seeding'),
    stalledUP: t('Seeding (stalled)'),
    pausedUP: t('Complete (paused)'),
    stoppedUP: t('Complete (stopped)'),
    queuedUP: t('Seeding (queued)'),
    checkingUP: t('Checking'),
    forcedUP: t('Seeding'),
    error: t('Error'),
    moving: t('Moving'),
    allocating: t('Allocating'),
    // Usenet clients and blackhole folders
    completed: t('Complete'),
    processing: t('Unpacking'),
  };
  return map[grab.client_state] || grab.client_state;
}

