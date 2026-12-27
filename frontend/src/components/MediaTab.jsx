import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { del, getJSON, patchJSON, postJSON } from '../api.js';
import BookCard from './BookCard.jsx';
import BookDrawer from './BookDrawer.jsx';
import { GreyRows, SearchingFor, Working } from './Searching.jsx';
import LibraryToolbar, {
  POSTER_GRID_CLASS,
  applyToolbar,
  useToolbarState,
} from './LibraryToolbar.jsx';
import { nothingFor } from '../searching.js';
import { useSearch } from '../useSearch.js';
import { useKeyboardShortcut } from '../keyboard.js';

/**
 * Shared media browser used by both /ebooks and /audiobooks.
 *
 * Props:
 *   format: 'ebook' | 'audiobook'   — which API namespace to hit
 *   pathPrefix: '/ebooks' | '/audiobooks'
 *   addLabel: button text in search results dropdown
 *   pairedFlagKey: 'also_audiobook' | 'also_ebook' — paired-format opt-in
 *   pairedFlagLabel: human label for the paired-format checkbox
 */
export default function MediaTab({ format, pathPrefix, addLabel, pairedFlagKey, pairedFlagLabel }) {
  const [books, setBooks] = useState([]);
  const [query, setQuery] = useState('');
  const { results, searching, searchedQuery, error: searchError, clear: clearSearch } = useSearch({
    query,
    format,
  });
  const [adding, setAdding] = useState(null);
  const [alsoOther, setAlsoOther] = useState(false);
  const [error, setError] = useState(null);
  const [activeBook, setActiveBook] = useState(null);
  const [toolbar, setToolbar] = useToolbarState(format);
  const [busy, setBusy] = useState({});
  const [toast, setToast] = useState(null);
  const searchBoxRef = useRef(null);
  const searchInputRef = useRef(null);

  // Ctrl/⌘ K focuses the metadata-search input — the *external* search
  // box at the top of the tab that hits Google Books / Open Library
  // to find candidates to add. The LibraryToolbar's `/` shortcut owns
  // the *internal* filter; the two surfaces are distinct enough to
  // warrant separate keys.
  useKeyboardShortcut(
    useCallback((e) => (e.key === 'k' || e.key === 'K') && (e.metaKey || e.ctrlKey), []),
    () => {
      searchInputRef.current?.focus();
      searchInputRef.current?.select();
    },
  );

  const filteredBooks = useMemo(() => applyToolbar(books, toolbar, format), [books, toolbar, format]);

  async function loadBooks() {
    try {
      setBooks(await getJSON(pathPrefix));
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    loadBooks();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathPrefix]);

  useEffect(() => {
    function onClick(e) {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target)) {
        clearSearch();
      }
    }
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [clearSearch]);

  async function add(candidate) {
    setAdding(`${candidate.provider}:${candidate.foreign_id}`);
    try {
      const payload = { ...candidate };
      if (pairedFlagKey) payload[pairedFlagKey] = alsoOther;
      await postJSON(pathPrefix, payload);
      setQuery('');
      clearSearch();
      setAlsoOther(false);
      await loadBooks();
    } catch (e) {
      setError(e.message);
    } finally {
      setAdding(null);
    }
  }

  async function remove(id) {
    try {
      await del(`${pathPrefix}/${id}`);
      await loadBooks();
    } catch (e) {
      setError(e.message);
    }
  }

  async function toggleMonitored(book) {
    try {
      const next = await patchJSON(`${pathPrefix}/${book.id}`, { monitored: !book.monitored });
      setBooks((bs) => bs.map((b) => (b.id === book.id ? next : b)));
      if (activeBook?.id === book.id) setActiveBook(next);
    } catch (e) {
      setError(e.message);
    }
  }

  // ---- Toolbar action wiring -------------------------------------------
  // All four actions surface a small toast on completion so the operator
  // sees the result without leaving the tab. Errors fall through to the
  // shared banner.

  function flag(key, value) {
    setBusy((prev) => ({ ...prev, [key]: value }));
  }

  async function runLoop(name, label) {
    flag(name, true);
    try {
      const out = await postJSON(`/system/loops/${name}/run`);
      setToast(`${label} kicked: ${summarize(out)}`);
    } catch (e) {
      setError(e.message);
    } finally {
      flag(name, false);
    }
  }

  async function onUpdateLibrary() {
    return runLoop('discovery', 'Update Library');
  }

  async function onRssSync() {
    return runLoop('grab', 'RSS Sync');
  }

  async function onUpdateFiltered() {
    flag('updateFiltered', true);
    try {
      const out = await postJSON('/books/bulk/rescan', {
        book_ids: filteredBooks.map((b) => b.id),
      });
      setToast(`Update Filtered: rescanned ${out.scanned}, updated ${out.updated}`);
      await loadBooks();
    } catch (e) {
      setError(e.message);
    } finally {
      flag('updateFiltered', false);
    }
  }

  async function onSearchFiltered() {
    flag('searchFiltered', true);
    try {
      const out = await postJSON('/wanted/bulk/search', {
        book_ids: filteredBooks.map((b) => b.id),
      });
      setToast(`Search Filtered: ${summarize(out)}`);
      await loadBooks();
    } catch (e) {
      setError(e.message);
    } finally {
      flag('searchFiltered', false);
    }
  }

  return (
    <div className="space-y-6">
      <div ref={searchBoxRef} className="relative max-w-2xl">
        <input
          ref={searchInputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search Google Books — title, author, ISBN…  (⌘K to focus)"
          className="w-full px-4 py-2.5 rounded-md bg-white border border-zinc-300 placeholder-zinc-400 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-900 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
        />
        <span aria-live="polite" className="absolute right-3 top-3 text-xs text-zinc-500 dark:text-zinc-400">
          {searching && <Working />}
        </span>
        {(searching || searchedQuery) && (
          <div className="absolute z-20 mt-1 w-full bg-white border border-zinc-200 rounded-md max-h-[28rem] overflow-auto shadow-lg dark:bg-zinc-900 dark:border-zinc-700">
            <SearchingFor words={searching ? query.trim() : null} />
            {searching && <GreyRows cover />}
            {pairedFlagKey && !searching && results.length > 0 && (
              <label className="flex items-center gap-2 px-3 py-2 border-b border-zinc-200 bg-zinc-50 text-xs text-zinc-600 dark:bg-zinc-800/60 dark:border-zinc-700 dark:text-zinc-300">
                <input
                  type="checkbox"
                  checked={alsoOther}
                  onChange={(e) => setAlsoOther(e.target.checked)}
                  className="accent-teal-600 dark:accent-teal-400"
                />
                {pairedFlagLabel}
              </label>
            )}
            {!searching && searchError && (
              <p className="px-3 py-3 text-sm text-red-600 dark:text-red-400">{searchError}</p>
            )}
            {!searching && !searchError && results.length === 0 && (
              <div className="px-3 py-3 text-sm text-zinc-500 dark:text-zinc-400">
                <p className="wrap-anywhere">{nothingFor(searchedQuery)}</p>
                <p className="mt-1 text-xs">
                  Without a Google Books API key the search hits anonymous rate limits quickly. Add one in Settings → Metadata.
                </p>
              </div>
            )}
            {!searching && results.map((r) => {
              const key = `${r.provider}:${r.foreign_id}`;
              return (
                <button
                  key={key}
                  disabled={adding === key}
                  onClick={() => add(r)}
                  className="flex gap-3 w-full px-3 py-2 text-left disabled:opacity-50 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                >
                  {r.cover_url ? (
                    <img src={r.cover_url} alt="" className="w-10 h-14 object-cover rounded-xs" />
                  ) : (
                    <div className="w-10 h-14 bg-zinc-200 dark:bg-zinc-800 rounded-xs" />
                  )}
                  <div className="flex-1 min-w-0">
                    <div className="text-zinc-900 dark:text-zinc-100 truncate">{r.title}</div>
                    <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
                      {(r.authors || []).join(', ') || '—'}
                    </div>
                  </div>
                  <span className="text-xs text-teal-600 dark:text-teal-400 self-center">
                    {adding === key ? 'adding…' : addLabel}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {error && (
        <p className="text-sm text-red-600 dark:text-red-400">
          {error}
          <button className="ml-2 underline" onClick={() => setError(null)}>dismiss</button>
        </p>
      )}

      {toast && (
        <p className="text-sm text-teal-700 dark:text-teal-300">
          {toast}
          <button className="ml-2 underline" onClick={() => setToast(null)}>dismiss</button>
        </p>
      )}

      {books.length > 0 && (
        <LibraryToolbar
          format={format}
          total={books.length}
          filtered={filteredBooks.length}
          state={toolbar}
          setState={setToolbar}
          busy={{
            updateLibrary: busy.discovery,
            updateFiltered: busy.updateFiltered,
            rssSync: busy.grab,
            searchFiltered: busy.searchFiltered,
          }}
          onUpdateLibrary={onUpdateLibrary}
          onUpdateFiltered={onUpdateFiltered}
          onRssSync={onRssSync}
          onSearchFiltered={onSearchFiltered}
        />
      )}

      {books.length === 0 ? (
        <div className="rounded-lg border border-zinc-200 bg-white p-8 text-center dark:border-zinc-800 dark:bg-zinc-900/50">
          <p className="text-zinc-700 dark:text-zinc-300 mb-1">
            No {format === 'audiobook' ? 'audiobooks' : format === 'comic' ? 'comics' : format === 'magazine' ? 'magazines' : 'eBooks'} yet.
          </p>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">Search above to add one.</p>
        </div>
      ) : filteredBooks.length === 0 ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          No books match the current filter.
        </p>
      ) : toolbar.view === 'list' ? (
        <BookList
          books={filteredBooks}
          format={format}
          onClick={setActiveBook}
          onToggleMonitor={toggleMonitored}
          onRemove={remove}
        />
      ) : toolbar.view === 'table' ? (
        <BookTable
          books={filteredBooks}
          format={format}
          sortKey={toolbar.sort}
          sortDir={toolbar.sortDir}
          onSort={(key) => setToolbar((s) => ({
            ...s,
            sort: key,
            // Toggle direction when clicking the same column; otherwise
            // start each new column ascending.
            sortDir: s.sort === key ? (s.sortDir === 'asc' ? 'desc' : 'asc') : 'asc',
          }))}
          onClick={setActiveBook}
          onToggleMonitor={toggleMonitored}
          onRemove={remove}
        />
      ) : (
        <div className={POSTER_GRID_CLASS[toolbar.posterSize] || POSTER_GRID_CLASS.md}>
          {filteredBooks.map((b) => (
            <BookCard
              key={b.id}
              book={b}
              format={format}
              onClick={() => setActiveBook(b)}
              onToggleMonitor={() => toggleMonitored(b)}
              onRemove={() => remove(b.id)}
            />
          ))}
        </div>
      )}

      <BookDrawer
        book={activeBook}
        format={format}
        pathPrefix={pathPrefix}
        onChange={(next) => {
          if (next && next.id) {
            setActiveBook(next);
            setBooks((bs) => bs.map((b) => (b.id === next.id ? next : b)));
          }
          loadBooks();
        }}
        onClose={() => setActiveBook(null)}
      />
    </div>
  );
}

function BookList({ books, format, onClick, onToggleMonitor, onRemove }) {
  // Compact list view — denser than the poster grid. Useful when the
  // operator is scanning by title or scrolling a large library.
  return (
    <ul className="divide-y divide-zinc-200 dark:divide-zinc-800 rounded-sm border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900">
      {books.map((b) => {
        const has = b[`has_${format}`];
        return (
          <li
            key={b.id}
            className="flex items-center gap-3 px-3 py-2 hover:bg-zinc-50 dark:hover:bg-zinc-800/50 cursor-pointer"
            onClick={() => onClick(b)}
          >
            {b.cover_url ? (
              <img src={b.cover_url} alt="" className="w-8 h-12 object-cover rounded-xs shrink-0" />
            ) : (
              <div className="w-8 h-12 bg-zinc-200 dark:bg-zinc-800 rounded-xs shrink-0" />
            )}
            <div className="flex-1 min-w-0">
              <Link
                to={`/books/${b.id}`}
                onClick={(e) => e.stopPropagation()}
                className="block text-sm text-zinc-900 dark:text-zinc-100 truncate hover:text-teal-700 dark:hover:text-teal-300"
                title={b.title}
              >
                {b.title}
              </Link>
              <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">{b.author}</div>
            </div>
            <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${
              has
                ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
                : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300'
            }`}>
              {has ? 'have' : b.status}
            </span>
            <button
              onClick={(e) => { e.stopPropagation(); onToggleMonitor(b); }}
              className={`text-xs px-1.5 py-0.5 rounded-sm ${
                b.monitored
                  ? 'text-teal-700 dark:text-teal-300'
                  : 'text-zinc-500 hover:text-zinc-700 dark:text-zinc-400 dark:hover:text-zinc-200'
              }`}
              title={b.monitored ? 'Unmonitor' : 'Monitor'}
            >
              {b.monitored ? 'Monitored' : 'Unmonitored'}
            </button>
            <button
              onClick={(e) => { e.stopPropagation(); onRemove(b.id); }}
              className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-500 dark:hover:text-red-400 opacity-0 group-hover:opacity-100"
            >
              Remove
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function BookTable({ books, format, sortKey, sortDir, onSort, onClick, onToggleMonitor, onRemove }) {
  // Sortable-column table — denser than list, clearer than poster.
  // Clicking a header sorts by that column (uses the same Toolbar
  // state so the sort selector + arrow stay in sync). Cover thumb
  // included in the title cell so the format-tab look stays
  // consistent across views.
  return (
    <div className="overflow-x-auto rounded-sm border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900">
      <table className="min-w-full text-sm">
        <thead className="border-b border-zinc-200 dark:border-zinc-800 text-xs uppercase tracking-wide text-zinc-500 dark:text-zinc-400">
          <tr>
            <Th onClick={() => onSort('title')} active={sortKey === 'title'} dir={sortDir}>
              Title
            </Th>
            <Th onClick={() => onSort('author')} active={sortKey === 'author'} dir={sortDir}>
              Author
            </Th>
            <Th onClick={() => onSort('status')} active={sortKey === 'status'} dir={sortDir}>
              Status
            </Th>
            <Th onClick={() => onSort('added')} active={sortKey === 'added'} dir={sortDir}>
              Added
            </Th>
            <th className="px-3 py-2 text-right">&nbsp;</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {books.map((b) => {
            const has = b[`has_${format}`];
            return (
              <tr
                key={b.id}
                onClick={() => onClick(b)}
                className="cursor-pointer hover:bg-zinc-50 dark:hover:bg-zinc-800/50"
              >
                <td className="px-3 py-2">
                  <div className="flex items-center gap-2 min-w-0">
                    {b.cover_url ? (
                      <img src={b.cover_url} alt="" className="w-7 h-10 object-cover rounded-xs shrink-0" />
                    ) : (
                      <div className="w-7 h-10 bg-zinc-200 dark:bg-zinc-800 rounded-xs shrink-0" />
                    )}
                    <Link
                      to={`/books/${b.id}`}
                      onClick={(e) => e.stopPropagation()}
                      className="text-zinc-900 dark:text-zinc-100 truncate hover:text-teal-700 dark:hover:text-teal-300"
                      title={b.title}
                    >
                      {b.title}
                    </Link>
                  </div>
                </td>
                <td className="px-3 py-2 text-zinc-600 dark:text-zinc-400 truncate max-w-[14rem]">{b.author}</td>
                <td className="px-3 py-2">
                  <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${
                    has
                      ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
                      : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300'
                  }`}>
                    {has ? 'have' : b.status}
                  </span>
                </td>
                <td className="px-3 py-2 text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
                  {b.created_at ? new Date(b.created_at).toLocaleDateString() : '—'}
                </td>
                <td className="px-3 py-2 text-right whitespace-nowrap">
                  <button
                    onClick={(e) => { e.stopPropagation(); onToggleMonitor(b); }}
                    className={`text-xs px-1.5 py-0.5 rounded-sm ${
                      b.monitored
                        ? 'text-teal-700 dark:text-teal-300'
                        : 'text-zinc-500 hover:text-zinc-700 dark:text-zinc-400 dark:hover:text-zinc-200'
                    }`}
                    title={b.monitored ? 'Unmonitor' : 'Monitor'}
                  >
                    {b.monitored ? '★' : '☆'}
                  </button>
                  <button
                    onClick={(e) => { e.stopPropagation(); onRemove(b.id); }}
                    className="ml-2 text-xs text-zinc-500 hover:text-red-600 dark:hover:text-red-400"
                  >
                    ×
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Th({ active, dir, onClick, children }) {
  return (
    <th
      onClick={onClick}
      className="px-3 py-2 text-left cursor-pointer select-none hover:text-zinc-700 dark:hover:text-zinc-200 whitespace-nowrap"
    >
      <span className="inline-flex items-center gap-1">
        {children}
        {active && <span className="text-[10px]">{dir === 'asc' ? '▲' : '▼'}</span>}
      </span>
    </th>
  );
}

function summarize(out) {
  if (!out) return 'done';
  // Loop runs return shape varies; just JSON-stringify the keys we know.
  if (typeof out === 'object') {
    const keys = Object.keys(out).filter((k) => typeof out[k] !== 'object');
    if (keys.length === 0) return 'done';
    return keys
      .slice(0, 3)
      .map((k) => `${k}=${out[k]}`)
      .join(', ');
  }
  return String(out);
}
