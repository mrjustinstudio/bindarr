import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { getJSON, patchJSON, postJSON } from '../api.js';
import { formatBytes } from '../format.js';
import { usePageTitle } from '../usePageTitle.js';
import { toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import { LoaderCircle, RefreshCcw, RefreshCw } from 'lucide-react';
import PageToolbar, { ToolbarAction } from '../components/PageToolbar.jsx';
import { N, t, tp } from '../i18n.js';

const SORT_OPTIONS = [
  ['name', N('Name A→Z')],
  ['books_desc', N('Most books')],
  ['size_desc', N('Largest on disk')],
  ['stalest', N('Stalest first')],
];

export default function Authors() {
  usePageTitle(t('Authors'));
  // Users browse read-only: no refresh, select, monitor or rename.
  const admin = useIsAdmin();
  // null until the first load answers: placeholders, not "No authors yet".
  const [authors, setAuthors] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('name');
  const [refreshing, setRefreshing] = useState(false);
  // Per-row state: { [authorId]: 'busy' }. Results and errors are toasts.
  const [rowState, setRowState] = useState({});
  // Multi-select state for bulk-monitor toolbar. Set of author ids;
  // empty set = no toolbar shown. ESC clears.
  const [selected, setSelected] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const filterRef = useRef(null);

  // "/" focuses the filter input — matches the Wanted page shortcut.
  // Skip when an input/textarea is already focused so it doesn't
  // intercept characters mid-typing.
  useEffect(() => {
    function isTyping(target) {
      if (!target) return false;
      const tag = target.tagName;
      return tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable;
    }
    function onKey(e) {
      if (e.key === '/' && !isTyping(e.target)) {
        e.preventDefault();
        filterRef.current?.focus();
        return;
      }
      // ESC clears multi-select (matches Wanted/History pattern).
      if (e.key === 'Escape' && selected.size > 0 && !isTyping(e.target)) {
        setSelected(new Set());
      }
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [selected.size]);

  function toggleSelected(id) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function bulkSetMonitored(monitored) {
    if (selected.size === 0) return;
    setBulkBusy(true);
    try {
      const result = await postJSON('/authors/bulk/monitor', {
        author_ids: [...selected],
        monitored,
      });
      const counts = { updated: result.updated, requested: result.requested };
      toast(monitored ? t('Monitored {updated} of {requested}.', counts) : t('Unmonitored {updated} of {requested}.', counts));
      setSelected(new Set());
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setBulkBusy(false);
    }
  }

  async function refreshOne(author) {
    setRowState((s) => ({ ...s, [author.id]: 'busy' }));
    try {
      await postJSON(`/authors/${author.id}/refresh`, {});
      toast(t('Refreshed {name}.', { name: author.name }));
      // Always reload after a successful refresh — picks up newly added
      // books *and* the bumped last_refreshed_at on this row, even when
      // the refresh was a no-op.
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setRowState((s) => {
        const next = { ...s };
        delete next[author.id];
        return next;
      });
    }
  }

  const monitoredCount = (authors || []).filter((a) => a.monitored).length;

  async function refreshAll(staleOnly = false) {
    setRefreshing(true);
    try {
      const path = staleOnly ? '/system/discovery/run-stale' : '/system/loops/discovery/run';
      const result = await postJSON(path, {});
      if (result?.skipped) toast.info(summarizeRefresh(result));
      else toast(summarizeRefresh(result));
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setRefreshing(false);
    }
  }

  // A failed first load shows the error card; a failed reload keeps the
  // list on screen and says so in a toast.
  async function load() {
    try {
      setAuthors(await getJSON('/authors'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  function retryLoad() {
    setLoadError(null);
    load();
  }

  useEffect(() => {
    load();
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const all = authors || [];
    const base = q
      ? all.filter((a) => a.name.toLowerCase().includes(q))
      : all;
    // Sort secondary key is always name asc so ties resolve stably.
    if (sort === 'books_desc') {
      return [...base].sort((a, b) =>
        b.book_count - a.book_count || a.name.localeCompare(b.name),
      );
    }
    if (sort === 'size_desc') {
      return [...base].sort((a, b) =>
        (b.size_bytes || 0) - (a.size_bytes || 0) || a.name.localeCompare(b.name),
      );
    }
    if (sort === 'stalest') {
      // null (never refreshed) sorts ahead of any timestamp — those
      // rows need attention most. Within each bucket, oldest first;
      // alphabetical secondary so ties resolve stably.
      return [...base].sort((a, b) => {
        const at = a.last_refreshed_at ? new Date(a.last_refreshed_at).getTime() : null;
        const bt = b.last_refreshed_at ? new Date(b.last_refreshed_at).getTime() : null;
        if (at === null && bt === null) return a.name.localeCompare(b.name);
        if (at === null) return -1;
        if (bt === null) return 1;
        return at - bt || a.name.localeCompare(b.name);
      });
    }
    return [...base].sort((a, b) => a.name.localeCompare(b.name));
  }, [authors, query, sort]);

  async function toggleMonitor(author) {
    try {
      const next = await patchJSON(`/authors/${author.id}`, { monitored: !author.monitored });
      setAuthors((as) => (as || []).map((a) => (a.id === author.id ? next : a)));
    } catch (e) {
      toastError(e);
    }
  }

  return (
    <div className="space-y-4 max-w-3xl">
      <div className="flex items-baseline justify-between gap-3 flex-wrap">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {authors === null ? '\u00a0' : tp(authors.length, '{n} author', '{n} authors')}
          {monitoredCount > 0 && (
            <span className="ml-1 text-zinc-500 dark:text-zinc-400">
              {t('· {n} monitored', { n: monitoredCount })}
            </span>
          )}
        </p>
        {admin && (
        <PageToolbar
          label={t('Author actions')}
          actions={<>
            <ToolbarAction
              icon={RefreshCw}
              label={t('Refresh stale')}
              onClick={() => refreshAll(true)}
              busy={refreshing}
              disabled={monitoredCount === 0}
              title={monitoredCount === 0 ? t('No monitored authors to refresh') : t('Refresh only monitored authors and series that haven\'t been refreshed in 7+ days (or never)')}
            />
            <ToolbarAction
              icon={RefreshCcw}
              label={t('Refresh all')}
              onClick={() => refreshAll(false)}
              busy={refreshing}
              disabled={monitoredCount === 0}
              title={monitoredCount === 0 ? t('No monitored authors to refresh') : t('Run a discovery sweep across all monitored authors and series')}
            />
          </>}
        />
        )}
      </div>

      <div className="flex items-center gap-3 flex-wrap">
        <input
          ref={filterRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t('Filter authors… ( / )')}
          className="flex-1 min-w-[min(200px,100%)] max-w-md px-4 py-2 rounded-md bg-white border border-zinc-300 placeholder-zinc-400 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-900 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <label className="flex items-center gap-2 text-sm">
          <span className="text-xs uppercase tracking-wide text-zinc-500 dark:text-zinc-400">{t('Sort')}</span>
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
          >
            {SORT_OPTIONS.map(([v, label]) => (
              <option key={v} value={v}>{t(label)}</option>
            ))}
          </select>
        </label>
      </div>

      {admin && selected.size > 0 && (
        <div className="sticky top-2 z-10 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
          <span className="text-sm text-teal-900 dark:text-teal-100">
            {t('{n} selected', { n: selected.size })}
          </span>
          <button
            onClick={() => setSelected(new Set(filtered.map((a) => a.id)))}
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
            onClick={() => bulkSetMonitored(true)}
            disabled={bulkBusy}
            className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-100 disabled:opacity-50 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-900/50"
          >
            {bulkBusy ? t('Working…') : t('Monitor')}
          </button>
          <button
            onClick={() => bulkSetMonitored(false)}
            disabled={bulkBusy}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 disabled:cursor-not-allowed dark:border-zinc-600 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            {t('Unmonitor')}
          </button>
        </div>
      )}

      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load your authors.')} />
      ) : authors === null ? (
        <Loading shape="rows" label={t('Loading authors')} />
      ) : authors.length === 0 ? (
        <Empty title={t('No authors yet.')} action={admin ? { to: '/ebooks', label: t('Add a book') } : undefined}>
          {t('Authors come from the books you add: add a book and its author shows up here.')}
        </Empty>
      ) : filtered.length === 0 ? (
        <Empty compact title={t('No authors match this filter.')} action={{ label: t('Clear the filter'), onClick: () => setQuery('') }} />
      ) : (
        <>
        {/* Mobile: stacked cards. Tablet+: the existing table. The
            full-width data shape (name, books count, size, freshness,
            monitored toggle, refresh) collapses to a card with the
            same affordances minus column alignment. */}
        <div className="md:hidden space-y-2">
          {filtered.map((a) => (
            <div
              key={a.id}
              className={`rounded-lg border p-3 ${
                selected.has(a.id)
                  ? 'border-teal-300 bg-teal-50/60 dark:border-teal-700/60 dark:bg-teal-950/40'
                  : 'border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900'
              }`}
            >
              <div className="flex items-center gap-3">
                {admin && (
                <label className="tap-area">
                  <input
                    type="checkbox"
                    aria-label={t('Select {name}', { name: a.name })}
                    checked={selected.has(a.id)}
                    onChange={() => toggleSelected(a.id)}
                    className="accent-teal-600 dark:accent-teal-400 w-5 h-5 shrink-0"
                  />
                </label>
                )}
                <div className="flex-1 min-w-0">
                  <NameCell
                    author={a}
                    onRenamed={(updated) => setAuthors((rows) => rows.map((row) => (row.id === a.id ? { ...row, ...updated } : row)))}
                    readOnly={!admin}
                  />
                </div>
                {admin && (
                <button
                  onClick={() => toggleMonitor(a)}
                  role="switch"
                  aria-checked={a.monitored}
                  className={`relative inline-flex h-6 w-11 rounded-full transition-colors shrink-0 ${
                    a.monitored
                      ? 'bg-teal-600 dark:bg-teal-500'
                      : 'bg-zinc-300 dark:bg-zinc-700'
                  }`}
                  aria-label={a.monitored ? t('Unmonitor') : t('Monitor')}
                >
                  <span
                    className={`inline-block h-5 w-5 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
                      a.monitored ? 'translate-x-[22px]' : 'translate-x-0.5'
                    }`}
                  />
                </button>
                )}
              </div>
              <div className="mt-1.5 flex items-center justify-between text-xs text-zinc-500 dark:text-zinc-400">
                <span className="tabular-nums">
                  {tp(a.book_count, '{n} book', '{n} books')}
                  {a.size_bytes ? ` · ${formatBytes(a.size_bytes)}` : ''}
                </span>
                <span className="flex items-center gap-2">
                  <RefreshAge iso={a.last_refreshed_at} />
                  {admin && (
                  <RowRefreshButton
                    state={rowState[a.id]}
                    onClick={() => refreshOne(a)}
                    label={t("Refresh this author's bibliography")}
                  />
                  )}
                </span>
              </div>
            </div>
          ))}
        </div>

        <div className="hidden md:block overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
          <table className="min-w-full text-sm">
            <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
              <tr>
                {admin && (
                <th className="px-2 py-2 w-8">
                  <label className="tap-area">
                    <input
                      type="checkbox"
                      aria-label={t('Select all visible authors')}
                      checked={filtered.length > 0 && filtered.every((a) => selected.has(a.id))}
                      onChange={(e) => {
                        if (e.target.checked) {
                          setSelected(new Set(filtered.map((a) => a.id)));
                        } else {
                          setSelected(new Set());
                        }
                      }}
                      className="accent-teal-600 dark:accent-teal-400"
                    />
                  </label>
                </th>
                )}
                <th className="px-4 py-2 text-left">{t('Name')}</th>
                <th className="px-4 py-2 text-right">{t('Books')}</th>
                <th className="px-4 py-2 text-right">{t('On disk')}</th>
                <th className="px-4 py-2 text-right">{t('Last refreshed')}</th>
                <th className="px-4 py-2 text-right">{t('Monitored')}</th>
                {admin && <th className="px-4 py-2 text-right"></th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-900">
              {filtered.map((a) => (
                <tr
                  key={a.id}
                  className={`group hover:bg-zinc-50 dark:hover:bg-zinc-800/40 ${
                    selected.has(a.id) ? 'bg-teal-50/60 dark:bg-teal-950/40' : ''
                  }`}
                >
                  {admin && (
                  <td className="px-2 py-2 w-8">
                    <label className="tap-area">
                      <input
                        type="checkbox"
                        aria-label={t('Select {name}', { name: a.name })}
                        checked={selected.has(a.id)}
                        onChange={() => toggleSelected(a.id)}
                        className="accent-teal-600 dark:accent-teal-400"
                      />
                    </label>
                  </td>
                  )}
                  <td className="px-4 py-2">
                    <NameCell
                      author={a}
                      onRenamed={(updated) => setAuthors((rows) => rows.map((row) => (row.id === a.id ? { ...row, ...updated } : row)))}
                    readOnly={!admin}
                    />
                  </td>
                  <td className="px-4 py-2 text-right text-zinc-700 dark:text-zinc-300 tabular-nums">
                    {a.book_count}
                  </td>
                  <td className="px-4 py-2 text-right text-zinc-500 dark:text-zinc-400 tabular-nums">
                    {a.size_bytes ? formatBytes(a.size_bytes) : '—'}
                  </td>
                  <td className="px-4 py-2 text-right whitespace-nowrap">
                    <RefreshAge iso={a.last_refreshed_at} />
                  </td>
                  <td className="px-4 py-2 text-right">
                    {admin ? (
                    <button
                      onClick={() => toggleMonitor(a)}
                      role="switch"
                      aria-checked={a.monitored}
                      className={`relative inline-flex h-5 w-9 rounded-full transition-colors ${
                        a.monitored
                          ? 'bg-teal-600 dark:bg-teal-500'
                          : 'bg-zinc-300 dark:bg-zinc-700'
                      }`}
                    >
                      <span
                        className={`inline-block h-4 w-4 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
                          a.monitored ? 'translate-x-[18px]' : 'translate-x-0.5'
                        }`}
                      />
                    </button>
                    ) : (
                      <span className="text-xs text-zinc-500 dark:text-zinc-400">{a.monitored ? t('Yes') : t('No')}</span>
                    )}
                  </td>
                  {admin && (
                  <td className="px-4 py-2 text-right">
                    <RowRefreshButton
                      state={rowState[a.id]}
                      onClick={() => refreshOne(a)}
                      label={t("Refresh this author's bibliography")}
                    />
                  </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        </>
      )}
    </div>
  );
}

function NameCell({ author, onRenamed, readOnly = false }) {
  // Default state: name renders as a link to the detail page with a
  // hover-revealed pencil. Click pencil → input + Save/Cancel; submitting
  // calls PATCH /authors/{id} and patches the row in place. ESC cancels;
  // Enter saves. Empty / whitespace-only names refuse to save.
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(author.name);
  const [busy, setBusy] = useState(false);

  async function save() {
    const next = draft.trim();
    if (!next || next === author.name) {
      setEditing(false);
      setDraft(author.name);
      return;
    }
    setBusy(true);
    try {
      const updated = await patchJSON(`/authors/${author.id}`, { name: next });
      onRenamed?.(updated);
      setEditing(false);
      toast(t('Renamed.'));
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  if (editing) {
    return (
      <div className="flex items-center gap-1.5">
        <input
          autoFocus
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') save();
            if (e.key === 'Escape') {
              setEditing(false);
              setDraft(author.name);
            }
          }}
          className="flex-1 min-w-0 px-2 py-0.5 rounded-sm text-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <button
          onClick={save}
          disabled={busy}
          className="text-xs px-1.5 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
        >
          {busy ? '…' : t('Save')}
        </button>
        <button
          onClick={() => { setEditing(false); setDraft(author.name); }}
          disabled={busy}
          className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {t('Cancel')}
        </button>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2 group/name">
      <Link to={`/authors/${author.id}`} className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300">
        {author.name}
      </Link>
      {!readOnly && (
      <button
        onClick={() => setEditing(true)}
        title={t('Rename author')}
        className="text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 opacity-0 group-hover/name:opacity-100 focus:opacity-100 transition"
      >
        {t('Rename')}
      </button>
      )}
    </div>
  );
}

function RefreshAge({ iso }) {
  // null = never refreshed since the column existed (added retroactively
  // for old rows). Show as "—" rather than "long ago" since we genuinely
  // don't know. >7 days renders amber so a stale row catches the eye.
  if (!iso) return <span className="text-zinc-500 dark:text-zinc-400">—</span>;
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) {
    return <span className="text-zinc-500 dark:text-zinc-400">—</span>;
  }
  const s = Math.floor(ms / 1000);
  let label;
  if (s < 60) label = t('just now');
  else if (s < 3600) label = t('{n}m ago', { n: Math.floor(s / 60) });
  else if (s < 86400) label = t('{n}h ago', { n: Math.floor(s / 3600) });
  else label = t('{n}d ago', { n: Math.floor(s / 86400) });
  const stale = s >= 7 * 86400;
  return (
    <span
      className={`text-xs tabular-nums ${stale ? 'text-amber-700 dark:text-amber-400' : 'text-zinc-500 dark:text-zinc-400'}`}
      title={new Date(iso).toLocaleString()}
    >
      {label}
    </span>
  );
}

function RowRefreshButton({ state, onClick, label }) {
  // Two states: idle (hover-revealed icon button) and busy (spinner).
  // The busy state stays visible so the person who started it sees
  // progress; the result arrives as a toast.
  const busy = state === 'busy';

  const baseCls = 'p-1 rounded-sm transition';
  const visibleCls = busy ? '' : 'opacity-0 group-hover:opacity-100 focus:opacity-100';
  const colorCls = 'text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300';

  return (
    <button
      onClick={onClick}
      disabled={busy}
      title={label}
      aria-label={label}
      className={`${baseCls} ${visibleCls} ${colorCls}`}
    >
      {busy ? <Spinner /> : <RefreshIcon />}
    </button>
  );
}

function RefreshIcon() {
  return <RefreshCw size={14} aria-hidden="true" />;
}

function Spinner() {
  return <LoaderCircle size={14} className="animate-spin" aria-hidden="true" />;
}

function summarizeRefresh(r) {
  if (!r) return '';
  if (r.skipped) return t('Refresh skipped: {reason}', { reason: r.skipped });
  const authors = r.authors_swept ? tp(r.authors_swept, '{n} author', '{n} authors') : null;
  const series = r.series_swept ? tp(r.series_swept, '{n} series', '{n} series') : null;
  const what = authors && series ? t('{authors} and {series}', { authors, series }) : authors || series;
  const found = r.added && r.linked ? t('added {added}, linked {linked}', { added: r.added, linked: r.linked })
    : r.added ? t('added {n}', { n: r.added })
    : r.linked ? t('linked {n}', { n: r.linked })
    : null;
  if (what) return found ? t('Refreshed {what}: {found}.', { what, found }) : t('Refreshed {what}.', { what });
  return found ? t('Refreshed: {found}.', { found }) : t('Refreshed.');
}
