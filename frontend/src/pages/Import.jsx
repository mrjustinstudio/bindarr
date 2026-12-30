import { useEffect, useMemo, useRef, useState } from 'react';
import { postJSON, imageSrc } from '../api.js';
import { errorText, toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading, SearchIcon } from '../components/states.jsx';
import { useSearch } from '../useSearch.js';
import { GreyRows, SearchingFor, Working } from '../components/Searching.jsx';
import { nothingFor } from '../searching.js';
import { usePageTitle } from '../usePageTitle.js';
import { Folder } from 'lucide-react';
import { N, labels, t } from '../i18n.js';

const FORMATS = ['ebook', 'audiobook', 'comic', 'manga', 'magazine'];

const FORMAT_LABELS = labels({
  ebook: N('eBook'),
  audiobook: N('Audiobook'),
  comic: N('Comic'),
  magazine: N('Magazine'),
  manga: N('Manga'),
});

// The words in a row's format picker (the values stay the codes).
const FORMAT_OPTIONS = labels({
  ebook: N('ebook'),
  audiobook: N('audiobook'),
  comic: N('comic'),
  magazine: N('magazine'),
  manga: N('manga'),
});

// Operators usually re-scan the same staging directory across sessions,
// so we remember the last path locally. localStorage rather than
// runtime_config since this is a per-browser convenience, not a
// shared-state knob.
const LAST_PATH_KEY = 'bindarr.import.last_path';

export default function Import() {
  usePageTitle(t('Manual import'));
  const [path, setPath] = useState(() => {
    try {
      return localStorage.getItem(LAST_PATH_KEY) || '';
    } catch {
      // Private mode / disabled storage — fall through to empty.
      return '';
    }
  });
  const [scanning, setScanning] = useState(false);
  const [scanResult, setScanResult] = useState(null);
  const [scanError, setScanError] = useState(null);
  // Per-row state keyed by candidate path: { match: BookOut|null, format: str, status: 'idle'|'running'|'done'|'failed', error?: str }
  const [rows, setRows] = useState({});
  const [hideImported, setHideImported] = useState(false);
  // Per-format filter chips: empty set = show all formats. Toggling a
  // chip narrows the list. Composes with Hide imported.
  const [activeFormats, setActiveFormats] = useState(new Set());

  async function scan() {
    setScanning(true);
    setScanError(null);
    setScanResult(null);
    setRows({});
    try {
      const out = await postJSON('/import/scan', { path });
      setScanResult(out);
      // Persist on successful scan only — a typo'd path shouldn't
      // overwrite the last working value.
      try {
        localStorage.setItem(LAST_PATH_KEY, path);
      } catch {
        /* swallow — UI still works without persistence */
      }
      // Initialize per-row state with detected format and empty match.
      const initial = {};
      for (const c of out.candidates) {
        initial[c.path] = { match: null, format: c.format, status: 'idle' };
      }
      setRows(initial);
    } catch (e) {
      setScanError(e);
    } finally {
      setScanning(false);
    }
  }

  function updateRow(p, patch) {
    setRows((r) => ({ ...r, [p]: { ...r[p], ...patch } }));
  }

  // Drops imported candidates from both scanResult and rows. Distinct
  // from the Hide toggle (which just filters): once cleared, the row
  // is gone from the page until the operator scans again. Useful after
  // a long batch where Hide isn't enough — the screen tracks just the
  // candidates that still need attention.
  function clearImported() {
    if (!scanResult) return;
    const donePaths = new Set(
      scanResult.candidates
        .filter((c) => rows[c.path]?.status === 'done')
        .map((c) => c.path),
    );
    if (donePaths.size === 0) return;
    setScanResult({
      ...scanResult,
      candidates: scanResult.candidates.filter((c) => !donePaths.has(c.path)),
    });
    setRows((r) => {
      const next = { ...r };
      for (const p of donePaths) delete next[p];
      return next;
    });
  }

  async function importRow(c) {
    const row = rows[c.path];
    if (!row?.match) return;
    updateRow(c.path, { status: 'running', error: undefined });
    try {
      await postJSON('/import/run', {
        path: c.path,
        book_id: row.match.id,
        format: row.format,
      });
      updateRow(c.path, { status: 'done' });
      toast(t('Imported {name}', { name: c.name }));
    } catch (e) {
      updateRow(c.path, { status: 'failed', error: errorText(e) });
    }
  }

  return (
    <div className="space-y-6 max-w-5xl">
      <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
        <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Manual import')}</h1>
        <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
          {t('Point Bindarr at a folder or file. We\'ll list candidates; match each to a book and import. Audiobook folders (≥2 audio files) are grouped automatically.')}
        </p>
        <div className="mt-3 flex gap-2">
          <input
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder={t('/absolute/path/to/folder/or/file')}
            className="flex-1 px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
            onKeyDown={(e) => { if (e.key === 'Enter' && path && !scanning) scan(); }}
          />
          <button
            onClick={scan}
            disabled={!path || scanning}
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
          >
            {scanning ? t('Scanning…') : t('Scan')}
          </button>
        </div>
      </div>

      {scanError && (
        <ErrorCard error={scanError} onRetry={path ? scan : undefined} title={t('Couldn’t scan that folder.')} />
      )}

      {scanning && !scanResult && <Loading shape="rows" count={4} label={t('Scanning')} />}

      {scanResult && (
        <CandidatesSection
          scanResult={scanResult}
          rows={rows}
          hideImported={hideImported}
          onToggleHide={() => setHideImported((v) => !v)}
          onClearImported={clearImported}
          activeFormats={activeFormats}
          onClearFilters={() => {
            setHideImported(false);
            setActiveFormats(new Set());
          }}
          onToggleFormat={(fmt) => setActiveFormats((prev) => {
            const next = new Set(prev);
            if (next.has(fmt)) next.delete(fmt);
            else next.add(fmt);
            return next;
          })}
          onUpdate={updateRow}
          onImport={importRow}
        />
      )}
    </div>
  );
}

function CandidatesSection({ scanResult, rows, hideImported, onToggleHide, onClearImported, activeFormats, onToggleFormat, onClearFilters, onUpdate, onImport }) {
  // Compute the visible list once per render so the count + the body
  // agree. The "Hide imported" toggle filters by per-row state status
  // === 'done' — running/failed/idle rows always stay visible because
  // they're still actionable. Format filter is also applied: chips
  // narrow to one or more formats; the per-row state's format takes
  // precedence (operator-overridden) over the candidate's detected
  // default.
  const importedCount = useMemo(
    () => scanResult.candidates.filter((c) => rows[c.path]?.status === 'done').length,
    [scanResult.candidates, rows],
  );
  // Counts per format on the unfiltered set so chip counts stay stable
  // as the operator narrows.
  const formatCounts = useMemo(() => {
    const out = {};
    for (const f of FORMATS) out[f] = 0;
    for (const c of scanResult.candidates) {
      const fmt = rows[c.path]?.format ?? c.format;
      if (out[fmt] != null) out[fmt] += 1;
    }
    return out;
  }, [scanResult.candidates, rows]);
  const visible = useMemo(() => {
    let pool = scanResult.candidates;
    if (hideImported) {
      pool = pool.filter((c) => rows[c.path]?.status !== 'done');
    }
    if (activeFormats.size > 0) {
      pool = pool.filter((c) => activeFormats.has(rows[c.path]?.format ?? c.format));
    }
    return pool;
  }, [scanResult.candidates, rows, hideImported, activeFormats]);
  const totalLabel = scanResult.truncated
    ? t('{n}, truncated at 500', { n: scanResult.candidates.length })
    : scanResult.candidates.length;
  const filtered = visible.length !== scanResult.candidates.length;
  const counts = { shown: visible.length, total: totalLabel, hidden: importedCount };
  const title = filtered
    ? hideImported && importedCount > 0
      ? t('Candidates ({shown} of {total} · {hidden} hidden)', counts)
      : t('Candidates ({shown} of {total})', counts)
    : t('Candidates ({total})', counts);
  return (
    <section>
      <div className="flex items-baseline justify-between gap-3 mb-3 flex-wrap">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          {title}
        </h2>
        {importedCount > 0 && (
          <div className="flex items-center gap-3 flex-wrap">
            <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300 cursor-pointer">
              <input
                type="checkbox"
                checked={hideImported}
                onChange={onToggleHide}
                className="accent-teal-600 dark:accent-teal-400"
              />
              {t('Hide imported')}
            </label>
            <button
              onClick={onClearImported}
              className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
              title={t('Drop imported candidates from the list — files on disk and library editions are untouched')}
            >
              {t('Clear imported ({n})', { n: importedCount })}
            </button>
          </div>
        )}
      </div>
      {scanResult.candidates.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mb-3">
          {FORMATS.filter((f) => formatCounts[f] > 0).map((f) => {
            const active = activeFormats.has(f);
            return (
              <button
                key={f}
                onClick={() => onToggleFormat(f)}
                className={`text-xs px-2.5 py-1 rounded-full border transition ${
                  active
                    ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
                    : 'border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800'
                }`}
              >
                {FORMAT_LABELS[f]}
                <span className="ml-1 tabular-nums">{formatCounts[f]}</span>
              </button>
            );
          })}
          {activeFormats.size > 0 && (
            <button
              onClick={() => activeFormats.forEach((f) => onToggleFormat(f))}
              className="text-xs px-2.5 py-1 text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              {t('Clear formats')}
            </button>
          )}
        </div>
      )}
      {scanResult.candidates.length === 0 ? (
        <Empty icon={<SearchIcon />} title={t('No files found.')}>
          {t('Bindarr looked in {path} and found no eBooks, audiobooks, comics, manga or magazines. Check the path, or scan a folder further up.', {
            path: <span className="font-mono break-all">{scanResult.path}</span>,
          })}
        </Empty>
      ) : visible.length === 0 ? (
        <Empty compact title={t('No files match these filters.')} action={{ label: t('Clear the filters'), onClick: onClearFilters }} />
      ) : (
        <div className="space-y-2">
          {visible.map((c) => (
            <CandidateRow
              key={c.path}
              candidate={c}
              state={rows[c.path]}
              onUpdate={(patch) => onUpdate(c.path, patch)}
              onImport={() => onImport(c)}
            />
          ))}
        </div>
      )}
    </section>
  );
}

function CandidateRow({ candidate, state, onUpdate, onImport }) {
  const status = state?.status ?? 'idle';
  return (
    <div className="rounded-md border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex items-baseline justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="text-sm text-zinc-900 dark:text-zinc-100 truncate" title={candidate.path}>
            {candidate.is_dir && <Folder size={14} className="mr-1 inline-block shrink-0 align-[-2px] text-zinc-500" aria-label={t('Folder')} />}{candidate.name}
          </div>
          <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
            {formatSize(candidate.size)} · {candidate.path}
          </div>
        </div>
        <select
          value={state?.format ?? candidate.format}
          onChange={(e) => onUpdate({ format: e.target.value })}
          aria-label={t('Format')}
          disabled={status === 'running' || status === 'done'}
          className="text-xs px-2 py-1 rounded-sm border border-zinc-300 bg-white text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
        >
          {FORMATS.map((f) => (
            <option key={f} value={f}>{FORMAT_OPTIONS[f]}</option>
          ))}
        </select>
      </div>

      <div className="mt-2 flex items-start gap-2">
        <BookSearch
          initialQuery={derivedQuery(candidate.name)}
          format={state?.format ?? candidate.format}
          selected={state?.match}
          disabled={status === 'running' || status === 'done'}
          onSelect={(book) => onUpdate({ match: book })}
        />
        <button
          onClick={onImport}
          disabled={!state?.match || status === 'running' || status === 'done'}
          className="px-3 py-1.5 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {status === 'running' ? t('Importing…') : status === 'done' ? t('Done') : t('Import')}
        </button>
      </div>

      {status === 'failed' && (
        <p className="mt-2 text-xs text-red-600 dark:text-red-400">{state.error}</p>
      )}
    </div>
  );
}

function BookSearch({ initialQuery, format, selected, disabled, onSelect }) {
  const [query, setQuery] = useState(initialQuery || '');
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const effectiveQuery = selected ? '' : query;
  const { results, searching, searchedQuery, error } = useSearch({
    query: effectiveQuery,
    format,
  });

  useEffect(() => {
    if (searching || (searchedQuery && results.length > 0)) setOpen(true);
  }, [searching, searchedQuery, results]);

  useEffect(() => {
    function onClick(e) {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    }
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, []);

  async function pick(candidate) {
    // Adopt via /api/ebooks add — gets a Book row with the right metadata
    // attached. Whichever tab the user later uses is fine; the manual import
    // will set the right want_<format> flag.
    try {
      const created = await postJSON('/ebooks', candidate);
      onSelect(created);
      setOpen(false);
    } catch (e) {
      toastError(e);
      onSelect(null);
      setOpen(false);
    }
  }

  if (selected) {
    return (
      <div ref={ref} className="flex-1 flex items-center gap-2 px-3 py-2 rounded-md bg-teal-50 border border-teal-200 dark:bg-teal-950/40 dark:border-teal-900/60">
        <div className="flex-1 min-w-0 text-sm">
          <div className="text-zinc-900 dark:text-zinc-100 truncate">{selected.title}</div>
          <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">{selected.author}</div>
        </div>
        <button
          onClick={() => onSelect(null)}
          disabled={disabled}
          className="text-xs text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          {t('Clear')}
        </button>
      </div>
    );
  }

  return (
    <div ref={ref} className="flex-1 relative">
      <input
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder={t('Search Google Books…')}
        disabled={disabled}
        className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-sm text-zinc-900 placeholder-zinc-400 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-teal-400"
      />
      <span aria-live="polite" className="absolute right-3 top-2.5 text-xs text-zinc-500 dark:text-zinc-400">
        {searching && <Working />}
      </span>
      {open && (searching || searchedQuery) && (
        <div className="absolute z-20 mt-1 w-full bg-white border border-zinc-200 rounded-md max-h-72 overflow-auto shadow-lg dark:bg-zinc-900 dark:border-zinc-700">
          <SearchingFor words={searching ? effectiveQuery.trim() : null} />
          {searching && <GreyRows cover count={3} />}
          {!searching && results.length === 0 && (
            <p className="px-3 py-3 text-sm text-zinc-500 dark:text-zinc-400">
              {error || nothingFor(searchedQuery)}
            </p>
          )}
          {!searching && results.slice(0, 10).map((r) => (
            <button
              key={`${r.provider}:${r.foreign_id}`}
              onClick={() => pick(r)}
              className="flex gap-3 w-full px-3 py-2 text-left hover:bg-zinc-100 dark:hover:bg-zinc-800"
            >
              {r.cover_url ? (
                <img src={imageSrc(r.cover_url)} alt="" className="w-8 h-12 object-cover rounded-xs" />
              ) : (
                <div className="w-8 h-12 bg-zinc-200 dark:bg-zinc-800 rounded-xs" />
              )}
              <div className="flex-1 min-w-0">
                <div className="text-sm text-zinc-900 dark:text-zinc-100 truncate">{r.title}</div>
                <div className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
                  {(r.authors || []).join(', ') || '—'}
                </div>
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function derivedQuery(filename) {
  // Strip extension and common bracket noise, leave the rest as a guess.
  return filename
    .replace(/\.[^./]+$/, '')
    .replace(/[[(].+?[\])]/g, '')
    .replace(/[._-]+/g, ' ')
    .trim();
}

function formatSize(bytes) {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let n = bytes;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}
