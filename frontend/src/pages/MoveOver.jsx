import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router';
import { ArrowRightLeft, Download, Loader2, Upload } from 'lucide-react';

import { downloadFile, getJSON, postForm, postJSON } from '../api.js';
import { ErrorCard, Loading } from '../components/states.jsx';
import { confirmAction, toast, toastError } from '../feedback.js';
import { Section } from './Settings.jsx';
import { t, tp } from '../i18n.js';
import OtherApp, { APPS } from './MoveOverMore.jsx';

// Settings > Moving over: bring a Readarr's authors, books, files, quality
// choice and root folders into Bindarr (services/readarr_import.py).
// Read first, then a preview that saves nothing, then Confirm. Readarr is
// only read; its API key is used for the reading and never saved. Books
// brought over wait for "Start searching for them" before Bindarr looks
// for them.

const INPUT =
  'w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100';
const BTN =
  'inline-flex items-center gap-2 min-h-[40px] rounded-md px-4 text-sm font-medium bg-teal-700 text-white hover:bg-teal-800 disabled:opacity-50 dark:bg-teal-600 dark:hover:bg-teal-500';
const QUIET =
  'inline-flex items-center gap-2 min-h-[40px] rounded-md border border-zinc-300 px-4 text-sm text-zinc-700 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
const CARD = 'rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900';

const SOURCES = [['readarr', 'Readarr'], ...Object.entries(APPS).map(([k, v]) => [k, v.name])];

export default function MoveOver() {
  const [params, setParams] = useSearchParams();
  const from = SOURCES.some(([k]) => k === params.get('from')) ? params.get('from') : 'readarr';
  return (
    <div className="space-y-6 max-w-4xl">
      <fieldset>
        <legend className="text-sm font-medium text-zinc-700 dark:text-zinc-300">{t('Move over from')}</legend>
        <div className="mt-2 flex flex-wrap gap-2" role="radiogroup">
          {SOURCES.map(([k, name]) => (
            <label key={k} className={`inline-flex min-h-11 cursor-pointer items-center rounded-md border px-4 text-sm focus-within:ring-2 focus-within:ring-teal-600 ${from === k
              ? 'border-teal-700 bg-teal-50 font-medium text-teal-900 dark:border-teal-500 dark:bg-teal-950/50 dark:text-teal-100'
              : 'border-zinc-300 text-zinc-700 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800'}`}>
              <input type="radio" name="from" value={k} className="sr-only" checked={from === k}
                onChange={() => setParams(k === 'readarr' ? {} : { from: k }, { replace: true })} />
              {name}
            </label>
          ))}
        </div>
      </fieldset>
      {from === 'readarr' ? <Readarr /> : <OtherApp key={from} app={from} />}
    </div>
  );
}

function Readarr() {
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let live = true;
    getJSON('/moving-over/readarr')
      .then((r) => { if (live) { setState(r); setError(null); } })
      .catch((e) => { if (live) setError(e); });
    return () => { live = false; };
  }, [version]);

  const running = state && (state.phase === 'reading' || state.phase === 'saving');
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(reload, 1500);
    return () => clearInterval(timer);
  }, [running, reload]);

  if (error) return <ErrorCard error={error} onRetry={reload} title={t('Couldn’t load Moving over.')} />;
  if (!state) return <Loading shape="rows" count={2} label={t('Loading Moving over')} />;

  return (
    <div className="space-y-8 max-w-4xl">
      <Section title={t('Moving over from Readarr')}>
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          {t('Bring your authors, books, book files, a quality profile and root folders from Readarr. Bindarr only reads Readarr and never changes it, and nothing is saved until you confirm. Files stay where they are.')}
        </p>
        {state.held > 0 && <Held count={state.held} onDone={reload} />}
        {(state.phase === 'idle' || state.phase === 'error') && <Start state={state} onStarted={reload} />}
        {state.phase === 'reading' && (
          <p className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300" role="status">
            <Loader2 size={16} className="animate-spin" aria-hidden="true" />
            {state.total
              ? t('Reading Readarr… authors {done} of {total}', { done: state.progress, total: state.total })
              : t('Reading Readarr…')}
          </p>
        )}
        {state.phase === 'saving' && (
          <p className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300" role="status">
            <Loader2 size={16} className="animate-spin" aria-hidden="true" />
            {t('Backing up Bindarr’s database, then bringing everything over…')}
          </p>
        )}
        {state.phase === 'ready' && <Review state={state} onChanged={setState} onConfirmed={reload} />}
        {state.phase === 'done' && <Done state={state} onReset={reload} />}
      </Section>
    </div>
  );
}

function Held({ count, onDone }) {
  const [busy, setBusy] = useState(false);
  async function release() {
    const ok = await confirmAction({
      title: t('Let Bindarr search for these books?'),
      body: tp(count,
        'Bindarr will look for the {n} book brought over from Readarr that it doesn’t have yet, a few at a time, and download what it finds.',
        'Bindarr will look for the {n} books brought over from Readarr that it doesn’t have yet, a few at a time, and download what it finds.'),
      action: t('Start searching'),
    });
    if (!ok) return;
    setBusy(true);
    try {
      const r = await postJSON('/moving-over/readarr/release-hold');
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
          '{n} book from Readarr is waiting. Bindarr won’t search for it until you say so.',
          '{n} books from Readarr are waiting. Bindarr won’t search for them until you say so.')}
      </span>
      <button type="button" className={BTN} onClick={release} disabled={busy}>{t('Start searching for them')}</button>
    </div>
  );
}

function Start({ state, onStarted }) {
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);

  async function connect(e) {
    e.preventDefault();
    setBusy(true);
    try {
      await postJSON('/moving-over/readarr/connect', { url, api_key: key });
      setKey('');
      onStarted();
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  async function upload(e) {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    try {
      const form = new FormData();
      form.append('file', file);
      await postForm('/moving-over/readarr/file', form);
      onStarted();
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {state.phase === 'error' && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
          {state.error}
        </p>
      )}
      <div className="grid gap-4 md:grid-cols-2">
        <form className={`${CARD} space-y-3`} onSubmit={connect}>
          <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{t('Connect to Readarr')}</h3>
          <label className="block text-sm text-zinc-700 dark:text-zinc-300">
            {t('Address')}
            <input className={`${INPUT} mt-1`} value={url} onChange={(e) => setUrl(e.target.value)}
              placeholder="http://readarr:8787" required autoComplete="off" />
          </label>
          <label className="block text-sm text-zinc-700 dark:text-zinc-300">
            {t('API key')}
            <input className={`${INPUT} mt-1`} value={key} onChange={(e) => setKey(e.target.value)}
              type="password" required autoComplete="off" />
            <span className="mt-1 block text-xs text-zinc-500 dark:text-zinc-400">
              {t('Readarr: Settings → General → API Key. Used for this reading only, never saved.')}
            </span>
          </label>
          <button type="submit" className={BTN} disabled={busy}>
            <ArrowRightLeft size={16} aria-hidden="true" /> {t('Read Readarr')}
          </button>
        </form>
        <form className={`${CARD} space-y-3`} onSubmit={upload}>
          <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{t('Or use a copy of its database')}</h3>
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            {t('For a Readarr that no longer runs: {file} from its config folder. Bindarr reads the copy and deletes it afterwards.', { file: <code>readarr.db</code> })}
          </p>
          <input type="file" accept=".db" aria-label={t('{file} file', { file: 'readarr.db' })} onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="block w-full text-sm text-zinc-700 dark:text-zinc-300" />
          <button type="submit" className={BTN} disabled={busy || !file}>
            <Upload size={16} aria-hidden="true" /> {t('Read the file')}
          </button>
        </form>
      </div>
    </>
  );
}

function optionsOf(state) {
  const o = state.options || {};
  return {
    kind: o.kind || state.kind_guess || 'ebook',
    path_from: o.path_from || '',
    path_to: o.path_to || '',
    profile_id: o.profile_id ?? null,
    hold_searches: o.hold_searches ?? true,
    folders: o.folders ?? true,
  };
}

function Review({ state, onChanged, onConfirmed }) {
  const [opts, setOpts] = useState(() => optionsOf(state));
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const f = state.found;
  const set = (k, v) => { setOpts((o) => ({ ...o, [k]: v })); setStale(true); };

  async function update() {
    setBusy(true);
    try {
      onChanged(await postJSON('/moving-over/readarr/preview', opts));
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
        ? t('Bindarr backs up its database first. Readarr isn’t changed, and no file is moved. Books brought over wait until you let Bindarr search for them.')
        : t('Bindarr backs up its database first. Readarr isn’t changed, and no file is moved. Bindarr starts searching for the missing books.'),
      action: t('Bring them over'),
    });
    if (!ok) return;
    setBusy(true);
    try {
      await postJSON('/moving-over/readarr/confirm', opts);
      onConfirmed();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function startAgain() {
    try { await postJSON('/moving-over/readarr/reset'); onConfirmed(); } catch (e) { toastError(e); }
  }

  return (
    <div className="space-y-6">
      <p className="text-sm text-zinc-700 dark:text-zinc-300">
        {state.version
          ? t('Found in Readarr {version}: {authors} authors, {books} books, {files} book files, {folders} root folders and {profiles} quality profiles.', { version: state.version, authors: f.authors, books: f.books, files: f.files, folders: f.folders, profiles: f.profiles })
          : t('Found: {authors} authors, {books} books, {files} book files, {folders} root folders and {profiles} quality profiles.', { authors: f.authors, books: f.books, files: f.files, folders: f.folders, profiles: f.profiles })}
      </p>

      <div className={`${CARD} space-y-4`}>
        <h3 className="font-medium text-zinc-900 dark:text-zinc-100">{t('Choices')}</h3>
        <fieldset>
          <legend className="text-sm text-zinc-700 dark:text-zinc-300">{t('This Readarr holds')}</legend>
          <div className="mt-1 flex gap-4 text-sm">
            {[['ebook', t('Ebooks')], ['audiobook', t('Audiobooks')]].map(([v, label]) => (
              <label key={v} className="flex items-center gap-2">
                <input type="radio" name="kind" checked={opts.kind === v} onChange={() => set('kind', v)} /> {label}
              </label>
            ))}
          </div>
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {t('Guessed from its files: {kind}. With two Readarrs, bring each in its own run.', { kind: state.kind_guess === 'audiobook' ? t('audiobooks') : t('ebooks') })}
          </p>
        </fieldset>
        <div className="grid gap-3 md:grid-cols-2">
          <label className="block text-sm text-zinc-700 dark:text-zinc-300">
            {t('Readarr’s path')}
            <input className={`${INPUT} mt-1`} value={opts.path_from} onChange={(e) => set('path_from', e.target.value)}
              placeholder="/books" />
          </label>
          <label className="block text-sm text-zinc-700 dark:text-zinc-300">
            {t('…is this path for Bindarr')}
            <input className={`${INPUT} mt-1`} value={opts.path_to} onChange={(e) => set('path_to', e.target.value)}
              placeholder="/library" />
          </label>
          <p className="md:col-span-2 -mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {t('Only needed when the two apps see the same folder under different names (two containers, say).')}
          </p>
        </div>
        <label className="block text-sm text-zinc-700 dark:text-zinc-300">
          {t('Quality')}
          <select className={`${INPUT} mt-1`} value={opts.profile_id ?? ''}
            onChange={(e) => set('profile_id', e.target.value === '' ? null : Number(e.target.value))}>
            <option value="">{t('Keep Bindarr’s')}</option>
            {(state.profiles || []).map((p) => (
              <option key={p.id} value={p.id}>{t('Use Readarr’s “{name}” ({formats})', { name: p.name, formats: p.order.join(', ') || t('nothing allowed') })}</option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
          <input type="checkbox" checked={opts.folders} onChange={(e) => set('folders', e.target.checked)} />
          {t('Add Readarr’s root folders as library folders')}
        </label>
        <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
          <input type="checkbox" checked={!opts.hold_searches} onChange={(e) => set('hold_searches', !e.target.checked)} />
          {t('Let Bindarr search for the missing books straight away')}
        </label>
        <button type="button" className={QUIET} onClick={update} disabled={busy}>{t('Update the preview')}</button>
      </div>

      <Preview plan={state.plan} stale={stale} />

      <div className="flex flex-wrap gap-3">
        <button type="button" className={BTN} onClick={confirm} disabled={busy || stale}>{t('Bring them over')}</button>
        <button type="button" className={QUIET} onClick={startAgain} disabled={busy}>{t('Start again')}</button>
        {stale && <span className="self-center text-sm text-amber-700 dark:text-amber-300">{t('Update the preview first.')}</span>}
      </div>
    </div>
  );
}

function Preview({ plan, stale, done = false }) {
  if (!plan) return null;
  const counts = { added: plan.authors_new, matched: plan.authors_matched };
  const books = { added: plan.books_new, matched: plan.books_matched, gain: plan.books_gain_format };
  const files = { count: plan.files_recorded, known: plan.files_known };
  const profile = plan.profile;
  const profileFormats = profile ? profile.format_order.join(', ') : '';
  const rows = [
    [t('Authors'), done
      ? t('{added} added, {matched} already in Bindarr', counts)
      : t('{added} to add, {matched} already in Bindarr', counts)],
    [t('Books'), done
      ? t('{added} added, {matched} already in Bindarr ({gain} of them gain this format)', books)
      : t('{added} to add, {matched} already in Bindarr ({gain} of them gain this format)', books)],
    [t('Book files'), done
      ? t('{count} recorded where they are, {known} already recorded', files)
      : t('{count} to record where they are, {known} already recorded', files)],
    [t('Library folders'), plan.folders_new.length ? plan.folders_new.join(', ') : t('none to add')],
    [t('Quality'), profile
      ? (profile.cutoff
        ? t('{name}: {formats}, good enough at {cutoff}', { name: profile.name, formats: profileFormats, cutoff: profile.cutoff })
        : `${profile.name}: ${profileFormats}`)
      : t('Bindarr’s stays')],
    [t('Waiting for your go-ahead'), plan.held
      ? (plan.books_gain_format
        ? tp(plan.held,
          '{n} book: Bindarr won’t search for it until you say so. That includes {gain} already in Bindarr that gain this format: their other formats wait too.',
          '{n} books: Bindarr won’t search for them until you say so. That includes {gain} already in Bindarr that gain this format: their other formats wait too.',
          { gain: plan.books_gain_format })
        : tp(plan.held,
          '{n} book: Bindarr won’t search for it until you say so.',
          '{n} books: Bindarr won’t search for them until you say so.'))
      : t('none')],
    [t('Can’t come across'), `${plan.left_out_count}`],
  ];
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
          <summary className="cursor-pointer text-zinc-700 dark:text-zinc-300">{t('Books to add (first {count})', { count: plan.sample.length })}</summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left">
              <thead className="text-xs text-zinc-500 dark:text-zinc-400">
                <tr><th className="py-1 pr-3">{t('Title')}</th><th className="py-1 pr-3">{t('Author')}</th><th className="py-1 pr-3">{t('Monitored')}</th><th className="py-1">{t('Files')}</th></tr>
              </thead>
              <tbody>
                {plan.sample.map((b, i) => (
                  <tr key={i} className="border-t border-zinc-100 dark:border-zinc-800">
                    <td className="py-1 pr-3">{b.title}</td><td className="py-1 pr-3">{b.author}</td>
                    <td className="py-1 pr-3">{b.monitored ? t('Yes') : t('No')}</td><td className="py-1">{b.files}</td>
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

function Done({ state, onReset }) {
  async function startAgain() {
    try { await postJSON('/moving-over/readarr/reset'); onReset(); } catch (e) { toastError(e); }
  }
  return (
    <div className="space-y-4">
      <p className="text-sm text-teal-800 dark:text-teal-300" role="status">{t('Done. Bindarr’s database was backed up first.')}</p>
      <Preview plan={state.plan} done />
      <div className="flex flex-wrap gap-3">
        {state.plan?.left_out_count > 0 && (
          <button type="button" className={QUIET}
            onClick={() => downloadFile('/moving-over/readarr/left-out.csv', 'readarr-not-brought.csv').catch(toastError)}>
            <Download size={16} aria-hidden="true" /> {t('Save the list of what didn’t come across')}
          </button>
        )}
        <button type="button" className={QUIET} onClick={startAgain}>{t('Bring over another Readarr')}</button>
      </div>
    </div>
  );
}
