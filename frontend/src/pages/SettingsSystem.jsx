import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { del, downloadFile, getJSON, postForm, postJSON } from '../api.js';
import { formatBytes, timeAgo } from '../format.js';
import { N, labels, t } from '../i18n.js';
import { confirmAction, toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { Section, useSettings } from './Settings.jsx';
import { CircleCheck, CircleX, TriangleAlert } from 'lucide-react';

// System > Backup and System > Status.

const REASON_LABEL = labels({
  manual: N('Manual'),
  scheduled: N('Scheduled'),
  'before-restore': N('Before a restore'),
  'before-upgrade': N('Before an upgrade'),
});

const btn =
  'px-3 py-1.5 rounded-md text-sm font-medium border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-40 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
const btnPrimary =
  'px-3 py-1.5 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-600 dark:hover:bg-teal-700';
const btnWarn =
  'px-3 py-1.5 rounded-md text-sm font-medium bg-amber-700 text-white hover:bg-amber-800 disabled:opacity-40';

function when(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

// ---- Backups -----------------------------------------------------------------

export function BackupsTab() {
  const { view, save } = useSettings();
  // null until the first answer: placeholders, not "No backups yet".
  const [info, setInfo] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [busy, setBusy] = useState(null); // 'backup' | 'restore' | 'delete' | 'upload'
  const [fileError, setFileError] = useState(null);
  const [staged, setStaged] = useState(null);
  const [restarting, setRestarting] = useState(false);
  const [keepDraft, setKeepDraft] = useState(String(view.auto_backup_keep_count));
  const fileRef = useRef(null);

  useEffect(() => { setKeepDraft(String(view.auto_backup_keep_count)); }, [view.auto_backup_keep_count]);

  // A failed first load shows the error card; a failed reload keeps the
  // list on screen and says so in a toast.
  async function load() {
    try {
      setInfo(await getJSON('/system/db/backups'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }
  useEffect(() => { load(); }, []);

  function retryLoad() {
    setLoadError(null);
    load();
  }

  async function act(kind, fn, done) {
    setBusy(kind);
    try {
      await fn();
      if (done) toast(done);
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(null);
    }
  }

  const backUpNow = () => act('backup', () => postJSON('/system/db/backups/run', {}), t('Backup made'));

  async function askDelete(name) {
    const ok = await confirmAction({
      title: t('Delete this backup?'),
      body: t('The backup file is deleted for good.'),
      detail: name,
      action: t('Delete backup'),
    });
    if (ok) act('delete', () => del(`/system/db/backups/${encodeURIComponent(name)}`), t('Backup deleted'));
  }

  async function askRestore(name) {
    const ok = await confirmAction({
      title: t('Restore this backup?'),
      body:
        t('The current database is replaced by this backup when Bindarr restarts. Bindarr backs up the current one first. Anything changed since this backup is lost.'),
      detail: name,
      action: t('Restore backup'),
    });
    if (ok) {
      act('restore', async () =>
        setStaged(await postJSON(`/system/db/backups/${encodeURIComponent(name)}/restore`, {})),
      );
    }
  }

  async function askUpload() {
    const file = fileRef.current?.files?.[0];
    if (!file) {
      setFileError(t('Choose a backup file first.'));
      return;
    }
    setFileError(null);
    const ok = await confirmAction({
      title: t('Restore from this file?'),
      body:
        t('The current database is replaced by this file when Bindarr restarts. Bindarr backs up the current one first.'),
      detail: file.name,
      action: t('Restore file'),
    });
    if (!ok) return;
    act('upload', async () => {
      const form = new FormData();
      form.append('file', file);
      setStaged(await postForm('/system/db/restore', form));
      if (fileRef.current) fileRef.current.value = '';
    });
  }

  async function restartNow() {
    setRestarting(true);
    try {
      await postJSON('/system/restart', {});
    } catch (e) {
      toastError(e);
      setRestarting(false);
    }
  }

  function commitKeep() {
    const n = parseInt(keepDraft, 10);
    if (Number.isNaN(n) || n === view.auto_backup_keep_count) {
      setKeepDraft(String(view.auto_backup_keep_count));
      return;
    }
    save({ auto_backup_keep_count: Math.max(1, Math.min(365, n)) });
  }

  const backups = info?.backups || [];
  const pending = staged || info?.restore_pending;

  return (
    <div className="space-y-8">
      <Section title={t('Backups')}>
        <p className="text-sm text-zinc-700 dark:text-zinc-300">
          {t('A backup is Bindarr’s database: your library list, history and every setting. It never includes your books or other media.')}
        </p>
        <p className="text-sm rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
          <strong>{t('Contains your keys, keep private.')}</strong>{' '}
          {t('Backups hold your API keys, passwords and sign-in secret. Don’t share them or post them anywhere.')}
        </p>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-3 text-sm">
          <label className="flex items-center gap-2 text-zinc-700 dark:text-zinc-300">
            <input
              type="checkbox"
              checked={view.auto_backup_enabled}
              onChange={(e) => save({ auto_backup_enabled: e.target.checked })}
              className="accent-teal-600"
            />
            {t('Back up every day')}
          </label>
          <label className="flex items-center gap-2 text-zinc-700 dark:text-zinc-300">
            {t('Keep the last {count} backups', {
              count: (
                <input
                  type="number"
                  min={1}
                  max={365}
                  value={keepDraft}
                  onChange={(e) => setKeepDraft(e.target.value)}
                  onBlur={commitKeep}
                  onKeyDown={(e) => { if (e.key === 'Enter') commitKeep(); }}
                  className="w-20 px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400"
                  aria-label={t('Backups to keep')}
                />
              ),
            })}
          </label>
          <button onClick={backUpNow} disabled={!!busy} className={btnPrimary}>
            {busy === 'backup' ? t('Backing up…') : t('Back up now')}
          </button>
        </div>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Backups are kept in {folder} inside Bindarr’s data folder.', { folder: <span className="font-mono">backups</span> })}
          {info && (
            <>
              {' '}
              {t('Last backup: {when}.', {
                when: info.last_run_at ? `${when(info.last_run_at)} (${timeAgo(info.last_run_at)})` : t('none yet'),
              })}
            </>
          )}
        </p>

        {pending && (
          <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200 space-y-2">
            <p>
              {staged?.from_filename
                ? t('A restore is ready from {file}. It takes effect when Bindarr restarts.', { file: staged.from_filename })
                : t('A restore is ready. It takes effect when Bindarr restarts.')}
              {staged?.backup_before && ` ${t('The database as it was is saved as {file}.', { file: staged.backup_before })}`}
            </p>
            <div className="flex flex-wrap items-center gap-3">
              <button onClick={restartNow} disabled={restarting} className={btnWarn}>
                {restarting ? t('Restarting…') : t('Restart now')}
              </button>
              <span className="text-xs">
                {t('Docker and most NAS apps start Bindarr again by themselves. If you run it by hand, start it again yourself.')}
              </span>
            </div>
          </div>
        )}

        {loadError ? (
          <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load the backups.')} />
        ) : !info ? (
          <Loading shape="rows" count={3} label={t('Loading backups')} />
        ) : backups.length === 0 ? (
          <Empty title={t('No backups yet.')} action={{ label: t('Back up now'), onClick: backUpNow }}>
            {t('Make one now, or tick Back up every day and Bindarr makes one each night.')}
          </Empty>
        ) : (
          <ul className="divide-y divide-zinc-200 rounded-md border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
            {backups.map((b) => (
              <li key={b.filename} className="px-3 py-2 text-sm">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <span className="font-medium text-zinc-800 dark:text-zinc-200">{when(b.created_at)}</span>
                  <span className="text-zinc-600 dark:text-zinc-400 tabular-nums">{formatBytes(b.size_bytes)}</span>
                  <span className="text-zinc-600 dark:text-zinc-400">
                    {b.version ? `Bindarr ${b.version}` : t('Version unknown')}
                  </span>
                  {b.reason && (
                    <span className="text-xs px-1.5 py-0.5 rounded-sm bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300">
                      {REASON_LABEL[b.reason] || b.reason}
                    </span>
                  )}
                  <span className="ml-auto flex flex-wrap items-center gap-3">
                    <button
                      onClick={() => downloadFile(`/system/db/backups/${encodeURIComponent(b.filename)}/download`, b.filename).catch(toastError)}
                      className="text-teal-700 hover:underline dark:text-teal-400"
                    >
                      {t('Download')}
                    </button>
                    <button
                      onClick={() => askRestore(b.filename)}
                      disabled={!!busy}
                      className="text-amber-800 hover:underline disabled:opacity-40 dark:text-amber-300"
                    >
                      {t('Restore')}
                    </button>
                    <button
                      onClick={() => askDelete(b.filename)}
                      disabled={!!busy}
                      className="text-red-700 hover:underline disabled:opacity-40 dark:text-red-400"
                    >
                      {t('Delete')}
                    </button>
                  </span>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title={t('Restore from a file')}>
        <p className="text-sm text-zinc-700 dark:text-zinc-300">
          {t('Restore a backup you downloaded earlier (a {ext} file). Bindarr backs up the database as it is now first, then applies the file when it restarts.', {
            ext: <span className="font-mono">.db</span>,
          })}
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <input
            ref={fileRef}
            type="file"
            accept=".db,application/octet-stream"
            aria-label={t('Backup file')}
            onChange={() => setFileError(null)}
            className="text-sm text-zinc-700 dark:text-zinc-300 file:mr-2 file:px-2 file:py-1 file:rounded-sm file:border file:border-zinc-300 file:text-sm file:bg-white dark:file:bg-zinc-900 dark:file:border-zinc-700 dark:file:text-zinc-200"
          />
          <button className={btn} disabled={!!busy} onClick={askUpload}>
            {busy === 'upload' ? t('Uploading…') : t('Restore this file…')}
          </button>
        </div>
        {fileError && <p className="text-sm text-red-700 dark:text-red-400">{fileError}</p>}
      </Section>
    </div>
  );
}

// ---- Status ------------------------------------------------------------------

const LOOP_LABEL = labels({
  watcher: N('Download check'),
  grab: N('Automatic search'),
  discovery: N('New books from authors and series'),
  rescan: N('Metadata refresh'),
  lists: N('Reading lists'),
});

export function StatusTab() {
  const { view, save } = useSettings();
  const [data, setData] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [checking, setChecking] = useState(false);

  // A failed first load shows the error card; a failed reload keeps the
  // page on screen and says so in a toast.
  async function load() {
    try {
      setData(await getJSON('/system/checks'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }
  useEffect(() => { load(); }, []);

  function retryLoad() {
    setLoadError(null);
    load();
  }

  async function checkNow() {
    setChecking(true);
    try {
      await postJSON('/system/update/check', {});
      await load();
    } catch (e) {
      toastError(e);
    } finally {
      setChecking(false);
    }
  }

  if (loadError) return <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load the status checks.')} />;
  if (!data) return <Loading shape="form" label={t('Loading status')} />;

  const failing = data.checks.filter((c) => !c.ok);
  const up = data.update;

  return (
    <div className="space-y-8">
      <Section title={t('Version')}>
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm">
          <span className="font-medium text-zinc-900 dark:text-zinc-100">Bindarr {data.version}</span>
          {up.update_available ? (
            <span className="text-teal-800 dark:text-teal-300">
              {t('Bindarr {version} is out.', { version: up.latest })}{' '}
              <Link to="/system/updates" className="underline">{t('What’s new')}</Link>
            </span>
          ) : (
            <Link to="/system/updates" className="text-zinc-600 underline dark:text-zinc-400">
              {up.latest ? t('Up to date. See what changed') : t('See what changed')}
            </Link>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
          <label className="flex items-center gap-2 text-zinc-700 dark:text-zinc-300">
            <input
              type="checkbox"
              checked={view.update_check_enabled}
              onChange={(e) => save({ update_check_enabled: e.target.checked })}
              className="accent-teal-600"
            />
            {t('Check for new versions every day')}
          </label>
          <button onClick={checkNow} disabled={checking} className={btn}>
            {checking ? t('Checking…') : t('Check now')}
          </button>
        </div>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('The check asks GitHub for the latest full release and sends nothing about your install. Test versions are never offered.')}
          {up.checked_at && ` ${t('Last checked {when}.', { when: when(up.checked_at) })}`}
          {up.error && ` ${up.error}`}
        </p>
      </Section>

      <Section title={t('Checks')}>
        {failing.length === 0 ? (
          <p className="flex items-center gap-1.5 text-sm text-teal-800 dark:text-teal-300"><CircleCheck size={16} aria-hidden="true" /> {t('All checks pass.')}</p>
        ) : null}
        <ul className="space-y-2">
          {data.checks.map((c) => (
            <li key={c.id} className="flex flex-wrap items-baseline gap-x-3 text-sm">
              <span
                className={
                  c.ok
                    ? 'text-teal-700 dark:text-teal-400'
                    : c.level === 'fail'
                      ? 'text-red-700 dark:text-red-400'
                      : 'text-amber-800 dark:text-amber-300'
                }
                aria-hidden
              >
                {c.ok ? <CircleCheck size={14} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> : c.level === 'fail' ? <CircleX size={14} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" /> : <TriangleAlert size={14} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" />}
              </span>
              <span className="text-zinc-800 dark:text-zinc-200">{c.label}</span>
              {!c.ok && c.detail && <span className="text-zinc-600 dark:text-zinc-400">{c.detail}</span>}
              {!c.ok && c.link && (
                <Link to={c.link} className="text-teal-700 underline underline-offset-2 dark:text-teal-400">{t('Open Settings > Metadata')}</Link>
              )}
            </li>
          ))}
        </ul>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('Connections to Prowlarr and your download client are checked on the {dashboard}. Uptime monitors can use {path}, which needs no sign-in and answers only ok or fail.', {
            dashboard: <Link to="/dashboard" className="text-teal-700 underline underline-offset-2 dark:text-teal-400">{t('dashboard')}</Link>,
            path: <span className="font-mono">/api/health</span>,
          })}
        </p>
      </Section>

      <Section title={t('Database and backups')}>
        <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-zinc-500 dark:text-zinc-400">{t('Size')}</dt>
          <dd className="text-zinc-800 dark:text-zinc-200 tabular-nums">{formatBytes(data.db.size_bytes)}</dd>
          <dt className="text-zinc-500 dark:text-zinc-400">{t('Schema')}</dt>
          <dd className="text-zinc-800 dark:text-zinc-200">
            {t('version {version} of {latest}', { version: data.db.schema_version, latest: data.db.latest })}
          </dd>
          <dt className="text-zinc-500 dark:text-zinc-400">{t('Last backup')}</dt>
          <dd className="text-zinc-800 dark:text-zinc-200">
            {data.backup.last ? `${when(data.backup.last.created_at)} (${timeAgo(data.backup.last.created_at)})` : t('None yet')}
            {' · '}
            <Link to="/system/backup" className="text-teal-700 underline underline-offset-2 dark:text-teal-400">{t('Backups')}</Link>
          </dd>
        </dl>
      </Section>

      <Section title={t('Next jobs')}>
        <ul className="space-y-1 text-sm">
          {Object.entries(data.loops).map(([name, s]) => (
            <li key={name} className="flex flex-wrap gap-x-3">
              <span className="text-zinc-800 dark:text-zinc-200 min-w-48">{LOOP_LABEL[name] || name}</span>
              <span className="text-zinc-600 dark:text-zinc-400">
                {s.paused ? t('Paused') : s.next_run_at ? t('next {when}', { when: when(s.next_run_at) }) : t('not run yet')}
                {s.last_run_at && ` · ${t('last {when}', { when: timeAgo(s.last_run_at) })}`}
              </span>
            </li>
          ))}
        </ul>
        <Link to="/system/tasks" className="text-sm text-teal-700 underline underline-offset-2 dark:text-teal-400">
          {t('Change schedules')}
        </Link>
      </Section>
    </div>
  );
}
