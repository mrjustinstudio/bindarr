import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { del, getJSON, patchJSON, postJSON } from '../api.js';
import { formatBytes } from '../format.js';
import BookCard from '../components/BookCard.jsx';
import BookDrawer from '../components/BookDrawer.jsx';
import RecentActivity from '../components/RecentActivity.jsx';
import EditableName from '../components/EditableName.jsx';
import { Working } from '../components/Searching.jsx';
import { usePageTitle } from '../usePageTitle.js';
import { confirmAction, toast, toastError } from '../feedback.js';
import { Bone, BookIcon, Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import FolderPicker from '../components/FolderPicker.jsx';
import { heldNote } from '../searchHeld.js';
import { t, tp } from '../i18n.js';

export default function SeriesDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  // Users browse read-only: no monitor, refresh, search, remove or select.
  const admin = useIsAdmin();
  const [series, setSeries] = useState(null);
  usePageTitle(series?.name || null);
  const [books, setBooks] = useState([]);
  // series stays null until the first load answers (placeholders); a
  // failed first load shows the error card, a failed reload a toast.
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [refreshing, setRefreshing] = useState(false);
  const [activeBook, setActiveBook] = useState(null);
  const [textFilter, setTextFilter] = useState('');
  const [searchingWanted, setSearchingWanted] = useState(false);
  const [selectedBookIds, setSelectedBookIds] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);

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
    try {
      const result = await postJSON('/wanted/bulk/search', { book_ids: wantedBookIds });
      if (result?.skipped) toast.info(t('Search skipped: {reason}', { reason: result.skipped }));
      else toast(`${tp(result.checked, 'Searched {n} target, grabbed {grabbed}.', 'Searched {n} targets, grabbed {grabbed}.', { grabbed: result.grabbed })}${heldNote(result)}`);
      await load();
    } catch (e) {
      toastError(e);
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
    // Another series' page: start again from placeholders.
    loaded.current = false;
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  async function toggleMonitor() {
    try {
      const next = await patchJSON(`/series/${id}`, { monitored: !series.monitored });
      setSeries(next);
    } catch (e) {
      toastError(e);
    }
  }

  async function refresh() {
    setRefreshing(true);
    try {
      const data = await postJSON(`/series/${id}/refresh`, {});
      const counts = { added: data?.added, linked: data?.linked };
      if (data?.added > 0 && data?.linked > 0) toast(t('Refreshed: added {added}, linked {linked} you already had.', counts));
      else if (data?.added > 0) toast(t('Refreshed: added {added}.', counts));
      else if (data?.linked > 0) toast(t('Refreshed: linked {linked} you already had.', counts));
      else toast(t('Refreshed: no new books found.'));
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setRefreshing(false);
    }
  }

  async function removeSeries() {
    const ok = await confirmAction({
      title: t('Remove this series?'),
      body: t('Bindarr stops tracking it and won’t add new books from it. Your books and their files stay.'),
      action: t('Remove series'),
    });
    if (!ok) return;
    try {
      await del(`/series/${id}`);
      toast(t('Removed {name}.', { name: series.name }));
      navigate('/series');
    } catch (e) {
      toastError(e);
    }
  }

  if (!series) {
    if (loadError?.status === 404) {
      return (
        <Empty title={t('This series isn’t here any more.')} action={{ to: '/series', label: t('Back to series') }}>
          {t('It may have been removed.')}
        </Empty>
      );
    }
    if (loadError) {
      return (
        <div className="space-y-4">
          <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load this series.')} />
          <Link to="/series" className="text-sm text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
            ← {t('All series')}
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
        <Loading shape="cards" label={t('Loading this series')} />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="text-sm">
        <Link to="/series" className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          ← {t('All series')}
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
              {t('by {author}', {
                author: (
                  <Link to={`/authors/${series.author_id}`} className="text-teal-700 underline underline-offset-2 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300">
                    {series.author}
                  </Link>
                ),
              })}
              {' · '}
              <span className="tabular-nums">{tp(books.length, '{n} book', '{n} books')}</span>
              {series.size_bytes > 0 && (
                <>
                  {' · '}
                  <span className="text-teal-700 dark:text-teal-400 tabular-nums">
                    {t('{size} on disk', { size: formatBytes(series.size_bytes) })}
                  </span>
                </>
              )}
            </p>
            {admin && (
              <div className="mt-2">
                <FolderPicker
                  value={series.library_folder_id}
                  onChange={async (v) => {
                    try {
                      setSeries(await patchJSON(`/series/${id}`, { library_folder_id: v }));
                    } catch (e) {
                      toastError(e);
                    }
                  }}
                />
              </div>
            )}
            {series.metadata_provider && series.foreign_id && (
              <p className="mt-1 text-xs text-teal-700 dark:text-teal-400">
                {admin
                  ? t('Tracked by {provider} (id {id}) — Refresh lists its issues straight from there.', { provider: series.metadata_provider, id: series.foreign_id })
                  : t('Tracked by {provider} (id {id}), which lists its issues.', { provider: series.metadata_provider, id: series.foreign_id })}
              </p>
            )}
          </div>

          <div className="flex items-center gap-2">
            {admin && (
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
              {t('Monitor')}
            </label>
            )}
            <div className="flex flex-col items-stretch gap-0.5">
              {admin && (
              <button
                onClick={refresh}
                disabled={refreshing}
                title={t('Pull this series\'s books from the metadata provider — adds new issues / linked books')}
                className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
              >
                {refreshing ? t('Refreshing…') : t('Refresh')}
              </button>
              )}
              <RefreshFreshness iso={series.last_refreshed_at} />
              {(series.last_refresh_added != null || series.last_refresh_linked != null) && series.last_refreshed_at && (
                <RefreshDelta
                  added={series.last_refresh_added}
                  linked={series.last_refresh_linked}
                />
              )}
            </div>
            {admin && (
            <>
            <button
              onClick={searchWanted}
              disabled={searchingWanted || wantedBookIds.length === 0}
              title={
                wantedBookIds.length === 0
                  ? t('No wanted books in this series')
                  : tp(wantedBookIds.length, 'Run auto-grab pick over {n} wanted book', 'Run auto-grab pick over {n} wanted books')
              }
              className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 disabled:cursor-not-allowed dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
            >
              {searchingWanted ? <Working /> : t('Search {n} wanted', { n: wantedBookIds.length })}
            </button>
            <button
              onClick={removeSeries}
              className="text-xs px-3 py-1.5 rounded-sm text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
            >
              {t('Remove')}
            </button>
            </>
            )}
          </div>
        </div>

        {admin && (
        <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
          {t('When monitored, discovery looks for new issues every 6 hours and either adds them or links books you already have to this series. Remove stops tracking the series but keeps your books.')}
        </p>
        )}
      </div>

      {books.length > 0 && (
        <div className="flex items-center gap-2 flex-wrap">
          <input
            value={textFilter}
            onChange={(e) => setTextFilter(e.target.value)}
            placeholder={t('Filter by title…')}
            className="flex-1 min-w-[min(200px,100%)] max-w-md px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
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
                {t('{shown} of {total}', { shown: filteredBooks.length, total: books.length })}
              </span>
            </>
          )}
        </div>
      )}

      {books.length === 0 ? (
        <Empty
          icon={<BookIcon />}
          title={t('No books in this series yet.')}
          action={admin ? { label: refreshing ? t('Refreshing…') : t('Refresh'), onClick: refresh } : undefined}
        >
          {admin ? t('Refresh to look through the author’s books, or put a book in this series from its page.') : null}
        </Empty>
      ) : filteredBooks.length === 0 ? (
        <Empty compact title={t('No books match this filter.')} action={{ label: t('Clear the filter'), onClick: () => setTextFilter('') }} />
      ) : (
        <>
          {admin && selectedBookIds.size > 0 && (
            <div className="sticky top-2 z-10 mb-4 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
              <span className="text-sm text-teal-900 dark:text-teal-100">
                {tp(selectedBookIds.size, '{n} selected', '{n} selected')}
              </span>
              <button
                onClick={() => setSelectedBookIds(new Set(filteredBooks.map((b) => b.id)))}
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
            {filteredBooks.map((b) => (
              <div key={b.id} className="relative">
                {b.series_position != null && (
                  <span className="absolute top-1.5 left-1.5 z-10 px-1.5 py-0.5 rounded-sm text-xs font-mono tabular-nums bg-teal-700 text-white">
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
                      toastError(e);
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

      <RecentActivity seriesId={series.id} title={t('Recent activity')} />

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
  // Mirrors the AuthorDetail version: small last-refreshed line under
  // the Refresh-now button. Amber past 7 days so stale series stand
  // out without an extra hover.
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
  else if (s < 3600) label = tp(Math.floor(s / 60), '{n}m ago', '{n}m ago');
  else if (s < 86400) label = tp(Math.floor(s / 3600), '{n}h ago', '{n}h ago');
  else label = tp(Math.floor(s / 86400), '{n}d ago', '{n}d ago');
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
