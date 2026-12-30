import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { del, getJSON, patchJSON, postForm, postJSON } from '../api.js';
import { usePageTitle } from '../usePageTitle.js';
import { confirmAction, toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { N, labels, t, tp } from '../i18n.js';

// What each list type needs. `source` is the main field; `shelves` (when
// set) are the choices for the shelf field, which the trending lists call
// the period (`shelfName`), with words for each choice (`shelfLabels`).
export const KIND_INFO = {
  goodreads: labels({
    label: N('Goodreads shelf'),
    source: N('Profile link or user number'),
    placeholder: 'https://www.goodreads.com/user/show/12345-name',
    help: N('Your Goodreads profile must be public. The number in your profile link is all Bindarr needs.'),
    shelfHelp: N('Shelf name, e.g. to-read, or one of your own shelves.'),
    defaultShelf: 'to-read',
  }),
  openlibrary: labels({
    label: N('Open Library shelf'),
    source: N('Open Library username'),
    placeholder: N('your_username'),
    help: N('Your reading log must be public (Open Library: Settings > Privacy).'),
    shelves: ['want-to-read', 'currently-reading', 'already-read'],
    defaultShelf: 'want-to-read',
  }),
  hardcover: labels({
    label: 'Hardcover',
    source: null,
    help: N('Uses the Hardcover API key from Settings > Metadata; follows your own shelves.'),
    shelves: ['want-to-read', 'currently-reading', 'read', 'did-not-finish'],
    defaultShelf: 'want-to-read',
  }),
  hardcover_trending: labels({
    label: N('Hardcover trending'),
    source: null,
    help: N('The 20 books the most Hardcover readers finished in the period you pick. Uses the Hardcover API key from Settings > Metadata. Each check adds the books that are new on the list; none are removed.'),
    shelfName: N('Period'),
    shelves: ['week', 'month', 'three_month', 'one_year', 'all'],
    shelfLabels: labels({
      week: N('Past week'),
      month: N('Past month'),
      three_month: N('Past 3 months'),
      one_year: N('Past year'),
      all: N('All time'),
    }),
    defaultShelf: 'week',
  }),
  openlibrary_trending: labels({
    label: N('Open Library trending'),
    source: null,
    help: N('The 20 most-wanted books on Open Library in the period you pick. No key needed. Each check adds the books that are new on the list; none are removed.'),
    shelfName: N('Period'),
    shelves: ['daily', 'weekly', 'monthly', 'yearly'],
    shelfLabels: labels({ daily: N('Today'), weekly: N('Past week'), monthly: N('Past month'), yearly: N('Past year') }),
    defaultShelf: 'weekly',
  }),
  hardcover_list: labels({
    label: N('Hardcover list'),
    source: N('List link'),
    placeholder: 'https://hardcover.app/@you/lists/my-list',
    help: N('One of your Hardcover lists, or anyone\'s public list. Uses the Hardcover API key from Settings > Metadata.'),
  }),
  openlibrary_list: labels({
    label: N('Open Library list'),
    source: N('List link'),
    placeholder: 'https://openlibrary.org/people/you/lists/OL123L',
    help: N('Any public Open Library list. Its works and editions are followed; authors and subjects in the list are skipped. No key needed.'),
  }),
  rss: labels({
    label: N('RSS or Atom feed'),
    source: N('Feed address'),
    placeholder: 'https://example.com/books.rss',
    help: N('Any feed of books: a blog\'s picks, a library\'s new arrivals, a shop\'s list. Each item\'s title is the book; the author comes from the item, or from "Title by Author".'),
  }),
  json: labels({
    label: N('Custom list (JSON)'),
    source: N('Address'),
    placeholder: 'https://example.com/books.json',
    help: N('An address that answers with a JSON list of books: [{"title": "...", "author": "...", "isbn": "..."}]. Only title is required.'),
  }),
  bindarr: labels({
    label: N('Another Bindarr'),
    source: N('Bindarr address'),
    placeholder: 'http://other-bindarr:8000',
    help: N('Follows the books on another Bindarr. Its API key is under Settings > Security there; leave it empty if that Bindarr has none.'),
    shelfName: N('Follow'),
    shelves: ['wanted', 'ebooks', 'audiobooks'],
    shelfLabels: labels({ wanted: N('Its wanted list'), ebooks: N('Its ebooks'), audiobooks: N('Its audiobooks') }),
    defaultShelf: 'wanted',
    apiKey: true,
  }),
  csv: labels({
    label: N('Goodreads or StoryGraph export (CSV)'),
    source: null,
    help: N('Goodreads: My Books > Import and export > Export library. StoryGraph: Manage account > Export StoryGraph library. Read once; upload again to add more.'),
    shelfHelp: N('Only rows on this shelf (Goodreads "Exclusive Shelf", StoryGraph "Read Status"). Blank for every row.'),
    defaultShelf: 'to-read',
  }),
};

// Sources that closed for good. Their lists stay (paused, with a note from
// the server) until deleted, but can't be added, checked or resumed.
export const RETIRED_KINDS = labels({
  nyt: N('New York Times best sellers'),
});

// The words for a list's shelf or period, e.g. "Past week" for "week".
export function shelfLabel(kind, shelf) {
  return KIND_INFO[kind]?.shelfLabels?.[shelf] || shelf;
}

export const STATUS_INFO = {
  added: labels({ label: N('Added'), cls: 'text-teal-800 bg-teal-100 dark:text-teal-300 dark:bg-teal-900/50' }),
  in_library: labels({ label: N('Already in library'), cls: 'text-zinc-700 bg-zinc-100 dark:text-zinc-200 dark:bg-zinc-800' }),
  pending: labels({ label: N('Waiting'), cls: 'text-sky-800 bg-sky-100 dark:text-sky-300 dark:bg-sky-900/40' }),
  not_found: labels({ label: N('Not found'), cls: 'text-amber-800 bg-amber-100 dark:text-amber-300 dark:bg-amber-900/40' }),
  excluded: labels({ label: N('Deleted, skipped'), cls: 'text-zinc-600 bg-zinc-100 dark:text-zinc-400 dark:bg-zinc-800' }),
};

const STATUS_ORDER = ['added', 'in_library', 'pending', 'not_found', 'excluded'];

// "5 added", "2 not found": one whole phrase per status, by number.
const COUNT_WORDS = {
  added: (n) => tp(n, '{n} added', '{n} added'),
  in_library: (n) => tp(n, '{n} already in library', '{n} already in library'),
  pending: (n) => tp(n, '{n} waiting', '{n} waiting'),
  not_found: (n) => tp(n, '{n} not found', '{n} not found'),
  excluded: (n) => tp(n, '{n} deleted, skipped', '{n} deleted, skipped'),
};

export function describeCounts(counts) {
  const parts = STATUS_ORDER.filter((s) => counts?.[s]).map((s) => COUNT_WORDS[s](counts[s]));
  return parts.length ? parts.join(' · ') : t('No books seen yet');
}

export function formatsLabel(list) {
  if (list.want_ebook && list.want_audiobook) return t('ebook + audiobook');
  if (list.want_audiobook) return t('audiobook');
  return t('ebook');
}

function ago(iso) {
  if (!iso) return t('never');
  const d = new Date(iso.endsWith('Z') || iso.includes('+') ? iso : `${iso}Z`);
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  if (mins < 1) return t('just now');
  if (mins < 60) return tp(mins, '{n} min ago', '{n} min ago');
  const hours = Math.round(mins / 60);
  if (hours < 48) return tp(hours, '{n} h ago', '{n} h ago');
  return d.toLocaleDateString();
}

const inputCls =
  'w-full px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100';
const btnCls =
  'text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
const primaryCls =
  'text-xs px-3 py-1.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50';

export default function ReadingLists() {
  usePageTitle(t('Reading lists'));
  // null until the first answer: placeholders, not "No reading lists yet".
  const [lists, setLists] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const typeRef = useRef(null);

  // A failed first load shows the error card; a failed reload keeps the
  // lists on screen and says so in a toast.
  const load = useCallback(async () => {
    try {
      setLists(await getJSON('/import-lists'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function retryLoad() {
    setLoadError(null);
    load();
  }

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">{t('Reading lists')}</h2>
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          {t('Bindarr checks these lists on a schedule (System > Tasks) and adds their new books as wanted. Books stay when they leave a list, and a book you delete is not added back.')}
        </p>
      </div>
      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load your reading lists.')} />
      ) : lists === null ? (
        <Loading shape="rows" count={3} label={t('Loading reading lists')} />
      ) : lists.length === 0 ? (
        <Empty
          title={t('No reading lists yet.')}
          action={{ label: t('Add a list'), onClick: () => typeRef.current?.focus() }}
        >
          {t('Follow a Goodreads shelf, a Hardcover list or a feed, and Bindarr adds its new books as wanted.')}
        </Empty>
      ) : (
        <div className="space-y-3">
          {lists.map((l) => (
            <ListCard key={l.id} list={l} onChange={load} />
          ))}
        </div>
      )}
      <AddList onAdded={load} typeRef={typeRef} />
    </div>
  );
}

// What a check found, in one line for the toast.
function syncSummary(r) {
  const vars = {
    onList: r.on_list ?? '?',
    fresh: r.new ?? 0,
    added: r.added ?? 0,
    inLibrary: r.in_library ?? 0,
    notFound: r.not_found ?? 0,
    retried: r.retried,
  };
  return r.retried !== undefined
    ? t('{onList} on the list, {fresh} new: added {added}, {inLibrary} already in library, {notFound} not found (retried {retried})', vars)
    : t('{onList} on the list, {fresh} new: added {added}, {inLibrary} already in library, {notFound} not found', vars);
}

function ListCard({ list, onChange }) {
  const [busy, setBusy] = useState(false);
  const [showItems, setShowItems] = useState(false);
  const info = KIND_INFO[list.kind] || { label: RETIRED_KINDS[list.kind] || list.kind };

  // done(result) gives the toast's words; a check that couldn't read the
  // list is an error toast.
  async function run(fn, done) {
    setBusy(true);
    try {
      const r = await fn();
      if (r?.error) toast.error(t('Couldn’t read the list: {error}', { error: r.error }));
      else if (done) toast(done(r));
      await onChange();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    const ok = await confirmAction({
      title: t('Remove this reading list?'),
      body: t('Bindarr stops following it. Books it added stay in your library.'),
      detail: list.name,
      action: t('Remove list'),
    });
    if (ok) run(() => del(`/import-lists/${list.id}`), () => t('Removed {name}', { name: list.name }));
  }

  const where = [list.source, shelfLabel(list.kind, list.shelf)].filter(Boolean).join(' · ');
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-2">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{list.name}</h3>
            {!list.enabled && (
              <span className="text-[11px] px-1.5 rounded-sm bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400">
                {list.retired ? t('closed') : t('paused')}
              </span>
            )}
          </div>
          <p className="text-xs text-zinc-500 dark:text-zinc-400 break-all">
            {info.label}
            {where ? ` · ${where}` : ''} · {t('adds as {formats}', { formats: formatsLabel(list) })}
          </p>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            {t('Checked {when}', { when: ago(list.last_synced_at) })} · {describeCounts(list.counts)}
          </p>
          {list.retired ? (
            <p className="text-xs text-amber-700 dark:text-amber-400">{list.last_error}</p>
          ) : (
            list.last_error && (
              <p className="text-xs text-red-600 dark:text-red-400">{t('Last check: {error}', { error: list.last_error })}</p>
            )
          )}
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          {!list.retired && (
            <button
              className={primaryCls}
              disabled={busy}
              onClick={() => run(() => postJSON(`/import-lists/${list.id}/sync`, {}), syncSummary)}
            >
              {busy ? t('Checking…') : t('Check now')}
            </button>
          )}
          {!list.retired && list.counts?.not_found > 0 && (
            <button
              className={btnCls}
              disabled={busy}
              onClick={() => run(() => postJSON(`/import-lists/${list.id}/retry`, {}), syncSummary)}
            >
              {t('Retry not found')}
            </button>
          )}
          <button className={btnCls} onClick={() => setShowItems((v) => !v)}>
            {showItems ? t('Hide books') : t('Books')}
          </button>
          {!list.retired && (
            <button
              className={btnCls}
              disabled={busy}
              onClick={() =>
                run(
                  () => patchJSON(`/import-lists/${list.id}`, { enabled: !list.enabled }),
                  () => (list.enabled ? t('{name} paused', { name: list.name }) : t('{name} resumed', { name: list.name })),
                )
              }
            >
              {list.enabled ? t('Pause') : t('Resume')}
            </button>
          )}
          <button
            className="text-xs px-3 py-1.5 rounded-sm text-red-700 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/40"
            title={t('Books it added stay in the library.')}
            disabled={busy}
            onClick={remove}
          >
            {t('Remove')}
          </button>
        </div>
      </div>
      <FormatToggles list={list} onChange={onChange} />
      {showItems && <ListItems listId={list.id} />}
    </div>
  );
}

function FormatToggles({ list, onChange }) {
  async function toggle(key) {
    try {
      await patchJSON(`/import-lists/${list.id}`, { [key]: !list[key] });
      await onChange();
    } catch (e) {
      toastError(e);
    }
  }
  return (
    <div className="flex items-center gap-4 text-xs text-zinc-700 dark:text-zinc-300">
      <label className="flex items-center gap-1.5">
        <input type="checkbox" checked={list.want_ebook} onChange={() => toggle('want_ebook')} />
        {t('Want ebook')}
      </label>
      <label className="flex items-center gap-1.5">
        <input type="checkbox" checked={list.want_audiobook} onChange={() => toggle('want_audiobook')} />
        {t('Want audiobook')}
      </label>
    </div>
  );
}

function ListItems({ listId }) {
  const [items, setItems] = useState(null);
  const [status, setStatus] = useState('');
  const [loadError, setLoadError] = useState(null);
  const [tries, setTries] = useState(0);
  const loaded = useRef(false);

  // A failed first load shows the error card; a failed filter change
  // keeps the books on screen and says so in a toast.
  useEffect(() => {
    let alive = true;
    const q = status ? `?status=${encodeURIComponent(status)}` : '';
    getJSON(`/import-lists/${listId}/items${q}`)
      .then((r) => {
        if (!alive) return;
        loaded.current = true;
        setItems(r);
        setLoadError(null);
      })
      .catch((e) => {
        if (!alive) return;
        if (loaded.current) toastError(e);
        else setLoadError(e);
      });
    return () => { alive = false; };
  }, [listId, status, tries]);

  return (
    <div className="border-t border-zinc-100 dark:border-zinc-800 pt-2 space-y-2">
      <select
        value={status}
        onChange={(e) => setStatus(e.target.value)}
        aria-label={t('Show')}
        className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-xs text-zinc-900 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100"
      >
        <option value="">{t('All books')}</option>
        {STATUS_ORDER.map((s) => (
          <option key={s} value={s}>
            {STATUS_INFO[s].label}
          </option>
        ))}
      </select>
      {loadError ? (
        <ErrorCard
          compact
          error={loadError}
          onRetry={() => { setLoadError(null); setTries((n) => n + 1); }}
          title={t('Couldn’t load this list’s books.')}
        />
      ) : items === null ? (
        <Loading shape="rows" count={3} label={t('Loading the list’s books')} />
      ) : items.length === 0 && status ? (
        <Empty compact title={t('No books match this filter.')} action={{ label: t('Show all books'), onClick: () => setStatus('') }} />
      ) : items.length === 0 ? (
        <Empty compact title={t('No books seen on this list yet.')}>
          {t('Check now reads the list and adds its books.')}
        </Empty>
      ) : (
        <ul className="divide-y divide-zinc-100 dark:divide-zinc-800 text-sm max-h-96 overflow-y-auto">
          {items.map((i) => {
            const st = STATUS_INFO[i.status] || STATUS_INFO.pending;
            return (
              <li key={i.id} className="flex items-center gap-2 py-1">
                <span className={`shrink-0 text-[11px] px-1.5 rounded-sm ${st.cls}`}>{st.label}</span>
                <span className="min-w-0 truncate text-zinc-900 dark:text-zinc-100" title={i.note || ''}>
                  {i.book_id ? (
                    <Link to={`/books/${i.book_id}`} className="hover:underline">
                      {i.title}
                    </Link>
                  ) : (
                    i.title
                  )}
                </span>
                {i.author && (
                  <span className="shrink-0 text-xs text-zinc-500 dark:text-zinc-400">{i.author}</span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function AddList({ onAdded, typeRef }) {
  const [kind, setKind] = useState('goodreads');
  const [name, setName] = useState('');
  const [source, setSource] = useState('');
  const [shelf, setShelf] = useState(KIND_INFO.goodreads.defaultShelf);
  const [wantEbook, setWantEbook] = useState(true);
  const [wantAudiobook, setWantAudiobook] = useState(false);
  const [file, setFile] = useState(null);
  const [apiKey, setApiKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const info = KIND_INFO[kind];

  function pickKind(k) {
    setKind(k);
    setShelf(KIND_INFO[k].defaultShelf || '');
    setSource('');
    setFile(null);
    setApiKey('');
  }

  async function submit(e) {
    e.preventDefault();
    // A missing file is told next to the field; the server's refusals
    // come back as a toast.
    if (kind === 'csv' && !file) {
      setError(t('Choose the export file first.'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const listName = name.trim() || info.label;
      let created;
      if (kind === 'csv') {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('name', listName);
        fd.append('shelf', shelf);
        fd.append('want_ebook', String(wantEbook));
        fd.append('want_audiobook', String(wantAudiobook));
        created = await postForm('/import-lists/csv', fd);
      } else {
        created = await postJSON('/import-lists', {
          name: listName,
          kind,
          source,
          shelf: info.shelves || info.shelfHelp ? shelf : null,
          want_ebook: wantEbook,
          want_audiobook: wantAudiobook,
          ...(info.apiKey && apiKey.trim() ? { api_key: apiKey.trim() } : {}),
        });
      }
      setName('');
      setSource('');
      setFile(null);
      setApiKey('');
      await onAdded();
      toast(t('Added {name}. Checking it now.', { name: listName }));
      // First check right away so the operator sees it work.
      postJSON(`/import-lists/${created.id}/sync`, {})
        .then(onAdded)
        .catch(() => {});
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3"
    >
      <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{t('Add a reading list')}</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
          <span>{t('Type')}</span>
          <select ref={typeRef} value={kind} onChange={(e) => pickKind(e.target.value)} className={inputCls}>
            {Object.entries(KIND_INFO).map(([k, v]) => (
              <option key={k} value={k}>
                {v.label}
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
          <span>{t('Name')}</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={info.label}
            maxLength={128}
            className={inputCls}
          />
        </label>
        {info.source && (
          <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
            <span>{info.source}</span>
            <input
              value={source}
              onChange={(e) => setSource(e.target.value)}
              placeholder={info.placeholder}
              list={info.suggestions ? `suggest-${kind}` : undefined}
              required
              className={inputCls}
            />
            {info.suggestions && (
              <datalist id={`suggest-${kind}`}>
                {info.suggestions.map((s) => (
                  <option key={s} value={s} />
                ))}
              </datalist>
            )}
          </label>
        )}
        {info.apiKey && (
          <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
            <span>{t('API key (optional)')}</span>
            <input
              type="password"
              autoComplete="off"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              className={inputCls}
            />
          </label>
        )}
        {kind === 'csv' && (
          <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
            <span>{t('Export file')}</span>
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => { setFile(e.target.files?.[0] || null); setError(null); }}
              className="block text-sm text-zinc-700 dark:text-zinc-300"
            />
            {error && <span className="block text-red-600 dark:text-red-400">{error}</span>}
          </label>
        )}
        {(info.shelves || info.shelfHelp) && (
          <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
            <span>{info.shelfName || t('Shelf')}</span>
            {info.shelves ? (
              <select value={shelf} onChange={(e) => setShelf(e.target.value)} className={inputCls}>
                {info.shelves.map((s) => (
                  <option key={s} value={s}>
                    {shelfLabel(kind, s)}
                  </option>
                ))}
              </select>
            ) : (
              <input value={shelf} onChange={(e) => setShelf(e.target.value)} className={inputCls} />
            )}
            {info.shelfHelp && <span className="block text-zinc-500 dark:text-zinc-400">{info.shelfHelp}</span>}
          </label>
        )}
      </div>
      <p className="text-xs text-zinc-500 dark:text-zinc-400">{info.help}</p>
      <div className="flex items-center gap-4 text-sm text-zinc-700 dark:text-zinc-300">
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={wantEbook} onChange={(e) => setWantEbook(e.target.checked)} />
          {t('Want ebook')}
        </label>
        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={wantAudiobook}
            onChange={(e) => setWantAudiobook(e.target.checked)}
          />
          {t('Want audiobook')}
        </label>
        <span className="flex-1" />
        <button type="submit" className={primaryCls} disabled={busy || !(wantEbook || wantAudiobook)}>
          {busy ? t('Adding…') : t('Add list')}
        </button>
      </div>
    </form>
  );
}
