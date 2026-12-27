import { Link } from 'react-router';

/**
 * Cover-grid card used by media tabs and the author detail page.
 *
 * Props:
 *   book        — BookOut shape from the API
 *   format      — 'ebook' | 'audiobook' | 'comic' | 'magazine' | null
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
  onToggleMonitor,
  onSearch,
  searchBusy,
  onRemove,
  selected,
  onToggleSelect,
}) {
  const has =
    format === 'audiobook' ? book.has_audiobook
    : format === 'comic' ? book.has_comic
    : format === 'magazine' ? book.has_magazine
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
          title={selected ? 'Deselect' : 'Select'}
          className={`absolute top-1.5 left-1.5 z-10 p-1 rounded-md backdrop-blur-xs transition ${
            selected
              ? 'bg-teal-600/90 text-white hover:bg-teal-700/90 dark:bg-teal-500/90 dark:hover:bg-teal-400/90'
              : 'bg-black/40 text-white opacity-0 group-hover:opacity-100 hover:bg-black/60'
          }`}
        >
          <CheckIcon checked={selected} />
        </button>
      )}
      {onToggleMonitor && (
        <button
          onClick={(e) => { e.stopPropagation(); onToggleMonitor(); }}
          title={book.monitored ? 'Unmonitor this book' : 'Monitor this book'}
          className={`absolute top-1.5 right-1.5 z-10 p-1 rounded-md backdrop-blur-xs transition ${
            book.monitored
              ? 'bg-teal-600/90 text-white hover:bg-teal-700/90 dark:bg-teal-500/90 dark:hover:bg-teal-400/90'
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
          title="Search Prowlarr now (auto-grab eligibility check)"
          // Tucked under the monitor pin (or top-right if no monitor button).
          className={`absolute ${onToggleMonitor ? 'top-9 right-1.5' : 'top-1.5 right-1.5'} z-10 p-1 rounded-md bg-black/40 text-white backdrop-blur-xs opacity-0 group-hover:opacity-100 hover:bg-black/60 disabled:opacity-50 transition`}
        >
          {searchBusy ? <SpinnerIcon /> : <SearchIcon />}
        </button>
      )}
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
        {showAuthor && (
          <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate" title={book.author}>{book.author}</div>
        )}
        <div className="mt-1.5 flex items-center justify-between">
          <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${
            has
              ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
              : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300'
          }`}>
            {has ? 'have' : book.status}
          </span>
          {onRemove && (
            <button
              onClick={(e) => { e.stopPropagation(); onRemove(); }}
              className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-500 dark:hover:text-red-400 opacity-0 group-hover:opacity-100 transition"
            >
              Remove
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function SearchIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="11" cy="11" r="8" />
      <line x1="21" y1="21" x2="16.65" y2="16.65" />
    </svg>
  );
}

function SpinnerIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="animate-spin">
      <line x1="12" y1="2" x2="12" y2="6" />
      <line x1="12" y1="18" x2="12" y2="22" />
      <line x1="4.93" y1="4.93" x2="7.76" y2="7.76" />
      <line x1="16.24" y1="16.24" x2="19.07" y2="19.07" />
      <line x1="2" y1="12" x2="6" y2="12" />
      <line x1="18" y1="12" x2="22" y2="12" />
      <line x1="4.93" y1="19.07" x2="7.76" y2="16.24" />
      <line x1="16.24" y1="7.76" x2="19.07" y2="4.93" />
    </svg>
  );
}

function BookmarkIcon({ filled }) {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill={filled ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
    </svg>
  );
}

function CheckIcon({ checked }) {
  if (checked) {
    return (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
        <polyline points="20 6 9 17 4 12" />
      </svg>
    );
  }
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="3" ry="3" />
    </svg>
  );
}
