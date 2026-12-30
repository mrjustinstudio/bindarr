import { Link } from 'react-router';
import { withBase } from '../api.js';
import { useIsAdmin } from '../me.js';
import { Bookmark, Check, LoaderCircle, Search, Square } from 'lucide-react';
import { N, labels, t } from '../i18n.js';

// The words shown for a book's status (the codes stay as they are).
const STATUS_WORDS = labels({
  wanted: N('wanted'),
  downloading: N('downloading'),
  downloaded: N('downloaded'),
  missing: N('missing'),
});

/**
 * Cover-grid card used by media tabs and the author detail page.
 *
 * Props:
 *   book        — BookOut shape from the API
 *   format      — 'ebook' | 'audiobook' | 'comic' | 'magazine' | 'manga' | null
 *                 Determines which `has_<format>` indicator drives the
 *                 status pill. When null, falls back to book.status.
 *   showAuthor  — render the author line under the title (default true)
 *   onClick     — open in drawer
 *   onToggleMonitor — flip book.monitored
 *   onSearch    — kick off an immediate auto-grab pick for this book
 *   onRemove    — remove from this format's view (or omit to hide)
 *   searchBusy  — render the search button as in-flight (parent owns the state)
 */
export default function BookCard({
  book,
  format = null,
  showAuthor = true,
  onClick,
  onToggleMonitor: onToggleMonitorProp,
  onSearch: onSearchProp,
  searchBusy,
  onRemove: onRemoveProp,
  selected,
  onToggleSelect: onToggleSelectProp,
}) {
  // Users browse read-only: no monitor pin, search, remove or select.
  const admin = useIsAdmin();
  const onToggleMonitor = admin ? onToggleMonitorProp : undefined;
  const onSearch = admin ? onSearchProp : undefined;
  const onRemove = admin ? onRemoveProp : undefined;
  const onToggleSelect = admin ? onToggleSelectProp : undefined;
  const has =
    format === 'audiobook' ? book.has_audiobook
    : format === 'comic' ? book.has_comic
    : format === 'magazine' ? book.has_magazine
    : format === 'manga' ? book.has_manga
    : format === 'ebook' ? book.has_ebook
    : null;

  const ringCls = selected
    ? 'ring-2 ring-teal-500 dark:ring-teal-400 border-teal-500 dark:border-teal-400'
    : 'border-zinc-200 dark:border-zinc-800 hover:border-teal-500 dark:hover:border-teal-400';

  return (
    <div
      onClick={onClick}
      className={`rounded-lg overflow-hidden bg-white border group cursor-pointer dark:bg-zinc-900 transition relative ${ringCls}`}
    >
      {onToggleSelect && (
        <button
          onClick={(e) => { e.stopPropagation(); onToggleSelect(); }}
          title={selected ? t('Deselect') : t('Select')}
          className={`absolute top-1.5 left-1.5 z-10 p-1 rounded-md backdrop-blur-xs transition ${
            selected
              ? 'bg-teal-600/90 text-white hover:bg-teal-700/90 dark:bg-teal-600/90 dark:hover:bg-teal-700/90'
              : 'bg-black/40 text-white opacity-0 group-hover:opacity-100 hover:bg-black/60'
          }`}
        >
          <CheckIcon checked={selected} />
        </button>
      )}
      {onToggleMonitor && (
        <button
          onClick={(e) => { e.stopPropagation(); onToggleMonitor(); }}
          title={book.monitored ? t('Unmonitor this book') : t('Monitor this book')}
          className={`absolute top-1.5 right-1.5 z-10 p-1 rounded-md backdrop-blur-xs transition ${
            book.monitored
              ? 'bg-teal-600/90 text-white hover:bg-teal-700/90 dark:bg-teal-600/90 dark:hover:bg-teal-700/90'
              : 'bg-black/40 text-white opacity-0 group-hover:opacity-100 hover:bg-black/60'
          }`}
        >
          <BookmarkIcon filled={book.monitored} />
        </button>
      )}
      {onSearch && (
        <button
          onClick={(e) => { e.stopPropagation(); onSearch(); }}
          disabled={searchBusy}
          title={t('Search Prowlarr now (auto-grab eligibility check)')}
          // Tucked under the monitor pin (or top-right if no monitor button).
          className={`absolute ${onToggleMonitor ? 'top-9 right-1.5' : 'top-1.5 right-1.5'} z-10 p-1 rounded-md bg-black/40 text-white backdrop-blur-xs opacity-0 group-hover:opacity-100 hover:bg-black/60 disabled:opacity-50 transition`}
        >
          {searchBusy ? <SpinnerIcon /> : <SearchIcon />}
        </button>
      )}
      {book.cover_url ? (
        <img src={withBase(book.cover_url)} alt="" className="w-full aspect-[2/3] object-cover" />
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
        {showAuthor && (
          <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate" title={book.author}>{book.author}</div>
        )}
        <div className="mt-1.5 flex items-center justify-between">
          <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${
            has
              ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
              : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300'
          }`}>
            {has ? t('have') : (Object.hasOwn(STATUS_WORDS, book.status) ? STATUS_WORDS[book.status] : book.status)}
          </span>
          {onRemove && (
            <button
              onClick={(e) => { e.stopPropagation(); onRemove(); }}
              className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400 opacity-0 group-hover:opacity-100 transition"
            >
              {t('Remove')}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function SearchIcon() {
  return <Search size={14} aria-hidden="true" />;
}

function SpinnerIcon() {
  return <LoaderCircle size={14} className="animate-spin" aria-hidden="true" />;
}

function BookmarkIcon({ filled }) {
  return <Bookmark size={14} fill={filled ? 'currentColor' : 'none'} aria-hidden="true" />;
}

function CheckIcon({ checked }) {
  return checked
    ? <Check size={14} strokeWidth={3} aria-hidden="true" />
    : <Square size={14} aria-hidden="true" />;
}
