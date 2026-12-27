import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { getJSON, patchJSON, postJSON } from '../api.js';
import { LANGUAGE_NAMES } from '../format.js';
import { SearchingReleases } from './Searching.jsx';

const FORMAT_PATHS = {
  ebook: '/ebooks',
  audiobook: '/audiobooks',
  comic: '/comics',
  magazine: '/magazines',
};

const FORMAT_LABELS = {
  ebook: 'eBook',
  audiobook: 'Audiobook',
  comic: 'Comic',
  magazine: 'Magazine',
};

export default function BookDrawer({ book, format = 'ebook', pathPrefix = '/ebooks', onChange, onClose }) {
  const [releases, setReleases] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshResult, setRefreshResult] = useState(null);
  const [rescanning, setRescanning] = useState(false);
  // Active "view" format inside the drawer — independent of how the drawer
  // was opened, so a multi-format book can browse non-current-tab releases
  // without leaving the drawer. Initialized from the `format` prop, then
  // owned by the drawer.
  const [viewFormat, setViewFormat] = useState(format);

  // Reset view format whenever a new book or a new opening-format prop
  // arrives (so re-opening the drawer with a different tab's context wins).
  useEffect(() => {
    setViewFormat(format);
  }, [book?.id, format]);

  const viewPath = FORMAT_PATHS[viewFormat] || pathPrefix;

  useEffect(() => {
    if (!book) return;
    setReleases(null);
    setError(null);
    setRefreshResult(null);
    setLoading(true);
    // Another book or format before the indexers answer drops this answer.
    let live = true;
    getJSON(`${viewPath}/${book.id}/releases`)
      .then((found) => live && setReleases(found))
      .catch((e) => live && setError(e.message))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [book, viewPath]);

  useEffect(() => {
    function onKey(e) {
      if (e.key === 'Escape') onClose();
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  if (!book) return null;

  async function patchBook(patch) {
    try {
      const next = await patchJSON(`${pathPrefix}/${book.id}`, patch);
      onChange?.(next);
    } catch (e) {
      setError(e.message);
    }
  }

  async function toggleAuthorMonitored() {
    try {
      await patchJSON(`/authors/${book.author_id}`, { monitored: !book.author_monitored });
      onChange?.({ ...book, author_monitored: !book.author_monitored });
    } catch (e) {
      setError(e.message);
    }
  }

  async function refreshAuthor() {
    setRefreshing(true);
    setRefreshResult(null);
    try {
      const data = await postJSON(`/authors/${book.author_id}/refresh`, {});
      setRefreshResult(data);
      onChange?.(book);
    } catch (e) {
      setError(e.message);
    } finally {
      setRefreshing(false);
    }
  }

  async function rescanMetadata() {
    setRescanning(true);
    try {
      const next = await postJSON(`/ebooks/${book.id}/rescan`, {});
      onChange?.(next);
    } catch (e) {
      setError(e.message);
    } finally {
      setRescanning(false);
    }
  }

  // Formats this drawer can browse: anything the book wants OR has acquired.
  // Always include the active view so the selector doesn't disappear if the
  // user toggles the want flag off mid-browse.
  const availableFormats = ['ebook', 'audiobook', 'comic', 'magazine'].filter(
    (f) => book[`want_${f}`] || book[`has_${f}`] || f === viewFormat,
  );
  const formatLabel = FORMAT_LABELS[viewFormat] || 'eBook';

  return (
    <div
      className="fixed inset-0 z-20 bg-black/50 flex justify-end"
      onClick={onClose}
    >
      <aside
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-2xl bg-white border-l border-zinc-200 overflow-y-auto dark:bg-zinc-900 dark:border-zinc-800"
      >
        <header className="sticky top-0 z-10 flex items-start gap-4 p-4 bg-white border-b border-zinc-200 dark:bg-zinc-900 dark:border-zinc-800">
          {book.cover_url ? (
            <img src={book.cover_url} alt="" className="w-16 h-24 object-cover rounded-xs shrink-0" />
          ) : (
            <div className="w-16 h-24 bg-zinc-200 dark:bg-zinc-800 rounded-xs shrink-0" />
          )}
          <div className="flex-1 min-w-0">
            <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">
              <Link
                to={`/books/${book.id}`}
                onClick={onClose}
                className="hover:text-teal-700 dark:hover:text-teal-300"
                title="Open book detail page"
              >
                {book.title}
              </Link>
            </h2>
            <p className="text-sm text-zinc-500 dark:text-zinc-400">
              <Link
                to={`/authors/${book.author_id}`}
                onClick={onClose}
                className="hover:text-teal-700 dark:hover:text-teal-300"
              >
                {book.author}
              </Link>
            </p>
            <div className="mt-1 flex items-center gap-2 flex-wrap">
              <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                {book.status}
              </span>
              <FormatBadge label="eBook" want={book.want_ebook} have={book.has_ebook} />
              <FormatBadge label="Audiobook" want={book.want_audiobook} have={book.has_audiobook} />
              <FormatBadge label="Comic" want={book.want_comic} have={book.has_comic} />
              <FormatBadge label="Magazine" want={book.want_magazine} have={book.has_magazine} />
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-1 rounded-sm text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800"
            aria-label="Close"
          >
            <CloseIcon />
          </button>
        </header>

        <BookMetadata book={book} />

        <div className="px-4 py-3 border-b border-zinc-200 dark:border-zinc-800 space-y-2">
          <ToggleRow
            label="Monitor this book"
            help="Bindarr keeps trying to acquire desired formats until they're downloaded."
            checked={book.monitored}
            onChange={() => patchBook({ monitored: !book.monitored })}
          />
          <ToggleRow
            label="Want eBook"
            checked={book.want_ebook}
            onChange={() => patchBook({ want_ebook: !book.want_ebook })}
          />
          <ToggleRow
            label="Want Audiobook"
            checked={book.want_audiobook}
            onChange={() => patchBook({ want_audiobook: !book.want_audiobook })}
          />
          <ToggleRow
            label="Want Comic"
            checked={book.want_comic}
            onChange={() => patchBook({ want_comic: !book.want_comic })}
          />
          <ToggleRow
            label="Want Magazine"
            checked={book.want_magazine}
            onChange={() => patchBook({ want_magazine: !book.want_magazine })}
          />
          <ToggleRow
            label={`Monitor ${book.author}`}
            help="Auto-discover and add new books from this author."
            checked={book.author_monitored}
            onChange={toggleAuthorMonitored}
            trailing={
              <button
                onClick={refreshAuthor}
                disabled={refreshing}
                className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
              >
                {refreshing ? 'Refreshing…' : 'Refresh now'}
              </button>
            }
          />
          {refreshResult && (
            <p className="text-xs text-teal-700 dark:text-teal-400">
              {refreshResult.added > 0
                ? `Added ${refreshResult.added} new book${refreshResult.added === 1 ? '' : 's'}.`
                : 'No new books found.'}
            </p>
          )}

          <SeriesEditor
            book={book}
            onChange={onChange}
            onError={setError}
          />

          <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800">
            <button
              onClick={rescanMetadata}
              disabled={rescanning}
              className="text-xs text-zinc-500 hover:text-teal-700 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-teal-300"
              title="Re-fetch cover/description/publish-date from the original metadata provider"
            >
              {rescanning ? 'Rescanning…' : 'Rescan metadata'}
            </button>
          </div>
        </div>

        <div className="p-4 space-y-3">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
              {formatLabel} releases (Prowlarr)
            </h3>
            {availableFormats.length > 1 && (
              <div className="flex gap-1">
                {availableFormats.map((f) => (
                  <button
                    key={f}
                    onClick={() => setViewFormat(f)}
                    className={`text-xs px-2 py-1 rounded-md transition ${
                      f === viewFormat
                        ? 'bg-teal-600 text-white dark:bg-teal-500'
                        : 'text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800'
                    }`}
                  >
                    {FORMAT_LABELS[f]}
                  </button>
                ))}
              </div>
            )}
          </div>
          <SearchingReleases searching={loading ? `${viewPath}/${book.id}` : null} />
          {error && (
            <div className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300">
              {error}
              {error.toLowerCase().includes('prowlarr') && (
                <p className="mt-1 text-xs opacity-80">Configure Prowlarr in Settings, then try again.</p>
              )}
            </div>
          )}
          {releases && releases.length === 0 && (
            <p className="text-sm text-zinc-500 dark:text-zinc-400">No releases found.</p>
          )}
          {releases && releases.length > 0 && (
            <ReleasesTable bookId={book.id} pathPrefix={viewPath} releases={releases} />
          )}
        </div>
      </aside>
    </div>
  );
}

function SeriesEditor({ book, onChange, onError }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(book.series_name || '');
  const [position, setPosition] = useState(
    book.series_position != null ? String(book.series_position) : '',
  );
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setName(book.series_name || '');
    setPosition(book.series_position != null ? String(book.series_position) : '');
    setEditing(false);
  }, [book.id, book.series_id, book.series_position]);

  async function save() {
    setSaving(true);
    try {
      const patch = {};
      if (name.trim()) {
        patch.series_name = name.trim();
        patch.series_position = position ? parseFloat(position) : null;
      } else {
        patch.clear_series = true;
      }
      const next = await patchJSON(`/ebooks/${book.id}`, patch);
      onChange?.(next);
      setEditing(false);
    } catch (e) {
      onError?.(e.message);
    } finally {
      setSaving(false);
    }
  }

  async function clearSeries() {
    setSaving(true);
    try {
      const next = await patchJSON(`/ebooks/${book.id}`, { clear_series: true });
      onChange?.(next);
    } catch (e) {
      onError?.(e.message);
    } finally {
      setSaving(false);
    }
  }

  if (!editing && book.series_id) {
    return (
      <div className="flex items-center gap-2 pt-2 border-t border-zinc-200 dark:border-zinc-800">
        <span className="text-sm text-zinc-700 dark:text-zinc-300">
          Series:{' '}
          <Link to={`/series/${book.series_id}`} className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300">
            {book.series_name}
          </Link>
          {book.series_position != null && (
            <span className="ml-1 text-xs text-zinc-500 dark:text-zinc-400">
              #{book.series_position}
            </span>
          )}
        </span>
        <button
          onClick={() => setEditing(true)}
          className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          Edit
        </button>
        <button
          onClick={clearSeries}
          disabled={saving}
          className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
        >
          Remove
        </button>
      </div>
    );
  }

  if (!editing) {
    return (
      <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800">
        <button
          onClick={() => setEditing(true)}
          className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
        >
          + Add to series
        </button>
      </div>
    );
  }

  return (
    <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800 space-y-2">
      <div className="text-xs text-zinc-500 dark:text-zinc-400">
        Series for {book.author}. A new series is created if the name doesn't exist.
      </div>
      <div className="flex gap-2">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Series name"
          className="flex-1 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <input
          type="number"
          step="0.5"
          value={position}
          onChange={(e) => setPosition(e.target.value)}
          placeholder="#"
          className="w-20 px-2 py-1.5 rounded-md bg-white border border-zinc-300 text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <button
          onClick={save}
          disabled={saving}
          className="px-3 py-1.5 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
        <button
          onClick={() => setEditing(false)}
          className="px-3 py-1.5 rounded-md text-sm text-zinc-600 border border-zinc-300 hover:bg-zinc-50 dark:text-zinc-300 dark:border-zinc-700 dark:hover:bg-zinc-800"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

function FormatBadge({ label, want, have }) {
  if (!want && !have) return null;
  const cls = have
    ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
    : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300';
  return (
    <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${cls}`}>
      {label} {have ? '✓' : '·' }
    </span>
  );
}

function ReleasesTable({ bookId, pathPrefix, releases }) {
  const [grabState, setGrabState] = useState({});

  async function grab(release) {
    setGrabState((s) => ({ ...s, [release.guid]: { status: 'grabbing' } }));
    try {
      await postJSON(`${pathPrefix}/${bookId}/grab`, {
        title: release.title,
        magnet_url: release.magnet_url,
        download_url: release.download_url,
        indexer: release.indexer,
        protocol: release.protocol,
      });
      setGrabState((s) => ({ ...s, [release.guid]: { status: 'sent' } }));
    } catch (e) {
      const url = release.magnet_url || release.download_url;
      setGrabState((s) => ({ ...s, [release.guid]: { status: 'failed', error: e.message, url } }));
    }
  }

  return (
    <div className="overflow-x-auto rounded-md border border-zinc-200 dark:border-zinc-800">
      <table className="min-w-full text-sm">
        <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
          <tr>
            <th className="px-3 py-2 text-left">Release</th>
            <th className="px-3 py-2 text-right">Size</th>
            <th className="px-3 py-2 text-right">Seeders</th>
            <th className="px-3 py-2 text-right">Age</th>
            <th className="px-3 py-2"></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {releases.map((r) => (
            <tr key={r.guid} className="hover:bg-zinc-50 dark:hover:bg-zinc-800/40">
              <td className="px-3 py-2 max-w-md">
                <div className="text-zinc-900 dark:text-zinc-100 truncate" title={r.title}>{r.title}</div>
                <div className="text-xs text-zinc-500 dark:text-zinc-400">
                  {r.indexer} · {r.protocol}
                </div>
              </td>
              <td className="px-3 py-2 text-right text-zinc-700 dark:text-zinc-300 whitespace-nowrap">{formatSize(r.size_bytes)}</td>
              <td className="px-3 py-2 text-right text-zinc-700 dark:text-zinc-300 whitespace-nowrap">{r.seeders ?? '—'}</td>
              <td className="px-3 py-2 text-right text-zinc-500 dark:text-zinc-400 whitespace-nowrap">{ageDays(r.publish_date)}</td>
              <td className="px-3 py-2 text-right whitespace-nowrap">
                <GrabCell release={r} state={grabState[r.guid]} onGrab={() => grab(r)} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function GrabCell({ release, state, onGrab }) {
  const href = release.magnet_url || release.download_url;
  if (!href) return <span className="text-xs text-zinc-400">—</span>;

  if (state?.status === 'sent') {
    return <span className="text-xs text-teal-700 dark:text-teal-400">✓ Sent</span>;
  }

  if (state?.status === 'failed') {
    return (
      <div className="flex items-center gap-2 justify-end">
        <span title={state.error} className="text-xs text-red-600 dark:text-red-400">✗ {trimError(state.error)}</span>
        {state.url && (
          <a
            href={state.url}
            target="_blank"
            rel="noreferrer"
            className="text-xs underline text-zinc-500 dark:text-zinc-400"
            title="Open magnet/URL manually as a fallback"
          >
            open
          </a>
        )}
      </div>
    );
  }

  return (
    <button
      onClick={onGrab}
      disabled={state?.status === 'grabbing'}
      className="text-xs px-2 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-50 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
    >
      {state?.status === 'grabbing' ? 'Sending…' : 'Grab'}
    </button>
  );
}

function trimError(msg) {
  if (!msg) return 'failed';
  return msg.length > 60 ? msg.slice(0, 57) + '…' : msg;
}

function formatSize(bytes) {
  if (!bytes) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let n = bytes;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}

function ageDays(iso) {
  if (!iso) return '—';
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms)) return '—';
  const d = Math.floor(ms / (1000 * 60 * 60 * 24));
  if (d < 1) return 'today';
  if (d < 30) return `${d}d`;
  if (d < 365) return `${Math.floor(d / 30)}mo`;
  return `${Math.floor(d / 365)}y`;
}

function ToggleRow({ label, help, checked, onChange, trailing }) {
  return (
    <div className="flex items-center gap-3">
      <button
        type="button"
        onClick={onChange}
        role="switch"
        aria-checked={checked}
        className={`relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors ${
          checked
            ? 'bg-teal-600 dark:bg-teal-500'
            : 'bg-zinc-300 dark:bg-zinc-700'
        }`}
      >
        <span
          className={`inline-block h-4 w-4 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
            checked ? 'translate-x-[18px]' : 'translate-x-0.5'
          }`}
        />
      </button>
      <div className="flex-1 min-w-0">
        <div className="text-sm text-zinc-900 dark:text-zinc-100">{label}</div>
        {help && <div className="text-xs text-zinc-500 dark:text-zinc-400">{help}</div>}
      </div>
      {trailing}
    </div>
  );
}

function BookMetadata({ book }) {
  // Compact key/value list for provider-supplied bibliographic fields
  // that BookOut already exposes. Each row hides itself when its
  // value is null so the block doesn't render a wall of em-dashes
  // for sparse metadata; the whole block hides when nothing's set.
  const rows = [];

  if (book.published_date) {
    rows.push(['Published', formatPublishedDate(book.published_date)]);
  }
  if (book.publisher) {
    rows.push(['Publisher', book.publisher]);
  }
  if (book.language) {
    const friendly = LANGUAGE_NAMES[book.language];
    rows.push([
      'Language',
      friendly ? (
        <>
          {friendly}
          <span className="ml-1.5 font-mono text-xs text-zinc-400 dark:text-zinc-500">
            {book.language}
          </span>
        </>
      ) : (
        <span className="font-mono">{book.language}</span>
      ),
    ]);
  }
  if (book.page_count) {
    rows.push(['Pages', book.page_count.toLocaleString()]);
  }
  if (book.isbn13) {
    rows.push([
      'ISBN',
      <span className="font-mono text-xs">{book.isbn13}</span>,
    ]);
  }

  if (rows.length === 0 && !book.description) return null;

  return (
    <div className="px-4 py-3 border-b border-zinc-200 dark:border-zinc-800 space-y-3">
      {rows.length > 0 && (
        <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-xs uppercase tracking-wide text-zinc-500 dark:text-zinc-400 self-center">
                {label}
              </dt>
              <dd className="text-zinc-700 dark:text-zinc-300 tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {book.description && <Description text={book.description} />}
    </div>
  );
}

function Description({ text }) {
  // Provider descriptions can run hundreds of words; collapse to four
  // lines initially with a Show more / Show less toggle so the toggles
  // and series editor below the header don't get pushed off-screen.
  const [expanded, setExpanded] = useState(false);
  // Cheap heuristic for whether the toggle is even worth showing.
  // Anything under ~280 chars almost certainly fits in 4 lines at our
  // text size, so don't clutter short descriptions with the control.
  const showToggle = text.length > 280;

  return (
    <div>
      <p
        className={`text-sm text-zinc-700 dark:text-zinc-300 whitespace-pre-line ${
          !expanded && showToggle ? 'line-clamp-4' : ''
        }`}
      >
        {text}
      </p>
      {showToggle && (
        <button
          onClick={() => setExpanded((v) => !v)}
          className="mt-1 text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
        >
          {expanded ? 'Show less' : 'Show more'}
        </button>
      )}
    </div>
  );
}

// "1989-05-26" → "May 26, 1989"; partial dates ("1989", "1989-05") fall
// back to the raw value rather than misrepresenting unknown precision.
function formatPublishedDate(iso) {
  if (!iso) return iso;
  if (iso.length === 10) {
    const d = new Date(iso);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
    }
  }
  return iso;
}

function CloseIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  );
}
