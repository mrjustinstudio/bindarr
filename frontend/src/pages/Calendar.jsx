import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { usePageTitle } from '../usePageTitle.js';
import BookDrawer from '../components/BookDrawer.jsx';

const FORMATS = ['ebook', 'audiobook', 'comic', 'magazine'];
const FORMAT_LABELS = {
  ebook: 'eBook',
  audiobook: 'Audiobook',
  comic: 'Comic',
  magazine: 'Magazine',
};

export default function Calendar() {
  usePageTitle('Calendar');
  const [books, setBooks] = useState([]);
  const [error, setError] = useState(null);
  const [monitoredOnly, setMonitoredOnly] = useState(false);
  const [hidePast, setHidePast] = useState(false);
  const [activeFormats, setActiveFormats] = useState(new Set());
  const [authorFilter, setAuthorFilter] = useState('');
  const [activeBook, setActiveBook] = useState(null);
  // Auto-scroll happens once per page mount (or refilter) — re-scrolling
  // on every books re-fetch would yank the operator's reading position.
  const didAutoScroll = useRef(false);

  async function load() {
    try {
      const params = new URLSearchParams();
      if (monitoredOnly) params.append('monitored_only', 'true');
      const data = await getJSON(`/calendar?${params.toString()}`);
      setBooks(data);
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [monitoredOnly]);

  function toggleFormat(f) {
    setActiveFormats((prev) => {
      const next = new Set(prev);
      if (next.has(f)) next.delete(f);
      else next.add(f);
      return next;
    });
  }

  // Apply client-side filters before grouping. Format filter passes a
  // book if it wants at least one of the selected formats; author filter
  // is a case-insensitive substring match.
  const filtered = useMemo(() => {
    const author = authorFilter.trim().toLowerCase();
    return books.filter((b) => {
      if (activeFormats.size > 0) {
        const matches = [...activeFormats].some((f) => b[`want_${f}`]);
        if (!matches) return false;
      }
      if (author && !b.author?.toLowerCase().includes(author)) {
        return false;
      }
      return true;
    });
  }, [books, activeFormats, authorFilter]);

  // Group by year + month, anchoring upcoming-vs-past at today.
  const groups = useMemo(() => {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const past = new Map();   // "YYYY-MM" -> [book]
    const upcoming = new Map();
    for (const b of filtered) {
      if (!b.published_date) continue;
      const d = new Date(b.published_date);
      const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
      const bucket = d >= today ? upcoming : past;
      if (!bucket.has(key)) bucket.set(key, []);
      bucket.get(key).push(b);
    }
    return { past, upcoming };
  }, [filtered]);

  const upcomingKeys = [...groups.upcoming.keys()].sort();
  const pastKeys = [...groups.past.keys()].sort().reverse();

  // After the calendar mounts and the first batch of books has been
  // grouped, scroll to the current month so the operator lands on
  // "what's coming up now" rather than the top of an arbitrarily-old
  // upcoming list. Scrolls once per visit; re-fetches don't re-scroll.
  useEffect(() => {
    if (didAutoScroll.current) return;
    if (upcomingKeys.length === 0 && pastKeys.length === 0) return;
    const today = new Date();
    const currentKey = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`;
    // Prefer the current month; otherwise the first upcoming month
    // (next release on the horizon); otherwise leave scroll alone.
    const target = upcomingKeys.includes(currentKey)
      ? currentKey
      : upcomingKeys[0];
    if (!target) {
      didAutoScroll.current = true;
      return;
    }
    const el = document.getElementById(`calendar-month-${target}`);
    if (el) {
      el.scrollIntoView({ behavior: 'auto', block: 'start' });
    }
    didAutoScroll.current = true;
  }, [upcomingKeys, pastKeys]);

  // Counts per format across the *unfiltered* set so the pill counts
  // don't shift around as the operator narrows things down.
  const formatCounts = useMemo(() => {
    const out = {};
    for (const f of FORMATS) {
      out[f] = books.filter((b) => b[`want_${f}`]).length;
    }
    return out;
  }, [books]);

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">Calendar</h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              Books grouped by publish month. Date precision varies — providers return year only, year-month, or full date; year-only entries anchor to January.
            </p>
            <SubscribeIcs monitoredOnly={monitoredOnly} />
          </div>
          <div className="flex items-center gap-4 flex-wrap">
            <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
              <input
                type="checkbox"
                checked={monitoredOnly}
                onChange={(e) => setMonitoredOnly(e.target.checked)}
                className="accent-teal-600 dark:accent-teal-400"
              />
              Monitored only
            </label>
            <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
              <input
                type="checkbox"
                checked={hidePast}
                onChange={(e) => setHidePast(e.target.checked)}
                className="accent-teal-600 dark:accent-teal-400"
              />
              Hide past
            </label>
          </div>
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
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-500 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {FORMAT_LABELS[f]} <span className="ml-1 opacity-70 tabular-nums">{formatCounts[f]}</span>
              </button>
            );
          })}
          {activeFormats.size > 0 && (
            <button
              onClick={() => setActiveFormats(new Set())}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Clear formats
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <input
            value={authorFilter}
            onChange={(e) => setAuthorFilter(e.target.value)}
            placeholder="Filter by author…"
            className="px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
          {authorFilter && (
            <button
              onClick={() => setAuthorFilter('')}
              className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Clear
            </button>
          )}
          <span className="text-xs text-zinc-500 dark:text-zinc-400 ml-auto tabular-nums">
            {filtered.length} of {books.length} {books.length === 1 ? 'book' : 'books'}
          </span>
        </div>
      </div>

      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}

      {books.length === 0 ? (
        <div className="rounded-lg border border-zinc-200 bg-white p-8 text-center dark:border-zinc-800 dark:bg-zinc-900/50">
          <p className="text-zinc-700 dark:text-zinc-300 mb-1">No dated books yet.</p>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            Books added before publish-date support won't show here. Re-add (or wait for a metadata
            refresh) to populate.
          </p>
        </div>
      ) : filtered.length === 0 ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          No books match the current filters.
        </p>
      ) : (
        <>
          {upcomingKeys.length > 0 && (
            <Group label="Upcoming" keys={upcomingKeys} groupMap={groups.upcoming} onPick={setActiveBook} accent />
          )}
          {pastKeys.length > 0 && !hidePast && (
            <Group label="Past" keys={pastKeys} groupMap={groups.past} onPick={setActiveBook} />
          )}
        </>
      )}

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

function SubscribeIcs({ monitoredOnly }) {
  // The ICS endpoint is unauthenticated by design (single-operator
  // self-hosted), so we surface the absolute URL using the live origin
  // — that's what subscriber apps need to refresh on a schedule. The
  // monitoredOnly toggle is reflected in the URL so the operator's
  // current Calendar filter matches what their calendar app fetches.
  const [copied, setCopied] = useState(false);
  const url = (() => {
    const base = `${window.location.origin}/api/calendar/feed.ics`;
    return monitoredOnly ? base : `${base}?monitored_only=false`;
  })();
  async function copy() {
    try {
      await navigator.clipboard?.writeText(url);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* swallow — operator can still select-and-copy from the link */
    }
  }
  return (
    <div className="mt-1 flex items-center gap-2 text-xs">
      <a
        href={url}
        download="bindarr-calendar.ics"
        className="text-teal-700 hover:underline dark:text-teal-400"
        title="Download a one-shot snapshot of the feed"
      >
        Download .ics
      </a>
      <span className="text-zinc-400 dark:text-zinc-500">·</span>
      <button
        onClick={copy}
        className={
          copied
            ? 'text-teal-700 dark:text-teal-400'
            : 'text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300'
        }
        title="Subscribe in your calendar app — pasting this URL keeps the calendar updated as books move"
      >
        {copied ? '✓ Subscribe URL copied' : 'Copy subscribe URL'}
      </button>
    </div>
  );
}

function Group({ label, keys, groupMap, onPick, accent }) {
  return (
    <section className="space-y-4">
      <h2 className={`text-sm font-semibold uppercase tracking-wider ${accent ? 'text-teal-700 dark:text-teal-400' : 'text-zinc-500 dark:text-zinc-400'}`}>
        {label}
      </h2>
      {keys.map((key) => {
        const items = groupMap.get(key);
        const [year, month] = key.split('-');
        const monthLabel = new Date(Number(year), Number(month) - 1, 1)
          .toLocaleDateString(undefined, { year: 'numeric', month: 'long' });
        return (
          <div key={key} id={`calendar-month-${key}`} className="scroll-mt-4">
            <h3 className="text-xs font-medium text-zinc-500 dark:text-zinc-400 mb-2">{monthLabel}</h3>
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
              {items.map((b) => <CalendarCard key={b.id} book={b} onClick={() => onPick(b)} />)}
            </div>
          </div>
        );
      })}
    </section>
  );
}

// Calendar-specific card variant: surfaces every wanted format with an
// at-a-glance acquired/missing indicator. The default BookCard only
// reflects one format's status, which loses signal on multi-format
// books which are exactly what the calendar view is most useful for.
function CalendarCard({ book, onClick }) {
  const wanted = FORMATS.filter((f) => book[`want_${f}`]);
  return (
    <div
      onClick={onClick}
      className="rounded-lg overflow-hidden bg-white border border-zinc-200 group cursor-pointer dark:bg-zinc-900 dark:border-zinc-800 hover:border-teal-500 dark:hover:border-teal-400 transition"
    >
      {book.cover_url ? (
        <img src={book.cover_url} alt="" className="w-full aspect-[2/3] object-cover" />
      ) : (
        <div className="w-full aspect-[2/3] bg-zinc-100 dark:bg-zinc-800 flex items-center justify-center text-zinc-400 dark:text-zinc-500 text-xs">
          No cover
        </div>
      )}
      <div className="p-2">
        <Link
          to={`/books/${book.id}`}
          onClick={(e) => e.stopPropagation()}
          title={book.title}
          className="block text-sm text-zinc-900 dark:text-zinc-100 line-clamp-2 hover:text-teal-700 dark:hover:text-teal-300"
        >
          {book.title}
        </Link>
        <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate" title={book.author}>
          {book.author_id ? (
            <Link
              to={`/authors/${book.author_id}`}
              onClick={(e) => e.stopPropagation()}
              className="hover:text-teal-700 dark:hover:text-teal-300"
            >
              {book.author}
            </Link>
          ) : (
            book.author
          )}
        </div>
        {wanted.length > 0 ? (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {wanted.map((f) => (
              <FormatChip key={f} format={f} have={book[`has_${f}`]} />
            ))}
          </div>
        ) : (
          <div className="mt-1.5">
            <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
              {book.status}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

function FormatChip({ format, have }) {
  // Acquired = teal pill with check; wanted-but-missing = neutral outline.
  // Symbol prefix gives a single-glyph anchor so the colors carry weight
  // even at small text sizes on the card.
  const cls = have
    ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
    : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300';
  return (
    <span
      className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${cls}`}
      title={have ? `${FORMAT_LABELS[format]} acquired` : `${FORMAT_LABELS[format]} wanted`}
    >
      {have ? '✓' : '·'} {FORMAT_LABELS[format]}
    </span>
  );
}
