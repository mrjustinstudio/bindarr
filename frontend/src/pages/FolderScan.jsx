import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router';
import { ArrowLeft, Check, EyeOff, Lock, Play, Search, Square, Undo2 } from 'lucide-react';

import { getJSON, postJSON } from '../api.js';
import { ErrorCard, Loading } from '../components/states.jsx';
import { toast, toastError } from '../feedback.js';
import { formatBytes } from '../format.js';
import { N, labels, t, tp } from '../i18n.js';

// Settings > Library folders > Scan: find the books already in a folder and
// record them where they are. Nothing is ever moved, renamed or deleted.

const GROUPS = [
  { status: 'matched', label: N('Sure matches'), help: N('Title and author (or ISBN) match a book in Bindarr.') },
  { status: 'unsure', label: N('Unsure'), help: N('Only the title matches, or a look-up found it. Check before confirming.') },
  { status: 'unmatched', label: N('Not matched'), help: N('Nothing in Bindarr matches. Look them up, or say what each one is.') },
  { status: 'second_copy', label: N('Second copies'), help: N('The book already has this format somewhere else. These are shown only; the recorded file stays.') },
  { status: 'confirmed', label: N('Added'), help: N('Recorded where they are.') },
  { status: 'ignored', label: N('Ignored'), help: N('Left out. Restore one to match it again.') },
];
// What a job is doing, and how it ended (services/folder_scan.py).
const JOB_KIND = labels({ scan: N('Scan'), lookup: N('Look-up'), confirm: N('Confirming') });
const JOB_STATE = labels({ running: N('running'), done: N('done'), stopped: N('stopped'), failed: N('failed') });
const PAGE = 100;
const BTN =
  'inline-flex items-center gap-1.5 rounded-md border border-zinc-300 px-3 py-1.5 text-sm text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
const PRIMARY =
  'inline-flex items-center gap-1.5 rounded-md bg-teal-600 px-3 py-1.5 text-sm text-white hover:bg-teal-700 disabled:opacity-50';

export default function FolderScan() {
  const { folderId } = useParams();
  const base = `/library-folders/${folderId}/scan`;
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [group, setGroup] = useState('matched');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [items, setItems] = useState(null);
  const [picked, setPicked] = useState(() => new Set());
  const [allInGroup, setAllInGroup] = useState(false);
  const [monitored, setMonitored] = useState(false);
  const [busy, setBusy] = useState(false);
  const running = state?.job?.state === 'running';
  const wasRunning = useRef(false);

  const loadState = useCallback(async () => {
    try {
      setState(await getJSON(base));
      setError(null);
    } catch (e) {
      setError(e);
    }
  }, [base]);

  const loadItems = useCallback(async () => {
    const q = new URLSearchParams({ status: group, page: String(page), size: String(PAGE) });
    if (query.trim()) q.set('q', query.trim());
    try {
      setItems(await getJSON(`${base}/items?${q}`));
    } catch (e) {
      toastError(e);
      setItems({ total: 0, items: [] });
    }
  }, [base, group, page, query]);

  useEffect(() => { loadState(); }, [loadState]);
  useEffect(() => { loadItems(); }, [loadItems]);
  // Moving to another group, page or search starts a fresh choice.
  function moveTo(next) {
    setPicked(new Set());
    setAllInGroup(false);
    next();
  }

  // While a job runs, check on it; when it ends, show what changed.
  useEffect(() => {
    if (running) {
      wasRunning.current = true;
      const timer = setTimeout(loadState, 1500);
      return () => clearTimeout(timer);
    }
    if (wasRunning.current) {
      wasRunning.current = false;
      loadItems();
      setPicked(new Set());
      setAllInGroup(false);
    }
    return undefined;
  }, [running, state, loadState, loadItems]);

  async function act(path, body, done) {
    setBusy(true);
    try {
      const next = await postJSON(`${base}${path}`, body);
      setState(next);
      if (done) toast(done);
      await loadItems();
      setPicked(new Set());
      setAllInGroup(false);
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  const pick = () => (allInGroup ? { status: group } : { ids: [...picked] });

  if (error) return <ErrorCard error={error} onRetry={loadState} title={t('Couldn’t load the scan.')} />;
  if (!state) return <Loading shape="rows" count={3} label={t('Loading the scan')} />;

  const { folder, job, counts } = state;
  const chosen = allInGroup ? items?.total ?? 0 : picked.size;
  const canConfirm = group === 'matched' || group === 'unsure';
  const open = ['matched', 'unsure', 'unmatched', 'second_copy'].includes(group);
  const pageIds = items?.items.map((i) => i.id) ?? [];
  const everyOnPage = pageIds.length > 0 && pageIds.every((id) => picked.has(id));

  return (
    <div className="space-y-6">
      <div>
        <Link to="/settings/folders" className="inline-flex items-center gap-1 text-sm text-zinc-600 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          <ArrowLeft size={14} aria-hidden="true" /> {t('Library folders')}
        </Link>
        <h2 className="mt-2 text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Scan “{name}”', { name: folder.name })}</h2>
        <p className="break-all font-mono text-xs text-zinc-600 dark:text-zinc-400">{folder.path}</p>
        <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
          {t('The scan only reads. Confirming a book records its file where it is: nothing is moved, renamed or deleted.')}
          {folder.read_only && (
            <span className="ml-1 inline-flex items-center gap-1"><Lock size={12} aria-hidden="true" /> {t('This folder is read-only.')}</span>
          )}
        </p>
      </div>

      <section className="space-y-3 rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900" aria-live="polite">
        <JobLine job={job} />
        <div className="flex flex-wrap gap-2">
          {running ? (
            <button type="button" className={BTN} onClick={() => act('/stop', {})} disabled={busy}>
              <Square size={14} aria-hidden="true" /> {t('Stop')}
            </button>
          ) : (
            <button type="button" className={PRIMARY} onClick={() => act('', {}, t('Scan started'))} disabled={busy}>
              <Play size={14} aria-hidden="true" /> {job ? t('Scan again') : t('Start scan')}
            </button>
          )}
        </div>
      </section>

      <div className="flex flex-wrap gap-1 border-b border-zinc-200 dark:border-zinc-800" role="tablist">
        {GROUPS.map((g) => (
          <button
            key={g.status}
            type="button"
            role="tab"
            aria-selected={group === g.status}
            onClick={() => moveTo(() => { setGroup(g.status); setPage(1); })}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${
              group === g.status
                ? 'border-teal-600 text-teal-700 dark:text-teal-300'
                : 'border-transparent text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100'
            }`}
          >
            {t(g.label)} <span className="tabular-nums text-zinc-500">{counts[g.status] ?? 0}</span>
          </button>
        ))}
      </div>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">{t(GROUPS.find((g) => g.status === group).help)}</p>

      <div className="flex flex-wrap items-center gap-2">
        <label className="relative">
          <span className="sr-only">{t('Search this group')}</span>
          <Search size={14} aria-hidden="true" className="absolute left-2 top-2.5 text-zinc-400" />
          <input
            value={query}
            onChange={(e) => { const v = e.target.value; moveTo(() => { setQuery(v); setPage(1); }); }}
            placeholder={t('Search this group')}
            className="rounded-md border border-zinc-300 bg-white py-1.5 pl-7 pr-2 text-sm dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
          />
        </label>
        {group === 'unmatched' && (
          <button type="button" className={BTN} disabled={busy || running || !counts.unmatched} onClick={() => act('/lookup', {}, t('Looking them up, one a second'))}>
            <Search size={14} aria-hidden="true" /> {t('Look up the rest')}
          </button>
        )}
      </div>

      {chosen > 0 && (
        <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded-md border border-teal-200 bg-teal-50 p-2 text-sm dark:border-teal-900 dark:bg-teal-950/60">
          <span className="font-medium text-zinc-900 dark:text-zinc-100">{tp(chosen, '{n} chosen', '{n} chosen')}</span>
          {everyOnPage && !allInGroup && !query.trim() && items.total > pageIds.length && (
            <button type="button" className="text-teal-700 underline dark:text-teal-300" onClick={() => setAllInGroup(true)}>
              {tp(items.total, 'Choose all {n} in this group', 'Choose all {n} in this group')}
            </button>
          )}
          {canConfirm && (
            <>
              <label className="flex items-center gap-1 text-zinc-700 dark:text-zinc-300">
                <span>{t('Books this adds:')}</span>
                <select
                  value={monitored ? 'yes' : 'no'}
                  onChange={(e) => setMonitored(e.target.value === 'yes')}
                  className="rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-950"
                >
                  <option value="no">{t('Not monitored')}</option>
                  <option value="yes">{t('Monitored')}</option>
                </select>
              </label>
              <button type="button" className={PRIMARY} disabled={busy || running} onClick={() => act('/confirm', { ...pick(), monitored }, t('Recording them where they are'))}>
                <Check size={14} aria-hidden="true" /> {t('Confirm')}
              </button>
            </>
          )}
          {open && (
            <button type="button" className={BTN} disabled={busy} onClick={() => act('/ignore', pick(), t('Ignored'))}>
              <EyeOff size={14} aria-hidden="true" /> {t('Ignore')}
            </button>
          )}
          {open && !allInGroup && (
            <ThisIs base={base} disabled={busy} onPick={(bookId) => act('/assign', { ids: [...picked], book_id: bookId }, t('Matched'))} />
          )}
          {group === 'ignored' && !allInGroup && (
            <button type="button" className={BTN} disabled={busy} onClick={() => act('/assign', { ids: [...picked], book_id: null }, t('Restored'))}>
              <Undo2 size={14} aria-hidden="true" /> {t('Restore')}
            </button>
          )}
        </div>
      )}

      {!items ? (
        <Loading shape="rows" count={4} label={t('Loading what the scan found')} />
      ) : items.items.length === 0 ? (
        <p className="rounded-md border border-dashed border-zinc-300 p-6 text-center text-sm text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
          {job ? t('Nothing here.') : t('Start a scan to see what this folder holds.')}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
          <table className="w-full text-left text-sm">
            <thead className="bg-zinc-50 text-xs uppercase text-zinc-500 dark:bg-zinc-900 dark:text-zinc-400">
              <tr>
                <th className="w-8 p-2">
                  <input
                    type="checkbox"
                    aria-label={t('Choose every item on this page')}
                    checked={everyOnPage}
                    onChange={(e) => { setPicked(e.target.checked ? new Set(pageIds) : new Set()); setAllInGroup(false); }}
                    className="accent-teal-600"
                  />
                </th>
                <th className="p-2">{t('File')}</th>
                <th className="p-2">{t('Looks like')}</th>
                <th className="p-2">{t('In Bindarr')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-950">
              {items.items.map((it) => (
                <tr key={it.id}>
                  <td className="p-2 align-top">
                    <input
                      type="checkbox"
                      aria-label={t('Choose {file}', { file: it.rel_path })}
                      checked={allInGroup || picked.has(it.id)}
                      onChange={(e) => {
                        const next = new Set(picked);
                        if (e.target.checked) next.add(it.id); else next.delete(it.id);
                        setPicked(next);
                        setAllInGroup(false);
                      }}
                      className="accent-teal-600"
                    />
                  </td>
                  <td className="max-w-xs p-2 align-top">
                    <span className="break-all font-mono text-xs text-zinc-800 dark:text-zinc-200">{it.rel_path}</span>
                    <span className="block text-xs text-zinc-500 dark:text-zinc-400">
                      {it.format}{it.size_bytes ? ` · ${formatBytes(it.size_bytes)}` : ''}
                    </span>
                  </td>
                  <td className="p-2 align-top text-zinc-700 dark:text-zinc-300">
                    {it.guess_title || '—'}
                    {it.guess_author && <span className="block text-xs text-zinc-500 dark:text-zinc-400">{it.guess_author}</span>}
                  </td>
                  <td className="p-2 align-top">
                    {it.book ? (
                      <Link to={`/books/${it.book.id}`} className="text-teal-700 underline underline-offset-2 dark:text-teal-300">
                        {it.book.title}
                        {it.book.author && <span className="block text-xs text-zinc-500 dark:text-zinc-400">{it.book.author}</span>}
                      </Link>
                    ) : it.candidate ? (
                      <span className="text-zinc-700 dark:text-zinc-300">
                        {t('New: {title}', { title: it.candidate.title })}
                        <span className="block text-xs text-zinc-500 dark:text-zinc-400">
                          {t('{authors} · from {provider}', { authors: it.candidate.authors.join(', '), provider: it.candidate.provider })}
                        </span>
                      </span>
                    ) : (
                      <span className="text-zinc-500 dark:text-zinc-400">—</span>
                    )}
                    {it.note && <span className="mt-1 block break-all text-xs text-amber-800 dark:text-amber-300">{it.note}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {items && items.total > PAGE && (
        <div className="flex items-center justify-between text-sm text-zinc-600 dark:text-zinc-400">
          <button type="button" className={BTN} disabled={page === 1} onClick={() => moveTo(() => setPage(page - 1))}>{t('Previous')}</button>
          <span className="tabular-nums">{t('Page {page} of {pages}', { page, pages: Math.ceil(items.total / PAGE) })}</span>
          <button type="button" className={BTN} disabled={page * PAGE >= items.total} onClick={() => moveTo(() => setPage(page + 1))}>{t('Next')}</button>
        </div>
      )}
    </div>
  );
}

function JobLine({ job }) {
  if (!job) return <p className="text-sm text-zinc-600 dark:text-zinc-400">{t('Not scanned yet.')}</p>;
  const what = JOB_KIND[job.kind] ?? job.kind;
  const state = JOB_STATE[job.state] ?? job.state;
  if (job.kind === 'scan') {
    return (
      <div className="text-sm text-zinc-700 dark:text-zinc-300">
        <p>
          {t('{what} {state}: {found} found ({new} new) in {dirs} folders', { what, state, found: job.found, new: job.new, dirs: job.dirs })}
        </p>
        {job.settling > 0 && <p className="text-xs text-zinc-500 dark:text-zinc-400">{tp(job.settling, '{n} still being copied: the next scan picks it up.', '{n} still being copied: the next scan picks them up.')}</p>}
        {job.links_skipped > 0 && <p className="text-xs text-zinc-500 dark:text-zinc-400">{tp(job.links_skipped, '{n} link skipped: the scan stays inside this folder.', '{n} links skipped: the scan stays inside this folder.')}</p>}
        {job.error && <p className="text-xs text-amber-800 dark:text-amber-300">{job.error}</p>}
      </div>
    );
  }
  return (
    <div className="text-sm text-zinc-700 dark:text-zinc-300">
      <p>{t('{what} {state}: {done} of {total}', { what, state, done: job.done, total: job.total })}</p>
      {job.error && <p className="text-xs text-amber-800 dark:text-amber-300">{job.error}</p>}
    </div>
  );
}

function ThisIs({ base, disabled, onPick }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const [found, setFound] = useState([]);

  useEffect(() => {
    if (!open || q.trim().length < 2) return undefined;
    let live = true;
    const timer = setTimeout(() => {
      getJSON(`${base}/books?q=${encodeURIComponent(q.trim())}`)
        .then((r) => { if (live) setFound(r); })
        .catch(() => { if (live) setFound([]); });
    }, 300);
    return () => { live = false; clearTimeout(timer); };
  }, [base, open, q]);

  if (!open) {
    return <button type="button" className={BTN} disabled={disabled} onClick={() => setOpen(true)}>{t('This is…')}</button>;
  }
  return (
    <div className="relative">
      <label>
        <span className="sr-only">{t('Find the book in Bindarr')}</span>
        <input
          autoFocus
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}
          placeholder={t('Find the book in Bindarr')}
          className="rounded-md border border-zinc-300 bg-white px-2 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
        />
      </label>
      {q.trim().length >= 2 && found.length > 0 && (
        <ul className="absolute z-20 mt-1 max-h-64 w-72 overflow-auto rounded-md border border-zinc-200 bg-white shadow-lg dark:border-zinc-700 dark:bg-zinc-900">
          {found.map((b) => (
            <li key={b.id}>
              <button
                type="button"
                onClick={() => { setOpen(false); setQ(''); onPick(b.id); }}
                className="block w-full px-3 py-2 text-left text-sm hover:bg-zinc-100 dark:hover:bg-zinc-800"
              >
                {b.title}
                {b.author && <span className="block text-xs text-zinc-500 dark:text-zinc-400">{b.author}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
