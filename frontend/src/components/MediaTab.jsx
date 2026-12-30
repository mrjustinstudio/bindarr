import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { del, getJSON, getPage, patchJSON, postJSON, imageSrc } from '../api.js';
import BookCard from './BookCard.jsx';
import BookDrawer from './BookDrawer.jsx';
import { GreyRows, SearchingFor, Working } from './Searching.jsx';
import LibraryToolbar, {
  POSTER_GRID_CLASS,
  toolbarParams,
  useToolbarState,
} from './LibraryToolbar.jsx';
import { nothingFor } from '../searching.js';
import { useSearch } from '../useSearch.js';
import { useKeyboardShortcut } from '../keyboard.js';
import { toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading, BookIcon } from './states.jsx';
import { useIsAdmin } from '../me.js';
import { Star } from 'lucide-react';
import { heldNote } from '../searchHeld.js';
import { N, labels, t } from '../i18n.js';

const PAGE = 120; // books per page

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
const AUTHOR_MONITOR_KEY = 'bindarr.new-author-monitor';

function savedAuthorMonitor() {
  try {
    const v = localStorage.getItem(AUTHOR_MONITOR_KEY) || '';
    return ['', 'all', 'future', 'missing'].includes(v) ? v : '';
  } catch {
    return '';
  }
}

// Whole sentences per kind, so each language can word them its own way.
const LOAD_FAILED = labels({
  ebook: N('Couldn’t load your eBooks.'),
  audiobook: N('Couldn’t load your audiobooks.'),
  comic: N('Couldn’t load your comics.'),
  magazine: N('Couldn’t load your magazines.'),
  manga: N('Couldn’t load your manga.'),
});
const LOADING = labels({
  ebook: N('Loading eBooks'),
  audiobook: N('Loading audiobooks'),
  comic: N('Loading comics'),
  magazine: N('Loading magazines'),
  manga: N('Loading manga'),
});
const NONE_YET = labels({
  ebook: N('No eBooks yet.'),
  audiobook: N('No audiobooks yet.'),
  comic: N('No comics yet.'),
  magazine: N('No magazines yet.'),
  manga: N('No manga yet.'),
});

// Book.status as shown on the badge (the codes stay as they are).
const STATUS_LABELS = labels({
  wanted: N('wanted'),
  downloading: N('downloading'),
  downloaded: N('downloaded'),
  missing: N('missing'),
});

export default function MediaTab({ format, pathPrefix, addLabel, pairedFlagKey, pairedFlagLabel }) {
  // Users browse read-only: no search-to-add box, no monitor / remove.
  const admin = useIsAdmin();
  // Monitor option for an author this add creates (remembered per browser).
  const [authorMonitor, setAuthorMonitor] = useState(savedAuthorMonitor);
  function chooseAuthorMonitor(v) {
    setAuthorMonitor(v);
    try {
      localStorage.setItem(AUTHOR_MONITOR_KEY, v);
    } catch {
      // private mode: this visit only
    }
  }
  // null until the first load answers: placeholders, not "No books yet".
  // One page at a time: the server filters and sorts, so a library of
  // 50,000 books opens as fast as one of 50.
  const [books, setBooks] = useState(null);
  const [counts, setCounts] = useState({ total: 0, filtered: 0 });
  const [loadingMore, setLoadingMore] = useState(false);
  const loadSeq = useRef(0);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [query, setQuery] = useState('');
  const { results, searching, searchedQuery, error: searchError, clear: clearSearch } = useSearch({
    query,
    format,
  });
  const [adding, setAdding] = useState(null);
  const [alsoOther, setAlsoOther] = useState(false);
  const [activeBook, setActiveBook] = useState(null);
  const [toolbar, setToolbar] = useToolbarState(format);
  const [busy, setBusy] = useState({});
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

  const filteredBooks = books || [];
  // The filter box waits for a pause in typing before asking the server.
  const [typed, setTyped] = useState(toolbar.text);
  useEffect(() => {
    const id = setTimeout(() => setTyped(toolbar.text), 300);
    return () => clearTimeout(id);
  }, [toolbar.text]);
  const listState = useMemo(
    () => ({ ...toolbar, text: typed }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [typed, toolbar.chipMonitored, toolbar.chipHasFiles, toolbar.chipMissingFiles, toolbar.sort, toolbar.sortDir],
  );

  // A failed first load shows the error card; a failed reload keeps the
  // books on screen and says so in a toast. keep=true reloads as many as
  // are on screen (after a change), otherwise the first page.
  async function loadBooks({ keep = false } = {}) {
    const seq = ++loadSeq.current;
    const limit = keep ? Math.min(500, Math.max(PAGE, books?.length || 0)) : PAGE;
    try {
      const page = await getPage(`${pathPrefix}?${toolbarParams(listState, { limit })}`);
      if (seq !== loadSeq.current) return; // a newer filter answered first
      setBooks(page.data);
      setCounts({ total: page.total, filtered: page.filtered });
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (seq !== loadSeq.current) return;
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  async function loadMore() {
    const seq = loadSeq.current;
    setLoadingMore(true);
    try {
      const page = await getPage(
        `${pathPrefix}?${toolbarParams(listState, { limit: PAGE, offset: books?.length || 0 })}`,
      );
      if (seq !== loadSeq.current) return;
      setBooks((bs) => {
        const seen = new Set((bs || []).map((b) => b.id));
        return [...(bs || []), ...page.data.filter((b) => !seen.has(b.id))];
      });
      setCounts({ total: page.total, filtered: page.filtered });
    } catch (e) {
      toastError(e);
    } finally {
      setLoadingMore(false);
    }
  }

  // Every id the filter keeps, not only the page on screen.
  async function filteredIds() {
    return getJSON(`${pathPrefix}/ids?${toolbarParams(listState)}`);
  }

  function retryLoad() {
    setLoadError(null);
    loadBooks();
  }

  useEffect(() => {
    // Each library route mounts its own MediaTab, so books start null.
    loaded.current = false;
    loadBooks();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathPrefix]);

  // A new filter or sort asks for its first page.
  const firstState = useRef(true);
  useEffect(() => {
    if (firstState.current) {
      firstState.current = false;
      return;
    }
    loadBooks();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listState]);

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
      if (authorMonitor) payload.author_monitor = authorMonitor;
      await postJSON(pathPrefix, payload);
      setQuery('');
      clearSearch();
      setAlsoOther(false);
      await loadBooks({ keep: true });
    } catch (e) {
      toastError(e);
    } finally {
      setAdding(null);
    }
  }

  async function remove(id) {
    try {
      await del(`${pathPrefix}/${id}`);
      await loadBooks({ keep: true });
    } catch (e) {
      toastError(e);
    }
  }

  async function toggleMonitored(book) {
    try {
      const next = await patchJSON(`${pathPrefix}/${book.id}`, { monitored: !book.monitored });
      setBooks((bs) => (bs || []).map((b) => (b.id === book.id ? next : b)));
      if (activeBook?.id === book.id) setActiveBook(next);
    } catch (e) {
      toastError(e);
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
      toast(t('{task} kicked: {summary}', { task: label, summary: summarize(out) }));
    } catch (e) {
      toastError(e);
    } finally {
      flag(name, false);
    }
  }

  async function onUpdateLibrary() {
    return runLoop('discovery', t('Update library'));
  }

  async function onRssSync() {
    return runLoop('grab', t('RSS sync'));
  }

  async function onUpdateFiltered() {
    flag('updateFiltered', true);
    try {
      const out = await postJSON('/books/bulk/rescan', {
        book_ids: await filteredIds(),
      });
      toast(t('Update filtered: rescanned {scanned}, updated {updated}', { scanned: out.scanned, updated: out.updated }));
      await loadBooks({ keep: true });
    } catch (e) {
      toastError(e);
    } finally {
      flag('updateFiltered', false);
    }
  }

  async function onSearchFiltered() {
    flag('searchFiltered', true);
    try {
      const out = await postJSON('/wanted/bulk/search', {
        book_ids: await filteredIds(),
      });
      toast(`${t('Search filtered: {summary}', { summary: summarize(out) })}${heldNote(out)}`);
      await loadBooks({ keep: true });
    } catch (e) {
      toastError(e);
    } finally {
      flag('searchFiltered', false);
    }
  }

  return (
    <div className="space-y-6">
      {admin && (
      <div ref={searchBoxRef} className="relative max-w-2xl">
        <input
          ref={searchInputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t('Search Google Books — title, author, ISBN…  (⌘K to focus)')}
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
            {!searching && results.length > 0 && (
              <label className="flex flex-wrap items-center gap-2 px-3 py-2 border-b border-zinc-200 bg-zinc-50 text-xs text-zinc-600 dark:bg-zinc-800/60 dark:border-zinc-700 dark:text-zinc-300">
                {t('If the author is new, follow')}
                <select
                  value={authorMonitor}
                  onChange={(e) => chooseAuthorMonitor(e.target.value)}
                  className="px-1.5 py-0.5 rounded-sm bg-white border border-zinc-300 text-xs text-zinc-900 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100"
                >
                  <option value="">{t('no other books')}</option>
                  <option value="all">{t('all their books')}</option>
                  <option value="future">{t('their future books')}</option>
                  <option value="missing">{t('their books I don’t have')}</option>
                </select>
              </label>
            )}
            {!searching && searchError && (
              <p className="px-3 py-3 text-sm text-red-600 dark:text-red-400">{searchError}</p>
            )}
            {!searching && !searchError && results.length === 0 && (
              <div className="px-3 py-3 text-sm text-zinc-500 dark:text-zinc-400">
                <p className="wrap-anywhere">{nothingFor(searchedQuery)}</p>
                <p className="mt-1 text-xs">
                  {t('Without a Google Books API key the search hits anonymous rate limits quickly. Add one in Settings → Metadata.')}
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
                    <img src={imageSrc(r.cover_url)} alt="" className="w-10 h-14 object-cover rounded-xs" />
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
                    {adding === key ? t('adding…') : addLabel}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>
      )}

      {counts.total > 0 && (
        <LibraryToolbar
          format={format}
          total={counts.total}
          filtered={counts.filtered}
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

      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={LOAD_FAILED[format] || t('Couldn’t load your books.')} />
      ) : books === null ? (
        <Loading shape="cards" label={LOADING[format] || t('Loading books')} />
      ) : counts.total === 0 ? (
        <Empty
          icon={<BookIcon />}
          title={NONE_YET[format] || t('No books yet.')}
          action={admin ? { label: t('Search to add one'), onClick: () => searchInputRef.current?.focus() } : undefined}
        >
          {admin ? t('Search above by title, author or ISBN, then pick a result to add it.') : null}
        </Empty>
      ) : counts.filtered === 0 ? (
        <Empty compact title={t('No books match this filter.')} action={{ label: t('Clear the filter'), onClick: () => setToolbar({ text: '', chipMonitored: false, chipHasFiles: false, chipMissingFiles: false }) }} />
      ) : toolbar.view === 'overview' ? (
        <BookOverview
          books={filteredBooks}
          format={format}
          onClick={setActiveBook}
          onToggleMonitor={admin ? toggleMonitored : undefined}
          onRemove={admin ? remove : undefined}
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
          onToggleMonitor={admin ? toggleMonitored : undefined}
          onRemove={admin ? remove : undefined}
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

      {books && books.length < counts.filtered && (
        <div className="flex justify-center py-4">
          <button
            type="button"
            className="inline-flex items-center justify-center min-h-9 px-4 rounded-md text-sm font-medium border border-zinc-300 text-zinc-800 hover:bg-zinc-100 disabled:opacity-60 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
            onClick={loadMore}
            disabled={loadingMore}
          >
            {loadingMore
              ? t('Loading…')
              : t('Show more ({shown} of {count})', { shown: books.length, count: counts.filtered })}
          </button>
        </div>
      )}

      <BookDrawer
        book={activeBook}
        format={format}
        pathPrefix={pathPrefix}
        onChange={(next) => {
          if (next && next.id) {
            setActiveBook(next);
            setBooks((bs) => (bs || []).map((b) => (b.id === next.id ? next : b)));
          }
          loadBooks({ keep: true });
        }}
        onClose={() => setActiveBook(null)}
      />
    </div>
  );
}

// Overview (DESIGN-RULES B2.2), as in Radarr and Sonarr: a row per book
// with its cover, title, author, year and series, and the start of its
// description.
function BookOverview({ books, format, onClick, onToggleMonitor, onRemove }) {
  return (
    <ul className="divide-y divide-zinc-200 dark:divide-zinc-800 rounded-sm border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900">
      {books.map((b) => {
        const has = b[`has_${format}`];
        const year = b.published_date ? String(b.published_date).slice(0, 4) : null;
        const series = b.series_name ? `${b.series_name}${b.series_position != null ? ` #${b.series_position}` : ''}` : null;
        return (
          <li
            key={b.id}
            className="group flex items-start gap-4 px-3 py-3 hover:bg-zinc-50 dark:hover:bg-zinc-800/50 cursor-pointer"
            onClick={() => onClick(b)}
          >
            {b.cover_url ? (
              <img src={imageSrc(b.cover_url)} alt="" loading="lazy" className="w-16 h-24 object-cover rounded-xs shrink-0" />
            ) : (
              <div className="w-16 h-24 bg-zinc-200 dark:bg-zinc-800 rounded-xs shrink-0" />
            )}
            <div className="flex-1 min-w-0">
              <Link
                to={`/books/${b.id}`}
                onClick={(e) => e.stopPropagation()}
                className="block font-medium text-zinc-900 dark:text-zinc-100 truncate hover:text-teal-700 dark:hover:text-teal-300"
                title={b.title}
              >
                {b.title}
              </Link>
              <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
                {[b.author, year, series].filter(Boolean).join(' · ')}
              </div>
              {b.description && (
                <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-300 line-clamp-2">{stripTags(b.description)}</p>
              )}
            </div>
            <span className={`shrink-0 text-xs uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${
              has
                ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
                : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300'
            }`}>
              {has ? t('have') : STATUS_LABELS[b.status] || b.status}
            </span>
            {onToggleMonitor && (
            <button
              onClick={(e) => { e.stopPropagation(); onToggleMonitor(b); }}
              className={`text-xs px-1.5 py-0.5 rounded-sm ${
                b.monitored
                  ? 'text-teal-700 dark:text-teal-300'
                  : 'text-zinc-500 hover:text-zinc-700 dark:text-zinc-400 dark:hover:text-zinc-200'
              }`}
              title={b.monitored ? t('Unmonitor') : t('Monitor')}
            >
              {b.monitored ? t('Monitored') : t('Unmonitored')}
            </button>
            )}
            {onRemove && (
            <button
              onClick={(e) => { e.stopPropagation(); onRemove(b.id); }}
              className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400 opacity-0 group-hover:opacity-100"
            >
              {t('Remove')}
            </button>
            )}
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
              {t('Title')}
            </Th>
            <Th onClick={() => onSort('author')} active={sortKey === 'author'} dir={sortDir}>
              {t('Author')}
            </Th>
            <Th onClick={() => onSort('status')} active={sortKey === 'status'} dir={sortDir}>
              {t('Status')}
            </Th>
            <Th onClick={() => onSort('added')} active={sortKey === 'added'} dir={sortDir}>
              {t('Added')}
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
                      <img src={imageSrc(b.cover_url)} alt="" className="w-7 h-10 object-cover rounded-xs shrink-0" />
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
                    {has ? t('have') : STATUS_LABELS[b.status] || b.status}
                  </span>
                </td>
                <td className="px-3 py-2 text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
                  {b.created_at ? new Date(b.created_at).toLocaleDateString() : '—'}
                </td>
                <td className="px-3 py-2 text-right whitespace-nowrap">
                  {onToggleMonitor && (
                  <button
                    onClick={(e) => { e.stopPropagation(); onToggleMonitor(b); }}
                    className={`text-xs px-1.5 py-0.5 rounded-sm ${
                      b.monitored
                        ? 'text-teal-700 dark:text-teal-300'
                        : 'text-zinc-500 hover:text-zinc-700 dark:text-zinc-400 dark:hover:text-zinc-200'
                    }`}
                    title={b.monitored ? t('Unmonitor') : t('Monitor')}
                  >
                    <Star size={14} fill={b.monitored ? 'currentColor' : 'none'} aria-hidden="true" />
                  </button>
                  )}
                  {onRemove && (
                  <button
                    onClick={(e) => { e.stopPropagation(); onRemove(b.id); }}
                    className="ml-2 text-xs text-zinc-500 dark:text-zinc-400 hover:text-red-600 dark:hover:text-red-400"
                  >
                    ×
                  </button>
                  )}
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
  if (!out) return t('done');
  // Loop runs return shape varies; just JSON-stringify the keys we know.
  if (typeof out === 'object') {
    const keys = Object.keys(out).filter((k) => typeof out[k] !== 'object');
    if (keys.length === 0) return t('done');
    return keys
      .slice(0, 3)
      .map((k) => `${k}=${out[k]}`)
      .join(', ');
  }
  return String(out);
}

// Descriptions can carry HTML from the provider; Overview shows plain text.
function stripTags(text) {
  return String(text).replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
}
