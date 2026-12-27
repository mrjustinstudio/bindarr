import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { getJSON, patchJSON, postJSON } from '../api.js';
import { LANGUAGE_NAMES, formatBytes } from '../format.js';
import { usePageTitle } from '../usePageTitle.js';
import RecentActivity from '../components/RecentActivity.jsx';
import { SearchingReleases } from '../components/Searching.jsx';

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

const ALL_FORMATS = ['ebook', 'audiobook', 'comic', 'magazine'];

export default function BookDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [book, setBook] = useState(null);
  const [error, setError] = useState(null);
  const [releases, setReleases] = useState(null);
  const [releasesLoading, setReleasesLoading] = useState(false);
  const [releasesError, setReleasesError] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshResult, setRefreshResult] = useState(null);
  const [rescanning, setRescanning] = useState(false);
  // Active "view" format for the releases section. Initialized from the
  // first format the book wants OR has, so the page lands on something
  // useful rather than always defaulting to ebook.
  const [viewFormat, setViewFormat] = useState(null);
  const [editions, setEditions] = useState(null);
  const releasesRef = useRef(null);
  usePageTitle(book?.title || null);

  function jumpToReplace(format) {
    // Switch the releases-section format tab (re-fetches releases for
    // that category) and scroll into view. Replacement itself is
    // handled by the import pipeline's _resolve_edition — once the
    // operator clicks Grab on a release, the existing Edition row
    // gets reused and the new file replaces the old in place.
    setViewFormat(format);
    setTimeout(() => {
      releasesRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 0);
  }

  async function loadEditions() {
    try {
      setEditions(await getJSON(`/books/${id}/editions`));
    } catch {
      // Non-fatal — the rest of the page still renders without the
      // editions block. Don't push this into the page-level error
      // state since the operator can still browse releases / toggle
      // wants without it.
      setEditions([]);
    }
  }

  async function loadBook() {
    try {
      const data = await getJSON(`/books/${id}`);
      setBook(data);
      // Pick a sensible initial view format the first time data loads.
      setViewFormat((current) => {
        if (current) return current;
        return ALL_FORMATS.find((f) => data[`want_${f}`] || data[`has_${f}`]) || 'ebook';
      });
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    loadBook();
    loadEditions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Re-fetch releases when the view format changes — the per-format
  // endpoints search Prowlarr with format-specific category filters.
  useEffect(() => {
    if (!book || !viewFormat) return;
    const path = FORMAT_PATHS[viewFormat];
    setReleasesLoading(true);
    setReleasesError(null);
    setReleases(null);
    // Another format before the indexers answer drops this answer.
    let live = true;
    getJSON(`${path}/${book.id}/releases`)
      .then((found) => live && setReleases(found))
      .catch((e) => live && setReleasesError(e.message))
      .finally(() => live && setReleasesLoading(false));
    return () => {
      live = false;
    };
  }, [book?.id, viewFormat]);

  async function patchBook(patch) {
    try {
      const next = await patchJSON(`/books/${id}`, patch);
      setBook(next);
    } catch (e) {
      setError(e.message);
    }
  }

  async function toggleAuthorMonitored() {
    try {
      await patchJSON(`/authors/${book.author_id}`, { monitored: !book.author_monitored });
      setBook({ ...book, author_monitored: !book.author_monitored });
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
      setBook(next);
    } catch (e) {
      setError(e.message);
    } finally {
      setRescanning(false);
    }
  }

  if (!book) {
    if (error) return <p className="text-sm text-red-600 dark:text-red-400">{error}</p>;
    return <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</p>;
  }

  const availableFormats = ALL_FORMATS.filter(
    (f) => book[`want_${f}`] || book[`has_${f}`] || f === viewFormat,
  );

  return (
    <div className="space-y-6 max-w-5xl">
      <div className="text-sm">
        <Link to={`/authors/${book.author_id}`} className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          ← {book.author}
        </Link>
      </div>

      <div className="rounded-lg border border-zinc-200 bg-white overflow-hidden dark:border-zinc-800 dark:bg-zinc-900">
        <div className="flex flex-col md:flex-row gap-6 p-6">
          {/* Left column: cover with inline edit */}
          <div className="shrink-0 space-y-2">
            {book.cover_url ? (
              <img
                src={book.cover_url}
                alt=""
                className="w-40 md:w-48 aspect-[2/3] object-cover rounded-md shadow-sm"
              />
            ) : (
              <div className="w-40 md:w-48 aspect-[2/3] bg-zinc-100 dark:bg-zinc-800 rounded-md flex items-center justify-center text-zinc-400 dark:text-zinc-500 text-xs">
                No cover
              </div>
            )}
            <CoverUrlEditor
              value={book.cover_url || ''}
              onSave={(next) => patchBook({ cover_url: next })}
            />
            <CoverUploader bookId={book.id} onUploaded={loadBook} />
          </div>

          {/* Right column: title, author, badges, metadata */}
          <div className="flex-1 min-w-0 space-y-3">
            <div>
              <TitleEditor
                value={book.title}
                onSave={(next) => patchBook({ title: next })}
              />
              <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
                <Link
                  to={`/authors/${book.author_id}`}
                  className="hover:text-teal-700 dark:hover:text-teal-300"
                >
                  {book.author}
                </Link>
                {book.series_id && (
                  <>
                    {' · '}
                    <Link
                      to={`/series/${book.series_id}`}
                      className="hover:text-teal-700 dark:hover:text-teal-300"
                    >
                      {book.series_name}
                    </Link>
                    {book.series_position != null && (
                      <span className="ml-1 text-xs">#{book.series_position}</span>
                    )}
                  </>
                )}
              </p>
            </div>

            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                {book.status}
              </span>
              {ALL_FORMATS.map((f) => (
                <FormatBadge
                  key={f}
                  label={FORMAT_LABELS[f]}
                  want={book[`want_${f}`]}
                  have={book[`has_${f}`]}
                />
              ))}
            </div>

            <BookMetadataBlock book={book} onPatch={patchBook} />
          </div>
        </div>

        {/* Controls strip — toggles + author monitor + rescan */}
        <div className="border-t border-zinc-200 dark:border-zinc-800 px-6 py-4 space-y-2">
          <ToggleRow
            label="Monitor this book"
            help="Bindarr keeps trying to acquire desired formats until they're downloaded."
            checked={book.monitored}
            onChange={() => patchBook({ monitored: !book.monitored })}
          />
          <div className="grid grid-cols-2 gap-x-6">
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
          </div>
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

          <SeriesEditor book={book} onChange={setBook} onError={setError} />

          <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800 flex items-center justify-between gap-3 flex-wrap">
            <button
              onClick={rescanMetadata}
              disabled={rescanning}
              className="text-xs text-zinc-500 hover:text-teal-700 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-teal-300"
              title="Re-fetch cover/description/publish-date from the original metadata provider"
            >
              {rescanning ? 'Rescanning…' : 'Rescan metadata'}
            </button>
            <DeleteBookButton
              bookId={book.id}
              authorId={book.author_id}
              navigate={navigate}
              onError={setError}
            />
          </div>
        </div>
      </div>

      {error && (
        <p className="text-sm text-red-600 dark:text-red-400">
          {error}
          <button className="ml-2 underline" onClick={() => setError(null)}>dismiss</button>
        </p>
      )}

      <OwnedEditions
        editions={editions}
        bookId={book.id}
        onChange={async () => { await Promise.all([loadBook(), loadEditions()]); }}
        onReplace={jumpToReplace}
      />

      {/* Releases */}
      <section ref={releasesRef} className="space-y-3 scroll-mt-4">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            {FORMAT_LABELS[viewFormat] || 'eBook'} releases (Prowlarr)
          </h2>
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
        <SearchingReleases searching={releasesLoading ? `${viewFormat}/${book.id}` : null} />
        {releasesError && (
          <div className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300">
            {releasesError}
            {releasesError.toLowerCase().includes('prowlarr') && (
              <p className="mt-1 text-xs opacity-80">Configure Prowlarr in Settings, then try again.</p>
            )}
          </div>
        )}
        {releases && releases.length === 0 && (
          <p className="text-sm text-zinc-500 dark:text-zinc-400">No releases found.</p>
        )}
        {releases && releases.length > 0 && (
          <ReleasesTable
            bookId={book.id}
            pathPrefix={FORMAT_PATHS[viewFormat]}
            releases={releases}
          />
        )}
      </section>

      <RecentActivity bookId={book.id} title="Activity for this book" />
    </div>
  );
}

function CopyPath({ value }) {
  // Click-to-copy with brief "Copied!" state. Falls back to a select-all
  // text node when navigator.clipboard is unavailable (older browsers,
  // non-https contexts) — operator can ctrl+c the highlighted run.
  const [copied, setCopied] = useState(false);

  if (!value) {
    return <span className="text-zinc-400 dark:text-zinc-500 text-xs">—</span>;
  }

  async function copy(e) {
    e.stopPropagation();
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value);
      } else {
        // Fallback: select the text node so the operator can copy manually.
        const sel = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(e.currentTarget);
        sel.removeAllRanges();
        sel.addRange(range);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      /* swallow — UI still shows the path either way */
    }
  }

  return (
    <button
      type="button"
      onClick={copy}
      title={copied ? 'Copied to clipboard' : `Copy: ${value}`}
      className={`block w-full text-left font-mono text-xs truncate transition ${
        copied
          ? 'text-teal-700 dark:text-teal-400'
          : 'text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300'
      }`}
    >
      {copied ? '✓ Copied' : value}
    </button>
  );
}

function DeleteBookButton({ bookId, authorId, navigate, onError }) {
  // Two-step confirm with optional file deletion. After success we
  // bounce to the author detail page since the book itself no longer
  // exists; falling back to /authors when there's no author context
  // (shouldn't happen in practice but defensively safe).
  const [confirming, setConfirming] = useState(false);
  const [deleteFiles, setDeleteFiles] = useState(false);
  const [busy, setBusy] = useState(false);

  async function remove() {
    setBusy(true);
    try {
      const r = await fetch(
        `/api/books/${bookId}?delete_files=${deleteFiles}`,
        { method: 'DELETE' },
      );
      if (!r.ok) {
        let detail = '';
        try {
          const body = await r.json();
          if (body && typeof body.detail === 'string') detail = body.detail;
        } catch {}
        throw new Error(detail || `${r.status} ${r.statusText}`);
      }
      navigate(authorId ? `/authors/${authorId}` : '/authors');
    } catch (e) {
      onError?.(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!confirming) {
    return (
      <button
        onClick={() => setConfirming(true)}
        className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
      >
        Delete book
      </button>
    );
  }

  return (
    <div className="flex items-center gap-3 flex-wrap">
      <label className="flex items-center gap-1.5 text-xs text-zinc-700 dark:text-zinc-300">
        <input
          type="checkbox"
          checked={deleteFiles}
          onChange={(e) => setDeleteFiles(e.target.checked)}
          className="accent-red-600 dark:accent-red-400"
        />
        Also delete files on disk
      </label>
      <button
        onClick={remove}
        disabled={busy}
        className="text-xs px-2.5 py-1 rounded-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50"
      >
        {busy ? 'Deleting…' : 'Confirm delete'}
      </button>
      <button
        onClick={() => { setConfirming(false); setDeleteFiles(false); }}
        disabled={busy}
        className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
      >
        Cancel
      </button>
    </div>
  );
}

function CoverUploader({ bookId, onUploaded }) {
  // File picker → POST /api/books/{id}/cover. Server stores under
  // data_dir/covers/<id>.<ext>, sets book.cover_url to the served
  // path, and the caller's loadBook() refresh picks the new URL up.
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const ref = useRef(null);

  async function pick(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const form = new FormData();
      form.append('file', file);
      const r = await fetch(`/api/books/${bookId}/cover`, { method: 'POST', body: form });
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail || `${r.status} ${r.statusText}`);
      }
      await onUploaded?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      if (ref.current) ref.current.value = '';
    }
  }

  return (
    <div className="space-y-1">
      <input
        ref={ref}
        type="file"
        accept="image/jpeg,image/png,image/webp,image/avif"
        onChange={pick}
        disabled={busy}
        className="hidden"
        id={`cover-upload-${bookId}`}
      />
      <label
        htmlFor={`cover-upload-${bookId}`}
        className={`block text-xs cursor-pointer ${
          busy
            ? 'text-zinc-400 dark:text-zinc-500'
            : 'text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300'
        }`}
      >
        {busy ? 'Uploading…' : 'Upload cover…'}
      </label>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
    </div>
  );
}

function TitleEditor({ value, onSave }) {
  // Inline rename for the book's title. Hover-revealed Edit affordance
  // swaps the heading for an input + Save/Cancel; ESC cancels, Enter
  // saves. Empty / whitespace-only / no-op submissions revert.
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => { setDraft(value); }, [value]);

  async function save() {
    const next = draft.trim();
    if (!next || next === value) {
      setEditing(false);
      setDraft(value);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSave(next);
      setEditing(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (editing) {
    return (
      <div className="space-y-1">
        <input
          autoFocus
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') save();
            if (e.key === 'Escape') {
              setEditing(false);
              setDraft(value);
              setError(null);
            }
          }}
          className="w-full text-2xl font-semibold px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <div className="flex items-center gap-2">
          <button
            onClick={save}
            disabled={busy}
            className="text-xs px-2 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
          >
            {busy ? 'Saving…' : 'Save'}
          </button>
          <button
            onClick={() => { setEditing(false); setDraft(value); setError(null); }}
            disabled={busy}
            className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            Cancel
          </button>
          {error && <span className="text-xs text-red-600 dark:text-red-400">{error}</span>}
        </div>
      </div>
    );
  }

  return (
    <div className="flex items-baseline gap-2 group/title">
      <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-100 min-w-0">
        {value}
      </h1>
      <button
        onClick={() => setEditing(true)}
        title="Rename book"
        className="text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 opacity-0 group-hover/title:opacity-100 transition shrink-0"
      >
        Rename
      </button>
    </div>
  );
}

function CoverUrlEditor({ value, onSave }) {
  // Collapsed state shows a single text-link affordance; expanded shows
  // the URL input with Save / Clear / Cancel. Cleared state hands the
  // backend an empty string so the rescan loop refills the cover from
  // the provider on its next pass — distinct from "set my own URL."
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [busy, setBusy] = useState(false);

  useEffect(() => { setDraft(value); }, [value]);

  async function commit(next) {
    setBusy(true);
    try {
      await onSave(next);
      setEditing(false);
    } finally {
      setBusy(false);
    }
  }

  if (!editing) {
    return (
      <button
        onClick={() => setEditing(true)}
        className="text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300"
      >
        {value ? 'Change cover URL' : 'Set cover URL'}
      </button>
    );
  }

  return (
    <div className="space-y-1.5">
      <input
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit(draft);
          if (e.key === 'Escape') { setEditing(false); setDraft(value); }
        }}
        placeholder="https://…"
        className="w-full px-2 py-1 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-xs focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
      />
      <div className="flex gap-1.5">
        <button
          onClick={() => commit(draft)}
          disabled={busy || draft === value}
          className="text-xs px-2 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {busy ? 'Saving…' : 'Save'}
        </button>
        {value && (
          <button
            onClick={() => commit('')}
            disabled={busy}
            title="Clear override — rescan loop will refill from the provider"
            className="text-xs px-2 py-0.5 rounded-sm text-zinc-500 hover:text-red-600 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-red-400"
          >
            Clear
          </button>
        )}
        <button
          onClick={() => { setEditing(false); setDraft(value); }}
          disabled={busy}
          className="text-xs px-2 py-0.5 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

function OwnedEditions({ editions, bookId, onChange, onReplace }) {
  // Show only acquired (file_path-not-null) rows. The endpoint also
  // returns pre-import slots, but the operator's question here is
  // "what do I actually have"; in-flight slots belong to the Activity
  // surface. Render the section header even on a book with nothing
  // acquired so the manual-add affordance is always reachable —
  // guard the render until editions has actually loaded so we don't
  // misreport ownedFormats and let the operator pick a format the
  // backend will 409 on.
  if (editions === null || editions === undefined) return null;
  const acquired = editions.filter((e) => e.file_path);
  // Format keys this book already owns — gates the manual-add format
  // dropdown so the operator can't pick a format that already has a
  // file_path linked (server would 409 anyway).
  const ownedFormats = new Set(acquired.map((e) => e.format));
  return (
    <section className="space-y-3">
      <div className="flex items-baseline justify-between gap-3 flex-wrap">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          Owned editions
        </h2>
      </div>
      {acquired.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-zinc-200 dark:border-zinc-800">
          <table className="min-w-full text-sm">
            <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
              <tr>
                <th className="px-3 py-2 text-left">Format</th>
                <th className="px-3 py-2 text-left">Quality</th>
                <th className="px-3 py-2 text-right">Size</th>
                <th className="px-3 py-2 text-left">Source</th>
                <th className="px-3 py-2 text-right">Downloaded</th>
                <th className="px-3 py-2 text-left">File</th>
                <th className="px-3 py-2"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
              {acquired.map((e) => (
                <EditionRow
                  key={e.id}
                  edition={e}
                  bookId={bookId}
                  onChange={onChange}
                  onReplace={onReplace ? () => onReplace(e.format) : null}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <ManualEditionForm
        bookId={bookId}
        ownedFormats={ownedFormats}
        onAdded={onChange}
      />
    </section>
  );
}

function ManualEditionForm({ bookId, ownedFormats, onAdded }) {
  // Hidden behind a "Link a file manually" toggle so the form doesn't
  // clutter books that just got grabbed normally. Useful when the
  // operator already has a file from elsewhere (Calibre, manual
  // download, restore from backup) and wants Bindarr to track it
  // without going through grab/import.
  const [open, setOpen] = useState(false);
  const [format, setFormat] = useState(() => {
    const free = ALL_FORMATS.find((f) => !ownedFormats.has(f));
    return free || 'ebook';
  });
  const [path, setPath] = useState('');
  const [quality, setQuality] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await postJSON(`/books/${bookId}/editions`, {
        format,
        file_path: path,
        quality: quality.trim() || null,
      });
      setOpen(false);
      setPath('');
      setQuality('');
      await onAdded?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button
        onClick={() => setOpen(true)}
        className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
      >
        + Link a file manually
      </button>
    );
  }

  // Free formats stay first in the dropdown; already-owned formats are
  // disabled so the user gets clear feedback rather than a 409.
  return (
    <div className="rounded-md border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900 space-y-2">
      <div className="text-xs text-zinc-500 dark:text-zinc-400">
        Register an existing file or audiobook folder as an edition. Bindarr won't
        move or copy the file — it just records the path.
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select
          value={format}
          onChange={(e) => setFormat(e.target.value)}
          className="text-xs px-2 py-1 rounded-sm border border-zinc-300 bg-white text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
        >
          {ALL_FORMATS.map((f) => (
            <option key={f} value={f} disabled={ownedFormats.has(f)}>
              {FORMAT_LABELS[f]}
              {ownedFormats.has(f) ? ' (already linked)' : ''}
            </option>
          ))}
        </select>
        <input
          value={path}
          onChange={(e) => setPath(e.target.value)}
          placeholder="/absolute/path/to/file-or-folder"
          className="flex-1 min-w-[min(260px,100%)] px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <input
          value={quality}
          onChange={(e) => setQuality(e.target.value)}
          placeholder="quality (optional)"
          className="w-32 px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <button
          onClick={submit}
          disabled={busy || !path.trim()}
          className="text-xs px-3 py-1 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {busy ? 'Linking…' : 'Link'}
        </button>
        <button
          onClick={() => { setOpen(false); setError(null); }}
          disabled={busy}
          className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          Cancel
        </button>
      </div>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
    </div>
  );
}

function EditionRow({ edition, bookId, onChange, onReplace }) {
  const [confirming, setConfirming] = useState(false);
  const [deleteFile, setDeleteFile] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [editingPath, setEditingPath] = useState(false);
  const [pathDraft, setPathDraft] = useState(edition.file_path || '');

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      const r = await fetch(
        `/api/books/${bookId}/editions/${edition.id}?delete_file=${deleteFile}`,
        { method: 'DELETE' },
      );
      if (!r.ok) {
        let detail = '';
        try {
          const body = await r.json();
          if (body && typeof body.detail === 'string') detail = body.detail;
        } catch {}
        throw new Error(detail || `${r.status} ${r.statusText}`);
      }
      setConfirming(false);
      setDeleteFile(false);
      await onChange?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function savePath() {
    setBusy(true);
    setError(null);
    try {
      await patchJSON(`/books/${bookId}/editions/${edition.id}`, {
        file_path: pathDraft,
      });
      setEditingPath(false);
      await onChange?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function renameToTemplate() {
    // Two-step UX: GET preview shows the target path, then a confirm
    // commits via POST. Skips the prompt entirely when the file is
    // already at its canonical position (no move needed).
    setBusy(true);
    setError(null);
    try {
      const preview = await getJSON(
        `/books/${bookId}/editions/${edition.id}/rename-preview`,
      );
      if (!preview?.would_rename) {
        setError('Already at canonical path.');
        setTimeout(() => setError(null), 2000);
        return;
      }
      const ok = window.confirm(
        `Move file?\n\nFrom: ${preview.from}\nTo:   ${preview.to}\n\n${
          preview.target_exists
            ? '⚠ A different file already exists at the target. The rename will refuse.'
            : ''
        }`,
      );
      if (!ok) return;
      const result = await postJSON(
        `/books/${bookId}/editions/${edition.id}/rename`,
        {},
      );
      if (result?.renamed === false) {
        setError('Already at canonical path.');
        setTimeout(() => setError(null), 2000);
      }
      await onChange?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr className={edition.file_present === false ? 'bg-red-50/40 dark:bg-red-950/20' : ''}>
      <td className="px-3 py-2 text-zinc-700 dark:text-zinc-300">
        {FORMAT_LABELS[edition.format] || edition.format}
        {edition.file_present === false && (
          <span
            className="ml-2 text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-red-100 text-red-800 dark:bg-red-900/50 dark:text-red-200"
            title="Edition row points at a path that's no longer on disk — file moved, renamed, or deleted outside Bindarr"
          >
            Missing
          </span>
        )}
      </td>
      <td className="px-3 py-2 font-mono text-xs text-zinc-700 dark:text-zinc-300">
        {edition.quality || '—'}
      </td>
      <td className="px-3 py-2 text-right text-zinc-700 dark:text-zinc-300 tabular-nums whitespace-nowrap">
        {edition.size_bytes ? formatBytes(edition.size_bytes) : '—'}
      </td>
      <td className="px-3 py-2 text-xs text-zinc-500 dark:text-zinc-400 whitespace-nowrap">
        {edition.source || 'manual'}
        {edition.download_client && (
          <span className="ml-1 text-zinc-400 dark:text-zinc-500">
            · {edition.download_client}
          </span>
        )}
      </td>
      <td className="px-3 py-2 text-right text-xs text-zinc-500 dark:text-zinc-400 whitespace-nowrap">
        {edition.downloaded_at ? new Date(edition.downloaded_at).toLocaleDateString() : '—'}
      </td>
      <td className="px-3 py-2 max-w-md">
        {editingPath ? (
          <div className="flex items-center gap-1.5">
            <input
              autoFocus
              value={pathDraft}
              onChange={(e) => setPathDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') savePath();
                if (e.key === 'Escape') {
                  setEditingPath(false);
                  setPathDraft(edition.file_path || '');
                  setError(null);
                }
              }}
              placeholder="/absolute/path/to/file"
              className="flex-1 min-w-0 px-2 py-0.5 rounded-sm font-mono text-xs bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
            />
            <button
              onClick={savePath}
              disabled={busy || pathDraft === edition.file_path}
              className="text-[10px] px-1.5 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
            >
              {busy ? '…' : 'Save'}
            </button>
            <button
              onClick={() => {
                setEditingPath(false);
                setPathDraft(edition.file_path || '');
                setError(null);
              }}
              disabled={busy}
              className="text-[10px] text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Cancel
            </button>
            {error && (
              <span className="text-[10px] text-red-600 dark:text-red-400 truncate" title={error}>{error}</span>
            )}
          </div>
        ) : (
          <div className="flex items-center gap-2 group/path">
            <div className="flex-1 min-w-0">
              <CopyPath value={edition.file_path} />
            </div>
            <button
              onClick={() => setEditingPath(true)}
              title="Edit the on-disk path for this edition"
              className="text-[10px] text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 opacity-0 group-hover/path:opacity-100 transition"
            >
              Edit
            </button>
          </div>
        )}
      </td>
      <td className="px-3 py-2 text-right whitespace-nowrap">
        {!confirming ? (
          <div className="flex items-center gap-2 justify-end">
            {onReplace && (
              <button
                onClick={onReplace}
                title="Find a better release for this format — picking one re-uses the existing edition row in place"
                className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
              >
                Replace
              </button>
            )}
            <button
              onClick={renameToTemplate}
              disabled={busy || edition.file_present === false}
              title={edition.file_present === false ? 'Cannot rename — file is missing on disk' : 'Move this edition\'s file to the canonical library path'}
              className="text-xs text-zinc-500 hover:text-teal-700 disabled:opacity-40 dark:text-zinc-400 dark:hover:text-teal-300"
            >
              {busy ? '…' : 'Rename'}
            </button>
            <button
              onClick={() => setConfirming(true)}
              className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
            >
              Remove
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-2 justify-end">
            <label className="flex items-center gap-1 text-xs text-zinc-700 dark:text-zinc-300">
              <input
                type="checkbox"
                checked={deleteFile}
                onChange={(e) => setDeleteFile(e.target.checked)}
                className="accent-red-600 dark:accent-red-400"
              />
              Delete file
            </label>
            <button
              onClick={remove}
              disabled={busy}
              className="text-xs px-2 py-1 rounded-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50"
            >
              {busy ? 'Removing…' : 'Confirm'}
            </button>
            <button
              onClick={() => { setConfirming(false); setDeleteFile(false); setError(null); }}
              disabled={busy}
              className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Cancel
            </button>
            {error && <span className="text-xs text-red-600 dark:text-red-400">{error}</span>}
          </div>
        )}
      </td>
    </tr>
  );
}

// ---------------------------------------------------------------------------
// Pieces below mirror what the drawer renders, slightly retuned for the
// wider full-page layout.

function BookMetadataBlock({ book, onPatch }) {
  const rows = [];
  if (book.published_date) {
    rows.push(['Published', formatPublishedDate(book.published_date)]);
  }
  if (book.publisher) rows.push(['Publisher', book.publisher]);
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
  if (book.page_count) rows.push(['Pages', book.page_count.toLocaleString()]);
  if (book.isbn13) rows.push(['ISBN', <span className="font-mono text-xs">{book.isbn13}</span>]);

  // Always render the description editor — even when description is
  // null, the operator might want to add one.
  return (
    <div className="space-y-3 pt-2">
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
      <DescriptionEditor
        value={book.description || ''}
        onSave={(next) => onPatch({ description: next })}
      />
      <FieldLocksEditor
        locks={book.field_locks || []}
        onSave={(next) => onPatch({ field_locks: next })}
      />
      <AudnexusLinker book={book} />
    </div>
  );
}

function AudnexusLinker({ book }) {
  // Operator-supplied ASIN re-links the book to Audnexus and triggers
  // an immediate force=true rescan, so chapter / narrator / runtime
  // info flows in. Useful for audiobook editions where the
  // google_books / open_library record was thin.
  const [open, setOpen] = useState(false);
  const [asin, setAsin] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const linked = book.metadata_provider === 'audnexus';

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await postJSON(`/books/${book.id}/audnexus`, { asin });
      setOpen(false);
      setAsin('');
      // Page reload to pick up the freshly-rescanned metadata.
      window.location.reload();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button
        onClick={() => setOpen(true)}
        className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
      >
        {linked ? 'Re-link Audnexus ASIN' : 'Link to Audnexus by ASIN'}
      </button>
    );
  }

  return (
    <div className="space-y-1">
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        Audnexus indexes Audible's catalog and ships rich audiobook metadata
        (chapters, narrators, runtime). Paste an Audible ASIN — it starts with
        B and shows up in the Audible URL.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <input
          autoFocus
          value={asin}
          onChange={(e) => setAsin(e.target.value)}
          placeholder="B0XXXXXXXX"
          className="px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm font-mono text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
        />
        <button
          onClick={submit}
          disabled={busy || !asin.trim()}
          className="text-xs px-3 py-1 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
        >
          {busy ? 'Linking…' : 'Link + rescan'}
        </button>
        <button
          onClick={() => { setOpen(false); setError(null); setAsin(''); }}
          disabled={busy}
          className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          Cancel
        </button>
      </div>
      {error && <p className="text-xs text-red-600 dark:text-red-400">✗ {error}</p>}
    </div>
  );
}

const LOCKABLE_FIELDS = [
  ['cover_url', 'Cover URL'],
  ['description', 'Description'],
  ['title', 'Title'],
  ['isbn13', 'ISBN'],
  ['language', 'Language'],
  ['page_count', 'Pages'],
  ['publisher', 'Publisher'],
  ['published_date', 'Published date'],
];

function FieldLocksEditor({ locks, onSave }) {
  // Lock individual fields against rescan-loop overwrites. Operators
  // who manually corrected a title or pasted a better description
  // toggle the relevant field to "locked" and the rescan loop skips
  // it. UI is collapsed by default since most books don't need it.
  const [open, setOpen] = useState(locks.length > 0);
  const lockSet = new Set(locks);

  function toggle(field) {
    const next = new Set(lockSet);
    if (next.has(field)) next.delete(field);
    else next.add(field);
    onSave([...next]);
  }

  return (
    <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800">
      <button
        onClick={() => setOpen((v) => !v)}
        className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
      >
        {open ? '▾' : '▸'} Field locks
        {locks.length > 0 && (
          <span className="ml-2 text-teal-700 dark:text-teal-400">
            🔒 {locks.length} locked
          </span>
        )}
      </button>
      {open && (
        <div className="mt-2 space-y-1">
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            Locked fields aren't overwritten by the daily rescan loop. Useful
            after manually correcting a title or pasting a better description —
            the operator's edit wins until unlocked.
          </p>
          <div className="grid grid-cols-2 gap-1">
            {LOCKABLE_FIELDS.map(([field, label]) => (
              <label
                key={field}
                className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300 cursor-pointer"
              >
                <input
                  type="checkbox"
                  checked={lockSet.has(field)}
                  onChange={() => toggle(field)}
                  className="accent-teal-600 dark:accent-teal-400"
                />
                {lockSet.has(field) ? '🔒' : '🔓'} {label}
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function DescriptionEditor({ value, onSave }) {
  // Collapsed shows the description text with a small "Edit" link;
  // expanded shows a textarea. Empty/null collapses to a "+ Add
  // description" affordance so the operator can author one. Clear
  // hands an empty string to the backend so the rescan loop refills
  // from the provider on its next pass.
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [busy, setBusy] = useState(false);

  useEffect(() => { setDraft(value); }, [value]);

  async function commit(next) {
    setBusy(true);
    try {
      await onSave(next);
      setEditing(false);
    } finally {
      setBusy(false);
    }
  }

  if (!editing) {
    if (!value) {
      return (
        <button
          onClick={() => setEditing(true)}
          className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
        >
          + Add description
        </button>
      );
    }
    return (
      <div className="group">
        <p className="text-sm text-zinc-700 dark:text-zinc-300 whitespace-pre-line">
          {value}
        </p>
        <button
          onClick={() => setEditing(true)}
          className="mt-1 text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 opacity-0 group-hover:opacity-100 transition"
        >
          Edit description
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <textarea
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={6}
        placeholder="Provider blurb missing? Paste your own here…"
        className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
      />
      <div className="flex gap-2 items-center flex-wrap">
        <button
          onClick={() => commit(draft)}
          disabled={busy || draft === value}
          className="text-xs px-3 py-1 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {busy ? 'Saving…' : 'Save'}
        </button>
        {value && (
          <button
            onClick={() => commit('')}
            disabled={busy}
            title="Clear override — rescan loop will refill from the provider"
            className="text-xs px-3 py-1 text-zinc-500 hover:text-red-600 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-red-400"
          >
            Clear
          </button>
        )}
        <button
          onClick={() => { setEditing(false); setDraft(value); }}
          disabled={busy}
          className="text-xs px-3 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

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

function ToggleRow({ label, help, checked, onChange, trailing }) {
  return (
    <div className="flex items-center gap-3">
      <button
        type="button"
        onClick={onChange}
        role="switch"
        aria-checked={checked}
        className={`relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors ${
          checked ? 'bg-teal-600 dark:bg-teal-500' : 'bg-zinc-300 dark:bg-zinc-700'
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

function FormatBadge({ label, want, have }) {
  if (!want && !have) return null;
  const cls = have
    ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
    : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300';
  return (
    <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${cls}`}>
      {label} {have ? '✓' : '·'}
    </span>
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
      const next = await patchJSON(`/books/${book.id}`, patch);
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
      const next = await patchJSON(`/books/${book.id}`, { clear_series: true });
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

function ReleasesTable({ bookId, pathPrefix, releases }) {
  const [grabState, setGrabState] = useState({});
  const [indexerFilter, setIndexerFilter] = useState(null);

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

  // Indexer breakdown — chips appear only when there's more than one
  // indexer in the result set, since a single-indexer environment
  // doesn't need filtering noise.
  const indexerCounts = releases.reduce((acc, r) => {
    const key = r.indexer || '(unknown)';
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
  const indexerNames = Object.keys(indexerCounts).sort();
  const filtered = indexerFilter
    ? releases.filter((r) => (r.indexer || '(unknown)') === indexerFilter)
    : releases;

  return (
    <div className="space-y-2">
      {indexerNames.length > 1 && (
        <div className="flex flex-wrap gap-1.5">
          {indexerNames.map((name) => {
            const active = indexerFilter === name;
            return (
              <button
                key={name}
                onClick={() => setIndexerFilter(active ? null : name)}
                className={`text-xs px-2.5 py-1 rounded-full border transition ${
                  active
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-500 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {name}
                <span className="ml-1 opacity-70 tabular-nums">{indexerCounts[name]}</span>
              </button>
            );
          })}
          {indexerFilter && (
            <button
              onClick={() => setIndexerFilter(null)}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Clear
            </button>
          )}
        </div>
      )}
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
          {filtered.map((r) => (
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
        <span title={state.error} className="text-xs text-red-600 dark:text-red-400">
          ✗ {trimError(state.error)}
        </span>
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
