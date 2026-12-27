import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router';
import { del, getJSON, patchJSON, postForm, postJSON } from '../api.js';
import { usePageTitle } from '../usePageTitle.js';

// What each list type needs. `source` is the main field; `shelves` (when
// set) are the choices for the shelf field, which the trending lists call
// the period (`shelfName`), with words for each choice (`shelfLabels`).
export const KIND_INFO = {
  goodreads: {
    label: 'Goodreads shelf',
    source: 'Profile link or user number',
    placeholder: 'https://www.goodreads.com/user/show/12345-name',
    help: 'Your Goodreads profile must be public. The number in your profile link is all Bindarr needs.',
    shelfHelp: 'Shelf name, e.g. to-read, or one of your own shelves.',
    defaultShelf: 'to-read',
  },
  openlibrary: {
    label: 'Open Library shelf',
    source: 'Open Library username',
    placeholder: 'your_username',
    help: 'Your reading log must be public (Open Library: Settings > Privacy).',
    shelves: ['want-to-read', 'currently-reading', 'already-read'],
    defaultShelf: 'want-to-read',
  },
  hardcover: {
    label: 'Hardcover',
    source: null,
    help: 'Uses the Hardcover API key from Settings > Connections; follows your own shelves.',
    shelves: ['want-to-read', 'currently-reading', 'read', 'did-not-finish'],
    defaultShelf: 'want-to-read',
  },
  hardcover_trending: {
    label: 'Hardcover trending',
    source: null,
    help: 'The 20 books the most Hardcover readers finished in the period you pick. Uses the Hardcover API key from Settings > Connections. Each check adds the books that are new on the list; none are removed.',
    shelfName: 'Period',
    shelves: ['week', 'month', 'three_month', 'one_year', 'all'],
    shelfLabels: {
      week: 'Past week',
      month: 'Past month',
      three_month: 'Past 3 months',
      one_year: 'Past year',
      all: 'All time',
    },
    defaultShelf: 'week',
  },
  openlibrary_trending: {
    label: 'Open Library trending',
    source: null,
    help: 'The 20 most-wanted books on Open Library in the period you pick. No key needed. Each check adds the books that are new on the list; none are removed.',
    shelfName: 'Period',
    shelves: ['daily', 'weekly', 'monthly', 'yearly'],
    shelfLabels: { daily: 'Today', weekly: 'Past week', monthly: 'Past month', yearly: 'Past year' },
    defaultShelf: 'weekly',
  },
  hardcover_list: {
    label: 'Hardcover list',
    source: 'List link',
    placeholder: 'https://hardcover.app/@you/lists/my-list',
    help: 'One of your Hardcover lists, or anyone\'s public list. Uses the Hardcover API key from Settings > Connections.',
  },
  openlibrary_list: {
    label: 'Open Library list',
    source: 'List link',
    placeholder: 'https://openlibrary.org/people/you/lists/OL123L',
    help: 'Any public Open Library list. Its works and editions are followed; authors and subjects in the list are skipped. No key needed.',
  },
  rss: {
    label: 'RSS or Atom feed',
    source: 'Feed address',
    placeholder: 'https://example.com/books.rss',
    help: 'Any feed of books: a blog\'s picks, a library\'s new arrivals, a shop\'s list. Each item\'s title is the book; the author comes from the item, or from "Title by Author".',
  },
  json: {
    label: 'Custom list (JSON)',
    source: 'Address',
    placeholder: 'https://example.com/books.json',
    help: 'An address that answers with a JSON list of books: [{"title": "...", "author": "...", "isbn": "..."}]. Only title is required.',
  },
  bindarr: {
    label: 'Another Bindarr',
    source: 'Bindarr address',
    placeholder: 'http://other-bindarr:8000',
    help: 'Follows the books on another Bindarr. Its API key is under Settings > Security there; leave it empty if that Bindarr has none.',
    shelfName: 'Follow',
    shelves: ['wanted', 'ebooks', 'audiobooks'],
    shelfLabels: { wanted: 'Its wanted list', ebooks: 'Its ebooks', audiobooks: 'Its audiobooks' },
    defaultShelf: 'wanted',
    apiKey: true,
  },
  csv: {
    label: 'Goodreads or StoryGraph export (CSV)',
    source: null,
    help: 'Goodreads: My Books > Import and export > Export library. StoryGraph: Manage account > Export StoryGraph library. Read once; upload again to add more.',
    shelfHelp: 'Only rows on this shelf (Goodreads "Exclusive Shelf", StoryGraph "Read Status"). Blank for every row.',
    defaultShelf: 'to-read',
  },
};

// Sources that closed for good. Their lists stay (paused, with a note from
// the server) until deleted, but can't be added, checked or resumed.
export const RETIRED_KINDS = {
  nyt: 'New York Times best sellers',
};

// The words for a list's shelf or period, e.g. "Past week" for "week".
export function shelfLabel(kind, shelf) {
  return KIND_INFO[kind]?.shelfLabels?.[shelf] || shelf;
}

export const STATUS_INFO = {
  added: { label: 'Added', cls: 'text-teal-800 bg-teal-100 dark:text-teal-300 dark:bg-teal-900/50' },
  in_library: { label: 'Already in library', cls: 'text-zinc-700 bg-zinc-100 dark:text-zinc-200 dark:bg-zinc-800' },
  pending: { label: 'Waiting', cls: 'text-sky-800 bg-sky-100 dark:text-sky-300 dark:bg-sky-900/40' },
  not_found: { label: 'Not found', cls: 'text-amber-800 bg-amber-100 dark:text-amber-300 dark:bg-amber-900/40' },
  excluded: { label: 'Deleted, skipped', cls: 'text-zinc-500 bg-zinc-100 dark:text-zinc-400 dark:bg-zinc-800' },
};

const STATUS_ORDER = ['added', 'in_library', 'pending', 'not_found', 'excluded'];

export function describeCounts(counts) {
  const parts = STATUS_ORDER.filter((s) => counts?.[s]).map(
    (s) => `${counts[s]} ${STATUS_INFO[s].label.toLowerCase()}`,
  );
  return parts.length ? parts.join(' · ') : 'No books seen yet';
}

export function formatsLabel(list) {
  if (list.want_ebook && list.want_audiobook) return 'ebook + audiobook';
  if (list.want_audiobook) return 'audiobook';
  return 'ebook';
}

function ago(iso) {
  if (!iso) return 'never';
  const d = new Date(iso.endsWith('Z') || iso.includes('+') ? iso : `${iso}Z`);
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours} h ago`;
  return d.toLocaleDateString();
}

const inputCls =
  'w-full px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100';
const btnCls =
  'text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
const primaryCls =
  'text-xs px-3 py-1.5 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-50';

export default function ReadingLists() {
  usePageTitle('Reading lists');
  const [lists, setLists] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      setLists(await getJSON('/import-lists'));
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">Reading lists</h2>
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          Bindarr checks these lists on a schedule (Settings &gt; Schedules) and adds their new books
          as wanted. Books stay when they leave a list, and a book you delete is not added back.
        </p>
      </div>
      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
      {lists === null ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading...</p>
      ) : lists.length === 0 ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">No reading lists yet. Add one below.</p>
      ) : (
        <div className="space-y-3">
          {lists.map((l) => (
            <ListCard key={l.id} list={l} onChange={load} />
          ))}
        </div>
      )}
      <AddList onAdded={load} />
    </div>
  );
}

function ListCard({ list, onChange }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [showItems, setShowItems] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const info = KIND_INFO[list.kind] || { label: RETIRED_KINDS[list.kind] || list.kind };

  async function run(fn) {
    setBusy(true);
    setError(null);
    try {
      const r = await fn();
      if (r) setResult(r);
      await onChange();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const where = [list.source, shelfLabel(list.kind, list.shelf)].filter(Boolean).join(' · ');
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-2">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{list.name}</h3>
            {!list.enabled && (
              <span className="text-[11px] px-1.5 rounded-sm bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400">
                {list.retired ? 'closed' : 'paused'}
              </span>
            )}
          </div>
          <p className="text-xs text-zinc-500 dark:text-zinc-400 break-all">
            {info.label}
            {where ? ` · ${where}` : ''} · adds as {formatsLabel(list)}
          </p>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            Checked {ago(list.last_synced_at)} · {describeCounts(list.counts)}
          </p>
          {list.retired ? (
            <p className="text-xs text-amber-700 dark:text-amber-400">{list.last_error}</p>
          ) : (
            list.last_error && (
              <p className="text-xs text-red-600 dark:text-red-400">Last check: {list.last_error}</p>
            )
          )}
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          {!list.retired && (
            <button
              className={primaryCls}
              disabled={busy}
              onClick={() => run(() => postJSON(`/import-lists/${list.id}/sync`, {}))}
            >
              {busy ? 'Checking...' : 'Check now'}
            </button>
          )}
          {!list.retired && list.counts?.not_found > 0 && (
            <button
              className={btnCls}
              disabled={busy}
              onClick={() => run(() => postJSON(`/import-lists/${list.id}/retry`, {}))}
            >
              Retry not found
            </button>
          )}
          <button className={btnCls} onClick={() => setShowItems((v) => !v)}>
            {showItems ? 'Hide books' : 'Books'}
          </button>
          {!list.retired && (
            <button
              className={btnCls}
              disabled={busy}
              onClick={() => run(() => patchJSON(`/import-lists/${list.id}`, { enabled: !list.enabled }))}
            >
              {list.enabled ? 'Pause' : 'Resume'}
            </button>
          )}
          {confirmDelete ? (
            <>
              <button
                className="text-xs px-3 py-1.5 rounded-sm bg-red-600 text-white hover:bg-red-700"
                onClick={() => run(() => del(`/import-lists/${list.id}`))}
              >
                Stop following
              </button>
              <button className={btnCls} onClick={() => setConfirmDelete(false)}>
                Cancel
              </button>
            </>
          ) : (
            <button
              className="text-xs px-3 py-1.5 rounded-sm text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
              title="Books it added stay in the library."
              onClick={() => setConfirmDelete(true)}
            >
              Remove
            </button>
          )}
        </div>
      </div>
      <FormatToggles list={list} onChange={onChange} />
      {result && (
        <p className="text-xs text-zinc-600 dark:text-zinc-300">
          {result.error
            ? `Could not read the list: ${result.error}`
            : `${result.on_list ?? '?'} on the list, ${result.new ?? 0} new: added ${result.added ?? 0}, ${result.in_library ?? 0} already in library, ${result.not_found ?? 0} not found`}
          {result.retried !== undefined ? ` (retried ${result.retried})` : ''}
        </p>
      )}
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
      {showItems && <ListItems listId={list.id} />}
    </div>
  );
}

function FormatToggles({ list, onChange }) {
  const [error, setError] = useState(null);
  async function toggle(key) {
    try {
      await patchJSON(`/import-lists/${list.id}`, { [key]: !list[key] });
      setError(null);
      await onChange();
    } catch (e) {
      setError(e.message);
    }
  }
  return (
    <div className="flex items-center gap-4 text-xs text-zinc-700 dark:text-zinc-300">
      <label className="flex items-center gap-1.5">
        <input type="checkbox" checked={list.want_ebook} onChange={() => toggle('want_ebook')} />
        Want ebook
      </label>
      <label className="flex items-center gap-1.5">
        <input type="checkbox" checked={list.want_audiobook} onChange={() => toggle('want_audiobook')} />
        Want audiobook
      </label>
      {error && <span className="text-red-600 dark:text-red-400">{error}</span>}
    </div>
  );
}

function ListItems({ listId }) {
  const [items, setItems] = useState(null);
  const [status, setStatus] = useState('');
  const [error, setError] = useState(null);

  useEffect(() => {
    const q = status ? `?status=${encodeURIComponent(status)}` : '';
    getJSON(`/import-lists/${listId}/items${q}`)
      .then((r) => {
        setItems(r);
        setError(null);
      })
      .catch((e) => setError(e.message));
  }, [listId, status]);

  return (
    <div className="border-t border-zinc-100 dark:border-zinc-800 pt-2 space-y-2">
      <select
        value={status}
        onChange={(e) => setStatus(e.target.value)}
        aria-label="Show"
        className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-xs text-zinc-900 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100"
      >
        <option value="">All books</option>
        {STATUS_ORDER.map((s) => (
          <option key={s} value={s}>
            {STATUS_INFO[s].label}
          </option>
        ))}
      </select>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
      {items === null ? (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">Loading...</p>
      ) : items.length === 0 ? (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">None.</p>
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

function AddList({ onAdded }) {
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
    setBusy(true);
    setError(null);
    try {
      const listName = name.trim() || info.label;
      let created;
      if (kind === 'csv') {
        if (!file) throw new Error('Choose the export file first');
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
      // First check right away so the operator sees it work.
      postJSON(`/import-lists/${created.id}/sync`, {})
        .then(onAdded)
        .catch(() => {});
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3"
    >
      <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">Add a reading list</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
          <span>Type</span>
          <select value={kind} onChange={(e) => pickKind(e.target.value)} className={inputCls}>
            {Object.entries(KIND_INFO).map(([k, v]) => (
              <option key={k} value={k}>
                {v.label}
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
          <span>Name</span>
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
            <span>API key (optional)</span>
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
            <span>Export file</span>
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
              className="block text-sm text-zinc-700 dark:text-zinc-300"
            />
          </label>
        )}
        {(info.shelves || info.shelfHelp) && (
          <label className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
            <span>{info.shelfName || 'Shelf'}</span>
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
          Want ebook
        </label>
        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={wantAudiobook}
            onChange={(e) => setWantAudiobook(e.target.checked)}
          />
          Want audiobook
        </label>
        <span className="flex-1" />
        <button type="submit" className={primaryCls} disabled={busy || !(wantEbook || wantAudiobook)}>
          {busy ? 'Adding...' : 'Add list'}
        </button>
      </div>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
    </form>
  );
}
