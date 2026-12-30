import { useCallback, useEffect, useState } from 'react';
import { ArrowRightLeft, Download, FolderOpen, Loader2, Upload } from 'lucide-react';

import { downloadFile, getJSON, postForm, postJSON } from '../api.js';
import { ErrorCard, Loading } from '../components/states.jsx';
import { confirmAction, toast, toastError } from '../feedback.js';
import { Section } from './Settings.jsx';
import { N, t, tp } from '../i18n.js';

// Settings > Moving over, the other four apps (services/moving_over/):
// LazyLibrarian, Mylar3 and Kapowarr through their API or a copy of their
// database; Calibre from its library folder. Read, preview (nothing saved),
// then confirm, as for Readarr.

const INPUT =
  'w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100';
const BTN =
  'inline-flex items-center gap-2 min-h-[40px] rounded-md px-4 text-sm font-medium bg-teal-700 text-white hover:bg-teal-800 disabled:opacity-50 dark:bg-teal-600 dark:hover:bg-teal-500';
const QUIET =
  'inline-flex items-center gap-2 min-h-[40px] rounded-md border border-zinc-300 px-4 text-sm text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
const CARD = 'rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900';

export const APPS = {
  lazylibrarian: {
    name: 'LazyLibrarian',
    brings: N('Bring your authors, books (ebooks and audiobooks), series, magazines and their issues, and the files you have.'),
    address: 'http://lazylibrarian:5299',
    keyHelp: N('LazyLibrarian: Config → Interface → API. The read-only key is enough. Used for this reading only, never saved.'),
    db: 'lazylibrarian.db',
  },
  mylar: {
    name: 'Mylar3',
    brings: N('Bring your comic runs and their issues, and with a copy of its database the issue files too.'),
    address: 'http://mylar:8090',
    keyHelp: N('Mylar3: Settings → Web Interface → API key. Used for this reading only, never saved.'),
    db: 'mylar.db',
  },
  kapowarr: {
    name: 'Kapowarr',
    brings: N('Bring your comic runs (volumes), their issues and files, and root folders.'),
    address: 'http://kapowarr:5656',
    keyHelp: N('Kapowarr: Settings → General → API key. Used for this reading only, never saved.'),
    db: 'Kapowarr.db',
  },
  calibre: {
    name: 'Calibre',
    brings: N('Bring the books in a Calibre library: authors, series, ISBNs and descriptions, with each book’s file recorded where it is. Calibre’s folder becomes a read-only library folder, so Bindarr never writes into it.'),
  },
};

export default function OtherApp({ app }) {
  const info = APPS[app];
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let live = true;
    getJSON(`/moving-over/${app}`)
      .then((r) => { if (live) { setState(r); setError(null); } })
      .catch((e) => { if (live) setError(e); });
    return () => { live = false; };
  }, [app, version]);

  const running = state && (state.phase === 'reading' || state.phase === 'saving');
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(reload, 1500);
    return () => clearInterval(timer);
  }, [running, reload]);

  if (error) return <ErrorCard error={error} onRetry={reload} title={t('Couldn’t load Moving over.')} />;
  if (!state) return <Loading shape="rows" count={2} label={t('Loading Moving over')} />;

  return (
    <Section title={t('Moving over from {app}', { app: info.name })}>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">
        {t(info.brings)} {t('Bindarr only reads {app} and never changes it, and nothing is saved until you confirm. Files stay where they are.', { app: info.name })}
      </p>
      {state.checked && (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">{t('Checked against {version}.', { version: state.checked })}</p>
      )}
      {state.held > 0 && <Held app={app} name={info.name} count={state.held} onDone={reload} />}
      {(state.phase === 'idle' || state.phase === 'error') && <Start app={app} info={info} state={state} onStarted={reload} />}
      {state.phase === 'reading' && (
        <p className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300" role="status">
          <Loader2 size={16} className="animate-spin" aria-hidden="true" />
          {state.total
            ? t('Reading {app}… {done} of {total}', { app: info.name, done: state.progress, total: state.total })
            : t('Reading {app}…', { app: info.name })}
        </p>
      )}
      {state.phase === 'saving' && (
        <p className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300" role="status">
          <Loader2 size={16} className="animate-spin" aria-hidden="true" />
          {t('Backing up Bindarr’s database, then bringing everything over…')}
        </p>
      )}
      {state.phase === 'ready' && <Review app={app} info={info} state={state} onChanged={setState} onConfirmed={reload} />}
      {state.phase === 'done' && <Done app={app} info={info} state={state} onReset={reload} />}
    </Section>
  );
}

function Held({ app, name, count, onDone }) {
  const [busy, setBusy] = useState(false);
  async function release() {
    const ok = await confirmAction({
      title: t('Let Bindarr search for these books?'),
      body: tp(count,
        'Bindarr will look for the {n} book brought over from {app} that it doesn’t have yet, a few at a time, and download what it finds.',
        'Bindarr will look for the {n} books brought over from {app} that it doesn’t have yet, a few at a time, and download what it finds.',
        { app: name }),
      action: t('Start searching'),
    });
    if (!ok) return;
    setBusy(true);
    try {
      const r = await postJSON(`/moving-over/${app}/release-hold`);
      toast(tp(r.released, 'Bindarr will search for {n} book.', 'Bindarr will search for {n} books.'));
      onDone();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
      <span className="flex-1 min-w-[14rem]">
        {tp(count,
          '{n} book from {app} is waiting. Bindarr won’t search for it until you say so.',
          '{n} books from {app} are waiting. Bindarr won’t search for them until you say so.',
          { app: name })}
      </span>
      <button type="button" className={BTN} onClick={release} disabled={busy}>{t('Start searching for them')}</button>
    </div>
  );
}

function Start({ app, info, state, onStarted }) {
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const [file, setFile] = useState(null);
  const [folder, setFolder] = useState('');
  const [busy, setBusy] = useState(false);

  async function run(fn) {
    setBusy(true);
    try {
      await fn();
      onStarted();
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  const connect = (e) => {
    e.preventDefault();
    run(async () => { await postJSON(`/moving-over/${app}/connect`, { url, api_key: key }); setKey(''); });
  };
  const upload = (e) => {
    e.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    run(() => postForm(`/moving-over/${app}/file`, form));
  };
  const readFolder = (e) => {
    e.preventDefault();
    run(() => postJSON('/moving-over/calibre/folder', { path: folder }));
  };

  return (
    <>
      {state.phase === 'error' && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
          {state.error}
        </p>
      )}
      {app === 'calibre' ? (
        <form className={`${CARD} space-y-3 max-w-xl`} onSubmit={readFolder}>
          <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{t('Your Calibre library')}</h3>
          <label className="block text-sm text-zinc-700 dark:text-zinc-300">
            {t('Library folder, as Bindarr sees it')}
            <input className={`${INPUT} mt-1`} value={folder} onChange={(e) => setFolder(e.target.value)}
              placeholder="/calibre" required autoComplete="off" />
            <span className="mt-1 block text-xs text-zinc-500 dark:text-zinc-400">
              {t('The folder that holds {file}. Calibre can stay open: Bindarr copies its database safely and asks you to close Calibre only if it’s in the middle of saving.', { file: <code>metadata.db</code> })}
            </span>
          </label>
          <button type="submit" className={BTN} disabled={busy}>
            <FolderOpen size={16} aria-hidden="true" /> {t('Read the library')}
          </button>
        </form>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          <form className={`${CARD} space-y-3`} onSubmit={connect}>
            <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{t('Connect to {app}', { app: info.name })}</h3>
            <label className="block text-sm text-zinc-700 dark:text-zinc-300">
              {t('Address')}
              <input className={`${INPUT} mt-1`} value={url} onChange={(e) => setUrl(e.target.value)}
                placeholder={info.address} required autoComplete="off" />
            </label>
            <label className="block text-sm text-zinc-700 dark:text-zinc-300">
              {t('API key')}
              <input className={`${INPUT} mt-1`} value={key} onChange={(e) => setKey(e.target.value)}
                type="password" required autoComplete="off" />
              <span className="mt-1 block text-xs text-zinc-500 dark:text-zinc-400">{t(info.keyHelp)}</span>
            </label>
            <button type="submit" className={BTN} disabled={busy}>
              <ArrowRightLeft size={16} aria-hidden="true" /> {t('Read {app}', { app: info.name })}
            </button>
          </form>
          <form className={`${CARD} space-y-3`} onSubmit={upload}>
            <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{t('Or use a copy of its database')}</h3>
            <p className="text-sm text-zinc-600 dark:text-zinc-400">
              {t('{file} from its config folder. Bindarr checks the copy, reads it and deletes it afterwards.', { file: <code>{info.db}</code> })}
            </p>
            <input type="file" accept=".db" aria-label={t('{file} file', { file: info.db })} onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="block w-full text-sm text-zinc-700 dark:text-zinc-300" />
            <button type="submit" className={BTN} disabled={busy || !file}>
              <Upload size={16} aria-hidden="true" /> {t('Read the file')}
            </button>
          </form>
        </div>
      )}
    </>
  );
}

function optionsOf(app, state) {
  const o = state.options || {};
  return {
    path_from: o.path_from || '',
    path_to: o.path_to || '',
    hold_searches: o.hold_searches ?? true,
    folders: o.folders ?? true,
    follow_authors: o.follow_authors ?? app !== 'calibre',
  };
}

function Review({ app, info, state, onChanged, onConfirmed }) {
  const [opts, setOpts] = useState(() => optionsOf(app, state));
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const f = state.found;
  const plan = state.plan;
  const set = (k, v) => { setOpts((o) => ({ ...o, [k]: v })); setStale(true); };

  async function update() {
    setBusy(true);
    try {
      onChanged(await postJSON(`/moving-over/${app}/preview`, opts));
      setStale(false);
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    const ok = await confirmAction({
      title: t('Bring these into Bindarr?'),
      body: opts.hold_searches
        ? t('Bindarr backs up its database first. {app} isn’t changed, and no file is moved. Books brought over wait until you let Bindarr search for them.', { app: info.name })
        : t('Bindarr backs up its database first. {app} isn’t changed, and no file is moved. Bindarr starts searching for the missing books.', { app: info.name }),
      action: t('Bring them over'),
    });
    if (!ok) return;
    setBusy(true);
    try {
      await postJSON(`/moving-over/${app}/confirm`, opts);
      onConfirmed();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function startAgain() {
    try { await postJSON(`/moving-over/${app}/reset`); onConfirmed(); } catch (e) { toastError(e); }
  }

  return (
    <div className="space-y-6">
      <p className="text-sm text-zinc-700 dark:text-zinc-300">
        {state.version
          ? t('Found in {app} {version}: {authors} authors, {series} series or titles, {books} books or issues, {files} files and {folders} folders.', { app: info.name, version: state.version, ...f })
          : t('Found: {authors} authors, {series} series or titles, {books} books or issues, {files} files and {folders} folders.', f)}
      </p>

      <div className={`${CARD} space-y-4`}>
        <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{t('Choices')}</h3>
        {app !== 'calibre' && (
          <div className="grid gap-3 md:grid-cols-2">
            <label className="block text-sm text-zinc-700 dark:text-zinc-300">
              {t('{app}’s path', { app: info.name })}
              <input className={`${INPUT} mt-1`} value={opts.path_from} onChange={(e) => set('path_from', e.target.value)}
                placeholder="/books" />
            </label>
            <label className="block text-sm text-zinc-700 dark:text-zinc-300">
              {t('…is this path for Bindarr')}
              <input className={`${INPUT} mt-1`} value={opts.path_to} onChange={(e) => set('path_to', e.target.value)}
                placeholder="/library" />
            </label>
            <p className="md:col-span-2 -mt-1 text-xs text-zinc-500 dark:text-zinc-400">
              {t('Files are only recorded from inside this folder (or Bindarr’s library folders when it’s empty). A path that leads anywhere else is listed as left out and never opened.')}
            </p>
          </div>
        )}
        <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
          <input type="checkbox" checked={opts.folders} onChange={(e) => set('folders', e.target.checked)} />
          {app === 'calibre'
            ? t('Add the Calibre library as a read-only library folder')
            : t('Add {app}’s folders as library folders', { app: info.name })}
        </label>
        {app === 'calibre' && (
          <label className="flex items-start gap-2 text-sm text-zinc-700 dark:text-zinc-300">
            <input type="checkbox" className="mt-1" checked={opts.follow_authors} onChange={(e) => set('follow_authors', e.target.checked)} />
            <span>
              {tp(plan?.follow_authors ?? 0,
                'Follow these authors ({n} author): Bindarr adds their new books as they come out.',
                'Follow these authors ({n} authors): Bindarr adds their new books as they come out.')}
              <span className="block text-xs text-zinc-500 dark:text-zinc-400">
                {t('Off unless you tick it. Books found later wait for your go-ahead too.')}
              </span>
            </span>
          </label>
        )}
        <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
          <input type="checkbox" checked={!opts.hold_searches} onChange={(e) => set('hold_searches', !e.target.checked)} />
          {t('Let Bindarr search for the missing books straight away')}
        </label>
        <button type="button" className={QUIET} onClick={update} disabled={busy}>{t('Update the preview')}</button>
      </div>

      <Preview plan={plan} stale={stale} />

      <div className="flex flex-wrap gap-3">
        <button type="button" className={BTN} onClick={confirm} disabled={busy || stale}>{t('Bring them over')}</button>
        <button type="button" className={QUIET} onClick={startAgain} disabled={busy}>{t('Start again')}</button>
        {stale && <span className="self-center text-sm text-amber-700 dark:text-amber-300">{t('Update the preview first.')}</span>}
      </div>
    </div>
  );
}

export function Preview({ plan, stale, done = false }) {
  if (!plan) return null;
  const a = { added: plan.authors_new, matched: plan.authors_matched };
  const s = { added: plan.series_new, matched: plan.series_matched };
  const b = { added: plan.books_new, matched: plan.books_matched, gain: plan.books_gain_format };
  const fl = { count: plan.files_recorded, known: plan.files_known };
  const rows = [
    [t('Authors'), done ? t('{added} added, {matched} already in Bindarr', a) : t('{added} to add, {matched} already in Bindarr', a)],
    [t('Series and titles'), done ? t('{added} added, {matched} already in Bindarr', s) : t('{added} to add, {matched} already in Bindarr', s)],
    [t('Books and issues'), done
      ? t('{added} added, {matched} already in Bindarr ({gain} of them gain a format)', b)
      : t('{added} to add, {matched} already in Bindarr ({gain} of them gain a format)', b)],
    [t('Files'), done
      ? t('{count} recorded where they are, {known} already recorded', fl)
      : t('{count} to record where they are, {known} already recorded', fl)],
    [t('Library folders'), plan.folders_new.length ? plan.folders_new.join(', ') : t('none to add')],
    [t('Waiting for your go-ahead'), plan.held
      ? tp(plan.held, '{n} book: Bindarr won’t search for it until you say so.', '{n} books: Bindarr won’t search for them until you say so.')
      : t('none')],
    [t('Can’t come across'), `${plan.left_out_count}`],
  ];
  if (plan.comicvine_hours) {
    rows.splice(3, 0, [t('ComicVine'), tp(plan.comicvine_series,
      '{n} run is followed on ComicVine. Bindarr refreshes at most a hundred each time, so the first refresh of all of them takes about {hours} hours; ComicVine allows only so many calls an hour.',
      '{n} runs are followed on ComicVine. Bindarr refreshes at most a hundred each time, so the first refresh of all of them takes about {hours} hours; ComicVine allows only so many calls an hour.',
      { hours: plan.comicvine_hours })]);
  }
  return (
    <div className={`space-y-4 ${stale ? 'opacity-60' : ''}`}>
      <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{done ? t('What came across') : t('Preview (nothing saved yet)')}</h3>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-[12rem_1fr]">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-zinc-500 dark:text-zinc-400">{k}</dt>
            <dd className="text-zinc-900 dark:text-zinc-100">{v}</dd>
          </div>
        ))}
      </dl>
      {!done && plan.sample.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-zinc-700 dark:text-zinc-300">{t('To add (first {count})', { count: plan.sample.length })}</summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left">
              <thead className="text-xs text-zinc-500 dark:text-zinc-400">
                <tr><th className="py-1 pr-3">{t('Title')}</th><th className="py-1 pr-3">{t('Author or series')}</th><th className="py-1 pr-3">{t('Monitored')}</th><th className="py-1">{t('Files')}</th></tr>
              </thead>
              <tbody>
                {plan.sample.map((x, i) => (
                  <tr key={i} className="border-t border-zinc-100 dark:border-zinc-800">
                    <td className="py-1 pr-3">{x.title}</td><td className="py-1 pr-3">{x.author}</td>
                    <td className="py-1 pr-3">{x.monitored ? t('Yes') : t('No')}</td><td className="py-1">{x.files}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
      {plan.left_out_count > 0 && (
        <details className="text-sm" open={done}>
          <summary className="cursor-pointer text-zinc-700 dark:text-zinc-300">
            {plan.left_out_count > plan.left_out.length
              ? t('What can’t come across ({count}, first {shown} shown)', { count: plan.left_out_count, shown: plan.left_out.length })
              : t('What can’t come across ({count})', { count: plan.left_out_count })}
          </summary>
          <ul className="mt-2 space-y-1">
            {plan.left_out.map((x, i) => (
              <li key={i} className="text-zinc-700 dark:text-zinc-300">
                <span className="text-zinc-500 dark:text-zinc-400">{x.what}:</span> <span className="break-all">{x.name}</span> — {x.why}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function Done({ app, info, state, onReset }) {
  async function startAgain() {
    try { await postJSON(`/moving-over/${app}/reset`); onReset(); } catch (e) { toastError(e); }
  }
  return (
    <div className="space-y-4">
      <p className="text-sm text-teal-800 dark:text-teal-300" role="status">{t('Done. Bindarr’s database was backed up first.')}</p>
      <Preview plan={state.plan} done />
      <div className="flex flex-wrap gap-3">
        <button type="button" className={QUIET}
          onClick={() => downloadFile(`/moving-over/${app}/left-out.csv`, `${app}-not-brought.csv`).catch(toastError)}>
          <Download size={16} aria-hidden="true" /> {t('Save the list of what didn’t come across')}
        </button>
        <button type="button" className={QUIET} onClick={startAgain}>{t('Bring over another {app}', { app: info.name })}</button>
      </div>
    </div>
  );
}
