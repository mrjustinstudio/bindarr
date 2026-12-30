import { useCallback, useEffect, useRef, useState } from 'react';
import { del, downloadFile, getJSON } from '../api.js';
import { confirmAction, toast, toastError } from '../feedback.js';
import { formatBytes } from '../format.js';
import { Bone, Empty, ErrorCard, Loading } from '../components/states.jsx';
import { N, t, tp } from '../i18n.js';

// Minimum level shown. Blank = everything Bindarr kept, DEBUG included.
export const LEVEL_OPTIONS = [
  { value: '', label: N('All levels') },
  { value: 'INFO', label: N('Info and up') },
  { value: 'WARNING', label: N('Warnings and errors') },
  { value: 'ERROR', label: N('Errors only') },
];

const LEVEL_CLS = {
  DEBUG: 'text-zinc-600 bg-zinc-100 dark:text-zinc-400 dark:bg-zinc-800',
  INFO: 'text-sky-800 bg-sky-100 dark:text-sky-300 dark:bg-sky-900/40',
  WARNING: 'text-amber-800 bg-amber-100 dark:text-amber-300 dark:bg-amber-900/40',
  ERROR: 'text-red-800 bg-red-100 dark:text-red-300 dark:bg-red-900/40',
  CRITICAL: 'text-white bg-red-700 dark:bg-red-600',
};

const PAGE = 200;
const REFRESH_MS = 5000;

export function levelClass(level) {
  return LEVEL_CLS[level] || LEVEL_CLS.DEBUG;
}

// "bindarr.services.grab_sweep" -> "grab_sweep"; uvicorn's own loggers
// keep their name ("uvicorn.error").
export function shortLogger(name) {
  if (!name) return '';
  if (name.startsWith('bindarr.')) {
    const parts = name.split('.');
    return parts[parts.length - 1];
  }
  return name;
}

export function logsQuery({ level, q, beforeId, limit = PAGE }) {
  const p = new URLSearchParams();
  if (level) p.set('level', level);
  if (q && q.trim()) p.set('q', q.trim());
  if (beforeId) p.set('before_id', String(beforeId));
  p.set('limit', String(limit));
  return `/system/logs?${p.toString()}`;
}

function formatTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const sameDay = d.toDateString() === new Date().toDateString();
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  return sameDay ? time : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`;
}

export default function Logs() {
  // The System shell sets the page title.
  const [level, setLevel] = useState('INFO');
  const [q, setQ] = useState('');
  const [query, setQuery] = useState('');
  // null until the first answer: placeholders, not "No log lines yet".
  const [rows, setRows] = useState(null);
  const [meta, setMeta] = useState(null);
  const [hasMore, setHasMore] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [live, setLive] = useState(true);
  const [open, setOpen] = useState(() => new Set());
  const [files, setFiles] = useState(null);
  const [filesError, setFilesError] = useState(null);
  const reqRef = useRef(0);
  // loaded: the first answer came. toasted: this outage was already said
  // once, so live mode doesn't toast every 5 seconds.
  const state = useRef({ loaded: false, toasted: false });

  // Debounce the search box so each keystroke doesn't hit the API.
  useEffect(() => {
    const timer = setTimeout(() => setQuery(q), 300);
    return () => clearTimeout(timer);
  }, [q]);

  const load = useCallback(async () => {
    const req = ++reqRef.current;
    setLoading(true);
    try {
      const body = await getJSON(logsQuery({ level, q: query }));
      if (req !== reqRef.current) return;
      setRows(body.entries);
      setHasMore(body.has_more);
      setMeta(body);
      setLoadError(null);
      state.current = { loaded: true, toasted: false };
    } catch (e) {
      if (req !== reqRef.current) return;
      // A failed reload keeps the lines on screen. Offline is the
      // connection banner's job.
      if (!state.current.loaded) setLoadError(e);
      else if (e?.kind !== 'offline' && !state.current.toasted) {
        state.current = { ...state.current, toasted: true };
        toastError(e);
      }
    } finally {
      if (req === reqRef.current) setLoading(false);
    }
  }, [level, query]);

  useEffect(() => {
    load();
  }, [load]);

  // Live mode re-reads the newest page every few seconds. It pauses
  // once older pages are loaded so the list doesn't jump while reading.
  const pagedBack = (rows?.length || 0) > PAGE;
  useEffect(() => {
    if (!live || pagedBack) return undefined;
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') load();
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [live, pagedBack, load]);

  const loadFiles = useCallback(() => {
    getJSON('/system/logs/files')
      .then((f) => {
        setFiles(f);
        setFilesError(null);
      })
      .catch(setFilesError);
  }, []);

  useEffect(() => {
    loadFiles();
  }, [loadFiles]);

  function retryLoad() {
    setLoadError(null);
    load();
  }

  function clearFilter() {
    setLevel('');
    setQ('');
    setQuery('');
  }

  async function loadOlder() {
    if (!rows?.length) return;
    try {
      const body = await getJSON(
        logsQuery({ level, q: query, beforeId: rows[rows.length - 1].id }),
      );
      setRows((prev) => [...(prev || []), ...body.entries]);
      setHasMore(body.has_more);
    } catch (e) {
      toastError(e);
    }
  }

  async function clearList() {
    const ok = await confirmAction({
      title: t('Clear the log list?'),
      body: t('The lines on this page are emptied. The log files are kept.'),
      action: t('Clear list'),
    });
    if (!ok) return;
    try {
      await del('/system/logs');
      setOpen(new Set());
      toast(t('Log list cleared'));
      await load();
    } catch (e) {
      toastError(e);
    }
  }

  function toggle(id) {
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const counts = meta?.counts || {};
  const problems = (counts.ERROR || 0) + (counts.CRITICAL || 0);

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-3">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Logs')}</h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              {t('What Bindarr has been doing, newest first. API keys, passwords and passkeys are hidden.')}
            </p>
          </div>
          {meta && (
            <div className="flex items-center gap-1.5 text-xs">
              <span className={`px-2 py-0.5 rounded-full ${levelClass('ERROR')}`}>
                {tp(problems, '{n} error', '{n} errors')}
              </span>
              <span className={`px-2 py-0.5 rounded-full ${levelClass('WARNING')}`}>
                {tp(counts.WARNING || 0, '{n} warning', '{n} warnings')}
              </span>
              <span className="text-zinc-500 dark:text-zinc-400 tabular-nums">
                {t('{kept} of last {capacity} kept', { kept: meta.kept.toLocaleString(), capacity: meta.capacity.toLocaleString() })}
              </span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={level}
            onChange={(e) => setLevel(e.target.value)}
            aria-label={t('Minimum level')}
            className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100"
          >
            {LEVEL_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {t(o.label)}
              </option>
            ))}
          </select>
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t('Search messages')}
            aria-label={t('Search messages')}
            className="flex-1 min-w-[min(12rem,100%)] px-2 py-1 rounded-sm bg-white border border-zinc-300 text-sm text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100"
          />
          <label className="flex items-center gap-1.5 text-sm text-zinc-700 dark:text-zinc-300">
            <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} />
            {t('Live')}
          </label>
          <button
            onClick={load}
            disabled={loading}
            className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {t('Refresh')}
          </button>
          <button
            onClick={clearList}
            title={t('Empties this list. Log files are kept.')}
            className="text-xs px-3 py-1.5 rounded-sm text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
          >
            {t('Clear')}
          </button>
        </div>
      </div>

      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load the logs.')} />
      ) : rows === null ? (
        <Loading shape="rows" count={8} label={t('Loading logs')} />
      ) : rows.length === 0 ? (
        query || level ? (
          <Empty compact title={t('No log lines match this filter.')} action={{ label: t('Clear the filter'), onClick: clearFilter }} />
        ) : (
          <Empty title={t('No log lines yet.')}>{t('Bindarr writes here as it works: searches, grabs, imports and problems.')}</Empty>
        )
      ) : (
      <div className="rounded-lg border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900 overflow-hidden">
        <ul className="divide-y divide-zinc-100 dark:divide-zinc-800 font-mono text-xs">
          {rows.map((r) => (
            <li key={r.id} className="px-3 py-1.5">
              <div className="flex items-start gap-2">
                <span className="shrink-0 w-28 text-zinc-500 dark:text-zinc-400 tabular-nums" title={r.time}>
                  {formatTime(r.time)}
                </span>
                <span className={`shrink-0 w-16 text-center rounded-sm px-1 ${levelClass(r.level)}`}>
                  {r.level === 'WARNING' ? 'WARN' : r.level}
                </span>
                <span
                  className="shrink-0 w-28 truncate text-zinc-500 dark:text-zinc-400"
                  title={r.logger}
                >
                  {shortLogger(r.logger)}
                </span>
                <span className="flex-1 min-w-0 whitespace-pre-wrap break-words text-zinc-900 dark:text-zinc-100">
                  {r.message}
                </span>
                {r.exception && (
                  <button
                    onClick={() => toggle(r.id)}
                    className="shrink-0 text-teal-700 hover:text-teal-900 dark:text-teal-300 dark:hover:text-teal-100"
                  >
                    {open.has(r.id) ? t('Hide details') : t('Details')}
                  </button>
                )}
              </div>
              {r.exception && open.has(r.id) && (
                <pre className="mt-1.5 ml-2 p-2 rounded-sm bg-zinc-50 dark:bg-zinc-950 overflow-x-auto text-[11px] text-zinc-700 dark:text-zinc-300">
                  {r.exception}
                </pre>
              )}
            </li>
          ))}
        </ul>
        {hasMore && (
          <div className="p-3 border-t border-zinc-100 dark:border-zinc-800">
            <button
              onClick={loadOlder}
              className="text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
            >
              {t('Load older')}
            </button>
          </div>
        )}
      </div>
      )}

      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 space-y-2">
        <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{t('Log files')}</h2>
        {filesError ? (
          <ErrorCard compact error={filesError} onRetry={() => { setFilesError(null); loadFiles(); }} title={t('Couldn’t list the log files.')} />
        ) : files === null ? (
          <div role="status" aria-label={t('Loading log files')} className="space-y-2 py-1">
            <Bone className="h-4 w-2/3" />
            <Bone className="h-4 w-1/2" />
          </div>
        ) : files.files.length === 0 ? (
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            {files.folder
              ? t('No log files yet.')
              : t('Log files are off: Bindarr could not write to its data folder.')}
          </p>
        ) : (
          <>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              {t('Kept in {folder} across restarts; the newest is {file}.', { folder: <span className="font-mono">{files.folder}</span>, file: 'bindarr.log' })}
            </p>
            <ul className="text-sm divide-y divide-zinc-100 dark:divide-zinc-800">
              {files.files.map((f) => (
                <li key={f.name} className="flex items-center gap-3 py-1.5">
                  <span className="font-mono text-zinc-900 dark:text-zinc-100">{f.name}</span>
                  <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
                    {formatBytes(f.size)} · {formatTime(f.modified)}
                  </span>
                  <span className="flex-1" />
                  <button
                    onClick={() =>
                      downloadFile(`/system/logs/files/${encodeURIComponent(f.name)}`, f.name).catch(
                        toastError,
                      )
                    }
                    className="text-xs px-3 py-1 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 dark:border-teal-400 dark:text-teal-300 dark:hover:bg-teal-950/40"
                  >
                    {t('Download')}
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
