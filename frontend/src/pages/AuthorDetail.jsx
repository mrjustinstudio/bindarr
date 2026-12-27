import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';
import { getJSON, patchJSON, postJSON } from '../api.js';
import { formatBytes } from '../format.js';
import BookCard from '../components/BookCard.jsx';
import BookDrawer from '../components/BookDrawer.jsx';
import RecentActivity from '../components/RecentActivity.jsx';
import EditableName from '../components/EditableName.jsx';
import { Working } from '../components/Searching.jsx';
import { usePageTitle } from '../usePageTitle.js';

const FORMAT_KEYS = ['ebook', 'audiobook', 'comic', 'magazine'];
const FORMAT_LABELS = {
  ebook: 'eBook',
  audiobook: 'Audiobook',
  comic: 'Comic',
  magazine: 'Magazine',
};

export default function AuthorDetail() {
  const { id } = useParams();
  const [author, setAuthor] = useState(null);
  usePageTitle(author?.name || null);
  const [books, setBooks] = useState([]);
  const [error, setError] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshResult, setRefreshResult] = useState(null);
  const [searchingWanted, setSearchingWanted] = useState(false);
  const [searchResult, setSearchResult] = useState(null);
  // Multi-select on the books grid for bulk monitor/unmonitor.
  // Mirrors the Wanted page pattern: clicking a card's checkbox
  // toggles selection; sticky toolbar shows aggregate actions; ESC
  // clears.
  const [selectedBookIds, setSelectedBookIds] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState(null);

  // Books that still want at least one format. The bulk-search endpoint
  // re-checks eligibility server-side, but we use this list to gate the
  // button and to show "search N wanted books" copy.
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
  const [activeBook, setActiveBook] = useState(null);
  const [activeFormats, setActiveFormats] = useState(new Set());
  const [wantedOnly, setWantedOnly] = useState(false);
  const [sort, setSort] = useState('series');
  const [textFilter, setTextFilter] = useState('');

  async function load() {
    try {
      const [a, bs] = await Promise.all([
        getJSON(`/authors/${id}`),
        getJSON(`/authors/${id}/books`),
      ]);
      setAuthor(a);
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
      const next = await patchJSON(`/authors/${id}`, { monitored: !author.monitored });
      setAuthor(next);
    } catch (e) {
      setError(e.message);
    }
  }

  async function refresh() {
    setRefreshing(true);
    setRefreshResult(null);
    try {
      const data = await postJSON(`/authors/${id}/refresh`, {});
      setRefreshResult(data);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setRefreshing(false);
    }
  }

  async function toggleBookMonitor(book) {
    try {
      const next = await patchJSON(`/ebooks/${book.id}`, { monitored: !book.monitored });
      setBooks((bs) => bs.map((b) => (b.id === book.id ? next : b)));
      if (activeBook?.id === book.id) setActiveBook(next);
    } catch (e) {
      setError(e.message);
    }
  }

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

  // ESC clears selection unless an overlay/modal owns it.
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

  function toggleFormat(f) {
    setActiveFormats((prev) => {
      const next = new Set(prev);
      if (next.has(f)) next.delete(f);
      else next.add(f);
      return next;
    });
  }

  // Format-aware counts. `wanted` is "wants this format"; `have` is the
  // canonical "has a downloaded edition for this format" — same semantic
  // as the Dashboard cards.
  const formatCounts = useMemo(() => {
    const out = {};
    for (const f of FORMAT_KEYS) {
      out[f] = {
        wanted: books.filter((b) => b[`want_${f}`]).length,
        have: books.filter((b) => b[`has_${f}`]).length,
      };
    }
    return out;
  }, [books]);

  const stats = useMemo(
    () => ({
      total: books.length,
      monitored: books.filter((b) => b.monitored).length,
    }),
    [books],
  );

  const collageCovers = useMemo(
    () => books.filter((b) => b.cover_url).slice(0, 4).map((b) => b.cover_url),
    [books],
  );

  const filteredSorted = useMemo(() => {
    let list = books;
    if (activeFormats.size > 0) {
      list = list.filter((b) => [...activeFormats].some((f) => b[`want_${f}`]));
    }
    if (wantedOnly) {
      // "Still wants something": status is anything but downloaded.
      // Catches WANTED, DOWNLOADING, MISSING, and partial-fulfilment
      // (one of two desired formats acquired).
      list = list.filter((b) => b.status !== 'downloaded');
    }
    const q = textFilter.trim().toLowerCase();
    if (q) {
      list = list.filter((b) => b.title.toLowerCase().includes(q));
    }
    const copy = [...list];
    if (sort === 'title') {
      copy.sort((a, b) => a.title.localeCompare(b.title));
    } else if (sort === 'added') {
      // Real created_at timestamps from BookOut.
      copy.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
    } else if (sort === 'series') {
      // Series-aware: group by series_name, ordered by series_position
      // within. Books without series fall to the end alphabetically.
      copy.sort((a, b) => {
        const sa = (a.series_name || '~').toLowerCase();
        const sb = (b.series_name || '~').toLowerCase();
        if (sa !== sb) return sa.localeCompare(sb);
        const pa = a.series_position ?? Number.POSITIVE_INFINITY;
        const pb = b.series_position ?? Number.POSITIVE_INFINITY;
        if (pa !== pb) return pa - pb;
        return a.title.localeCompare(b.title);
      });
    }
    return copy;
  }, [books, activeFormats, sort, wantedOnly, textFilter]);

  if (!author) {
    if (error) return <p className="text-sm text-red-600 dark:text-red-400">{error}</p>;
    return <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</p>;
  }

  return (
    <div className="space-y-6">
      <div className="text-sm">
        <Link to="/authors" className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          ← All authors
        </Link>
      </div>

      <div className="rounded-lg border border-zinc-200 bg-white overflow-hidden dark:border-zinc-800 dark:bg-zinc-900">
        {collageCovers.length > 0 && <CoverCollage covers={collageCovers} />}

        <div className="p-4">
          <div className="flex items-start justify-between gap-4 flex-wrap">
            <div>
              <EditableName
                value={author.name}
                onSave={async (next) => {
                  const updated = await patchJSON(`/authors/${author.id}`, { name: next });
                  setAuthor(updated);
                }}
              />
              <div className="mt-2 flex items-center gap-3 flex-wrap text-sm text-zinc-600 dark:text-zinc-300">
                <Stat label="Books" value={stats.total} />
                <Stat label="Monitored" value={stats.monitored} />
                {author.size_bytes > 0 && (
                  <Stat label="On disk" value={formatBytes(author.size_bytes)} accent />
                )}
                {FORMAT_KEYS.map((f) =>
                  formatCounts[f].have > 0 ? (
                    <Stat key={f} label={`${FORMAT_LABELS[f]}s`} value={formatCounts[f].have} accent />
                  ) : null,
                )}
              </div>
            </div>

            <div className="flex items-center gap-2">
              <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
                <button
                  type="button"
                  onClick={toggleMonitor}
                  role="switch"
                  aria-checked={author.monitored}
                  className={`relative inline-flex h-5 w-9 rounded-full transition-colors ${
                    author.monitored ? 'bg-teal-600 dark:bg-teal-500' : 'bg-zinc-300 dark:bg-zinc-700'
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
                      author.monitored ? 'translate-x-[18px]' : 'translate-x-0.5'
                    }`}
                  />
                </button>
                Monitor
              </label>
              <div className="flex flex-col items-stretch gap-0.5">
                <button
                  onClick={refresh}
                  disabled={refreshing}
                  title="Pull this author's bibliography from the metadata provider — adds new books"
                  className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
                >
                  {refreshing ? 'Refreshing…' : 'Refresh now'}
                </button>
                <RefreshFreshness iso={author.last_refreshed_at} />
                {author.last_refresh_added != null && author.last_refreshed_at && (
                  <RefreshDelta added={author.last_refresh_added} />
                )}
              </div>
              <button
                onClick={searchWanted}
                disabled={searchingWanted || wantedBookIds.length === 0}
                title={
                  wantedBookIds.length === 0
                    ? 'No wanted books from this author'
                    : `Run auto-grab pick over ${wantedBookIds.length} wanted book${wantedBookIds.length === 1 ? '' : 's'}`
                }
                className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
              >
                {searchingWanted ? <Working /> : `Search ${wantedBookIds.length} wanted`}
              </button>
            </div>
          </div>

          {refreshResult && (
            <p className="mt-3 text-xs text-teal-700 dark:text-teal-400">
              {refreshResult.added > 0
                ? `Added ${refreshResult.added} new book${refreshResult.added === 1 ? '' : 's'}.`
                : 'No new books found.'}
            </p>
          )}
          {searchResult && (
            <p className="mt-3 text-xs text-teal-700 dark:text-teal-400">
              ✓ {summarizeSearch(searchResult)}
              <button
                className="ml-2 underline opacity-70"
                onClick={() => setSearchResult(null)}
              >
                dismiss
              </button>
            </p>
          )}
          <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
            When monitored, the discovery sweep auto-adds new books from this author every 6 hours.
          </p>
        </div>
      </div>

      {error && (
        <p className="text-sm text-red-600 dark:text-red-400">
          {error}
          <button className="ml-2 underline" onClick={() => setError(null)}>dismiss</button>
        </p>
      )}

      {books.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {FORMAT_KEYS.map((f) => {
            const c = formatCounts[f];
            if (c.wanted === 0 && c.have === 0) return null;
            const active = activeFormats.has(f);
            return (
              <button
                key={f}
                onClick={() => toggleFormat(f)}
                className={`text-xs px-2.5 py-1 rounded-full border transition ${
                  active
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-500 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {FORMAT_LABELS[f]}s <span className="ml-1 opacity-70 tabular-nums">{c.wanted}</span>
              </button>
            );
          })}
          {activeFormats.size > 0 && (
            <button
              onClick={() => setActiveFormats(new Set())}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Clear
            </button>
          )}
          <span className="mx-1 h-5 w-px bg-zinc-300 dark:bg-zinc-700" aria-hidden />
          <button
            onClick={() => setWantedOnly((v) => !v)}
            title="Hide books that are fully downloaded"
            className={`text-xs px-2.5 py-1 rounded-full border transition ${
              wantedOnly
                ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-500 dark:border-teal-500'
                : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
            }`}
          >
            Wanted only
          </button>
          <input
            value={textFilter}
            onChange={(e) => setTextFilter(e.target.value)}
            placeholder="Filter by title…"
            className="flex-1 min-w-[min(180px,100%)] px-2.5 py-1 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-xs focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
          />
          {textFilter && (
            <button
              onClick={() => setTextFilter('')}
              className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Clear
            </button>
          )}
          <label className="flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
            Sort
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value)}
              className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
            >
              <option value="series">Series order</option>
              <option value="title">Title A→Z</option>
              <option value="added">Recently added</option>
            </select>
          </label>
        </div>
      )}

      {books.length === 0 ? (
        <div className="rounded-lg border border-zinc-200 bg-white p-8 text-center dark:border-zinc-800 dark:bg-zinc-900/50">
          <p className="text-zinc-700 dark:text-zinc-300 mb-1">No books for this author yet.</p>
          {!author.monitored && (
            <p className="text-sm text-zinc-500 dark:text-zinc-400">
              Monitor and refresh to pull their bibliography.
            </p>
          )}
        </div>
      ) : filteredSorted.length === 0 ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          No books match the current filters.
        </p>
      ) : (
        <>
          {selectedBookIds.size > 0 && (
            <div className="sticky top-2 z-10 mb-4 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
              <span className="text-sm text-teal-900 dark:text-teal-100">
                {selectedBookIds.size} selected
              </span>
              <button
                onClick={() => setSelectedBookIds(new Set(filteredSorted.map((b) => b.id)))}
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
            {filteredSorted.map((b) => (
              <BookCard
                key={b.id}
                book={b}
                showAuthor={false}
                onClick={() => setActiveBook(b)}
                onToggleMonitor={() => toggleBookMonitor(b)}
                selected={selectedBookIds.has(b.id)}
                onToggleSelect={() => toggleSelectedBook(b.id)}
              />
            ))}
          </div>
        </>
      )}

      <RecentActivity authorId={author.id} title="Recent activity" />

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
  // Tiny "+ N added" line below the freshness stamp. Renders neutral
  // for 0 (informational — refresh ran, nothing was new) and accented
  // teal when there's a non-zero count to celebrate. Linked is
  // optional (only series tracks it).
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
  // Tiny status line under Refresh now: "last refreshed 2h ago" /
  // "5d ago" / "—" when never. Amber past 7 days so the operator
  // notices stale entries without reading the row hover.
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

function CoverCollage({ covers }) {
  // 4-up collage if we have 4 covers, otherwise stretch what's available.
  // Heavy backdrop tint so the title text in the body has contrast against
  // it without overlapping the collage itself.
  return (
    <div className="relative h-32 w-full bg-zinc-200 dark:bg-zinc-800 overflow-hidden border-b border-zinc-200 dark:border-zinc-800">
      <div className="absolute inset-0 flex">
        {covers.map((url, i) => (
          <div
            key={i}
            className="flex-1 bg-cover bg-center opacity-80"
            style={{ backgroundImage: `url(${url})` }}
          />
        ))}
      </div>
      <div className="absolute inset-0 bg-linear-to-b from-transparent via-transparent to-white/90 dark:to-zinc-900/90" />
    </div>
  );
}

function Stat({ label, value, accent }) {
  return (
    <span className={`inline-flex items-center gap-1 ${accent ? 'text-teal-700 dark:text-teal-400' : ''}`}>
      <span className="font-medium tabular-nums">{value}</span>
      <span className="text-xs uppercase tracking-wide opacity-70">{label}</span>
    </span>
  );
}

function summarizeSearch(r) {
  if (!r) return '';
  if (r.skipped) return `Search skipped: ${r.skipped}`;
  return `Searched ${r.checked} target${r.checked === 1 ? '' : 's'}, grabbed ${r.grabbed}.`;
}
