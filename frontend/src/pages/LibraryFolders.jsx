import { useCallback, useEffect, useState } from 'react';
import { HardDrive, Lock, Plus, ScanSearch, Trash2 } from 'lucide-react';
import { Link } from 'react-router';

import { del, getJSON, patchJSON, postJSON, putJSON } from '../api.js';
import { ErrorCard, Loading } from '../components/states.jsx';
import { confirmAction, toast, toastError } from '../feedback.js';
import { KIND_LABELS } from '../folders.js';
import { formatBytes } from '../format.js';
import { N, t } from '../i18n.js';
import { Section } from './Settings.jsx';

// Settings > Library folders (like Radarr's root folders). Each change here
// saves straight away, like a connection card's dialog: nothing on this page
// waits for Save changes. Bindarr never moves, renames or deletes files
// because of anything here.


// The toast after a kind's folder changes, one whole sentence per kind.
const NEW_GO_TO = {
  ebook: N('New ebooks go to {folder}'),
  audiobook: N('New audiobooks go to {folder}'),
  comic: N('New comics go to {folder}'),
  manga: N('New manga go to {folder}'),
  magazine: N('New magazines go to {folder}'),
};

const INPUT =
  'w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100';

export default function LibraryFolders() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let live = true;
    getJSON('/library-folders')
      .then((r) => { if (live) { setData(r); setError(null); } })
      .catch((e) => { if (live) setError(e); });
    return () => { live = false; };
  }, [version]);

  if (error) return <ErrorCard error={error} onRetry={reload} title={t('Couldn’t load the library folders.')} />;
  if (!data) return <Loading shape="rows" count={2} label={t('Loading library folders')} />;

  return (
    <div className="space-y-8">
      <Section title={t('Library folders')}>
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          {t('The folders that hold your books. New books go to the folder chosen for the book, its series or its author, otherwise to the folder for its kind below. Changing a choice never moves files that are already there.')}
        </p>
        <ul className="space-y-3">
          {data.folders.map((f) => (
            <FolderRow key={f.id} folder={f} onChanged={reload} />
          ))}
        </ul>
        <AddFolder onAdded={reload} />
      </Section>
      <Defaults folders={data.folders} defaults={data.defaults} onChanged={reload} />
    </div>
  );
}

function SpaceBar({ free, total }) {
  if (free == null || !total) return <span className="text-xs text-zinc-500 dark:text-zinc-400">{t('Space unknown')}</span>;
  const used = Math.min(100, Math.max(0, Math.round(((total - free) / total) * 100)));
  return (
    <div className="space-y-1">
      <div className="h-1.5 w-full rounded-full bg-zinc-200 dark:bg-zinc-800" aria-hidden="true">
        <div className={`h-1.5 rounded-full ${used > 90 ? 'bg-red-500' : 'bg-teal-600'}`} style={{ width: `${used}%` }} />
      </div>
      <p className="text-xs text-zinc-600 dark:text-zinc-400">
        {t('{free} free of {total}', { free: formatBytes(free), total: formatBytes(total) })}
      </p>
    </div>
  );
}

function FolderRow({ folder, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState(folder.name);
  const main = folder.id === 1;

  async function save(body, done) {
    setBusy(true);
    try {
      await patchJSON(`/library-folders/${folder.id}`, body);
      toast(done);
      onChanged();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    const ok = await confirmAction({
      title: t('Remove “{name}”?', { name: folder.name }),
      body: t('Bindarr stops using this folder. Nothing in it is moved or deleted.'),
      action: t('Remove folder'),
    });
    if (!ok) return;
    setBusy(true);
    try {
      await del(`/library-folders/${folder.id}`);
      toast(t('Folder removed'));
      onChanged();
    } catch (e) {
      toastError(e);
      setBusy(false);
    }
  }

  return (
    <li className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
      <div className="flex flex-wrap items-start gap-3">
        <HardDrive size={20} aria-hidden="true" className="mt-1 shrink-0 text-zinc-500" />
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <label className="sr-only" htmlFor={`folder-name-${folder.id}`}>{t('Name')}</label>
            <input
              id={`folder-name-${folder.id}`}
              value={name}
              onChange={(e) => setName(e.target.value)}
              onBlur={() => name.trim() && name.trim() !== folder.name && save({ name: name.trim() }, t('Folder renamed'))}
              className="min-w-0 rounded-sm border border-transparent bg-transparent px-1 font-medium text-zinc-900 hover:border-zinc-300 focus:border-zinc-400 dark:text-zinc-100 dark:hover:border-zinc-700"
            />
            <span
              className={`rounded-sm px-1.5 py-0.5 text-xs ${
                folder.online
                  ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/50 dark:text-teal-300'
                  : 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300'
              }`}
            >
              {folder.online ? t('Online') : t('Offline')}
            </span>
            {folder.read_only && (
              <span className="inline-flex items-center gap-1 rounded-sm bg-zinc-100 px-1.5 py-0.5 text-xs text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300">
                <Lock size={12} aria-hidden="true" /> {t('Read-only')}
              </span>
            )}
            {folder.default_for?.map((k) => (
              <span key={k} className="rounded-sm bg-zinc-100 px-1.5 py-0.5 text-xs text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                {t(KIND_LABELS[k])}
              </span>
            ))}
          </div>
          <p className="break-all font-mono text-xs text-zinc-600 dark:text-zinc-400">
            {folder.path}
            {folder.from_env && <span className="font-sans"> {t('(the main folder; {setting} changes it)', { setting: 'BINDARR_LIBRARY_DIR' })}</span>}
          </p>
          {!folder.online && (
            <p className="text-xs text-amber-800 dark:text-amber-300">
              {t('Bindarr can’t reach this folder. Its books aren’t treated as missing, and nothing is changed or downloaded again for them until it’s back.')}
            </p>
          )}
          <SpaceBar free={folder.free_bytes} total={folder.total_bytes} />
        </div>
        <div className="flex shrink-0 flex-col items-end gap-2">
          <Link
            to={`/settings/folders/${folder.id}/scan`}
            className="inline-flex items-center gap-1 text-sm text-teal-700 underline underline-offset-2 dark:text-teal-300"
          >
            <ScanSearch size={14} aria-hidden="true" /> {t('Scan')}
          </Link>
          {!main && (
            <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
              <input
                type="checkbox"
                checked={folder.read_only}
                disabled={busy}
                onChange={(e) => save({ read_only: e.target.checked }, e.target.checked ? t('Folder is read-only') : t('Folder is writable'))}
                className="accent-teal-600"
              />
              {t('Read-only')}
            </label>
          )}
          {!main && (
            <button
              type="button"
              onClick={remove}
              disabled={busy}
              className="inline-flex items-center gap-1 text-sm text-red-700 hover:underline disabled:opacity-50 dark:text-red-400"
            >
              <Trash2 size={14} aria-hidden="true" /> {t('Remove')}
            </button>
          )}
        </div>
      </div>
      {folder.read_only && (
        <p className="mt-2 text-xs text-zinc-600 dark:text-zinc-400">
          {t('Bindarr reads this folder but never writes, renames or deletes anything in it. Upgrades of its books go to a writable folder.')}
        </p>
      )}
    </li>
  );
}

function AddFolder({ onAdded }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [path, setPath] = useState('');
  const [readOnly, setReadOnly] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    try {
      await postJSON('/library-folders', { name: name.trim(), path: path.trim(), read_only: readOnly });
      toast(t('Folder added'));
      setName('');
      setPath('');
      setReadOnly(false);
      setOpen(false);
      onAdded();
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1.5 rounded-md border border-dashed border-zinc-300 px-3 py-2 text-sm text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
      >
        <Plus size={16} aria-hidden="true" /> {t('Add folder')}
      </button>
    );
  }
  return (
    <form onSubmit={submit} className="space-y-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-800" aria-label={t('Add folder')}>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block space-y-1 text-sm text-zinc-700 dark:text-zinc-300">
          <span>{t('Name')}</span>
          <input required value={name} onChange={(e) => setName(e.target.value)} placeholder={t('Second NAS')} className={INPUT} />
        </label>
        <label className="block space-y-1 text-sm text-zinc-700 dark:text-zinc-300">
          <span>{t('Path')}</span>
          <input required value={path} onChange={(e) => setPath(e.target.value)} placeholder="/books2" className={`${INPUT} font-mono`} />
        </label>
      </div>
      <p className="text-xs text-zinc-600 dark:text-zinc-400">
        {t('The folder as Bindarr sees it. In Docker that’s the path inside the container, so add the volume first.')}
      </p>
      <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
        <input type="checkbox" checked={readOnly} onChange={(e) => setReadOnly(e.target.checked)} className="accent-teal-600" />
        {t('Read-only: Bindarr reads it but never writes there')}
      </label>
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className="rounded-md bg-teal-600 px-3 py-1.5 text-sm text-white hover:bg-teal-700 disabled:opacity-50">
          {busy ? t('Adding…') : t('Add folder')}
        </button>
        <button type="button" onClick={() => setOpen(false)} className="rounded-md px-3 py-1.5 text-sm text-zinc-700 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800">
          {t('Cancel')}
        </button>
      </div>
    </form>
  );
}

function Defaults({ folders, defaults, onChanged }) {
  const writable = folders.filter((f) => !f.read_only);
  async function choose(kind, id) {
    try {
      await putJSON('/library-folders/defaults', { [kind]: Number(id) });
      toast(t(NEW_GO_TO[kind], { folder: folders.find((f) => f.id === Number(id))?.name }));
      onChanged();
    } catch (e) {
      toastError(e);
    }
  }
  return (
    <Section title={t('Where new books go')}>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">
        {t('For each kind, the folder new books go to when nothing more specific is chosen.')}
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        {Object.entries(KIND_LABELS).map(([kind, label]) => (
          <label key={kind} className="flex items-center justify-between gap-3 text-sm text-zinc-700 dark:text-zinc-300">
            <span>{t(label)}</span>
            <select
              value={defaults[kind]}
              onChange={(e) => choose(kind, e.target.value)}
              disabled={writable.length < 2}
              className="rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-950"
            >
              {writable.map((f) => (
                <option key={f.id} value={f.id}>{f.name}</option>
              ))}
            </select>
          </label>
        ))}
      </div>
    </Section>
  );
}
