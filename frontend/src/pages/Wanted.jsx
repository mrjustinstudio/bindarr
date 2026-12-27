import { useEffect, useMemo, useRef, useState } from 'react';
import { getJSON, postJSON } from '../api.js';
import { usePageTitle } from '../usePageTitle.js';
import BookCard from '../components/BookCard.jsx';
import BookDrawer from '../components/BookDrawer.jsx';
import { Working } from '../components/Searching.jsx';

const FORMATS = ['ebook', 'audiobook', 'comic', 'magazine'];
// A wanted book that's been sitting unfilled for over a month is the
// signal — auto-grab runs every 30 min, so a 30+ day failure to find
// anything means the operator should triage manually or unmonitor.
const STALE_WANTED_THRESHOLD_MS = 30 * 24 * 60 * 60 * 1000;

export default function Wanted() {
  usePageTitle('Wanted');
  const [books, setBooks] = useState([]);
  const [error, setError] = useState(null);
  const [activeFormats, setActiveFormats] = useState(new Set());
  const [activeStatus, setActiveStatus] = useState('open'); // 'open' | 'wanted' | 'downloading'
  const [sort, setSort] = useState('added_desc');
  const [textFilter, setTextFilter] = useState('');
  const [activeBook, setActiveBook] = useState(null);
  const [selected, setSelected] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(null); // 'unmonitor' | 'search' | 'delete' | 'set_format' | null
  const [bulkResult, setBulkResult] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [formatPicker, setFormatPicker] = useState(null); // 'add' | 'drop' | null
  const [singleSearchId, setSingleSearchId] = useState(null);
  const filterRef = useRef(null);

  async function load() {
    try {
      const params = new URLSearchParams();
      for (const f of activeFormats) params.append('formats', f);
      if (activeStatus !== 'open') params.append('status', activeStatus);
      params.append('sort', sort);
      const data = await getJSON(`/wanted?${params.toString()}`);
      setBooks(data);
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeStatus, sort, activeFormats]);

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
    setBulkResult(null);
  }

  // ESC clears selection / closes the format picker. (Confirm dialogs
  // catch their own ESC first.) "/" focuses the filter input — only
  // when no other input/textarea has focus (let typists keep typing).
  useEffect(() => {
    function isTyping(target) {
      if (!target) return false;
      const tag = target.tagName;
      return tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable;
    }
    function onKey(e) {
      if (e.key === '/' && !confirmDelete && !activeBook && !isTyping(e.target)) {
        e.preventDefault();
        filterRef.current?.focus();
        return;
      }
      if (e.key !== 'Escape' || confirmDelete || activeBook) return;
      if (formatPicker) {
        setFormatPicker(null);
      } else if (selected.size > 0) {
        setSelected(new Set());
      }
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [selected.size, confirmDelete, activeBook, formatPicker]);

  async function bulkAction(kind) {
    if (selected.size === 0) return;
    if (kind === 'delete' && !confirmDelete) {
      setConfirmDelete(true);
      return;
    }
    setBulkBusy(kind);
    setBulkResult(null);
    try {
      const path =
        kind === 'unmonitor' ? '/wanted/bulk/unmonitor'
        : kind === 'search' ? '/wanted/bulk/search'
        : '/wanted/bulk/delete';
      const result = await postJSON(path, { book_ids: [...selected] });
      setBulkResult({ kind, result });
      setSelected(new Set());
      setConfirmDelete(false);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBulkBusy(null);
    }
  }

  async function searchOne(book) {
    setSingleSearchId(book.id);
    setBulkResult(null);
    try {
      const result = await postJSON('/wanted/bulk/search', { book_ids: [book.id] });
      // Reuse the bulk-result banner shape so the operator sees consistent
      // copy whether they searched one or many. `kind: 'search'` →
      // "Searched N targets, grabbed M." or skip reason.
      setBulkResult({ kind: 'search', result });
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setSingleSearchId(null);
    }
  }

  async function bulkSetFormat(format, want) {
    if (selected.size === 0) return;
    setBulkBusy('set_format');
    setBulkResult(null);
    try {
      const result = await postJSON('/wanted/bulk/set-format', {
        book_ids: [...selected],
        format,
        want,
      });
      setBulkResult({
        kind: want ? 'add_format' : 'drop_format',
        result: { ...result, format },
      });
      setSelected(new Set());
      setFormatPicker(null);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBulkBusy(null);
    }
  }

  const counts = useMemo(() => {
    return {
      ebook: books.filter((b) => b.want_ebook && !b.has_ebook).length,
      audiobook: books.filter((b) => b.want_audiobook && !b.has_audiobook).length,
      comic: books.filter((b) => b.want_comic && !b.has_comic).length,
      magazine: books.filter((b) => b.want_magazine && !b.has_magazine).length,
    };
  }, [books]);

  // Client-side text filter applied AFTER the server has narrowed by
  // format/status/sort. Format-pill counts above stay computed from the
  // unfiltered set so they don't shift as the operator types.
  const filteredBooks = useMemo(() => {
    const q = textFilter.trim().toLowerCase();
    if (!q) return books;
    return books.filter((b) =>
      b.title.toLowerCase().includes(q) ||
      (b.author || '').toLowerCase().includes(q),
    );
  }, [books, textFilter]);

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">Wanted</h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              Monitored books not yet acquired. Auto-grab works through these on its 30-min schedule;
              click into one to search manually.
            </p>
          </div>
          <div className="text-sm tabular-nums text-zinc-700 dark:text-zinc-300">
            {books.length} {books.length === 1 ? 'book' : 'books'}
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
                {f} <span className="ml-1 opacity-70">{counts[f]}</span>
              </button>
            );
          })}
          {activeFormats.size > 0 && (
            <button
              onClick={() => setActiveFormats(new Set())}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Clear filters
            </button>
          )}
        </div>

        <div className="flex flex-wrap gap-3 text-sm items-center">
          <Filter
            label="Status"
            value={activeStatus}
            onChange={setActiveStatus}
            options={[
              ['open', 'Wanted + Downloading'],
              ['wanted', 'Wanted only'],
              ['downloading', 'Downloading only'],
            ]}
          />
          <Filter
            label="Sort"
            value={sort}
            onChange={setSort}
            options={[
              ['added_desc', 'Newest first'],
              ['added_asc', 'Oldest first'],
              ['title', 'Title A→Z'],
            ]}
          />
          <input
            ref={filterRef}
            value={textFilter}
            onChange={(e) => setTextFilter(e.target.value)}
            placeholder="Filter by title or author… ( / )"
            className="flex-1 min-w-[min(200px,100%)] px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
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
      </div>

      <StaleWantedSection
        onAction={async () => { await load(); }}
        onError={setError}
      />

      {selected.size > 0 && (
        <div className="sticky top-2 z-10 rounded-lg border border-teal-300 bg-teal-50/90 backdrop-blur-sm p-3 flex items-center gap-3 flex-wrap dark:border-teal-700/60 dark:bg-teal-950/60">
          <span className="text-sm text-teal-900 dark:text-teal-100">
            {selected.size} selected
          </span>
          <button
            onClick={() => setSelected(new Set(filteredBooks.map((b) => b.id)))}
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
            onClick={() => bulkAction('search')}
            disabled={bulkBusy !== null}
            className="text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-100 disabled:opacity-50 dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-900/50"
          >
            {bulkBusy === 'search' ? <Working /> : 'Search now'}
          </button>
          <FormatPickerButton
            label="Want format…"
            kind="add"
            picker={formatPicker}
            setPicker={setFormatPicker}
            busy={bulkBusy === 'set_format'}
            onPick={(f) => bulkSetFormat(f, true)}
          />
          <FormatPickerButton
            label="Drop format…"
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
            {bulkBusy === 'unmonitor' ? 'Unmonitoring…' : 'Unmonitor'}
          </button>
          {!confirmDelete ? (
            <button
              onClick={() => bulkAction('delete')}
              disabled={bulkBusy !== null}
              className="text-xs px-3 py-1.5 rounded-sm text-red-600 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/40"
            >
              Delete
            </button>
          ) : (
            <span className="flex items-center gap-1.5">
              <button
                onClick={() => bulkAction('delete')}
                disabled={bulkBusy !== null}
                className="text-xs px-3 py-1.5 rounded-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50"
              >
                {bulkBusy === 'delete' ? 'Deleting…' : `Confirm delete ${selected.size}`}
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
      )}

      {bulkResult && (
        <p className="text-sm text-teal-700 dark:text-teal-400">
          ✓ {summarizeBulk(bulkResult)}
          <button
            className="ml-2 underline opacity-70"
            onClick={() => setBulkResult(null)}
          >
            dismiss
          </button>
        </p>
      )}

      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}

      {books.length === 0 ? (
        <div className="rounded-lg border border-zinc-200 bg-white p-8 text-center dark:border-zinc-800 dark:bg-zinc-900/50">
          <p className="text-zinc-700 dark:text-zinc-300 mb-1">Nothing wanted right now.</p>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            Add books to a media tab and they'll show here while they're acquired.
          </p>
        </div>
      ) : filteredBooks.length === 0 ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          No books match "{textFilter}".
        </p>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {filteredBooks.map((b) => (
            <BookCard
              key={b.id}
              book={b}
              onClick={() => setActiveBook(b)}
              onSearch={() => searchOne(b)}
              searchBusy={singleSearchId === b.id}
              selected={selected.has(b.id)}
              onToggleSelect={() => toggleSelected(b.id)}
            />
          ))}
        </div>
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

function StaleWantedSection({ onAction, onError }) {
  // Pulls only the 30 oldest still-wanted books and filters client-side
  // by the stale threshold. limit=30 gives plenty of headroom for the
  // top-10 cap we render (some of the oldest 30 may be just under the
  // threshold) without scanning every wanted book.
  const [stale, setStale] = useState([]);
  const [busy, setBusy] = useState(null); // {id, kind} | null

  async function load() {
    try {
      const data = await getJSON('/wanted?status=wanted&sort=added_asc&limit=30');
      const cutoff = Date.now() - STALE_WANTED_THRESHOLD_MS;
      setStale(
        data
          .filter((b) => b.created_at && new Date(b.created_at).getTime() <= cutoff)
          .slice(0, 10),
      );
    } catch (e) {
      onError?.(e.message);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function singleAction(book, kind) {
    setBusy({ id: book.id, kind });
    try {
      const path = kind === 'search' ? '/wanted/bulk/search' : '/wanted/bulk/unmonitor';
      await postJSON(path, { book_ids: [book.id] });
      await load();
      await onAction?.();
    } catch (e) {
      onError?.(e.message);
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
            Waiting longest
          </h2>
          <p className="text-xs text-zinc-500 dark:text-zinc-400 mt-0.5">
            Wanted for over 30 days with nothing acquired. Trigger a manual search or unmonitor to clean the queue.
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
          />
        ))}
      </div>
    </section>
  );
}

function StaleWantedRow({ book, busy, onSearch, onUnmonitor }) {
  const age = staleAge(book.created_at);
  const wantedFormats = ['ebook', 'audiobook', 'comic', 'magazine'].filter(
    (f) => book[`want_${f}`] && !book[`has_${f}`],
  );
  return (
    <div className="flex items-center gap-3 rounded-md bg-white px-3 py-2 dark:bg-zinc-900">
      {book.cover_url ? (
        <img src={book.cover_url} alt="" className="w-8 h-12 object-cover rounded-xs shrink-0" />
      ) : (
        <div className="w-8 h-12 bg-zinc-100 dark:bg-zinc-800 rounded-xs shrink-0" />
      )}
      <div className="flex-1 min-w-0">
        <div className="text-sm text-zinc-900 dark:text-zinc-100 truncate">{book.title}</div>
        <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
          {book.author}
          {wantedFormats.length > 0 && (
            <span className="ml-2 opacity-75">· wants {wantedFormats.join(' + ')}</span>
          )}
        </div>
      </div>
      {age && (
        <span
          className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm whitespace-nowrap ${age.className}`}
          title={`Added ${new Date(book.created_at).toLocaleDateString()}`}
        >
          {age.label}
        </span>
      )}
      <div className="flex gap-1.5">
        <button
          onClick={onSearch}
          disabled={busy !== null}
          className="text-xs px-2 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-50 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
        >
          {busy === 'search' ? <Working /> : 'Search'}
        </button>
        <button
          onClick={onUnmonitor}
          disabled={busy !== null}
          className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
        >
          {busy === 'unmonitor' ? 'Unmonitoring…' : 'Unmonitor'}
        </button>
      </div>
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
  if (days < 30) label = `${days}d`;
  else if (days < 365) label = `${Math.floor(days / 30)}mo`;
  else label = `${Math.floor(days / 365)}y`;
  let className = 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300';
  if (days >= 180) {
    className = 'bg-red-200 text-red-800 dark:bg-red-900/60 dark:text-red-200';
  } else if (days >= 90) {
    className = 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200';
  }
  return { label, className };
}

function summarizeBulk({ kind, result }) {
  if (kind === 'unmonitor') return `Unmonitored ${result.updated} ${result.updated === 1 ? 'book' : 'books'}.`;
  if (kind === 'delete') return `Deleted ${result.deleted} ${result.deleted === 1 ? 'book' : 'books'}.`;
  if (kind === 'search') {
    if (result.skipped) return `Search skipped: ${result.skipped}`;
    return `Searched ${result.checked} target${result.checked === 1 ? '' : 's'}, grabbed ${result.grabbed}.`;
  }
  if (kind === 'add_format' || kind === 'drop_format') {
    const verb = kind === 'add_format' ? 'Added' : 'Dropped';
    const skipped = result.skipped > 0 ? ` (${result.skipped} already in that state)` : '';
    return `${verb} want_${result.format} on ${result.updated} ${result.updated === 1 ? 'book' : 'books'}${skipped}.`;
  }
  return JSON.stringify(result);
}

function FormatPickerButton({ label, kind, picker, setPicker, busy, onPick }) {
  // Open/close behavior is mutually exclusive between the two pickers
  // — clicking the other side closes whichever one is open.
  const open = picker === kind;
  const FORMATS_LIST = ['ebook', 'audiobook', 'comic', 'magazine'];
  const FORMAT_LABELS = {
    ebook: 'eBook',
    audiobook: 'Audiobook',
    comic: 'Comic',
    magazine: 'Magazine',
  };
  return (
    <span className="relative">
      <button
        onClick={() => setPicker(open ? null : kind)}
        disabled={busy}
        className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
      >
        {busy && open ? 'Working…' : label}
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
