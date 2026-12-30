import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { getJSON, postJSON, imageSrc } from '../api.js';
import { confirmAction, toast, toastError } from '../feedback.js';
import { usePageTitle } from '../usePageTitle.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import BookDrawer from '../components/BookDrawer.jsx';
import { Check, Square } from 'lucide-react';
import { N, labels, t, tp } from '../i18n.js';

const STATUS_LABELS = labels({
  grabbed: N('Grabbed'),
  importing: N('Importing'),
  imported: N('Imported'),
  failed: N('Failed'),
});

// Grab.format as shown on a row (the codes stay as they are).
const FORMAT_LABELS = labels({
  ebook: N('ebook'),
  audiobook: N('audiobook'),
  comic: N('comic'),
  magazine: N('magazine'),
  manga: N('manga'),
});

const STATUS_CLS = {
  grabbed: 'text-zinc-700 bg-zinc-100 dark:text-zinc-200 dark:bg-zinc-800',
  importing: 'text-zinc-700 bg-zinc-100 dark:text-zinc-200 dark:bg-zinc-800',
  imported: 'text-teal-800 bg-teal-100 dark:text-teal-300 dark:bg-teal-900/50',
  failed: 'text-red-800 bg-red-100 dark:text-red-300 dark:bg-red-900/40',
};

const SINCE_OPTIONS = [
  { value: '', label: N('All time') },
  { value: '24h', label: N('Last 24 hours') },
  { value: '7d', label: N('Last 7 days') },
  { value: '30d', label: N('Last 30 days') },
];

function sinceParam(value) {
  if (!value) return null;
  const now = new Date();
  if (value === '24h') return new Date(now.getTime() - 86400_000).toISOString();
  if (value === '7d') return new Date(now.getTime() - 7 * 86400_000).toISOString();
  if (value === '30d') return new Date(now.getTime() - 30 * 86400_000).toISOString();
  return null;
}

export default function History() {
  usePageTitle(t('History'));
  // Users browse read-only: no select, Retry or Delete.
  const admin = useIsAdmin();
  const [searchParams, setSearchParams] = useSearchParams();
  const scope = useMemo(() => {
    // URL-driven scope filter — exactly one of author_id / series_id /
    // book_id, set by deep-links from RecentActivity. Lets the operator
    // share a "history filtered to this author" link.
    if (searchParams.get('author_id')) {
      return { kind: 'author', id: parseInt(searchParams.get('author_id'), 10) };
    }
    if (searchParams.get('series_id')) {
      return { kind: 'series', id: parseInt(searchParams.get('series_id'), 10) };
    }
    if (searchParams.get('book_id')) {
      return { kind: 'book', id: parseInt(searchParams.get('book_id'), 10) };
    }
    return null;
  }, [searchParams]);
  const [scopeName, setScopeName] = useState(null);

  // null until the first answer: placeholders, not "No history yet".
  const [rows, setRows] = useState(null);
  const [stats, setStats] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [statusFilter, setStatusFilter] = useState('');
  const [sinceWindow, setSinceWindow] = useState('');
  const [indexerFilter, setIndexerFilter] = useState('');
  const PAGE_SIZE = 200;
  const [page, setPage] = useState(0);
  const [activeBook, setActiveBook] = useState(null);
  const [activeFormat, setActiveFormat] = useState('ebook');
  const [selected, setSelected] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(null); // 'delete' | 'retry' | null

  function toggleSelected(id) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  // ESC clears selection if no overlay/dialog is consuming it.
  useEffect(() => {
    function onKey(e) {
      // The confirm dialog takes its own Esc.
      if (e.key === 'Escape' && selected.size > 0 && !activeBook && !document.querySelector('[role="alertdialog"], [role="dialog"]')) {
        setSelected(new Set());
      }
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [selected.size, activeBook]);

  async function bulkAction(kind) {
    if (selected.size === 0) return;
    if (kind === 'delete') {
      const n = selected.size;
      const ok = await confirmAction({
        title: tp(n, 'Delete {n} history event?', 'Delete {n} history events?'),
        body: t('They’re taken off History for good. Books and files in your library aren’t touched.'),
        action: t('Delete'),
      });
      if (!ok) return;
    }
    setBulkBusy(kind);
    try {
      const path = kind === 'delete' ? '/queue/bulk/delete' : '/queue/bulk/retry';
      const result = await postJSON(path, { grab_ids: [...selected] });
      if (kind === 'retry' && result?.errors?.length > 0) toast.error(summarizeBulk({ kind, result }));
      else toast(summarizeBulk({ kind, result }));
      setSelected(new Set());
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setBulkBusy(null);
    }
  }

  // Only FAILED rows can retry — disable Retry when the selection has
  // none. Selecting non-failed rows alongside failed ones is fine; the
  // backend silently skips ineligible rows.
  const hasFailedSelected = useMemo(
    () => (rows || []).some((r) => selected.has(r.id) && r.status === 'failed'),
    [rows, selected],
  );

  const since = useMemo(() => sinceParam(sinceWindow), [sinceWindow]);

  // Build the indexer dropdown from rows actually present in the
  // current window, sorted alphabetically. Client-side filter — keeps
  // server query identical to before, and the dropdown reflects what's
  // visible (status + since combined). "(none)" buckets indexer=null
  // rows so the operator can find manually-added grabs.
  const indexerOptions = useMemo(() => {
    const set = new Set();
    let hasNull = false;
    for (const r of rows || []) {
      if (r.indexer) set.add(r.indexer);
      else hasNull = true;
    }
    const out = [...set].sort((a, b) => a.localeCompare(b));
    if (hasNull) out.push('');
    return out;
  }, [rows]);

  const visibleRows = useMemo(() => {
    const all = rows || [];
    if (!indexerFilter) return all;
    if (indexerFilter === '__none') return all.filter((r) => !r.indexer);
    return all.filter((r) => r.indexer === indexerFilter);
  }, [rows, indexerFilter]);

  async function openRow(row) {
    // Fetch the real book through the matching format endpoint so the
    // drawer renders against actual want_*/has_*/status state rather
    // than a synthetic shape inferred from the history row.
    const path = formatPath(row.format);
    try {
      const book = await getJSON(`${path}/${row.book_id}`);
      setActiveFormat(row.format);
      setActiveBook(book);
    } catch (e) {
      toastError(e);
    }
  }

  async function load() {
    try {
      const params = new URLSearchParams();
      if (statusFilter) params.set('status', statusFilter);
      if (since) params.set('since', since);
      if (scope) params.set(`${scope.kind}_id`, String(scope.id));
      params.set('limit', String(PAGE_SIZE));
      params.set('offset', String(page * PAGE_SIZE));
      const [rowsRes, statsRes] = await Promise.all([
        getJSON(`/history?${params.toString()}`),
        getJSON(`/history/stats${since ? `?since=${encodeURIComponent(since)}` : ''}`),
      ]);
      setRows(rowsRes);
      setStats(statsRes);
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      // A failed reload (filter change, paging) keeps the rows on screen.
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  function retryLoad() {
    setLoadError(null);
    load();
  }

  const filtering = !!(statusFilter || sinceWindow || scope);
  function clearFilters() {
    setStatusFilter('');
    setSinceWindow('');
    setIndexerFilter('');
    if (scope) clearScope();
  }

  // Whenever filters change, reset to page 0 — operators expect
  // "newer filter, fresh top of results" not "I'm still on page 4 of
  // the old filter."
  useEffect(() => {
    setPage(0);
  }, [statusFilter, sinceWindow, scope?.kind, scope?.id]);

  // Resolve the scope's display name for the pill. Best-effort —
  // failures fall back to a generic label so the pill still tells
  // the operator the URL is filtering.
  useEffect(() => {
    if (!scope) {
      setScopeName(null);
      return;
    }
    let cancelled = false;
    const path =
      scope.kind === 'author' ? `/authors/${scope.id}`
      : scope.kind === 'series' ? `/series/${scope.id}`
      : `/books/${scope.id}`;
    getJSON(path)
      .then((data) => {
        if (cancelled) return;
        setScopeName(data.title || data.name || `#${scope.id}`);
      })
      .catch(() => { if (!cancelled) setScopeName(`#${scope.id}`); });
    return () => { cancelled = true; };
  }, [scope?.kind, scope?.id]);

  function clearScope() {
    const next = new URLSearchParams(searchParams);
    next.delete('author_id');
    next.delete('series_id');
    next.delete('book_id');
    setSearchParams(next);
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, sinceWindow, scope?.kind, scope?.id, page]);

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('History')}</h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              {t('Everything Bindarr grabbed and imported, newest first.')}
            </p>
          </div>
          {stats && (
            <div className="text-sm tabular-nums text-zinc-700 dark:text-zinc-300">
              {tp(stats.total, '{n} event', '{n} events')}
            </div>
          )}
        </div>

        {scope && (
          <div className="flex items-center gap-2 text-xs">
            <span className="px-2.5 py-1 rounded-full bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300">
              {(() => {
                const name = <span className="font-semibold">{scopeName || `#${scope.id}`}</span>;
                if (scope.kind === 'author') return t('Scoped to author: {name}', { name });
                if (scope.kind === 'series') return t('Scoped to series: {name}', { name });
                return t('Scoped to book: {name}', { name });
              })()}
            </span>
            <button
              onClick={clearScope}
              className="text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Show all history')}
            </button>
            <span className="text-zinc-500 dark:text-zinc-400">
              · {t('the counts are for the whole library')}
            </span>
          </div>
        )}

        <div className="flex flex-wrap gap-1.5">
          <StatusPill label={t('All')} value="" active={statusFilter} onClick={setStatusFilter} count={stats?.total} />
          {Object.entries(STATUS_LABELS).map(([key, label]) => (
            <StatusPill
              key={key}
              label={label}
              value={key}
              active={statusFilter}
              onClick={setStatusFilter}
              count={stats?.counts?.[key]}
            />
          ))}
          <span className="flex-1" />
          <IndexerFilter
            value={indexerFilter}
            onChange={setIndexerFilter}
            indexers={indexerOptions}
          />
          <select
            value={sinceWindow}
            onChange={(e) => setSinceWindow(e.target.value)}
            aria-label={t('Period')}
            className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
          >
            {SINCE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>{t(opt.label)}</option>
            ))}
          </select>
        </div>
      </div>

      {admin && selected.size > 0 && (
        <div className="sticky top-2 z-10 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
          <span className="text-sm text-teal-900 dark:text-teal-100">
            {tp(selected.size, '{n} selected', '{n} selected')}
          </span>
          <button
            onClick={() => setSelected(new Set(visibleRows.map((r) => r.id)))}
            className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
          >
            {t('Select all visible')}
          </button>
          <button
            onClick={() => setSelected(new Set())}
            className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
          >
            {t('Clear')}
          </button>
          <span className="flex-1" />
          <button
            onClick={() => bulkAction('retry')}
            disabled={bulkBusy !== null || !hasFailedSelected}
            title={hasFailedSelected ? t('Retry failed grabs in selection (others skip)') : t('Selection has no failed grabs')}
            className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-100 disabled:opacity-50 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-900/50"
          >
            {bulkBusy === 'retry' ? t('Retrying…') : t('Retry')}
          </button>
          <button
            onClick={() => bulkAction('delete')}
            disabled={bulkBusy !== null}
            className="text-xs px-3 py-1.5 rounded-sm text-red-700 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/40"
          >
            {bulkBusy === 'delete' ? t('Deleting…') : t('Delete')}
          </button>
        </div>
      )}

      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load history.')} />
      ) : rows === null ? (
        <Loading shape="rows" count={8} label={t('Loading history')} />
      ) : rows.length === 0 && (filtering || page > 0) ? (
        <Empty compact title={t('No history matches this filter.')} action={{ label: t('Clear the filter'), onClick: clearFilters }} />
      ) : rows.length === 0 ? (
        <Empty title={t('No history yet.')} action={{ to: '/wanted', label: t('Go to Wanted') }}>
          {t('Every grab and import shows here, newest first, once Bindarr starts finding wanted books.')}
        </Empty>
      ) : visibleRows.length === 0 ? (
        <Empty compact title={t('No history matches this indexer.')} action={{ label: t('Show all indexers'), onClick: () => setIndexerFilter('') }} />
      ) : (
        <div className="space-y-1.5">
          {visibleRows.map((r) => (
            <HistoryRow
              key={r.id}
              row={r}
              onOpen={() => openRow(r)}
              selected={admin && selected.has(r.id)}
              onToggleSelect={admin ? () => toggleSelected(r.id) : undefined}
            />
          ))}
        </div>
      )}

      {/* Pagination — Prev/Next anchored at the bottom of the list.
          Next disables when the response is short (server returned fewer
          than PAGE_SIZE rows, so there's nothing past this offset).
          Prev disables on page 0. */}
      {rows && (page > 0 || rows.length === PAGE_SIZE) && (
        <div className="flex items-center justify-between gap-3 pt-2">
          <button
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={page === 0}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-40 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            ← {t('Previous')}
          </button>
          <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
            {t('Page {n}', { n: page + 1 })}
          </span>
          <button
            onClick={() => setPage((p) => p + 1)}
            disabled={rows.length < PAGE_SIZE}
            title={rows.length < PAGE_SIZE ? t('No more events past this page') : ''}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-40 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {t('Next')} →
          </button>
        </div>
      )}

      <BookDrawer
        book={activeBook}
        format={activeFormat}
        pathPrefix={formatPath(activeFormat)}
        onChange={(next) => {
          if (next && next.id) setActiveBook(next);
          load();
        }}
        onClose={() => setActiveBook(null)}
      />
    </div>
  );
}

function IndexerFilter({ value, onChange, indexers }) {
  // Hidden when there's only one indexer (or none) — no signal to add
  // for a single-source library. The "(none)" option uses the sentinel
  // '__none' value because Prowlarr's empty-string row is also a real
  // value we'd want to filter on if it ever showed up; keeping the
  // sentinel distinct avoids ambiguity.
  if (indexers.length <= 1) return null;
  const showNone = indexers.includes('');
  const real = indexers.filter((i) => i !== '');
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      title={t('Filter by indexer')}
      aria-label={t('Filter by indexer')}
      className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
    >
      <option value="">{t('All indexers')}</option>
      {real.map((i) => <option key={i} value={i}>{i}</option>)}
      {showNone && <option value="__none">{t('(none)')}</option>}
    </select>
  );
}

function StatusPill({ label, value, active, onClick, count }) {
  const isActive = active === value;
  return (
    <button
      onClick={() => onClick(value)}
      className={`text-xs px-2.5 py-1 rounded-full border transition ${
        isActive
          ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
          : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
      }`}
    >
      {label}
      {typeof count === 'number' && <span className="ml-1">{count}</span>}
    </button>
  );
}

function HistoryRow({ row, onOpen, selected, onToggleSelect }) {
  const status = row.status;
  const ts = new Date(row.event_at);
  const ringCls = selected
    ? 'ring-2 ring-teal-500 dark:ring-teal-400 border-teal-500 dark:border-teal-400'
    : 'border-zinc-200 dark:border-zinc-800 hover:border-teal-500 dark:hover:border-teal-400';
  return (
    <div
      onClick={onOpen}
      className={`flex items-center gap-3 rounded-md border bg-white px-3 py-2 cursor-pointer dark:bg-zinc-900 transition ${ringCls}`}
    >
      {onToggleSelect && (
      <button
        onClick={(e) => { e.stopPropagation(); onToggleSelect(); }}
        title={selected ? t('Deselect') : t('Select')}
        className={`p-1 rounded-sm transition shrink-0 ${
          selected
            ? 'bg-teal-600/90 text-white hover:bg-teal-700/90 dark:bg-teal-600/90 dark:hover:bg-teal-700/90'
            : 'text-zinc-500 hover:text-zinc-700 dark:text-zinc-400 dark:hover:text-zinc-200'
        }`}
      >
        <CheckIcon checked={selected} />
      </button>
      )}
      <Cover url={row.book_cover_url} />
      <div className="flex-1 min-w-0">
        <div className="flex items-baseline gap-2 flex-wrap">
          {row.book_id ? (
            <Link
              to={`/books/${row.book_id}`}
              onClick={(e) => e.stopPropagation()}
              className="text-sm text-zinc-900 dark:text-zinc-100 truncate hover:text-teal-700 dark:hover:text-teal-300"
              title={row.book_title || '?'}
            >
              {row.book_title || t('Unknown book')}
            </Link>
          ) : (
            <span className="text-sm text-zinc-900 dark:text-zinc-100 truncate" title={row.book_title || '?'}>
              {row.book_title || t('Unknown book')}
            </span>
          )}
          <span className="text-xs text-zinc-500 dark:text-zinc-400 truncate">{row.book_author}</span>
          <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${STATUS_CLS[status] || ''}`}>
            {STATUS_LABELS[status] || status}
          </span>
        </div>
        <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate" title={row.release_title}>
          {FORMAT_LABELS[row.format] || row.format} · {row.release_title || '—'}
          {row.indexer ? ` · ${row.indexer}` : ''}
        </div>
        {row.error && (
          <div className="mt-0.5 text-xs text-red-600 dark:text-red-400 truncate" title={row.error}>
            {row.error}
          </div>
        )}
      </div>
      <time className="text-xs text-zinc-500 dark:text-zinc-400 whitespace-nowrap" title={ts.toLocaleString()}>
        {timeAgo(ts)}
      </time>
    </div>
  );
}

function CheckIcon({ checked }) {
  return checked
    ? <Check size={14} strokeWidth={3} aria-hidden="true" />
    : <Square size={14} aria-hidden="true" />;
}

function summarizeBulk({ kind, result }) {
  if (kind === 'delete') {
    return tp(result.deleted, 'Deleted {n} event.', 'Deleted {n} events.');
  }
  if (kind === 'retry') {
    const vars = { retried: result.retried, skipped: result.skipped };
    const errorCount = result.errors?.length || 0;
    const errors = tp(errorCount, '{n} error', '{n} errors');
    if (result.skipped > 0 && errorCount > 0) return t('Retried {retried}, skipped {skipped}, {errors}.', { ...vars, errors });
    if (result.skipped > 0) return t('Retried {retried}, skipped {skipped}.', vars);
    if (errorCount > 0) return t('Retried {retried}, {errors}.', { ...vars, errors });
    return t('Retried {retried}.', vars);
  }
  return JSON.stringify(result);
}

function Cover({ url }) {
  if (url) return <img src={imageSrc(url)} alt="" className="w-8 h-12 object-cover rounded-xs shrink-0" />;
  return <div className="w-8 h-12 bg-zinc-100 dark:bg-zinc-800 rounded-xs shrink-0" />;
}

function formatPath(format) {
  return ({ ebook: '/ebooks', audiobook: '/audiobooks', comic: '/comics', magazine: '/magazines', manga: '/manga' })[format] || '/ebooks';
}

function timeAgo(date) {
  const ms = Date.now() - date.getTime();
  const s = Math.floor(ms / 1000);
  if (s < 60) return t('just now');
  const m = Math.floor(s / 60);
  if (m < 60) return tp(m, '{n}m ago', '{n}m ago');
  const h = Math.floor(m / 60);
  if (h < 24) return tp(h, '{n}h ago', '{n}h ago');
  const d = Math.floor(h / 24);
  if (d < 30) return tp(d, '{n}d ago', '{n}d ago');
  const months = Math.floor(d / 30);
  return tp(months, '{n}mo ago', '{n}mo ago');
}
