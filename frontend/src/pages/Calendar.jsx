import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { getJSON, withBase, imageSrc } from '../api.js';
import { usePageTitle } from '../usePageTitle.js';
import BookDrawer from '../components/BookDrawer.jsx';
import { toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import { CalendarDays, Check, ChevronLeft, ChevronRight, List } from 'lucide-react';
import { N, labels, t, tp } from '../i18n.js';

const FORMATS = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'];
const FORMAT_LABELS = labels({
  ebook: N('eBook'),
  audiobook: N('Audiobook'),
  comic: N('Comic'),
  magazine: N('Magazine'),
  manga: N('Manga'),
});

// Book.status as shown on the badge (the codes stay as they are).
const STATUS_LABELS = labels({
  wanted: N('wanted'),
  downloading: N('downloading'),
  downloaded: N('downloaded'),
  missing: N('missing'),
});

export default function Calendar() {
  usePageTitle(t('Calendar'));
  // Users can't add books, so their empty calendar has no Add button.
  const admin = useIsAdmin();
  // null until the first load answers: placeholders, not "No books".
  const [books, setBooks] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [monitoredOnly, setMonitoredOnly] = useState(false);
  const [hidePast, setHidePast] = useState(false);
  const [activeFormats, setActiveFormats] = useState(new Set());
  const [authorFilter, setAuthorFilter] = useState('');
  const [activeBook, setActiveBook] = useState(null);
  // Month (a grid, as in Radarr and Sonarr) or List (grouped by month);
  // remembered per browser.
  const [view, setView] = useState(() => {
    try { return localStorage.getItem(VIEW_KEY) || 'month'; } catch { return 'month'; }
  });
  const [shown, setShown] = useState(() => {
    const now = new Date();
    return { year: now.getFullYear(), month: now.getMonth() };
  });
  function chooseView(v) {
    setView(v);
    try { localStorage.setItem(VIEW_KEY, v); } catch { /* private mode */ }
  }
  function stepMonth(by) {
    setShown(({ year, month }) => {
      const d = new Date(year, month + by, 1);
      return { year: d.getFullYear(), month: d.getMonth() };
    });
  }
  // Auto-scroll happens once per page mount (or refilter) — re-scrolling
  // on every books re-fetch would yank the operator's reading position.
  const didAutoScroll = useRef(false);

  async function load() {
    try {
      const params = new URLSearchParams();
      if (monitoredOnly) params.append('monitored_only', 'true');
      const data = await getJSON(`/calendar?${params.toString()}`);
      setBooks(data);
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      // A failed first load shows the error card; a failed reload keeps
      // the calendar on screen and says so in a toast.
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  function retryLoad() {
    setLoadError(null);
    load();
  }

  function clearFilters() {
    setMonitoredOnly(false);
    setActiveFormats(new Set());
    setAuthorFilter('');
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
    return (books || []).filter((b) => {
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
    if (view !== 'list' || didAutoScroll.current) return;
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
  }, [upcomingKeys, pastKeys, view]);

  // Counts per format across the *unfiltered* set so the pill counts
  // don't shift around as the operator narrows things down.
  const formatCounts = useMemo(() => {
    const out = {};
    for (const f of FORMATS) {
      out[f] = (books || []).filter((b) => b[`want_${f}`]).length;
    }
    return out;
  }, [books]);

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Calendar')}</h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              {t('Books by the day they come out. Some sources give only a year, or a year and month; those show on the first of the month (January for a year).')}
            </p>
            <SubscribeIcs monitoredOnly={monitoredOnly} />
          </div>
          <div className="flex items-center gap-4 flex-wrap">
            <div role="group" aria-label={t('View')} className="inline-flex rounded-md border border-zinc-300 dark:border-zinc-700 overflow-hidden">
              {[['month', t('Month'), CalendarDays], ['list', t('List'), List]].map(([v, label, Icon]) => (
                <button
                  key={v}
                  type="button"
                  onClick={() => chooseView(v)}
                  aria-pressed={view === v}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm ${view === v
                    ? 'bg-teal-600 text-white dark:bg-teal-600'
                    : 'text-zinc-700 hover:bg-zinc-50 dark:text-zinc-300 dark:hover:bg-zinc-800'}`}
                >
                  <Icon size={16} aria-hidden="true" /> {label}
                </button>
              ))}
            </div>
            <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
              <input
                type="checkbox"
                checked={monitoredOnly}
                onChange={(e) => setMonitoredOnly(e.target.checked)}
                className="accent-teal-600 dark:accent-teal-400"
              />
              {t('Monitored only')}
            </label>
            {view === 'list' && <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
              <input
                type="checkbox"
                checked={hidePast}
                onChange={(e) => setHidePast(e.target.checked)}
                className="accent-teal-600 dark:accent-teal-400"
              />
              {t('Hide past')}
            </label>}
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
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {FORMAT_LABELS[f]} <span className="ml-1 tabular-nums">{formatCounts[f]}</span>
              </button>
            );
          })}
          {activeFormats.size > 0 && (
            <button
              onClick={() => setActiveFormats(new Set())}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Clear formats')}
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <input
            value={authorFilter}
            onChange={(e) => setAuthorFilter(e.target.value)}
            placeholder={t('Filter by author…')}
            className="px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
          {authorFilter && (
            <button
              onClick={() => setAuthorFilter('')}
              className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Clear')}
            </button>
          )}
          {books && (
            <span className="text-xs text-zinc-500 dark:text-zinc-400 ml-auto tabular-nums">
              {tp(books.length, '{shown} of {n} book', '{shown} of {n} books', { shown: filtered.length })}
            </span>
          )}
        </div>
      </div>

      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load the calendar.')} />
      ) : books === null ? (
        <Loading shape="cards" label={t('Loading the calendar')} />
      ) : books.length === 0 && !monitoredOnly ? (
        <Empty title={t('No books with dates in this range.')} action={admin ? { to: '/ebooks', label: t('Add a book') } : undefined}>
          {t('Books show here once their sources give a publish date.')}{admin ? ` ${t('A metadata refresh fills in missing dates.')}` : ''}
        </Empty>
      ) : filtered.length === 0 ? (
        <Empty compact title={t('No books match these filters.')} action={{ label: t('Clear the filters'), onClick: clearFilters }} />
      ) : view === 'month' ? (
        <MonthGrid
          year={shown.year}
          month={shown.month}
          books={filtered}
          onStep={stepMonth}
          onToday={() => { const now = new Date(); setShown({ year: now.getFullYear(), month: now.getMonth() }); }}
          onPick={setActiveBook}
        />
      ) : upcomingKeys.length === 0 && hidePast ? (
        <Empty compact title={t('No upcoming books.')} action={{ label: t('Show past books'), onClick: () => setHidePast(false) }} />
      ) : (
        <>
          {upcomingKeys.length > 0 && (
            <Group label={t('Upcoming')} keys={upcomingKeys} groupMap={groups.upcoming} onPick={setActiveBook} accent />
          )}
          {pastKeys.length > 0 && !hidePast && (
            <Group label={t('Past')} keys={pastKeys} groupMap={groups.past} onPick={setActiveBook} />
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
            setBooks((bs) => (bs || []).map((b) => (b.id === next.id ? next : b)));
          }
          load();
        }}
        onClose={() => setActiveBook(null)}
      />
    </div>
  );
}

const VIEW_KEY = 'bindarr.calendar-view';

// "YYYY-MM-DD" as a local day (new Date("2019-04-02") would be UTC
// midnight, the day before west of Greenwich).
function localDay(iso) {
  const [y, m, d] = String(iso).slice(0, 10).split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

function dayKey(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

// The first day of the week for the browser's language (Sunday in the US,
// Monday in most of Europe). 0 = Sunday.
function firstWeekday() {
  try {
    const loc = new Intl.Locale(navigator.language || 'en-US');
    const info = loc.getWeekInfo ? loc.getWeekInfo() : loc.weekInfo;
    if (info?.firstDay) return info.firstDay % 7;
  } catch { /* older browser */ }
  return 0;
}

// A month as a grid of weeks, Radarr-style. On phones the empty days fold
// away and it reads as a list of the days that have books.
function MonthGrid({ year, month, books, onStep, onToday, onPick }) {
  const first = firstWeekday();
  const offset = (new Date(year, month, 1).getDay() - first + 7) % 7;
  const inDays = new Date(year, month + 1, 0).getDate();
  const cells = Math.ceil((offset + inDays) / 7) * 7;
  const days = Array.from({ length: cells }, (_, i) => new Date(year, month, 1 - offset + i));
  const byDay = new Map();
  for (const b of books) {
    if (!b.published_date) continue;
    const k = dayKey(localDay(b.published_date));
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(b);
  }
  const todayKey = dayKey(new Date());
  const title = new Date(year, month, 1).toLocaleDateString(undefined, { year: 'numeric', month: 'long' });
  const weekdays = days.slice(0, 7).map((d) => d.toLocaleDateString(undefined, { weekday: 'short' }));
  const inMonth = books.filter((b) => {
    if (!b.published_date) return false;
    const d = localDay(b.published_date);
    return d.getFullYear() === year && d.getMonth() === month;
  }).length;
  const navBtn = 'inline-flex items-center justify-center min-w-9 h-9 px-2 rounded-md border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
  return (
    <section aria-label={title} className="space-y-3">
      <div className="flex items-center gap-2 flex-wrap">
        <button type="button" onClick={() => onStep(-1)} className={navBtn} aria-label={t('Previous month')}><ChevronLeft size={18} aria-hidden="true" /></button>
        <button type="button" onClick={onToday} className={navBtn}>{t('Today')}</button>
        <button type="button" onClick={() => onStep(1)} className={navBtn} aria-label={t('Next month')}><ChevronRight size={18} aria-hidden="true" /></button>
        <h2 className="ml-2 text-base font-semibold text-zinc-900 dark:text-zinc-100">{title}</h2>
        <span className="ml-auto text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {tp(inMonth, '{n} book this month', '{n} books this month')}
        </span>
      </div>
      <div className="hidden md:grid grid-cols-7 gap-px rounded-lg overflow-hidden border border-zinc-200 bg-zinc-200 dark:border-zinc-800 dark:bg-zinc-800">
        {weekdays.map((w) => (
          <div key={w} className="bg-zinc-50 px-2 py-1 text-xs font-medium text-zinc-500 dark:bg-zinc-900 dark:text-zinc-400">{w}</div>
        ))}
        {days.map((d) => {
          const k = dayKey(d);
          const items = byDay.get(k) || [];
          const other = d.getMonth() !== month;
          return (
            <div key={k} className={`min-h-24 p-1.5 ${other ? 'bg-zinc-50 dark:bg-zinc-950' : 'bg-white dark:bg-zinc-900'}`}>
              <div className={`text-xs tabular-nums mb-1 ${k === todayKey
                ? 'inline-flex items-center justify-center w-6 h-6 rounded-full bg-teal-600 text-white font-semibold'
                : other ? 'text-zinc-400 dark:text-zinc-600' : 'text-zinc-600 dark:text-zinc-300'}`}
              >
                {d.getDate()}
              </div>
              <ul className="space-y-1">
                {items.map((b) => <li key={b.id}><DayEntry book={b} onPick={onPick} /></li>)}
              </ul>
            </div>
          );
        })}
      </div>
      <ol className="md:hidden space-y-3">
        {days.filter((d) => d.getMonth() === month && byDay.has(dayKey(d))).map((d) => (
          <li key={dayKey(d)}>
            <h3 className={`text-xs font-medium mb-1 ${dayKey(d) === todayKey ? 'text-teal-700 dark:text-teal-400' : 'text-zinc-500 dark:text-zinc-400'}`}>
              {d.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}
            </h3>
            <ul className="space-y-1">
              {byDay.get(dayKey(d)).map((b) => <li key={b.id}><DayEntry book={b} onPick={onPick} /></li>)}
            </ul>
          </li>
        ))}
        {inMonth === 0 && <li className="text-sm text-zinc-500 dark:text-zinc-400">{t('No books this month.')}</li>}
      </ol>
    </section>
  );
}

// One book on a calendar day: teal when every wanted format is in, grey
// while some are still wanted.
function DayEntry({ book, onPick }) {
  const wanted = FORMATS.filter((f) => book[`want_${f}`]);
  const done = wanted.length > 0 && wanted.every((f) => book[`has_${f}`]);
  return (
    <button
      type="button"
      onClick={() => onPick(book)}
      title={`${book.title}${book.author ? ` · ${book.author}` : ''}`}
      className={`w-full text-left rounded-sm px-1.5 py-1 text-xs border-l-4 ${done
        ? 'border-teal-600 bg-teal-50 text-teal-900 hover:bg-teal-100 dark:border-teal-400 dark:bg-teal-950/60 dark:text-teal-100'
        : 'border-zinc-400 bg-zinc-100 text-zinc-800 hover:bg-zinc-200 dark:border-zinc-500 dark:bg-zinc-800 dark:text-zinc-100 dark:hover:bg-zinc-700'}`}
    >
      <span className="block truncate font-medium">{book.title}</span>
      <span className="block truncate text-zinc-500 dark:text-zinc-400">
        {book.author}{wanted.length ? ` · ${wanted.map((f) => FORMAT_LABELS[f]).join(', ')}` : ''}
      </span>
    </button>
  );
}

function SubscribeIcs({ monitoredOnly }) {
  // The ICS endpoint is unauthenticated by design (single-operator
  // self-hosted), so we surface the absolute URL using the live origin
  // — that's what subscriber apps need to refresh on a schedule. The
  // monitoredOnly toggle is reflected in the URL so the operator's
  // current Calendar filter matches what their calendar app fetches.
  const url = (() => {
    const base = `${window.location.origin}${withBase('/api/calendar/feed.ics')}`;
    return monitoredOnly ? base : `${base}?monitored_only=false`;
  })();
  async function copy() {
    try {
      if (!navigator.clipboard) throw new Error('no clipboard');
      await navigator.clipboard.writeText(url);
      toast(t('Subscribe address copied. Paste it into your calendar app.'));
    } catch {
      // No clipboard (plain http, old browser): the link still works.
      toast.info(t('Couldn’t copy here. Right-click Download .ics and copy the link instead.'));
    }
  }
  return (
    <div className="mt-1 flex items-center gap-2 text-xs">
      <a
        href={url}
        download="bindarr-calendar.ics"
        className="text-teal-700 underline underline-offset-2 dark:text-teal-400"
        title={t('Download a one-shot snapshot of the feed')}
      >
        {t('Download .ics')}
      </a>
      <span className="text-zinc-500 dark:text-zinc-400">·</span>
      <button
        onClick={copy}
        className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300"
        title={t('Subscribe in your calendar app: pasting this address keeps the calendar up to date as books move')}
      >
        {t('Copy subscribe address')}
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
        <img src={imageSrc(book.cover_url)} alt="" className="w-full aspect-[2/3] object-cover" />
      ) : (
        <div className="w-full aspect-[2/3] bg-zinc-100 dark:bg-zinc-800 flex items-center justify-center text-zinc-600 dark:text-zinc-400 text-xs">
          {t('No cover')}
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
            <span className="text-xs uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
              {STATUS_LABELS[book.status] || book.status}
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
      className={`text-xs uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${cls}`}
      title={have ? t('{format} acquired', { format: FORMAT_LABELS[format] }) : t('{format} wanted', { format: FORMAT_LABELS[format] })}
    >
      {have ? <Check size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> : '·'} {FORMAT_LABELS[format]}
    </span>
  );
}
