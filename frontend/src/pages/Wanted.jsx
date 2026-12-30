import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { getJSON, getPage, postJSON, withBase } from '../api.js';
import { usePageTitle } from '../usePageTitle.js';
import BookCard from '../components/BookCard.jsx';
import BookDrawer from '../components/BookDrawer.jsx';
import { Working } from '../components/Searching.jsx';
import { confirmAction, toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import { heldNote } from '../searchHeld.js';
import { N, labels, t, tp } from '../i18n.js';

const PAGE = 120; // books per page

const FORMATS = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'];
// A wanted book that's been sitting unfilled for over a month is the
// signal — auto-grab runs every 30 min, so a 30+ day failure to find
// anything means the operator should triage manually or unmonitor.
const STALE_WANTED_THRESHOLD_MS = 30 * 24 * 60 * 60 * 1000;

const VIEWS = [
  { id: 'missing', label: N('Missing') },
  { id: 'cutoff', label: N('Cutoff unmet') },
];

// Wanted has two lists: books not acquired yet (Missing) and books whose
// file is below the quality profile's cutoff (Cutoff unmet), which the grab
// sweep tries to upgrade.
export default function Wanted() {
  usePageTitle(t('Wanted'));
  const [params, setParams] = useSearchParams();
  const view = params.get('view') === 'cutoff' ? 'cutoff' : 'missing';
  return (
    <div className="space-y-4">
      <div role="tablist" aria-label={t('Wanted lists')} className="flex gap-1 border-b border-zinc-200 dark:border-zinc-800">
        {VIEWS.map((v) => (
          <button
            key={v.id}
            role="tab"
            aria-selected={view === v.id}
            onClick={() => setParams(v.id === 'missing' ? {} : { view: v.id })}
            className={`px-3 py-2 text-sm -mb-px border-b-2 ${
              view === v.id
                ? 'border-teal-600 text-teal-800 font-medium dark:border-teal-400 dark:text-teal-300'
                : 'border-transparent text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100'
            }`}
          >
            {t(v.label)}
          </button>
        ))}
      </div>
      {view === 'cutoff' ? <CutoffUnmet /> : <WantedMissing />}
    </div>
  );
}

const FORMAT_LABEL = labels({ ebook: N('Ebook'), audiobook: N('Audiobook'), comic: N('Comic'), magazine: N('Magazine'), manga: N('Manga') });

// The format chips and the bulk toasts name formats in lower case.
const FORMAT_CHIP = labels({ ebook: N('ebook'), audiobook: N('audiobook'), comic: N('comic'), manga: N('manga'), magazine: N('magazine') });
const FORMAT_IN_TOAST = labels({ ebook: N('eBook'), audiobook: N('audiobook'), comic: N('comic'), magazine: N('magazine'), manga: N('manga') });

function CutoffUnmet() {
  // Users can read the list; searching and quality settings are admin-only.
  const admin = useIsAdmin();
  // null until the first load answers: placeholders, then the list.
  const [rows, setRows] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [busy, setBusy] = useState(false);

  async function load() {
    try {
      setRows(await getJSON('/wanted/cutoff'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }
  useEffect(() => { load(); }, []);

  function retryLoad() {
    setLoadError(null);
    load();
  }

  async function searchAll() {
    setBusy(true);
    try {
      const ids = [...new Set(rows.map((r) => r.book.id))];
      const result = await postJSON('/wanted/bulk/search', { book_ids: ids });
      if (result?.skipped) toast.info(t('Not searched: {reason}.', { reason: result.skipped }));
      else toast(t('Checked {checked}, grabbed {grabbed}.{held}', { checked: result?.checked ?? 0, grabbed: result?.grabbed ?? 0, held: heldNote(result) }));
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Cutoff unmet')}</h1>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            {t('Books you have in a format below your quality profile’s cutoff. Auto-grab looks for a better copy on its schedule. Set the cutoff in Settings → Quality.')}
          </p>
        </div>
        {admin && rows?.length > 0 && (
          <button
            onClick={searchAll}
            disabled={busy}
            className="px-3 py-1.5 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
          >
            {busy ? t('Searching…') : t('Search all {n}', { n: rows.length })}
          </button>
        )}
      </div>
      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load the books below the cutoff.')} />
      ) : !rows ? (
        <Loading shape="rows" count={4} label={t('Loading books below the cutoff')} />
      ) : rows.length === 0 ? (
        <Empty title={t('Nothing below the cutoff.')} action={admin ? { to: '/settings/quality', label: t('Open quality settings') } : undefined}>
          {t('Every book you have meets your quality profile.')}{admin ? ` ${t('Raise the cutoff to look for better copies.')}` : ''}
        </Empty>
      ) : (
        <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {rows.map((r) => (
            <li key={`${r.book.id}-${r.format}`} className="py-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
              <Link to={`/books/${r.book.id}`} className="font-medium text-zinc-900 hover:underline dark:text-zinc-100">
                {r.book.title}
              </Link>
              <span className="text-zinc-600 dark:text-zinc-400">{r.book.author}</span>
              <span className="ml-auto text-zinc-700 dark:text-zinc-300">
                {t('{format}: {quality} → wants {cutoff} or better', {
                  format: FORMAT_LABEL[r.format] || r.format,
                  quality: (r.quality || t('unknown')).toUpperCase(),
                  cutoff: r.cutoff.toUpperCase(),
                })}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function WantedMissing() {
  // Users browse read-only: no select, bulk toolbar or per-book search.
  const admin = useIsAdmin();
  // null until the first load answers: placeholders, not "Nothing wanted".
  const [books, setBooks] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [activeFormats, setActiveFormats] = useState(new Set());
  const [activeStatus, setActiveStatus] = useState('open'); // 'open' | 'wanted' | 'downloading'
  const [sort, setSort] = useState('added_desc');
  const [textFilter, setTextFilter] = useState('');
  const [activeBook, setActiveBook] = useState(null);
  const [selected, setSelected] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(null); // 'unmonitor' | 'search' | 'delete' | 'set_format' | null
  const [formatPicker, setFormatPicker] = useState(null); // 'add' | 'drop' | null
  const [singleSearchId, setSingleSearchId] = useState(null);
  const filterRef = useRef(null);

  // One page at a time, filtered on the server, so a long wanted list
  // (after moving a big library over) opens at once.
  const [listCounts, setListCounts] = useState({ total: 0, filtered: 0 });
  const [counts, setCounts] = useState({ ebook: 0, audiobook: 0, comic: 0, magazine: 0, manga: 0 });
  const [loadingMore, setLoadingMore] = useState(false);
  const loadSeq = useRef(0);
  // The filter box waits for a pause in typing before asking the server.
  const [typed, setTyped] = useState('');
  useEffect(() => {
    const id = setTimeout(() => setTyped(textFilter), 300);
    return () => clearTimeout(id);
  }, [textFilter]);

  function listParams({ withText = true } = {}) {
    const params = new URLSearchParams();
    for (const f of activeFormats) params.append('formats', f);
    if (activeStatus !== 'open') params.append('status', activeStatus);
    params.append('sort', sort);
    if (withText && typed.trim()) params.append('q', typed.trim());
    return params;
  }

  async function load({ keep = false } = {}) {
    const seq = ++loadSeq.current;
    try {
      const params = listParams();
      params.append('limit', String(keep ? Math.min(500, Math.max(PAGE, books?.length || 0)) : PAGE));
      const [page, perFormat] = await Promise.all([
        getPage(`/wanted?${params.toString()}`),
        getJSON(`/wanted/counts?${listParams({ withText: false }).toString()}`),
      ]);
      if (seq !== loadSeq.current) return; // a newer filter answered first
      setBooks(page.data);
      setListCounts({ total: page.total, filtered: page.filtered });
      if (perFormat && typeof perFormat === 'object' && !Array.isArray(perFormat)) setCounts((c) => ({ ...c, ...perFormat }));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (seq !== loadSeq.current) return;
      // A failed first load shows the error card; a failed reload (a
      // filter change, after an action) keeps the books and toasts.
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  async function loadMore() {
    const seq = loadSeq.current;
    setLoadingMore(true);
    try {
      const params = listParams();
      params.append('limit', String(PAGE));
      params.append('offset', String(books?.length || 0));
      const page = await getPage(`/wanted?${params.toString()}`);
      if (seq !== loadSeq.current) return;
      setBooks((bs) => {
        const seen = new Set((bs || []).map((b) => b.id));
        return [...(bs || []), ...page.data.filter((b) => !seen.has(b.id))];
      });
      setListCounts({ total: page.total, filtered: page.filtered });
    } catch (e) {
      toastError(e);
    } finally {
      setLoadingMore(false);
    }
  }

  function retryLoad() {
    setLoadError(null);
    load();
  }

  const filtersOn = activeFormats.size > 0 || activeStatus !== 'open';
  function clearFilters() {
    setActiveFormats(new Set());
    setActiveStatus('open');
    setTextFilter('');
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeStatus, sort, activeFormats, typed]);

  function toggleFormat(f) {
    setActiveFormats((prev) => {
      const next = new Set(prev);
      if (next.has(f)) next.delete(f);
      else next.add(f);
      return next;
    });
  }

  function toggleSelected(id) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  // ESC clears selection / closes the format picker. (The confirm dialog
  // catches its own ESC first.) "/" focuses the filter input — only
  // when no other input/textarea has focus (let typists keep typing).
  useEffect(() => {
    function isTyping(target) {
      if (!target) return false;
      const tag = target.tagName;
      return tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable;
    }
    function onKey(e) {
      if (e.key === '/' && !activeBook && !isTyping(e.target)) {
        e.preventDefault();
        filterRef.current?.focus();
        return;
      }
      if (e.key !== 'Escape' || activeBook) return;
      if (formatPicker) {
        setFormatPicker(null);
      } else if (selected.size > 0) {
        setSelected(new Set());
      }
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [selected.size, activeBook, formatPicker]);

  async function bulkAction(kind) {
    if (selected.size === 0) return;
    if (kind === 'delete') {
      const n = selected.size;
      const ok = await confirmAction({
        title: n === 1 ? t('Delete this book?') : tp(n, 'Delete {n} book?', 'Delete {n} books?'),
        body: t('They’re taken out of Bindarr with their history, and reading lists won’t add them back. Files on disk aren’t touched.'),
        action: n === 1 ? t('Delete book') : tp(n, 'Delete {n} book', 'Delete {n} books'),
      });
      if (!ok) return;
    }
    setBulkBusy(kind);
    try {
      const path =
        kind === 'unmonitor' ? '/wanted/bulk/unmonitor'
        : kind === 'search' ? '/wanted/bulk/search'
        : '/wanted/bulk/delete';
      const result = await postJSON(path, { book_ids: [...selected] });
      showResult({ kind, result });
      setSelected(new Set());
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setBulkBusy(null);
    }
  }

  async function searchOne(book) {
    setSingleSearchId(book.id);
    try {
      const result = await postJSON('/wanted/bulk/search', { book_ids: [book.id] });
      // Same wording whether one book or many was searched.
      showResult({ kind: 'search', result });
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setSingleSearchId(null);
    }
  }

  async function bulkSetFormat(format, want) {
    if (selected.size === 0) return;
    setBulkBusy('set_format');
    try {
      const result = await postJSON('/wanted/bulk/set-format', {
        book_ids: [...selected],
        format,
        want,
      });
      showResult({
        kind: want ? 'add_format' : 'drop_format',
        result: { ...result, format },
      });
      setSelected(new Set());
      setFormatPicker(null);
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setBulkBusy(null);
    }
  }

  // The server already kept only the books matching the text filter.
  const filteredBooks = books || [];

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Wanted')}</h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              {admin
                ? t('Monitored books you don’t have yet. Auto-grab works through these every 30 minutes; open one to search by hand.')
                : t('Monitored books you don’t have yet. Auto-grab works through these every 30 minutes.')}
            </p>
          </div>
          {books && (
            <div className="text-sm tabular-nums text-zinc-700 dark:text-zinc-300">
              {tp(books.length, '{n} book', '{n} books')}
            </div>
          )}
        </div>

        <div className="flex flex-wrap gap-1.5">
          {FORMATS.map((f) => {
            const active = activeFormats.has(f);
            return (
              <button
                key={f}
                onClick={() => toggleFormat(f)}
                className={`text-xs px-2.5 py-1 rounded-full border transition ${
                  active
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {FORMAT_CHIP[f]} <span className="ml-1">{counts[f]}</span>
              </button>
            );
          })}
          {activeFormats.size > 0 && (
            <button
              onClick={() => setActiveFormats(new Set())}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Clear filters')}
            </button>
          )}
        </div>

        <div className="flex flex-wrap gap-3 text-sm items-center">
          <Filter
            label={t('Status')}
            value={activeStatus}
            onChange={setActiveStatus}
            options={[
              ['open', t('Wanted and downloading')],
              ['wanted', t('Wanted only')],
              ['downloading', t('Downloading only')],
            ]}
          />
          <Filter
            label={t('Sort')}
            value={sort}
            onChange={setSort}
            options={[
              ['added_desc', t('Newest first')],
              ['added_asc', t('Oldest first')],
              ['title', t('Title A→Z')],
            ]}
          />
          <input
            ref={filterRef}
            value={textFilter}
            onChange={(e) => setTextFilter(e.target.value)}
            placeholder={t('Filter by title or author… ( / )')}
            className="flex-1 min-w-[min(200px,100%)] px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
          {textFilter && (
            <>
              <button
                onClick={() => setTextFilter('')}
                className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
              >
                {t('Clear')}
              </button>
              <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
                {t('{shown} of {total}', { shown: filteredBooks.length, total: (books || []).length })}
              </span>
            </>
          )}
        </div>
      </div>

      <StaleWantedSection
        onAction={async () => { await load(); }}
        readOnly={!admin}
      />

      {admin && selected.size > 0 && (
        <div className="sticky top-2 z-10 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
          <span className="text-sm text-teal-900 dark:text-teal-100">
            {t('{n} selected', { n: selected.size })}
          </span>
          <button
            onClick={() => setSelected(new Set(filteredBooks.map((b) => b.id)))}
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
            onClick={() => bulkAction('search')}
            disabled={bulkBusy !== null}
            className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-100 disabled:opacity-50 dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-900/50"
          >
            {bulkBusy === 'search' ? <Working /> : t('Search now')}
          </button>
          <FormatPickerButton
            label={t('Want format…')}
            kind="add"
            picker={formatPicker}
            setPicker={setFormatPicker}
            busy={bulkBusy === 'set_format'}
            onPick={(f) => bulkSetFormat(f, true)}
          />
          <FormatPickerButton
            label={t('Drop format…')}
            kind="drop"
            picker={formatPicker}
            setPicker={setFormatPicker}
            busy={bulkBusy === 'set_format'}
            onPick={(f) => bulkSetFormat(f, false)}
          />
          <button
            onClick={() => bulkAction('unmonitor')}
            disabled={bulkBusy !== null}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {bulkBusy === 'unmonitor' ? t('Unmonitoring…') : t('Unmonitor')}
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
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load your wanted books.')} />
      ) : books === null ? (
        <Loading shape="cards" label={t('Loading wanted books')} />
      ) : listCounts.total === 0 && !filtersOn ? (
        <Empty title={t('Nothing is wanted right now.')} action={admin ? { to: '/ebooks', label: t('Add a book') } : undefined}>
          {t('Monitored books you don’t have yet show here until Bindarr finds them.')}
        </Empty>
      ) : listCounts.filtered === 0 ? (
        <Empty compact title={t('No books match these filters.')} action={{ label: t('Clear the filters'), onClick: clearFilters }} />
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {filteredBooks.map((b) => (
            <BookCard
              key={b.id}
              book={b}
              onClick={() => setActiveBook(b)}
              onSearch={admin ? () => searchOne(b) : undefined}
              searchBusy={singleSearchId === b.id}
              selected={admin && selected.has(b.id)}
              onToggleSelect={admin ? () => toggleSelected(b.id) : undefined}
            />
          ))}
        </div>
      )}

      {books && books.length < listCounts.filtered && (
        <div className="flex justify-center py-4">
          <button
            type="button"
            className="inline-flex items-center justify-center min-h-9 px-4 rounded-md text-sm font-medium border border-zinc-300 text-zinc-800 hover:bg-zinc-100 disabled:opacity-60 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
            onClick={loadMore}
            disabled={loadingMore}
          >
            {loadingMore
              ? t('Loading…')
              : t('Show more ({shown} of {count})', { shown: books.length, count: listCounts.filtered })}
          </button>
        </div>
      )}

      <BookDrawer
        book={activeBook}
        format="ebook"
        pathPrefix="/ebooks"
        onChange={(next) => {
          if (next && next.id) {
            setActiveBook(next);
            setBooks((bs) => (bs || []).map((b) => (b.id === next.id ? next : b)));
          }
          load();
        }}
        onClose={() => setActiveBook(null)}
      />
    </div>
  );
}

function StaleWantedSection({ onAction, readOnly = false }) {
  // Pulls only the 30 oldest still-wanted books and filters client-side
  // by the stale threshold. limit=30 gives plenty of headroom for the
  // top-10 cap we render (some of the oldest 30 may be just under the
  // threshold) without scanning every wanted book.
  const [stale, setStale] = useState([]);
  const [busy, setBusy] = useState(null); // {id, kind} | null
  const loaded = useRef(false);

  async function load() {
    try {
      const data = await getJSON('/wanted?status=wanted&sort=added_asc&limit=30');
      const cutoff = Date.now() - STALE_WANTED_THRESHOLD_MS;
      setStale(
        data
          .filter((b) => b.created_at && new Date(b.created_at).getTime() <= cutoff)
          .slice(0, 10),
      );
      loaded.current = true;
    } catch (e) {
      // A failed first load stays quiet: the main list shows the error.
      if (loaded.current) toastError(e);
    }
  }

  useEffect(() => {
    load();
  }, []);

  async function singleAction(book, kind) {
    setBusy({ id: book.id, kind });
    try {
      const path = kind === 'search' ? '/wanted/bulk/search' : '/wanted/bulk/unmonitor';
      const result = await postJSON(path, { book_ids: [book.id] });
      showResult({ kind, result });
      await load();
      await onAction?.();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(null);
    }
  }

  if (stale.length === 0) return null;

  return (
    <section className="rounded-lg border border-amber-300/60 bg-amber-50/40 p-4 dark:border-amber-900/60 dark:bg-amber-950/20">
      <div className="flex items-baseline justify-between gap-3 flex-wrap mb-3">
        <div>
          <h2 className="text-sm font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-300">
            {t('Waiting longest')}
          </h2>
          <p className="text-xs text-zinc-500 dark:text-zinc-400 mt-0.5">
            {t('Wanted for over 30 days with nothing found.')}{readOnly ? '' : ` ${t('Search again, or unmonitor the ones you no longer need.')}`}
          </p>
        </div>
      </div>
      <div className="space-y-1.5">
        {stale.map((b) => (
          <StaleWantedRow
            key={b.id}
            book={b}
            busy={busy?.id === b.id ? busy.kind : null}
            onSearch={() => singleAction(b, 'search')}
            onUnmonitor={() => singleAction(b, 'unmonitor')}
            readOnly={readOnly}
          />
        ))}
      </div>
    </section>
  );
}

function StaleWantedRow({ book, busy, onSearch, onUnmonitor, readOnly = false }) {
  const age = staleAge(book.created_at);
  const wantedFormats = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'].filter(
    (f) => book[`want_${f}`] && !book[`has_${f}`],
  );
  return (
    <div className="flex items-center gap-3 rounded-md bg-white px-3 py-2 dark:bg-zinc-900">
      {book.cover_url ? (
        <img src={withBase(book.cover_url)} alt="" className="w-8 h-12 object-cover rounded-xs shrink-0" />
      ) : (
        <div className="w-8 h-12 bg-zinc-100 dark:bg-zinc-800 rounded-xs shrink-0" />
      )}
      <div className="flex-1 min-w-0">
        <div className="text-sm text-zinc-900 dark:text-zinc-100 truncate">{book.title}</div>
        <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
          {book.author}
          {wantedFormats.length > 0 && (
            <span className="ml-2 opacity-75">{t('· wants {formats}', { formats: wantedFormats.join(' + ') })}</span>
          )}
        </div>
      </div>
      {age && (
        <span
          className={`text-xs uppercase tracking-wide px-1.5 py-0.5 rounded-sm whitespace-nowrap ${age.className}`}
          title={t('Added {date}', { date: new Date(book.created_at).toLocaleDateString() })}
        >
          {age.label}
        </span>
      )}
      {!readOnly && (
      <div className="flex gap-1.5">
        <button
          onClick={onSearch}
          disabled={busy !== null}
          className="text-xs px-2 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-50 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
        >
          {busy === 'search' ? <Working /> : t('Search')}
        </button>
        <button
          onClick={onUnmonitor}
          disabled={busy !== null}
          className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
        >
          {busy === 'unmonitor' ? t('Unmonitoring…') : t('Unmonitor')}
        </button>
      </div>
      )}
    </div>
  );
}

// Heat scale tuned for the wanted timescale (longer than failed/stuck
// since wanted books legitimately wait days while auto-grab works).
// Neutral 30-90d, amber 90-180d, red >180d.
function staleAge(iso) {
  if (!iso) return null;
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) return null;
  const days = Math.floor(ms / (1000 * 60 * 60 * 24));
  let label;
  if (days < 30) label = t('{n}d', { n: days });
  else if (days < 365) label = t('{n}mo', { n: Math.floor(days / 30) });
  else label = t('{n}y', { n: Math.floor(days / 365) });
  let className = 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300';
  if (days >= 180) {
    className = 'bg-red-200 text-red-800 dark:bg-red-900/60 dark:text-red-200';
  } else if (days >= 90) {
    className = 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200';
  }
  return { label, className };
}

// An action's result as a toast; a skipped search is info, not done.
function showResult(r) {
  if (r.kind === 'search' && r.result?.skipped) toast.info(summarizeBulk(r));
  else toast(summarizeBulk(r));
}

function summarizeBulk({ kind, result }) {
  if (kind === 'unmonitor') return tp(result.updated, 'Unmonitored {n} book.', 'Unmonitored {n} books.');
  if (kind === 'delete') return tp(result.deleted, 'Deleted {n} book.', 'Deleted {n} books.');
  if (kind === 'search') {
    if (result.skipped) return t('Search skipped: {reason}', { reason: result.skipped });
    return tp(result.checked, 'Searched {n} target, grabbed {grabbed}.{held}', 'Searched {n} targets, grabbed {grabbed}.{held}', {
      grabbed: result.grabbed,
      held: heldNote(result),
    });
  }
  if (kind === 'add_format' || kind === 'drop_format') {
    const vars = { format: FORMAT_IN_TOAST[result.format] || result.format, skipped: result.skipped };
    if (result.skipped > 0) {
      return kind === 'add_format'
        ? tp(result.updated, 'Now wanting the {format} of {n} book ({skipped} already set).', 'Now wanting the {format} of {n} books ({skipped} already set).', vars)
        : tp(result.updated, 'No longer wanting the {format} of {n} book ({skipped} already set).', 'No longer wanting the {format} of {n} books ({skipped} already set).', vars);
    }
    return kind === 'add_format'
      ? tp(result.updated, 'Now wanting the {format} of {n} book.', 'Now wanting the {format} of {n} books.', vars)
      : tp(result.updated, 'No longer wanting the {format} of {n} book.', 'No longer wanting the {format} of {n} books.', vars);
  }
  return t('Done.');
}

function FormatPickerButton({ label, kind, picker, setPicker, busy, onPick }) {
  // Open/close behavior is mutually exclusive between the two pickers
  // — clicking the other side closes whichever one is open.
  const open = picker === kind;
  const FORMATS_LIST = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'];
  const FORMAT_LABELS = {
    ebook: t('eBook'),
    audiobook: t('Audiobook'),
    comic: t('Comic'),
    magazine: t('Magazine'),
    manga: t('Manga'),
  };
  return (
    <span className="relative">
      <button
        onClick={() => setPicker(open ? null : kind)}
        disabled={busy}
        className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
      >
        {busy && open ? t('Working…') : label}
      </button>
      {open && (
        <div className="absolute z-20 mt-1 right-0 min-w-[160px] rounded-md border border-zinc-200 bg-white shadow-lg dark:border-zinc-700 dark:bg-zinc-900">
          {FORMATS_LIST.map((f) => (
            <button
              key={f}
              onClick={() => onPick(f)}
              disabled={busy}
              className="block w-full px-3 py-1.5 text-left text-xs text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:text-zinc-200 dark:hover:bg-zinc-800"
            >
              {FORMAT_LABELS[f]}
            </button>
          ))}
        </div>
      )}
    </span>
  );
}

function Filter({ label, value, onChange, options }) {
  return (
    <label className="flex items-center gap-2">
      <span className="text-xs uppercase tracking-wide text-zinc-500 dark:text-zinc-400">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
      >
        {options.map(([v, label]) => (
          <option key={v} value={v}>{label}</option>
        ))}
      </select>
    </label>
  );
}
