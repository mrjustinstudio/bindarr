import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';
import { del, getJSON, patchJSON, postJSON } from '../api.js';
import { formatBytes } from '../format.js';
import BookCard from '../components/BookCard.jsx';
import BookDrawer from '../components/BookDrawer.jsx';
import RecentActivity from '../components/RecentActivity.jsx';
import EditableName from '../components/EditableName.jsx';
import { Working } from '../components/Searching.jsx';
import { usePageTitle } from '../usePageTitle.js';

export default function SeriesDetail() {
  const { id } = useParams();
  const [series, setSeries] = useState(null);
  usePageTitle(series?.name || null);
  const [books, setBooks] = useState([]);
  const [error, setError] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshResult, setRefreshResult] = useState(null);
  const [activeBook, setActiveBook] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [textFilter, setTextFilter] = useState('');
  const [searchingWanted, setSearchingWanted] = useState(false);
  const [searchResult, setSearchResult] = useState(null);
  const [selectedBookIds, setSelectedBookIds] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState(null);

  function toggleSelectedBook(bookId) {
    setSelectedBookIds((prev) => {
      const next = new Set(prev);
      if (next.has(bookId)) next.delete(bookId);
      else next.add(bookId);
      return next;
    });
    setBulkResult(null);
  }

  async function bulkBookMonitor(monitored) {
    if (selectedBookIds.size === 0) return;
    setBulkBusy(true);
    setBulkResult(null);
    try {
      const path = monitored ? '/wanted/bulk/monitor' : '/wanted/bulk/unmonitor';
      const result = await postJSON(path, { book_ids: [...selectedBookIds] });
      setBulkResult({ monitored, ...result });
      setSelectedBookIds(new Set());
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBulkBusy(false);
    }
  }

  useEffect(() => {
    function onKey(e) {
      if (e.key !== 'Escape' || activeBook) return;
      if (selectedBookIds.size > 0) {
        setSelectedBookIds(new Set());
      }
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [selectedBookIds.size, activeBook]);

  const wantedBookIds = books
    .filter((b) => b.status !== 'downloaded')
    .map((b) => b.id);

  async function searchWanted() {
    if (wantedBookIds.length === 0) return;
    setSearchingWanted(true);
    setSearchResult(null);
    try {
      const result = await postJSON('/wanted/bulk/search', { book_ids: wantedBookIds });
      setSearchResult(result);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setSearchingWanted(false);
    }
  }

  const filteredBooks = useMemo(() => {
    const q = textFilter.trim().toLowerCase();
    if (!q) return books;
    return books.filter((b) => b.title.toLowerCase().includes(q));
  }, [books, textFilter]);

  async function load() {
    try {
      const [s, bs] = await Promise.all([
        getJSON(`/series/${id}`),
        getJSON(`/series/${id}/books`),
      ]);
      setSeries(s);
      setBooks(bs);
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  async function toggleMonitor() {
    try {
      const next = await patchJSON(`/series/${id}`, { monitored: !series.monitored });
      setSeries(next);
    } catch (e) {
      setError(e.message);
    }
  }

  async function refresh() {
    setRefreshing(true);
    setRefreshResult(null);
    try {
      const data = await postJSON(`/series/${id}/refresh`, {});
      setRefreshResult(data);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setRefreshing(false);
    }
  }

  async function unsubscribe() {
    try {
      await del(`/series/${id}`);
      window.location.href = '/series';
    } catch (e) {
      setError(e.message);
    }
  }

  if (!series) {
    if (error) return <p className="text-sm text-red-600 dark:text-red-400">{error}</p>;
    return <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</p>;
  }

  return (
    <div className="space-y-6">
      <div className="text-sm">
        <Link to="/series" className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          ← All series
        </Link>
      </div>

      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div>
            <EditableName
              value={series.name}
              onSave={async (next) => {
                const updated = await patchJSON(`/series/${id}`, { name: next });
                setSeries(updated);
              }}
            />
            <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
              by{' '}
              <Link to={`/authors/${series.author_id}`} className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300">
                {series.author}
              </Link>
              {' · '}
              <span className="tabular-nums">{books.length} {books.length === 1 ? 'book' : 'books'}</span>
              {series.size_bytes > 0 && (
                <>
                  {' · '}
                  <span className="text-teal-700 dark:text-teal-400 tabular-nums">
                    {formatBytes(series.size_bytes)} on disk
                  </span>
                </>
              )}
            </p>
            {series.metadata_provider && series.foreign_id && (
              <p className="mt-1 text-xs text-teal-700 dark:text-teal-400">
                Tracked by {series.metadata_provider} (id {series.foreign_id}) — Refresh enumerates issues directly.
              </p>
            )}
          </div>

          <div className="flex items-center gap-2">
            <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
              <button
                type="button"
                onClick={toggleMonitor}
                role="switch"
                aria-checked={series.monitored}
                className={`relative inline-flex h-5 w-9 rounded-full transition-colors ${
                  series.monitored ? 'bg-teal-600 dark:bg-teal-500' : 'bg-zinc-300 dark:bg-zinc-700'
                }`}
              >
                <span className={`inline-block h-4 w-4 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
                  series.monitored ? 'translate-x-[18px]' : 'translate-x-0.5'
                }`} />
              </button>
              Monitor
            </label>
            <div className="flex flex-col items-stretch gap-0.5">
              <button
                onClick={refresh}
                disabled={refreshing}
                title="Pull this series's books from the metadata provider — adds new issues / linked books"
                className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
              >
                {refreshing ? 'Refreshing…' : 'Refresh now'}
              </button>
              <RefreshFreshness iso={series.last_refreshed_at} />
              {(series.last_refresh_added != null || series.last_refresh_linked != null) && series.last_refreshed_at && (
                <RefreshDelta
                  added={series.last_refresh_added}
                  linked={series.last_refresh_linked}
                />
              )}
            </div>
            <button
              onClick={searchWanted}
              disabled={searchingWanted || wantedBookIds.length === 0}
              title={
                wantedBookIds.length === 0
                  ? 'No wanted books in this series'
                  : `Run auto-grab pick over ${wantedBookIds.length} wanted book${wantedBookIds.length === 1 ? '' : 's'}`
              }
              className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
            >
              {searchingWanted ? <Working /> : `Search ${wantedBookIds.length} wanted`}
            </button>
            {!confirmDelete ? (
              <button
                onClick={() => setConfirmDelete(true)}
                className="text-xs px-3 py-1.5 rounded-sm text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
              >
                Unsubscribe
              </button>
            ) : (
              <span className="flex items-center gap-1.5">
                <button
                  onClick={unsubscribe}
                  className="text-xs px-3 py-1.5 rounded-sm bg-red-600 text-white hover:bg-red-700"
                >
                  Confirm
                </button>
                <button
                  onClick={() => setConfirmDelete(false)}
                  className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
                >
                  Cancel
                </button>
              </span>
            )}
          </div>
        </div>

        {refreshResult && (
          <p className="mt-3 text-xs text-teal-700 dark:text-teal-400">
            {refreshResult.added > 0 && `Added ${refreshResult.added}.`}
            {refreshResult.linked > 0 && ` Linked ${refreshResult.linked} existing.`}
            {refreshResult.added === 0 && refreshResult.linked === 0 && 'No new books found.'}
          </p>
        )}
        {searchResult && (
          <p className="mt-3 text-xs text-teal-700 dark:text-teal-400">
            ✓ {searchResult.skipped
              ? `Search skipped: ${searchResult.skipped}`
              : `Searched ${searchResult.checked} target${searchResult.checked === 1 ? '' : 's'}, grabbed ${searchResult.grabbed}.`}
            <button
              className="ml-2 underline opacity-70"
              onClick={() => setSearchResult(null)}
            >
              dismiss
            </button>
          </p>
        )}
        <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
          When monitored, the discovery sweep finds new issues every 6 hours and either
          adds them or links existing standalone books to this series. Unsubscribe
          removes the series row but keeps your books.
        </p>
      </div>

      {error && (
        <p className="text-sm text-red-600 dark:text-red-400">
          {error}
          <button className="ml-2 underline" onClick={() => setError(null)}>dismiss</button>
        </p>
      )}

      {books.length > 0 && (
        <div className="flex items-center gap-2 flex-wrap">
          <input
            value={textFilter}
            onChange={(e) => setTextFilter(e.target.value)}
            placeholder="Filter by title…"
            className="flex-1 min-w-[min(200px,100%)] max-w-md px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
          />
          {textFilter && (
            <>
              <button
                onClick={() => setTextFilter('')}
                className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
              >
                Clear
              </button>
              <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
                {filteredBooks.length} of {books.length}
              </span>
            </>
          )}
        </div>
      )}

      {books.length === 0 ? (
        <div className="rounded-lg border border-zinc-200 bg-white p-8 text-center dark:border-zinc-800 dark:bg-zinc-900/50">
          <p className="text-zinc-700 dark:text-zinc-300 mb-1">No books linked to this series yet.</p>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            Click Refresh now to scan the author's bibliography, or assign an existing book from its drawer.
          </p>
        </div>
      ) : filteredBooks.length === 0 ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          No books match "{textFilter}".
        </p>
      ) : (
        <>
          {selectedBookIds.size > 0 && (
            <div className="sticky top-2 z-10 mb-4 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
              <span className="text-sm text-teal-900 dark:text-teal-100">
                {selectedBookIds.size} selected
              </span>
              <button
                onClick={() => setSelectedBookIds(new Set(filteredBooks.map((b) => b.id)))}
                className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
              >
                Select all visible
              </button>
              <button
                onClick={() => setSelectedBookIds(new Set())}
                className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
              >
                Clear
              </button>
              <span className="flex-1" />
              <button
                onClick={() => bulkBookMonitor(true)}
                disabled={bulkBusy}
                className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-100 disabled:opacity-50 dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-900/50"
              >
                {bulkBusy ? 'Working…' : 'Monitor'}
              </button>
              <button
                onClick={() => bulkBookMonitor(false)}
                disabled={bulkBusy}
                className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-600 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                Unmonitor
              </button>
            </div>
          )}
          {bulkResult && (
            <p className="text-xs text-teal-700 dark:text-teal-400 mb-3">
              ✓ {bulkResult.monitored ? 'Monitored' : 'Unmonitored'} {bulkResult.updated} of {bulkResult.requested}.
              <button
                className="ml-2 underline opacity-70"
                onClick={() => setBulkResult(null)}
              >
                dismiss
              </button>
            </p>
          )}
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
            {filteredBooks.map((b) => (
              <div key={b.id} className="relative">
                {b.series_position != null && (
                  <span className="absolute top-1.5 left-1.5 z-10 px-1.5 py-0.5 rounded-sm text-[10px] font-mono tabular-nums bg-teal-600/90 text-white dark:bg-teal-500/90">
                    #{Number.isInteger(b.series_position) ? b.series_position : b.series_position.toFixed(1)}
                  </span>
                )}
                <BookCard
                  book={b}
                  showAuthor={false}
                  onClick={() => setActiveBook(b)}
                  onToggleMonitor={async () => {
                    try {
                      const next = await patchJSON(`/ebooks/${b.id}`, { monitored: !b.monitored });
                      setBooks((bs) => bs.map((x) => (x.id === b.id ? next : x)));
                      if (activeBook?.id === b.id) setActiveBook(next);
                    } catch (e) {
                      setError(e.message);
                    }
                  }}
                  selected={selectedBookIds.has(b.id)}
                  onToggleSelect={() => toggleSelectedBook(b.id)}
                />
              </div>
            ))}
          </div>
        </>
      )}

      <RecentActivity seriesId={series.id} title="Recent activity" />

      <BookDrawer
        book={activeBook}
        format="ebook"
        pathPrefix="/ebooks"
        onChange={(next) => {
          if (next && next.id) {
            setActiveBook(next);
            setBooks((bs) => bs.map((b) => (b.id === next.id ? next : b)));
          }
          load();
        }}
        onClose={() => setActiveBook(null)}
      />
    </div>
  );
}

function RefreshDelta({ added, linked }) {
  // Tiny "+ N added · M linked" line below the freshness stamp. Mirrors
  // the AuthorDetail variant; series gets the extra "linked" axis since
  // existing books can attach to the series in addition to brand-new
  // adds.
  const total = (added || 0) + (linked || 0);
  if (total === 0) {
    return (
      <span className="text-[10px] text-center text-zinc-400 dark:text-zinc-500">
        no new books
      </span>
    );
  }
  const parts = [];
  if (added) parts.push(`+${added} new`);
  if (linked) parts.push(`${linked} linked`);
  return (
    <span className="text-[10px] text-center text-teal-700 dark:text-teal-400 tabular-nums">
      {parts.join(' · ')}
    </span>
  );
}

function RefreshFreshness({ iso }) {
  // Mirrors the AuthorDetail version: small last-refreshed line under
  // the Refresh-now button. Amber past 7 days so stale series stand
  // out without an extra hover.
  if (!iso) {
    return <span className="text-[10px] text-zinc-400 dark:text-zinc-500 text-center">never refreshed</span>;
  }
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) {
    return <span className="text-[10px] text-zinc-400 dark:text-zinc-500 text-center">—</span>;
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
      className={`text-[10px] text-center tabular-nums ${stale ? 'text-amber-700 dark:text-amber-400' : 'text-zinc-500 dark:text-zinc-400'}`}
      title={new Date(iso).toLocaleString()}
    >
      {label}
    </span>
  );
}
