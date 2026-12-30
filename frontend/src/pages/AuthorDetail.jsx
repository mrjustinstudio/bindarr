import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router';
import { getJSON, patchJSON, postJSON, imageSrc } from '../api.js';
import { formatBytes } from '../format.js';
import BookCard from '../components/BookCard.jsx';
import BookDrawer from '../components/BookDrawer.jsx';
import RecentActivity from '../components/RecentActivity.jsx';
import EditableName from '../components/EditableName.jsx';
import { Working } from '../components/Searching.jsx';
import { usePageTitle } from '../usePageTitle.js';
import { toast, toastError } from '../feedback.js';
import { Bone, BookIcon, Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import FolderPicker from '../components/FolderPicker.jsx';
import { heldNote } from '../searchHeld.js';
import { N, labels, t, tp } from '../i18n.js';

const FORMAT_KEYS = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'];
// Format names as shown on the stats and filter chips (plural).
const FORMAT_PLURALS = labels({
  ebook: N('eBooks'),
  audiobook: N('Audiobooks'),
  comic: N('Comics'),
  magazine: N('Magazines'),
  manga: N('Mangas'),
});


// Monitor options (backend: services/author_monitor.py). Choosing one sets
// every existing book of this author and the rule for books found later.
const MONITOR_OPTIONS = [
  { value: 'all', label: N('All books') },
  { value: 'future', label: N('Future books') },
  { value: 'missing', label: N('Missing books') },
  { value: 'none', label: N('None') },
];
const MONITOR_HELP = N('Which of this author’s books Bindarr looks for. Changing it updates every book of this author.');
export default function AuthorDetail() {
  const { id } = useParams();
  // Users browse read-only: no monitor option, refresh, search or select.
  const admin = useIsAdmin();
  const [author, setAuthor] = useState(null);
  usePageTitle(author?.name || null);
  const [books, setBooks] = useState([]);
  // author stays null until the first load answers (placeholders); a
  // failed first load shows the error card, a failed reload a toast.
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [refreshing, setRefreshing] = useState(false);
  const [searchingWanted, setSearchingWanted] = useState(false);
  // Multi-select on the books grid for bulk monitor/unmonitor.
  // Mirrors the Wanted page pattern: clicking a card's checkbox
  // toggles selection; sticky toolbar shows aggregate actions; ESC
  // clears.
  const [selectedBookIds, setSelectedBookIds] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);

  // Books that still want at least one format. The bulk-search endpoint
  // re-checks eligibility server-side, but we use this list to gate the
  // button and to show "search N wanted books" copy.
  const wantedBookIds = books
    .filter((b) => b.status !== 'downloaded')
    .map((b) => b.id);

  async function searchWanted() {
    if (wantedBookIds.length === 0) return;
    setSearchingWanted(true);
    try {
      const result = await postJSON('/wanted/bulk/search', { book_ids: wantedBookIds });
      if (result?.skipped) toast.info(summarizeSearch(result));
      else toast(summarizeSearch(result));
      await load();
    } catch (e) {
      toastError(e);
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
    // Another author's page: start again from placeholders.
    loaded.current = false;
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  async function setMonitorOption(option) {
    try {
      const next = await postJSON(`/authors/${id}/monitor`, { option });
      setAuthor(next);
      const label = MONITOR_OPTIONS.find((o) => o.value === option)?.label;
      toast(t('Monitoring: {option}.', { option: label ? t(label) : option }));
      await load();
    } catch (e) {
      toastError(e);
    }
  }

  async function refresh() {
    setRefreshing(true);
    try {
      const data = await postJSON(`/authors/${id}/refresh`, {});
      toast(data?.added > 0
        ? tp(data.added, 'Refreshed: added {n} new book.', 'Refreshed: added {n} new books.')
        : t('Refreshed: no new books found.'));
      await load();
    } catch (e) {
      toastError(e);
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
      toastError(e);
    }
  }

  function toggleSelectedBook(bookId) {
    setSelectedBookIds((prev) => {
      const next = new Set(prev);
      if (next.has(bookId)) next.delete(bookId);
      else next.add(bookId);
      return next;
    });
  }

  async function bulkBookMonitor(monitored) {
    if (selectedBookIds.size === 0) return;
    setBulkBusy(true);
    try {
      const path = monitored ? '/wanted/bulk/monitor' : '/wanted/bulk/unmonitor';
      const result = await postJSON(path, { book_ids: [...selectedBookIds] });
      const counts = { updated: result.updated, requested: result.requested };
      toast(monitored ? t('Monitored {updated} of {requested}.', counts) : t('Unmonitored {updated} of {requested}.', counts));
      setSelectedBookIds(new Set());
      await load();
    } catch (e) {
      toastError(e);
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
    if (loadError?.status === 404) {
      return (
        <Empty title={t('This author isn’t here any more.')} action={{ to: '/authors', label: t('Back to authors') }}>
          {t('It may have been deleted, or its last book removed.')}
        </Empty>
      );
    }
    if (loadError) {
      return (
        <div className="space-y-4">
          <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load this author.')} />
          <Link to="/authors" className="text-sm text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
            {t('← All authors')}
          </Link>
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <div className="rounded-lg border border-zinc-200 bg-white p-4 space-y-3 dark:border-zinc-800 dark:bg-zinc-900">
          <Bone className="h-7 w-56" />
          <Bone className="h-4 w-72 max-w-full" />
        </div>
        <Loading shape="cards" label={t('Loading this author')} />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="text-sm">
        <Link to="/authors" className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          {t('← All authors')}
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
                <Stat label={t('Books')} value={stats.total} />
                <Stat label={t('Monitored')} value={stats.monitored} />
                {author.size_bytes > 0 && (
                  <Stat label={t('On disk')} value={formatBytes(author.size_bytes)} accent />
                )}
                {FORMAT_KEYS.map((f) =>
                  formatCounts[f].have > 0 ? (
                    <Stat key={f} label={FORMAT_PLURALS[f]} value={formatCounts[f].have} accent />
                  ) : null,
                )}
              </div>
              {admin && (
                <div className="mt-2">
                  <FolderPicker
                    value={author.library_folder_id}
                    onChange={async (v) => {
                      try {
                        setAuthor(await patchJSON(`/authors/${author.id}`, { library_folder_id: v }));
                      } catch (e) {
                        toastError(e);
                      }
                    }}
                  />
                </div>
              )}
            </div>

            <div className="flex items-center gap-2">
              {admin && (
              <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
                {t('Monitor')}
                <select
                  value={author.monitor_option || (author.monitored ? 'all' : 'none')}
                  onChange={(e) => setMonitorOption(e.target.value)}
                  title={t(MONITOR_HELP)}
                  className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
                >
                  {MONITOR_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>{t(o.label)}</option>
                  ))}
                </select>
              </label>
              )}
              <div className="flex flex-col items-stretch gap-0.5">
                {admin && (
                <button
                  onClick={refresh}
                  disabled={refreshing}
                  title={t("Pull this author's bibliography from the metadata provider — adds new books")}
                  className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
                >
                  {refreshing ? t('Refreshing…') : t('Refresh')}
                </button>
                )}
                <RefreshFreshness iso={author.last_refreshed_at} />
                {author.last_refresh_added != null && author.last_refreshed_at && (
                  <RefreshDelta added={author.last_refresh_added} />
                )}
              </div>
              {admin && (
              <button
                onClick={searchWanted}
                disabled={searchingWanted || wantedBookIds.length === 0}
                title={
                  wantedBookIds.length === 0
                    ? t('No wanted books from this author')
                    : tp(wantedBookIds.length, 'Run auto-grab pick over {n} wanted book', 'Run auto-grab pick over {n} wanted books')
                }
                className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
              >
                {searchingWanted ? <Working /> : t('Search {n} wanted', { n: wantedBookIds.length })}
              </button>
              )}
            </div>
          </div>

          {admin && (
          <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
            {t('All books: every book, now and as new ones appear. Future books: only books published from today. Missing books: books you don’t have yet (no upgrades of the ones you do). None: no books, and new ones aren’t added. Discovery looks for new books every 6 hours.')}
          </p>
          )}
        </div>
      </div>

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
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {FORMAT_PLURALS[f]} <span className="ml-1 tabular-nums">{c.wanted}</span>
              </button>
            );
          })}
          {activeFormats.size > 0 && (
            <button
              onClick={() => setActiveFormats(new Set())}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Clear')}
            </button>
          )}
          <span className="mx-1 h-5 w-px bg-zinc-300 dark:bg-zinc-700" aria-hidden />
          <button
            onClick={() => setWantedOnly((v) => !v)}
            title={t('Hide books that are fully downloaded')}
            className={`text-xs px-2.5 py-1 rounded-full border transition ${
              wantedOnly
                ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
                : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
            }`}
          >
            {t('Wanted only')}
          </button>
          <input
            value={textFilter}
            onChange={(e) => setTextFilter(e.target.value)}
            placeholder={t('Filter by title…')}
            className="flex-1 min-w-[min(180px,100%)] px-2.5 py-1 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-xs focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
          />
          {textFilter && (
            <button
              onClick={() => setTextFilter('')}
              className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Clear')}
            </button>
          )}
          <label className="flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
            {t('Sort')}
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value)}
              className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
            >
              <option value="series">{t('Series order')}</option>
              <option value="title">{t('Title A→Z')}</option>
              <option value="added">{t('Recently added')}</option>
            </select>
          </label>
        </div>
      )}

      {books.length === 0 ? (
        <Empty
          icon={<BookIcon />}
          title={t('No books for this author yet.')}
          action={admin ? { label: refreshing ? t('Refreshing…') : t('Refresh'), onClick: refresh } : undefined}
        >
          {admin ? t('Refresh to pull their bibliography from the metadata providers.') : null}
        </Empty>
      ) : filteredSorted.length === 0 ? (
        <Empty
          compact
          title={t('No books match these filters.')}
          action={{
            label: t('Clear the filters'),
            onClick: () => { setActiveFormats(new Set()); setWantedOnly(false); setTextFilter(''); },
          }}
        />
      ) : (
        <>
          {admin && selectedBookIds.size > 0 && (
            <div className="sticky top-2 z-10 mb-4 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
              <span className="text-sm text-teal-900 dark:text-teal-100">
                {t('{n} selected', { n: selectedBookIds.size })}
              </span>
              <button
                onClick={() => setSelectedBookIds(new Set(filteredSorted.map((b) => b.id)))}
                className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
              >
                {t('Select all visible')}
              </button>
              <button
                onClick={() => setSelectedBookIds(new Set())}
                className="text-xs text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
              >
                {t('Clear')}
              </button>
              <span className="flex-1" />
              <button
                onClick={() => bulkBookMonitor(true)}
                disabled={bulkBusy}
                className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-100 disabled:opacity-50 dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-900/50"
              >
                {bulkBusy ? t('Working…') : t('Monitor')}
              </button>
              <button
                onClick={() => bulkBookMonitor(false)}
                disabled={bulkBusy}
                className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-600 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                {t('Unmonitor')}
              </button>
            </div>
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

      <RecentActivity authorId={author.id} title={t('Recent activity')} />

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
      <span className="text-xs text-center text-zinc-500 dark:text-zinc-400">
        {t('no new books')}
      </span>
    );
  }
  const parts = [];
  if (added) parts.push(t('+{n} new', { n: added }));
  if (linked) parts.push(t('{n} linked', { n: linked }));
  return (
    <span className="text-xs text-center text-teal-700 dark:text-teal-400 tabular-nums">
      {parts.join(' · ')}
    </span>
  );
}

function RefreshFreshness({ iso }) {
  // Tiny status line under Refresh now: "last refreshed 2h ago" /
  // "5d ago" / "—" when never. Amber past 7 days so the operator
  // notices stale entries without reading the row hover.
  if (!iso) {
    return <span className="text-xs text-zinc-500 dark:text-zinc-400 text-center">{t('never refreshed')}</span>;
  }
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) {
    return <span className="text-xs text-zinc-500 dark:text-zinc-400 text-center">—</span>;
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
      className={`text-xs text-center tabular-nums ${stale ? 'text-amber-700 dark:text-amber-400' : 'text-zinc-500 dark:text-zinc-400'}`}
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
            style={{ backgroundImage: `url(${imageSrc(url)})` }}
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
      <span className="text-xs uppercase tracking-wide">{label}</span>
    </span>
  );
}

function summarizeSearch(r) {
  if (!r) return '';
  if (r.skipped) return t('Search skipped: {reason}', { reason: r.skipped });
  return tp(r.checked, 'Searched {n} target, grabbed {grabbed}.{held}', 'Searched {n} targets, grabbed {grabbed}.{held}', {
    grabbed: r.grabbed,
    held: heldNote(r),
  });
}
