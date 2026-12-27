import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { timeAgo } from '../format.js';

const STATUS_LABELS = {
  grabbed: 'Grabbed',
  importing: 'Importing',
  imported: 'Imported',
  failed: 'Failed',
};
const STATUS_CLS = {
  grabbed: 'text-zinc-700 bg-zinc-100 dark:text-zinc-200 dark:bg-zinc-800',
  importing: 'text-zinc-700 bg-zinc-100 dark:text-zinc-200 dark:bg-zinc-800',
  imported: 'text-teal-800 bg-teal-100 dark:text-teal-300 dark:bg-teal-900/50',
  failed: 'text-red-800 bg-red-100 dark:text-red-300 dark:bg-red-900/40',
};

/**
 * Last-N grab events scoped to a single book, author, or series.
 * Hidden when the scope has no history yet so we don't render an
 * empty section.
 *
 * Props:
 *   bookId / authorId / seriesId — exactly one drives the /api/history filter
 *   limit                        — defaults to 10
 *   title                        — section heading
 */
export default function RecentActivity({ bookId, authorId, seriesId, limit = 10, title = 'Recent activity' }) {
  const [rows, setRows] = useState(null);

  const params = new URLSearchParams({ limit: String(limit) });
  if (bookId != null) params.set('book_id', String(bookId));
  if (authorId != null) params.set('author_id', String(authorId));
  if (seriesId != null) params.set('series_id', String(seriesId));
  const qs = params.toString();

  // Build a scope-preserving deep-link to /history. The History page
  // reads the same author_id / series_id / book_id params and applies
  // them as a scope pill, so "View all →" stays in context rather
  // than dumping the operator into an unfiltered timeline.
  const historyParams = new URLSearchParams();
  if (bookId != null) historyParams.set('book_id', String(bookId));
  if (authorId != null) historyParams.set('author_id', String(authorId));
  if (seriesId != null) historyParams.set('series_id', String(seriesId));

  useEffect(() => {
    let cancelled = false;
    getJSON(`/history?${qs}`)
      .then((data) => { if (!cancelled) setRows(data); })
      .catch(() => { if (!cancelled) setRows([]); });
    return () => { cancelled = true; };
  }, [qs]);

  if (!rows || rows.length === 0) return null;

  return (
    <section>
      <div className="flex items-center justify-between mb-3">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          {title}
        </h2>
        <Link
          to={`/history?${historyParams.toString()}`}
          className="text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300"
          title="View full History (scope preserved)"
        >
          View all →
        </Link>
      </div>
      <div className="space-y-1.5">
        {rows.map((r) => <ActivityRow key={r.id} row={r} />)}
      </div>
    </section>
  );
}

function ActivityRow({ row }) {
  const ts = new Date(row.event_at);
  return (
    <div className="flex items-center gap-3 rounded-md border border-zinc-200 bg-white px-3 py-2 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex-1 min-w-0">
        <div className="flex items-baseline gap-2 flex-wrap">
          <Link
            to={`/books/${row.book_id}`}
            className="text-sm text-zinc-900 dark:text-zinc-100 truncate hover:text-teal-700 dark:hover:text-teal-300"
            title={row.book_title || '?'}
          >
            {row.book_title || 'Unknown book'}
          </Link>
          <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${STATUS_CLS[row.status] || ''}`}>
            {STATUS_LABELS[row.status] || row.status}
          </span>
        </div>
        <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate" title={row.release_title}>
          {row.format} · {row.release_title || '—'}
        </div>
        {row.error && (
          <div className="mt-0.5 text-xs text-red-600 dark:text-red-400 truncate" title={row.error}>
            {row.error}
          </div>
        )}
      </div>
      <time className="text-xs text-zinc-500 dark:text-zinc-400 whitespace-nowrap" title={ts.toLocaleString()}>
        {timeAgo(ts)}
      </time>
    </div>
  );
}

