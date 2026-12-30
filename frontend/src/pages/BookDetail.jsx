import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { del, getJSON, patchJSON, postForm, postJSON, imageSrc } from '../api.js';
import { LANGUAGE_NAMES, formatBytes } from '../format.js';
import { usePageTitle } from '../usePageTitle.js';
import RecentActivity from '../components/RecentActivity.jsx';
import { confirmAction, errorText, toast, toastError } from '../feedback.js';
import { SearchingReleases } from '../components/Searching.jsx';
import { Bone, BookIcon, Empty, ErrorCard } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import { Check, Lock, LockOpen } from 'lucide-react';
import FolderPicker from '../components/FolderPicker.jsx';
import { N, labels, t, tp } from '../i18n.js';

const FORMAT_PATHS = {
  ebook: '/ebooks',
  audiobook: '/audiobooks',
  comic: '/comics',
  magazine: '/magazines',
  manga: '/manga',
};

const FORMAT_LABELS = labels({
  ebook: N('eBook'),
  audiobook: N('Audiobook'),
  comic: N('Comic'),
  magazine: N('Magazine'),
  manga: N('Manga'),
});

// The words shown for a book's status (the codes stay as they are).
const STATUS_WORDS = labels({
  wanted: N('wanted'),
  downloading: N('downloading'),
  downloaded: N('downloaded'),
  missing: N('missing'),
});

const ALL_FORMATS = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'];

export default function BookDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  // Users browse read-only: no editors, toggles, deletes or releases (the
  // releases search is admin-only on the server too).
  const admin = useIsAdmin();
  const [book, setBook] = useState(null);
  // book stays null until the first load answers (placeholders); a failed
  // first load shows the error card, a failed reload a toast. Actions
  // report through toasts.
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [releases, setReleases] = useState(null);
  const [releasesLoading, setReleasesLoading] = useState(false);
  const [releasesError, setReleasesError] = useState(null);
  // Bumped by Try again to ask the indexers once more.
  const [releasesAttempt, setReleasesAttempt] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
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
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  function retryLoad() {
    setLoadError(null);
    loadBook();
    loadEditions();
  }

  useEffect(() => {
    // Another book's page: start again from placeholders.
    loaded.current = false;
    loadBook();
    loadEditions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Re-fetch releases when the view format changes — the per-format
  // endpoints search Prowlarr with format-specific category filters.
  useEffect(() => {
    if (!book || !viewFormat || !admin) return;
    const path = FORMAT_PATHS[viewFormat];
    setReleasesLoading(true);
    setReleasesError(null);
    setReleases(null);
    // Another format before the indexers answer drops this answer.
    let live = true;
    getJSON(`${path}/${book.id}/releases`)
      .then((found) => live && setReleases(found))
      .catch((e) => live && setReleasesError(e))
      .finally(() => live && setReleasesLoading(false));
    return () => {
      live = false;
    };
  }, [book?.id, viewFormat, releasesAttempt, admin]);

  // true when saved; a failure is a toast and false, so an open editor
  // can stay open with what was typed.
  async function patchBook(patch) {
    try {
      const next = await patchJSON(`/books/${id}`, patch);
      setBook(next);
      return true;
    } catch (e) {
      toastError(e);
      return false;
    }
  }

  async function toggleAuthorMonitored() {
    try {
      await patchJSON(`/authors/${book.author_id}`, { monitored: !book.author_monitored });
      setBook({ ...book, author_monitored: !book.author_monitored });
    } catch (e) {
      toastError(e);
    }
  }

  async function refreshAuthor() {
    setRefreshing(true);
    try {
      const data = await postJSON(`/authors/${book.author_id}/refresh`, {});
      toast(data?.added > 0
        ? tp(data.added, 'Refreshed {author}: added {n} new book.', 'Refreshed {author}: added {n} new books.', { author: book.author })
        : t('Refreshed {author}: no new books found.', { author: book.author }));
    } catch (e) {
      toastError(e);
    } finally {
      setRefreshing(false);
    }
  }

  async function rescanMetadata() {
    setRescanning(true);
    try {
      const next = await postJSON(`/ebooks/${book.id}/rescan`, {});
      setBook(next);
      toast(t('Metadata rescanned.'));
    } catch (e) {
      toastError(e);
    } finally {
      setRescanning(false);
    }
  }

  if (!book) {
    if (loadError?.status === 404) {
      return (
        <Empty icon={<BookIcon />} title={t('This book isn’t here any more.')} action={{ to: '/ebooks', label: t('Back to the library') }}>
          {t('It may have been deleted, or never added.')}
        </Empty>
      );
    }
    if (loadError) {
      return (
        <div className="space-y-4 max-w-5xl">
          <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load this book.')} />
          <Link to="/ebooks" className="text-sm text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
            {t('← Back to the library')}
          </Link>
        </div>
      );
    }
    return <BookPageBones />;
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
                src={imageSrc(book.cover_url)}
                alt=""
                className="w-40 md:w-48 aspect-[2/3] object-cover rounded-md shadow-sm"
              />
            ) : (
              <div className="w-40 md:w-48 aspect-[2/3] bg-zinc-100 dark:bg-zinc-800 rounded-md flex items-center justify-center text-zinc-600 dark:text-zinc-400 text-xs">
                {t('No cover')}
              </div>
            )}
            {admin && (
              <>
                <CoverUrlEditor
                  value={book.cover_url || ''}
                  onSave={(next) => patchBook({ cover_url: next })}
                />
                <CoverUploader bookId={book.id} onUploaded={loadBook} />
              </>
            )}
          </div>

          {/* Right column: title, author, badges, metadata */}
          <div className="flex-1 min-w-0 space-y-3">
            <div>
              {admin ? (
                <TitleEditor
                  value={book.title}
                  onSave={(next) => patchBook({ title: next })}
                />
              ) : (
                <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-100 min-w-0">
                  {book.title}
                </h1>
              )}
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
              <span className="text-xs uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                {Object.hasOwn(STATUS_WORDS, book.status) ? STATUS_WORDS[book.status] : book.status}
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

            <BookMetadataBlock book={book} onPatch={patchBook} readOnly={!admin} />
          </div>
        </div>

        {/* Controls strip — toggles + author monitor + rescan */}
        {admin && (
        <div className="border-t border-zinc-200 dark:border-zinc-800 px-6 py-4 space-y-2">
          <ToggleRow
            label={t('Monitor this book')}
            help={t('Bindarr keeps trying to acquire desired formats until they\'re downloaded.')}
            checked={book.monitored}
            onChange={() => patchBook({ monitored: !book.monitored })}
          />
          <div className="grid grid-cols-2 gap-x-6">
            <ToggleRow
              label={t('Want the eBook')}
              checked={book.want_ebook}
              onChange={() => patchBook({ want_ebook: !book.want_ebook })}
            />
            <ToggleRow
              label={t('Want the audiobook')}
              checked={book.want_audiobook}
              onChange={() => patchBook({ want_audiobook: !book.want_audiobook })}
            />
            <ToggleRow
              label={t('Want the comic')}
              checked={book.want_comic}
              onChange={() => patchBook({ want_comic: !book.want_comic })}
            />
            <ToggleRow
              label={t('Want the manga')}
              checked={book.want_manga}
              onChange={() => patchBook({ want_manga: !book.want_manga })}
            />
            <ToggleRow
              label={t('Want the magazine')}
              checked={book.want_magazine}
              onChange={() => patchBook({ want_magazine: !book.want_magazine })}
            />
          </div>
          <FolderPicker value={book.library_folder_id} onChange={(v) => patchBook({ library_folder_id: v })} />
          <ToggleRow
            label={t('Monitor {author}', { author: book.author })}
            help={t('Auto-discover and add new books from this author.')}
            checked={book.author_monitored}
            onChange={toggleAuthorMonitored}
            trailing={
              <button
                onClick={refreshAuthor}
                disabled={refreshing}
                className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
              >
                {refreshing ? t('Refreshing…') : t('Refresh')}
              </button>
            }
          />

          <SeriesEditor book={book} onChange={setBook} />

          <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800 flex items-center justify-between gap-3 flex-wrap">
            <button
              onClick={rescanMetadata}
              disabled={rescanning}
              className="text-xs text-zinc-500 hover:text-teal-700 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-teal-300"
              title={t('Re-fetch cover/description/publish-date from the original metadata provider')}
            >
              {rescanning ? t('Rescanning…') : t('Rescan metadata')}
            </button>
            <DeleteBookButton
              book={book}
              files={(editions || []).map((e) => e.file_path).filter(Boolean)}
              navigate={navigate}
            />
          </div>
        </div>
        )}
      </div>

      <OwnedEditions
        editions={editions}
        bookId={book.id}
        onChange={async () => { await Promise.all([loadBook(), loadEditions()]); }}
        onReplace={jumpToReplace}
        readOnly={!admin}
      />

      {/* Releases */}
      {admin && (
      <section ref={releasesRef} className="space-y-3 scroll-mt-4">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            {t('{format} releases (Prowlarr)', { format: FORMAT_LABELS[viewFormat] || t('eBook') })}
          </h2>
          {availableFormats.length > 1 && (
            <div className="flex gap-1">
              {availableFormats.map((f) => (
                <button
                  key={f}
                  onClick={() => setViewFormat(f)}
                  className={`text-xs px-2 py-1 rounded-md transition ${
                    f === viewFormat
                      ? 'bg-teal-600 text-white dark:bg-teal-600'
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
          <ErrorCard
            compact
            error={releasesError}
            onRetry={() => setReleasesAttempt((n) => n + 1)}
            title={t('Couldn’t search the indexers.')}
            setupTo="/settings/indexers"
          />
        )}
        {releases && releases.length === 0 && (
          <Empty
            compact
            title={t('No releases found.')}
            action={{ label: t('Search again'), onClick: () => setReleasesAttempt((n) => n + 1) }}
          >
            {t('The indexers had nothing for this {format} right now.', { format: (FORMAT_LABELS[viewFormat] || t('eBook')).toLowerCase() })}
          </Empty>
        )}
        {releases && releases.length > 0 && (
          <ReleasesTable
            bookId={book.id}
            pathPrefix={FORMAT_PATHS[viewFormat]}
            releases={releases}
          />
        )}
      </section>
      )}

      <RecentActivity bookId={book.id} title={t('Activity for this book')} />
    </div>
  );
}

// Placeholders in the book page's shape: cover, title, a few lines, then
// the controls strip.
function BookPageBones() {
  return (
    <div role="status" aria-live="polite" className="space-y-6 max-w-5xl">
      <span className="sr-only">{t('Loading this book…')}</span>
      <div className="rounded-lg border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
        <div className="flex flex-col md:flex-row gap-6 p-6">
          <Bone className="w-40 md:w-48 aspect-[2/3] rounded-md shrink-0" />
          <div className="flex-1 space-y-3">
            <Bone className="h-8 w-2/3" />
            <Bone className="h-4 w-1/3" />
            <Bone className="h-5 w-48" />
            <Bone className="h-4 w-full" />
            <Bone className="h-4 w-5/6" />
            <Bone className="h-4 w-4/6" />
          </div>
        </div>
        <div className="border-t border-zinc-200 dark:border-zinc-800 px-6 py-4 space-y-3">
          <Bone className="h-5 w-56" />
          <Bone className="h-5 w-72 max-w-full" />
        </div>
      </div>
    </div>
  );
}

function CopyPath({ value }) {
  // Click to copy, with a toast. Falls back to a select-all text node
  // when navigator.clipboard is unavailable (older browsers, non-https
  // contexts) so the path can be copied with Ctrl+C.
  if (!value) {
    return <span className="text-zinc-500 dark:text-zinc-400 text-xs">—</span>;
  }

  async function copy(e) {
    e.stopPropagation();
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value);
        toast(t('Path copied.'));
      } else {
        // Fallback: select the text node so it can be copied by hand.
        const sel = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(e.currentTarget);
        sel.removeAllRanges();
        sel.addRange(range);
        toast.info(t('Path selected. Press Ctrl+C to copy it.'));
      }
    } catch {
      toast.info(t('Couldn’t copy here. Select the path and copy it yourself.'));
    }
  }

  return (
    <button
      type="button"
      onClick={copy}
      title={t('Copy: {path}', { path: value })}
      className="block w-full text-left font-mono text-xs truncate transition text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300"
    >
      {value}
    </button>
  );
}

function DeleteBookButton({ book, files, navigate }) {
  // Two ways out, each asking first: the book alone (its files stay, so
  // the download client can keep seeding) or the book and its files.
  // After success we go to the author's page, since the book is gone.
  const [busy, setBusy] = useState(false);

  async function remove(deleteFiles) {
    const ok = await confirmAction(deleteFiles
      ? {
          title: t('Delete this book and its files?'),
          body: files.length
            ? t('The book is taken out of Bindarr and these files are deleted (to the recycle bin if one is set up).')
            : t('The book is taken out of Bindarr. It has no files on disk.'),
          detail: files.join('\n'),
          action: t('Delete book and files'),
        }
      : {
          title: t('Delete this book?'),
          body: t('The book and its history are taken out of Bindarr. Its files stay on disk.'),
          action: t('Delete book'),
        });
    if (!ok) return;
    setBusy(true);
    try {
      await del(`/books/${book.id}?delete_files=${deleteFiles}`);
      toast(t('Deleted {title}.', { title: book.title }));
      navigate(book.author_id ? `/authors/${book.author_id}` : '/authors');
    } catch (e) {
      toastError(e);
      setBusy(false);
    }
  }

  return (
    <div className="flex items-center gap-3 flex-wrap">
      <button
        onClick={() => remove(false)}
        disabled={busy}
        className="text-xs text-zinc-500 hover:text-red-600 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-red-400"
      >
        {busy ? t('Deleting…') : t('Delete book')}
      </button>
      {files.length > 0 && (
        <button
          onClick={() => remove(true)}
          disabled={busy}
          className="text-xs text-zinc-500 hover:text-red-600 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-red-400"
        >
          {t('Delete book and files')}
        </button>
      )}
    </div>
  );
}

function CoverUploader({ bookId, onUploaded }) {
  // File picker → POST /api/books/{id}/cover. Server stores under
  // data_dir/covers/<id>.<ext>, sets book.cover_url to the served
  // path, and the caller's loadBook() refresh picks the new URL up.
  const [busy, setBusy] = useState(false);
  const ref = useRef(null);

  async function pick(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    try {
      const form = new FormData();
      form.append('file', file);
      await postForm(`/books/${bookId}/cover`, form);
      toast(t('Cover uploaded.'));
      await onUploaded?.();
    } catch (err) {
      toastError(err);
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
            ? 'text-zinc-500 dark:text-zinc-400'
            : 'text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300'
        }`}
      >
        {busy ? t('Uploading…') : t('Upload cover…')}
      </label>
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

  useEffect(() => { setDraft(value); }, [value]);

  // onSave toasts its own error and answers false; the editor then stays
  // open with what was typed.
  async function save() {
    const next = draft.trim();
    if (!next || next === value) {
      setEditing(false);
      setDraft(value);
      return;
    }
    setBusy(true);
    try {
      if ((await onSave(next)) !== false) {
        setEditing(false);
        toast(t('Renamed.'));
      }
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
            }
          }}
          aria-label={t('Title')}
          className="w-full text-2xl font-semibold px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
        />
        <div className="flex items-center gap-2">
          <button
            onClick={save}
            disabled={busy}
            className="text-xs px-2 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
          >
            {busy ? t('Saving…') : t('Save')}
          </button>
          <button
            onClick={() => { setEditing(false); setDraft(value); }}
            disabled={busy}
            className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            {t('Cancel')}
          </button>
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
        title={t('Rename book')}
        className="text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 opacity-0 group-hover/title:opacity-100 focus:opacity-100 transition shrink-0"
      >
        {t('Rename')}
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
      if ((await onSave(next)) !== false) {
        setEditing(false);
        toast(next ? t('Cover saved.') : t('Cover cleared. The next rescan fills it in again.'));
      }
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
        {value ? t('Change cover URL') : t('Set cover URL')}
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
        aria-label={t('Cover URL')}
        className="w-full px-2 py-1 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-xs focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
      />
      <div className="flex gap-1.5">
        <button
          onClick={() => commit(draft)}
          disabled={busy || draft === value}
          className="text-xs px-2 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {busy ? t('Saving…') : t('Save')}
        </button>
        {value && (
          <button
            onClick={() => commit('')}
            disabled={busy}
            title={t('Clear override — rescan loop will refill from the provider')}
            className="text-xs px-2 py-0.5 rounded-sm text-zinc-500 hover:text-red-600 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-red-400"
          >
            {t('Clear')}
          </button>
        )}
        <button
          onClick={() => { setEditing(false); setDraft(value); }}
          disabled={busy}
          className="text-xs px-2 py-0.5 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {t('Cancel')}
        </button>
      </div>
    </div>
  );
}

function OwnedEditions({ editions, bookId, onChange, onReplace, readOnly = false }) {
  // Show only acquired (file_path-not-null) rows. The endpoint also
  // returns pre-import slots, but the operator's question here is
  // "what do I actually have"; in-flight slots belong to the Activity
  // surface. Render the section header even on a book with nothing
  // acquired so the manual-add affordance is always reachable —
  // guard the render until editions has actually loaded so we don't
  // misreport ownedFormats and let the operator pick a format the
  // backend will 409 on.
  if (editions === null || editions === undefined) return null;
  // has_file: a User gets no path from the server, only the file's name.
  const acquired = editions.filter((e) => e.file_path || e.has_file);
  // Format keys this book already owns — gates the manual-add format
  // dropdown so the operator can't pick a format that already has a
  // file_path linked (server would 409 anyway).
  const ownedFormats = new Set(acquired.map((e) => e.format));
  // Users have nothing to add here, so an empty section stays hidden.
  if (readOnly && acquired.length === 0) return null;
  return (
    <section className="space-y-3">
      <div className="flex items-baseline justify-between gap-3 flex-wrap">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          {t('Owned editions')}
        </h2>
      </div>
      {acquired.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-zinc-200 dark:border-zinc-800">
          <table className="min-w-full text-sm">
            <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
              <tr>
                <th className="px-3 py-2 text-left">{t('Format')}</th>
                <th className="px-3 py-2 text-left">{t('Quality')}</th>
                <th className="px-3 py-2 text-right">{t('Size')}</th>
                <th className="px-3 py-2 text-left">{t('Source')}</th>
                <th className="px-3 py-2 text-right">{t('Downloaded')}</th>
                <th className="px-3 py-2 text-left">{t('File')}</th>
                {!readOnly && <th className="px-3 py-2"></th>}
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
                  readOnly={readOnly}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!readOnly && (
        <ManualEditionForm
          bookId={bookId}
          ownedFormats={ownedFormats}
          onAdded={onChange}
        />
      )}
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
      toast(t('File linked.'));
      await onAdded?.();
    } catch (e) {
      // Usually about the path just typed, so it stays next to the field.
      setError(errorText(e));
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
        {t('+ Link a file manually')}
      </button>
    );
  }

  // Free formats stay first in the dropdown; already-owned formats are
  // disabled so the user gets clear feedback rather than a 409.
  return (
    <div className="rounded-md border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900 space-y-2">
      <div className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('Register an existing file or audiobook folder as an edition. Bindarr won’t move or copy the file — it just records the path.')}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select
          value={format}
          onChange={(e) => setFormat(e.target.value)}
          aria-label={t('Format')}
          className="text-xs px-2 py-1 rounded-sm border border-zinc-300 bg-white text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
        >
          {ALL_FORMATS.map((f) => (
            <option key={f} value={f} disabled={ownedFormats.has(f)}>
              {ownedFormats.has(f) ? t('{format} (already linked)', { format: FORMAT_LABELS[f] }) : FORMAT_LABELS[f]}
            </option>
          ))}
        </select>
        <input
          value={path}
          onChange={(e) => setPath(e.target.value)}
          placeholder="/absolute/path/to/file-or-folder"
          aria-label={t('Path to the file or folder')}
          className="flex-1 min-w-[min(260px,100%)] px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <input
          value={quality}
          onChange={(e) => setQuality(e.target.value)}
          placeholder={t('Quality (optional)')}
          aria-label={t('Quality')}
          className="w-32 px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <button
          onClick={submit}
          disabled={busy || !path.trim()}
          className="text-xs px-3 py-1 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {busy ? t('Linking…') : t('Link')}
        </button>
        <button
          onClick={() => { setOpen(false); setError(null); }}
          disabled={busy}
          className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {t('Cancel')}
        </button>
      </div>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
    </div>
  );
}

function EditionRow({ edition, bookId, onChange, onReplace, readOnly = false }) {
  const [busy, setBusy] = useState(false);
  // Only the path editor's own error: it is about the path just typed.
  const [pathError, setPathError] = useState(null);
  const [editingPath, setEditingPath] = useState(false);
  const [pathDraft, setPathDraft] = useState(edition.file_path || '');
  const label = FORMAT_LABELS[edition.format] || edition.format;

  // Remove forgets the edition and leaves the file; Delete file also
  // deletes it from disk. Both ask first.
  async function remove(deleteFile) {
    const ok = await confirmAction(deleteFile
      ? {
          title: t('Delete this {format} file?', { format: label.toLowerCase() }),
          body: t('The file is deleted (to the recycle bin if one is set up) and Bindarr stops tracking it. If the format is still wanted, Bindarr looks for it again.'),
          detail: edition.file_path || '',
          action: t('Delete file'),
        }
      : {
          title: t('Remove this {format} edition?', { format: label.toLowerCase() }),
          body: t('Bindarr stops tracking it. The file stays on disk. If the format is still wanted, Bindarr looks for it again.'),
          detail: edition.file_path || '',
          action: t('Remove edition'),
        });
    if (!ok) return;
    setBusy(true);
    try {
      await del(`/books/${bookId}/editions/${edition.id}?delete_file=${deleteFile}`);
      toast(deleteFile ? t('File deleted.') : t('Edition removed.'));
      await onChange?.();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function savePath() {
    setBusy(true);
    setPathError(null);
    try {
      await patchJSON(`/books/${bookId}/editions/${edition.id}`, {
        file_path: pathDraft,
      });
      setEditingPath(false);
      toast(t('Path saved.'));
      await onChange?.();
    } catch (e) {
      setPathError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function renameToTemplate() {
    // Two-step UX: GET preview shows the target path, then a confirm
    // commits via POST. Skips the prompt entirely when the file is
    // already at its canonical position (no move needed).
    setBusy(true);
    try {
      const preview = await getJSON(
        `/books/${bookId}/editions/${edition.id}/rename-preview`,
      );
      if (!preview?.would_rename) {
        toast.info(t('This file is already where your folder settings put it.'));
        return;
      }
      const ok = await confirmAction({
        title: t('Move this file?'),
        body: preview.target_exists
          ? t('A different file is already at the new place, so Bindarr will refuse to move it.')
          : t('The file moves to the place your folder settings give it.'),
        detail: t('From: {from}\nTo:   {to}', { from: preview.from, to: preview.to }),
        action: t('Move file'),
        danger: false,
      });
      if (!ok) return;
      const result = await postJSON(
        `/books/${bookId}/editions/${edition.id}/rename`,
        {},
      );
      if (result?.renamed === false) {
        toast.info(t('This file is already where your folder settings put it.'));
      } else {
        toast(t('File moved.'));
      }
      await onChange?.();
    } catch (e) {
      toastError(e);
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
            className="ml-2 text-xs uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-red-100 text-red-800 dark:bg-red-900/50 dark:text-red-200"
            title={t('Edition row points at a path that’s no longer on disk — file moved, renamed, or deleted outside Bindarr')}
          >
            {t('Missing')}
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
        {edition.source || t('manual')}
        {edition.download_client && (
          <span className="ml-1 text-zinc-500 dark:text-zinc-400">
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
                  setPathError(null);
                }
              }}
              placeholder="/absolute/path/to/file"
              aria-label={t('Path on disk')}
              className="flex-1 min-w-0 px-2 py-0.5 rounded-sm font-mono text-xs bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
            />
            <button
              onClick={savePath}
              disabled={busy || pathDraft === edition.file_path}
              className="text-xs px-1.5 py-0.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
            >
              {busy ? '…' : t('Save')}
            </button>
            <button
              onClick={() => {
                setEditingPath(false);
                setPathDraft(edition.file_path || '');
                setPathError(null);
              }}
              disabled={busy}
              className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Cancel')}
            </button>
            {pathError && (
              <span className="text-xs text-red-600 dark:text-red-400 truncate" title={pathError}>{pathError}</span>
            )}
          </div>
        ) : (
          <div className="flex items-center gap-2 group/path">
            <div className="flex-1 min-w-0">
              {readOnly ? (
                <span className="block truncate font-mono text-xs text-zinc-700 dark:text-zinc-300" title={edition.file_name || undefined}>
                  {edition.file_name || '—'}
                </span>
              ) : (
                <CopyPath value={edition.file_path} />
              )}
            </div>
            {!readOnly && (
            <button
              onClick={() => setEditingPath(true)}
              title={t('Edit the on-disk path for this edition')}
              className="text-xs text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300 opacity-0 group-hover/path:opacity-100 focus:opacity-100 transition"
            >
              {t('Edit')}
            </button>
            )}
          </div>
        )}
      </td>
      {!readOnly && (
      <td className="px-3 py-2 text-right whitespace-nowrap">
        <div className="flex items-center gap-2 justify-end">
          {onReplace && (
            <button
              onClick={onReplace}
              title={t('Find a better release for this format — picking one re-uses the existing edition row in place')}
              className="text-xs text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
            >
              {t('Replace')}
            </button>
          )}
          <button
            onClick={renameToTemplate}
            disabled={busy || edition.file_present === false}
            title={edition.file_present === false ? t('Can’t move it: the file is missing on disk') : t('Move this file to the place your folder settings give it')}
            className="text-xs text-zinc-500 hover:text-teal-700 disabled:opacity-40 dark:text-zinc-400 dark:hover:text-teal-300"
          >
            {busy ? '…' : t('Rename')}
          </button>
          <button
            onClick={() => remove(false)}
            disabled={busy}
            className="text-xs text-zinc-500 hover:text-red-600 disabled:opacity-40 dark:text-zinc-400 dark:hover:text-red-400"
          >
            {t('Remove')}
          </button>
          {edition.file_present !== false && (
            <button
              onClick={() => remove(true)}
              disabled={busy}
              className="text-xs text-zinc-500 hover:text-red-600 disabled:opacity-40 dark:text-zinc-400 dark:hover:text-red-400"
            >
              {t('Delete file')}
            </button>
            )}
        </div>
      </td>
      )}
    </tr>
  );
}

// ---------------------------------------------------------------------------
// Pieces below mirror what the drawer renders, slightly retuned for the
// wider full-page layout.

function BookMetadataBlock({ book, onPatch, readOnly = false }) {
  const rows = [];
  if (book.published_date) {
    rows.push([t('Published'), formatPublishedDate(book.published_date)]);
  }
  if (book.publisher) rows.push([t('Publisher'), book.publisher]);
  if (book.language) {
    const friendly = LANGUAGE_NAMES[book.language];
    rows.push([
      t('Language'),
      friendly ? (
        <>
          {friendly}
          <span className="ml-1.5 font-mono text-xs text-zinc-500 dark:text-zinc-400">
            {book.language}
          </span>
        </>
      ) : (
        <span className="font-mono">{book.language}</span>
      ),
    ]);
  }
  if (book.page_count) rows.push([t('Pages'), book.page_count.toLocaleString()]);
  if (book.isbn13) rows.push([t('ISBN'), <span className="font-mono text-xs">{book.isbn13}</span>]);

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
      {readOnly ? (
        book.description && (
          <p className="text-sm text-zinc-700 dark:text-zinc-300 whitespace-pre-line">
            {book.description}
          </p>
        )
      ) : (
        <>
          <DescriptionEditor
            value={book.description || ''}
            onSave={(next) => onPatch({ description: next })}
          />
          <FieldLocksEditor
            locks={book.field_locks || []}
            onSave={(next) => onPatch({ field_locks: next })}
          />
          <AudnexusLinker book={book} />
        </>
      )}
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
      // Usually about the ASIN just typed, so it stays next to the field.
      setError(errorText(e));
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
        {linked ? t('Re-link Audnexus ASIN') : t('Link to Audnexus by ASIN')}
      </button>
    );
  }

  return (
    <div className="space-y-1">
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('Audnexus indexes Audible’s catalog and ships rich audiobook metadata (chapters, narrators, runtime). Paste an Audible ASIN — it starts with B and shows up in the Audible URL.')}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <input
          autoFocus
          value={asin}
          onChange={(e) => setAsin(e.target.value)}
          placeholder="B0XXXXXXXX"
          aria-label={t('Audible ASIN')}
          className="px-2 py-1 rounded-sm border border-zinc-300 bg-white text-sm font-mono text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
        />
        <button
          onClick={submit}
          disabled={busy || !asin.trim()}
          className="text-xs px-3 py-1 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40"
        >
          {busy ? t('Linking…') : t('Link and rescan')}
        </button>
        <button
          onClick={() => { setOpen(false); setError(null); setAsin(''); }}
          disabled={busy}
          className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {t('Cancel')}
        </button>
      </div>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
    </div>
  );
}

const LOCKABLE_FIELDS = [
  ['cover_url', N('Cover URL')],
  ['description', N('Description')],
  ['title', N('Title')],
  ['isbn13', N('ISBN')],
  ['language', N('Language')],
  ['page_count', N('Pages')],
  ['publisher', N('Publisher')],
  ['published_date', N('Published date')],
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
        {open ? '▾' : '▸'} {t('Field locks')}
        {locks.length > 0 && (
          <span className="ml-2 text-teal-700 dark:text-teal-400">
            <Lock size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> {tp(locks.length, '{n} locked', '{n} locked')}
          </span>
        )}
      </button>
      {open && (
        <div className="mt-2 space-y-1">
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            {t('Locked fields aren’t overwritten by the daily rescan loop. Useful after manually correcting a title or pasting a better description — the operator’s edit wins until unlocked.')}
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
                {lockSet.has(field) ? <Lock size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> : <LockOpen size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" />} {t(label)}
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
      if ((await onSave(next)) !== false) {
        setEditing(false);
        toast(next ? t('Description saved.') : t('Description cleared. The next rescan fills it in again.'));
      }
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
          {t('+ Add description')}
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
          {t('Edit description')}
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
        placeholder={t('Provider blurb missing? Paste your own here…')}
        aria-label={t('Description')}
        className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400"
      />
      <div className="flex gap-2 items-center flex-wrap">
        <button
          onClick={() => commit(draft)}
          disabled={busy || draft === value}
          className="text-xs px-3 py-1 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {busy ? t('Saving…') : t('Save')}
        </button>
        {value && (
          <button
            onClick={() => commit('')}
            disabled={busy}
            title={t('Clear override — rescan loop will refill from the provider')}
            className="text-xs px-3 py-1 text-zinc-500 hover:text-red-600 disabled:opacity-50 dark:text-zinc-400 dark:hover:text-red-400"
          >
            {t('Clear')}
          </button>
        )}
        <button
          onClick={() => { setEditing(false); setDraft(value); }}
          disabled={busy}
          className="text-xs px-3 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {t('Cancel')}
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
    <span className={`text-xs uppercase tracking-wide px-1.5 py-0.5 rounded-sm ${cls}`}>
      {label} {have ? <Check size={12} className="inline-block shrink-0 align-[-2px]" role="img" aria-label={t('acquired')} /> : '·'}
    </span>
  );
}

function SeriesEditor({ book, onChange }) {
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
      toast(patch.clear_series ? t('Taken out of its series.') : t('Series saved.'));
      onChange?.(next);
      setEditing(false);
    } catch (e) {
      toastError(e);
    } finally {
      setSaving(false);
    }
  }

  async function clearSeries() {
    setSaving(true);
    try {
      const next = await patchJSON(`/books/${book.id}`, { clear_series: true });
      toast(t('Taken out of its series.'));
      onChange?.(next);
    } catch (e) {
      toastError(e);
    } finally {
      setSaving(false);
    }
  }

  if (!editing && book.series_id) {
    return (
      <div className="flex items-center gap-2 pt-2 border-t border-zinc-200 dark:border-zinc-800">
        <span className="text-sm text-zinc-700 dark:text-zinc-300">
          {t('Series:')}{' '}
          <Link to={`/series/${book.series_id}`} className="text-teal-700 underline underline-offset-2 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300">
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
          {t('Edit')}
        </button>
        <button
          onClick={clearSeries}
          disabled={saving}
          className="text-xs text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400"
        >
          {t('Remove')}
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
          {t('+ Add to series')}
        </button>
      </div>
    );
  }

  return (
    <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800 space-y-2">
      <div className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('Series for {author}. A new series is created if the name doesn’t exist.', { author: book.author })}
      </div>
      <div className="flex gap-2">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder={t('Series name')}
          aria-label={t('Series name')}
          className="flex-1 px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <input
          type="number"
          step="0.5"
          value={position}
          onChange={(e) => setPosition(e.target.value)}
          placeholder="#"
          aria-label={t('Number in the series')}
          className="w-20 px-2 py-1.5 rounded-md bg-white border border-zinc-300 text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
        />
        <button
          onClick={save}
          disabled={saving}
          className="px-3 py-1.5 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {saving ? t('Saving…') : t('Save')}
        </button>
        <button
          onClick={() => setEditing(false)}
          className="px-3 py-1.5 rounded-md text-sm text-zinc-600 border border-zinc-300 hover:bg-zinc-50 dark:text-zinc-300 dark:border-zinc-700 dark:hover:bg-zinc-800"
        >
          {t('Cancel')}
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
      toast(t('Sent to the download client.'));
    } catch (e) {
      // The reason is a toast; the row offers Try again and the link itself.
      toastError(e);
      setGrabState((s) => ({ ...s, [release.guid]: { status: 'failed' } }));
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
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {name === '(unknown)' ? t('(unknown)') : name}
                <span className="ml-1 tabular-nums">{indexerCounts[name]}</span>
              </button>
            );
          })}
          {indexerFilter && (
            <button
              onClick={() => setIndexerFilter(null)}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Clear')}
            </button>
          )}
        </div>
      )}
      <div className="overflow-x-auto rounded-md border border-zinc-200 dark:border-zinc-800">
      <table className="min-w-full text-sm">
        <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
          <tr>
            <th className="px-3 py-2 text-left">{t('Release')}</th>
            <th className="px-3 py-2 text-right">{t('Size')}</th>
            <th className="px-3 py-2 text-right">{t('Seeders')}</th>
            <th className="px-3 py-2 text-right">{t('Age')}</th>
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
  if (!href) return <span className="text-xs text-zinc-500 dark:text-zinc-400">—</span>;

  if (state?.status === 'sent') {
    return <span className="inline-flex items-center gap-1 text-xs text-teal-700 dark:text-teal-400"><Check size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> {t('Sent')}</span>;
  }

  if (state?.status === 'failed') {
    return (
      <div className="flex items-center gap-2 justify-end">
        <button
          onClick={onGrab}
          className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
        >
          {t('Try again')}
        </button>
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="text-xs underline text-zinc-500 dark:text-zinc-400"
          title={t('Open the magnet or download link yourself')}
        >
          {t('Open link')}
        </a>
      </div>
    );
  }

  return (
    <button
      onClick={onGrab}
      disabled={state?.status === 'grabbing'}
      className="text-xs px-2 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-50 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
    >
      {state?.status === 'grabbing' ? t('Sending…') : t('Grab')}
    </button>
  );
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
  if (d < 1) return t('today');
  if (d < 30) return t('{n}d', { n: d });
  if (d < 365) return t('{n}mo', { n: Math.floor(d / 30) });
  return t('{n}y', { n: Math.floor(d / 365) });
}
