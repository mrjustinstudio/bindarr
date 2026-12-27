import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { getJSON, patchJSON, postJSON } from '../api.js';
import { formatBytes } from '../format.js';
import { usePageTitle } from '../usePageTitle.js';

const SORT_OPTIONS = [
  ['name', 'Name A→Z'],
  ['books_desc', 'Most books'],
  ['size_desc', 'Largest on disk'],
  ['stalest', 'Stalest first'],
];

export default function Series() {
  usePageTitle('Series');
  const [series, setSeries] = useState([]);
  const [authors, setAuthors] = useState([]);
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('name');
  const [error, setError] = useState(null);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState('');
  const [newAuthorId, setNewAuthorId] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [refreshResult, setRefreshResult] = useState(null);
  const [rowState, setRowState] = useState({});
  const [selected, setSelected] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState(null);
  const filterRef = useRef(null);

  // "/" focuses the filter input — matches Wanted/Authors. Skip when
  // an input/textarea is already focused so typists can keep typing.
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
    setBulkResult(null);
  }

  async function bulkSetMonitored(monitored) {
    if (selected.size === 0) return;
    setBulkBusy(true);
    setBulkResult(null);
    try {
      const result = await postJSON('/series/bulk/monitor', {
        series_ids: [...selected],
        monitored,
      });
      setBulkResult({ monitored, ...result });
      setSelected(new Set());
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBulkBusy(false);
    }
  }

  async function refreshOne(s) {
    setRowState((st) => ({ ...st, [s.id]: 'busy' }));
    try {
      await postJSON(`/series/${s.id}/refresh`, {});
      setRowState((st) => ({ ...st, [s.id]: 'ok' }));
      setTimeout(() => {
        setRowState((st) => {
          const next = { ...st };
          delete next[s.id];
          return next;
        });
      }, 1500);
      // Always reload — picks up newly added/linked books *and* the
      // bumped last_refreshed_at, even when the refresh was a no-op.
      await load();
    } catch (e) {
      setRowState((st) => ({ ...st, [s.id]: { error: e.message } }));
    }
  }

  const monitoredCount = series.filter((s) => s.monitored).length;

  async function refreshAll(staleOnly = false) {
    setRefreshing(true);
    setRefreshResult(null);
    try {
      const path = staleOnly ? '/system/discovery/run-stale' : '/system/loops/discovery/run';
      const result = await postJSON(path, {});
      setRefreshResult(result);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setRefreshing(false);
    }
  }

  async function load() {
    try {
      const [s, a] = await Promise.all([getJSON('/series'), getJSON('/authors')]);
      setSeries(s);
      setAuthors(a);
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    load();
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const base = q
      ? series.filter(
          (s) => s.name.toLowerCase().includes(q) || s.author.toLowerCase().includes(q),
        )
      : series;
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
  }, [series, query, sort]);

  async function toggle(s) {
    try {
      const next = await patchJSON(`/series/${s.id}`, { monitored: !s.monitored });
      setSeries((rows) => rows.map((r) => (r.id === s.id ? next : r)));
    } catch (e) {
      setError(e.message);
    }
  }

  async function create(e) {
    e.preventDefault();
    if (!newName.trim() || !newAuthorId) return;
    setCreating(true);
    try {
      await postJSON('/series', {
        name: newName.trim(),
        author_id: parseInt(newAuthorId, 10),
        monitored: true,
      });
      setNewName('');
      setNewAuthorId('');
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setCreating(false);
    }
  }

  return (
    <div className="space-y-6 max-w-3xl">
      <div className="flex items-baseline justify-between gap-3 flex-wrap">
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {series.length} series
          {monitoredCount > 0 && (
            <span className="ml-1 text-zinc-400 dark:text-zinc-500">
              · {monitoredCount} monitored
            </span>
          )}
        </p>
        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => refreshAll(true)}
            disabled={refreshing || monitoredCount === 0}
            title={monitoredCount === 0 ? 'No monitored series to refresh' : 'Refresh only monitored authors and series that haven\'t been refreshed in 7+ days (or never)'}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 disabled:cursor-not-allowed dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {refreshing ? 'Refreshing…' : 'Refresh stale'}
          </button>
          <button
            onClick={() => refreshAll(false)}
            disabled={refreshing || monitoredCount === 0}
            title={monitoredCount === 0 ? 'No monitored series to refresh' : 'Run a discovery sweep across all monitored series and authors'}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 disabled:cursor-not-allowed dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {refreshing ? 'Refreshing…' : 'Refresh all monitored'}
          </button>
        </div>
      </div>

      {refreshResult && (
        <p className="text-xs text-teal-700 dark:text-teal-400">
          ✓ {summarizeRefresh(refreshResult)}
          <button
            className="ml-2 underline opacity-70"
            onClick={() => setRefreshResult(null)}
          >
            dismiss
          </button>
        </p>
      )}

      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-2">
          Subscribe to a series
        </h2>
        {authors.length === 0 ? (
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            Add at least one book first — series need an author.
          </p>
        ) : (
          <form onSubmit={create} className="flex flex-wrap gap-2 items-stretch">
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Series name (e.g., Hyperion Cantos)"
              className="flex-1 min-w-[min(200px,100%)] px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
            />
            <select
              value={newAuthorId}
              onChange={(e) => setNewAuthorId(e.target.value)}
              className="px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
            >
              <option value="">Author…</option>
              {authors.map((a) => (
                <option key={a.id} value={a.id}>{a.name}</option>
              ))}
            </select>
            <button
              type="submit"
              disabled={creating || !newName.trim() || !newAuthorId}
              className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
            >
              {creating ? 'Creating…' : 'Create + subscribe'}
            </button>
          </form>
        )}
      </div>

      <div className="flex items-center gap-3 flex-wrap">
        <input
          ref={filterRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Filter series… ( / )"
          className="flex-1 min-w-[min(200px,100%)] max-w-md px-4 py-2 rounded-md bg-white border border-zinc-300 placeholder-zinc-400 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-900 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <label className="flex items-center gap-2 text-sm">
          <span className="text-xs uppercase tracking-wide text-zinc-500 dark:text-zinc-400">Sort</span>
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
          >
            {SORT_OPTIONS.map(([v, label]) => (
              <option key={v} value={v}>{label}</option>
            ))}
          </select>
        </label>
      </div>

      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}

      {selected.size > 0 && (
        <div className="sticky top-2 z-10 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
          <span className="text-sm text-teal-900 dark:text-teal-100">
            {selected.size} selected
          </span>
          <button
            onClick={() => setSelected(new Set(filtered.map((s) => s.id)))}
            className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
          >
            Select all visible
          </button>
          <button
            onClick={() => setSelected(new Set())}
            className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
          >
            Clear
          </button>
          <span className="flex-1" />
          <button
            onClick={() => bulkSetMonitored(true)}
            disabled={bulkBusy}
            className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-100 disabled:opacity-50 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-900/50"
          >
            {bulkBusy ? 'Working…' : 'Monitor'}
          </button>
          <button
            onClick={() => bulkSetMonitored(false)}
            disabled={bulkBusy}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 disabled:cursor-not-allowed dark:border-zinc-600 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            Unmonitor
          </button>
        </div>
      )}

      {bulkResult && (
        <p className="text-xs text-teal-700 dark:text-teal-400">
          ✓ {bulkResult.monitored ? 'Monitored' : 'Unmonitored'} {bulkResult.updated} of {bulkResult.requested}.
          <button
            className="ml-2 underline opacity-70"
            onClick={() => setBulkResult(null)}
          >
            dismiss
          </button>
        </p>
      )}

      {filtered.length === 0 ? (
        <div className="rounded-lg border border-zinc-200 bg-white p-8 text-center dark:border-zinc-800 dark:bg-zinc-900/50">
          <p className="text-zinc-700 dark:text-zinc-300 mb-1">
            {series.length === 0 ? 'No series yet.' : 'No matches.'}
          </p>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            Create one above, or assign an existing book to a series from its drawer.
          </p>
        </div>
      ) : (
        <>
        {/* Mobile: stacked cards. Tablet+: the existing table. */}
        <div className="md:hidden space-y-2">
          {filtered.map((s) => (
            <div
              key={s.id}
              className={`rounded-lg border p-3 ${
                selected.has(s.id)
                  ? 'border-teal-300 bg-teal-50/60 dark:border-teal-700/60 dark:bg-teal-950/40'
                  : 'border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900'
              }`}
            >
              <div className="flex items-center gap-3">
                <label className="tap-area">
                  <input
                    type="checkbox"
                    aria-label={`Select ${s.name}`}
                    checked={selected.has(s.id)}
                    onChange={() => toggleSelected(s.id)}
                    className="accent-teal-600 dark:accent-teal-400 w-5 h-5 shrink-0"
                  />
                </label>
                <div className="flex-1 min-w-0">
                  <NameCell
                    series={s}
                    onRenamed={(updated) => setSeries((rows) => rows.map((row) => (row.id === s.id ? { ...row, ...updated } : row)))}
                  />
                  <Link
                    to={`/authors/${s.author_id}`}
                    className="block text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 truncate"
                  >
                    {s.author}
                  </Link>
                </div>
                <button
                  onClick={() => toggle(s)}
                  role="switch"
                  aria-checked={s.monitored}
                  className={`relative inline-flex h-6 w-11 rounded-full transition-colors shrink-0 ${
                    s.monitored
                      ? 'bg-teal-600 dark:bg-teal-500'
                      : 'bg-zinc-300 dark:bg-zinc-700'
                  }`}
                  aria-label={s.monitored ? 'Unmonitor' : 'Monitor'}
                >
                  <span
                    className={`inline-block h-5 w-5 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
                      s.monitored ? 'translate-x-[22px]' : 'translate-x-0.5'
                    }`}
                  />
                </button>
              </div>
              <div className="mt-1.5 flex items-center justify-between text-xs text-zinc-500 dark:text-zinc-400">
                <span className="tabular-nums">
                  {s.book_count} {s.book_count === 1 ? 'book' : 'books'}
                  {s.size_bytes ? ` · ${formatBytes(s.size_bytes)}` : ''}
                </span>
                <span className="flex items-center gap-2">
                  <RefreshAge iso={s.last_refreshed_at} />
                  <RowRefreshButton
                    state={rowState[s.id]}
                    onClick={() => refreshOne(s)}
                    label="Refresh this series's books"
                  />
                </span>
              </div>
            </div>
          ))}
        </div>

        <div className="hidden md:block overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
          <table className="min-w-full text-sm">
            <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
              <tr>
                <th className="px-2 py-2 w-8">
                  <label className="tap-area">
                    <input
                      type="checkbox"
                      aria-label="Select all visible series"
                      checked={filtered.length > 0 && filtered.every((s) => selected.has(s.id))}
                      onChange={(e) => {
                        if (e.target.checked) {
                          setSelected(new Set(filtered.map((s) => s.id)));
                        } else {
                          setSelected(new Set());
                        }
                        setBulkResult(null);
                      }}
                      className="accent-teal-600 dark:accent-teal-400"
                    />
                  </label>
                </th>
                <th className="px-4 py-2 text-left">Series</th>
                <th className="px-4 py-2 text-left">Author</th>
                <th className="px-4 py-2 text-right">Books</th>
                <th className="px-4 py-2 text-right">On disk</th>
                <th className="px-4 py-2 text-right">Last refreshed</th>
                <th className="px-4 py-2 text-right">Monitored</th>
                <th className="px-4 py-2 text-right"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-900">
              {filtered.map((s) => (
                <tr
                  key={s.id}
                  className={`group hover:bg-zinc-50 dark:hover:bg-zinc-800/40 ${
                    selected.has(s.id) ? 'bg-teal-50/60 dark:bg-teal-950/40' : ''
                  }`}
                >
                  <td className="px-2 py-2 w-8">
                    <label className="tap-area">
                      <input
                        type="checkbox"
                        aria-label={`Select ${s.name}`}
                        checked={selected.has(s.id)}
                        onChange={() => toggleSelected(s.id)}
                        className="accent-teal-600 dark:accent-teal-400"
                      />
                    </label>
                  </td>
                  <td className="px-4 py-2">
                    <NameCell
                      series={s}
                      onRenamed={(updated) => setSeries((rows) => rows.map((row) => (row.id === s.id ? { ...row, ...updated } : row)))}
                    />
                  </td>
                  <td className="px-4 py-2 text-zinc-700 dark:text-zinc-300">
                    <Link to={`/authors/${s.author_id}`} className="hover:text-teal-700 dark:hover:text-teal-300">
                      {s.author}
                    </Link>
                  </td>
                  <td className="px-4 py-2 text-right text-zinc-700 dark:text-zinc-300 tabular-nums">
                    {s.book_count}
                  </td>
                  <td className="px-4 py-2 text-right text-zinc-500 dark:text-zinc-400 tabular-nums">
                    {s.size_bytes ? formatBytes(s.size_bytes) : '—'}
                  </td>
                  <td className="px-4 py-2 text-right whitespace-nowrap">
                    <RefreshAge iso={s.last_refreshed_at} />
                  </td>
                  <td className="px-4 py-2 text-right">
                    <button
                      onClick={() => toggle(s)}
                      role="switch"
                      aria-checked={s.monitored}
                      className={`relative inline-flex h-5 w-9 rounded-full transition-colors ${
                        s.monitored
                          ? 'bg-teal-600 dark:bg-teal-500'
                          : 'bg-zinc-300 dark:bg-zinc-700'
                      }`}
                    >
                      <span
                        className={`inline-block h-4 w-4 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
                          s.monitored ? 'translate-x-[18px]' : 'translate-x-0.5'
                        }`}
                      />
                    </button>
                  </td>
                  <td className="px-4 py-2 text-right">
                    <RowRefreshButton
                      state={rowState[s.id]}
                      onClick={() => refreshOne(s)}
                      label="Refresh this series's books"
                    />
                  </td>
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

function NameCell({ series, onRenamed }) {
  // Mirrors Authors page's inline rename. Series has a longer
  // potential name (book series titles run long) so the input takes
  // whatever flex room is available without truncating the row.
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(series.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function save() {
    const next = draft.trim();
    if (!next || next === series.name) {
      setEditing(false);
      setDraft(series.name);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await patchJSON(`/series/${series.id}`, { name: next });
      onRenamed?.(updated);
      setEditing(false);
    } catch (e) {
      setError(e.message);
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
              setDraft(series.name);
              setError(null);
            }
          }}
          className="flex-1 min-w-0 px-2 py-0.5 rounded-sm text-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <button
          onClick={save}
          disabled={busy}
          className="text-[10px] px-1.5 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
        >
          {busy ? '…' : 'Save'}
        </button>
        <button
          onClick={() => { setEditing(false); setDraft(series.name); setError(null); }}
          disabled={busy}
          className="text-[10px] text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          Cancel
        </button>
        {error && <span className="text-[10px] text-red-600 dark:text-red-400">{error}</span>}
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2 group/name">
      <Link to={`/series/${series.id}`} className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300">
        {series.name}
      </Link>
      <button
        onClick={() => setEditing(true)}
        title="Rename series"
        className="text-[10px] text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 opacity-0 group-hover/name:opacity-100 transition"
      >
        Rename
      </button>
    </div>
  );
}

function RefreshAge({ iso }) {
  // null = never refreshed since the column existed (added retroactively
  // for old rows). Show as "—" rather than "long ago" since we genuinely
  // don't know. >7 days renders amber so a stale row catches the eye.
  if (!iso) return <span className="text-zinc-400 dark:text-zinc-500">—</span>;
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) {
    return <span className="text-zinc-400 dark:text-zinc-500">—</span>;
  }
  const s = Math.floor(ms / 1000);
  let label;
  if (s < 60) label = 'just now';
  else if (s < 3600) label = `${Math.floor(s / 60)}m ago`;
  else if (s < 86400) label = `${Math.floor(s / 3600)}h ago`;
  else label = `${Math.floor(s / 86400)}d ago`;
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
  const busy = state === 'busy';
  const ok = state === 'ok';
  const err = state && typeof state === 'object' ? state.error : null;
  const visibleCls = busy || ok || err ? '' : 'opacity-0 group-hover:opacity-100';
  const colorCls = ok
    ? 'text-teal-600 dark:text-teal-400'
    : err
    ? 'text-red-600 dark:text-red-400'
    : 'text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300';
  return (
    <button
      onClick={onClick}
      disabled={busy}
      title={err || (ok ? 'Refreshed' : label)}
      className={`p-1 rounded-sm transition ${visibleCls} ${colorCls}`}
    >
      {busy ? <Spinner /> : ok ? <Check /> : err ? <Cross /> : <RefreshIcon />}
    </button>
  );
}

function RefreshIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polyline points="23 4 23 10 17 10" />
      <polyline points="1 20 1 14 7 14" />
      <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
    </svg>
  );
}

function Spinner() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="animate-spin">
      <line x1="12" y1="2" x2="12" y2="6" />
      <line x1="12" y1="18" x2="12" y2="22" />
      <line x1="4.93" y1="4.93" x2="7.76" y2="7.76" />
      <line x1="16.24" y1="16.24" x2="19.07" y2="19.07" />
      <line x1="2" y1="12" x2="6" y2="12" />
      <line x1="18" y1="12" x2="22" y2="12" />
      <line x1="4.93" y1="19.07" x2="7.76" y2="16.24" />
      <line x1="16.24" y1="7.76" x2="19.07" y2="4.93" />
    </svg>
  );
}

function Check() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
      <polyline points="20 6 9 17 4 12" />
    </svg>
  );
}

function Cross() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}

function summarizeRefresh(r) {
  if (!r) return '';
  if (r.skipped) return `Discovery skipped: ${r.skipped}`;
  const parts = [];
  if (r.authors_swept) parts.push(`swept ${r.authors_swept} author${r.authors_swept === 1 ? '' : 's'}`);
  if (r.series_swept) parts.push(`${r.series_swept} series`);
  if (r.added) parts.push(`added ${r.added}`);
  if (r.linked) parts.push(`linked ${r.linked}`);
  return parts.length ? parts.join(', ') + '.' : 'Discovery sweep complete.';
}
