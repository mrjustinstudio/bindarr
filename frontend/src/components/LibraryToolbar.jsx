import { useCallback, useEffect, useRef, useState } from 'react';
import { useKeyboardShortcut } from '../keyboard.js';
import PageToolbar, { ToolbarAction } from './PageToolbar.jsx';
import { useIsAdmin } from '../me.js';
import { LayoutGrid, Newspaper, RefreshCcwDot, RefreshCw, Rss, Search, Table } from 'lucide-react';
import { N, t, tp } from '../i18n.js';

// Shared library toolbar — used by every MediaTab. Owns:
// - sort selection (field + direction)
// - text + chip filters
// - poster size + view mode (grid vs. list)
// - the four bulk actions (Update Library, Update Filtered, RSS Sync,
//   Search Filtered)
//
// State is held by the parent via `state` / `setState`; persistence is
// handled by `useToolbarState` below so each media tab remembers its
// own preferences across reloads.

const DEFAULT_STATE = {
  text: '',
  sort: 'added',
  sortDir: 'desc',
  chipMonitored: false,
  chipHasFiles: false,
  chipMissingFiles: false,
  posterSize: 'md',
  view: 'poster',
};

const SORT_OPTIONS = [
  { value: 'added', label: N('Added') },
  { value: 'title', label: N('Title') },
  { value: 'author', label: N('Author') },
  { value: 'status', label: N('Status') },
];

// Posters, Overview and Table (DESIGN-RULES B2.2). Overview was "list"
// before; a saved "list" opens as Overview.
const VIEWS = [
  { value: 'poster', label: N('Posters'), icon: LayoutGrid },
  { value: 'overview', label: N('Overview'), icon: Newspaper },
  { value: 'table', label: N('Table'), icon: Table },
];

const SIZE_OPTIONS = [
  { value: 'sm', label: N('Small') },
  { value: 'md', label: N('Medium') },
  { value: 'lg', label: N('Large') },
];

export function useToolbarState(format) {
  const storageKey = `bindarr.library.toolbar.${format}`;
  const [state, setStateRaw] = useState(() => loadState(storageKey));

  const setState = useCallback(
    (patchOrFn) => {
      setStateRaw((prev) => {
        const next =
          typeof patchOrFn === 'function' ? patchOrFn(prev) : { ...prev, ...patchOrFn };
        try {
          window.localStorage.setItem(storageKey, JSON.stringify(next));
        } catch {
          // Quota / private mode — fall through. Preferences are non-critical.
        }
        return next;
      });
    },
    [storageKey],
  );

  // Re-hydrate when the format changes (sidebar swap from /ebooks → /audiobooks).
  useEffect(() => {
    setStateRaw(loadState(storageKey));
  }, [storageKey]);

  return [state, setState];
}

function loadState(storageKey) {
  if (typeof window === 'undefined') return { ...DEFAULT_STATE };
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return { ...DEFAULT_STATE };
    const parsed = JSON.parse(raw);
    if (parsed.view === 'list') parsed.view = 'overview';
    return { ...DEFAULT_STATE, ...parsed };
  } catch {
    return { ...DEFAULT_STATE };
  }
}

// The toolbar's filter and sort as the list routes take them (the server
// filters and sorts, so a library of any size loads one page at a time).
export function toolbarParams(state, { limit, offset } = {}) {
  const p = new URLSearchParams();
  const text = (state.text || '').trim();
  if (text) p.set('q', text);
  if (state.chipMonitored) p.set('monitored', 'true');
  if (state.chipHasFiles) p.set('has_files', 'true');
  if (state.chipMissingFiles) p.set('missing_files', 'true');
  p.set('sort', state.sort || 'added');
  p.set('dir', state.sortDir === 'asc' ? 'asc' : 'desc');
  if (limit != null) p.set('limit', String(limit));
  if (offset) p.set('offset', String(offset));
  return p.toString();
}

export function applyToolbar(books, state, format) {
  // Filter
  let out = books;
  const text = state.text.trim().toLowerCase();
  if (text) {
    out = out.filter(
      (b) =>
        b.title.toLowerCase().includes(text) ||
        (b.author || '').toLowerCase().includes(text),
    );
  }
  if (state.chipMonitored) out = out.filter((b) => b.monitored);
  const hasKey = `has_${format}`;
  if (state.chipHasFiles) out = out.filter((b) => Boolean(b[hasKey]));
  if (state.chipMissingFiles) out = out.filter((b) => !b[hasKey]);

  // Sort
  const dir = state.sortDir === 'asc' ? 1 : -1;
  out = [...out].sort((a, b) => compareBooks(a, b, state.sort) * dir);
  return out;
}

function compareBooks(a, b, key) {
  if (key === 'title') return a.title.localeCompare(b.title);
  if (key === 'author') return (a.author || '').localeCompare(b.author || '');
  if (key === 'status') return (a.status || '').localeCompare(b.status || '');
  // 'added' — created_at iso string, so string compare is chronological.
  // Fall back to id (monotonic) when created_at is missing.
  const av = a.created_at || `id:${a.id}`;
  const bv = b.created_at || `id:${b.id}`;
  return av.localeCompare(bv);
}

export const POSTER_GRID_CLASS = {
  sm: 'grid grid-cols-3 sm:grid-cols-4 md:grid-cols-6 lg:grid-cols-8 gap-3',
  md: 'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4',
  lg: 'grid grid-cols-2 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-5',
};

export default function LibraryToolbar({
  total,
  filtered,
  state,
  setState,
  busy = {},
  onUpdateLibrary,
  onUpdateFiltered,
  onRssSync,
  onSearchFiltered,
}) {
  // The bulk actions (Update / RSS Sync / Search) are admin-only.
  const admin = useIsAdmin();
  const filterCount = filtered ?? total ?? 0;
  const hasNarrowedView =
    state.text.trim() ||
    state.chipMonitored ||
    state.chipHasFiles ||
    state.chipMissingFiles;

  // `/` focuses + selects the filter input. Selecting the existing
  // text means a fresh keystroke replaces what was there — operator
  // can re-filter with one shortcut + one type, no manual clear.
  const filterInputRef = useRef(null);
  useKeyboardShortcut(
    useCallback((e) => e.key === '/', []),
    () => {
      filterInputRef.current?.focus();
      filterInputRef.current?.select();
    },
  );

  const actions = admin ? (
    <>
      <ToolbarAction
        icon={RefreshCw}
        label={t('Update library')}
        onClick={onUpdateLibrary}
        busy={busy.updateLibrary}
        title={t('Look for new books by the authors and series you follow')}
      />
      <ToolbarAction
        icon={RefreshCcwDot}
        label={t('Update filtered')}
        onClick={onUpdateFiltered}
        busy={busy.updateFiltered}
        disabled={!hasNarrowedView || filterCount === 0}
        title={hasNarrowedView
          ? tp(filterCount, 'Refresh metadata for the {n} filtered book', 'Refresh metadata for the {n} filtered books')
          : t('Apply a filter first')}
      />
      <ToolbarAction
        icon={Rss}
        label={t('RSS sync')}
        onClick={onRssSync}
        busy={busy.rssSync}
        title={t('Run the search for wanted books now')}
      />
      <ToolbarAction
        icon={Search}
        label={t('Search filtered')}
        primary
        onClick={onSearchFiltered}
        busy={busy.searchFiltered}
        disabled={!hasNarrowedView || filterCount === 0}
        title={hasNarrowedView
          ? tp(filterCount, 'Search Prowlarr for the {n} filtered book', 'Search Prowlarr for the {n} filtered books')
          : t('Apply a filter first')}
      />
    </>
  ) : null;

  const options = (
    <>
      {/* Options */}
      <Select
        label={t('Size')}
        value={state.posterSize}
        options={SIZE_OPTIONS}
        onChange={(value) => setState({ posterSize: value })}
        disabled={state.view !== 'poster'}
      />
      {/* View */}
      <div role="group" aria-label={t('View')} className="inline-flex rounded-sm border border-zinc-300 dark:border-zinc-700 overflow-hidden">
        {VIEWS.map(({ value, label, icon: Icon }) => (
          <ViewButton key={value} active={state.view === value} onClick={() => setState({ view: value })} title={t(label)}>
            <Icon size={14} aria-hidden="true" />
            <span className="ml-1 hidden sm:inline">{t(label)}</span>
          </ViewButton>
        ))}
      </div>
      {/* Sort */}
      <Select
        label={t('Sort')}
        value={state.sort}
        options={SORT_OPTIONS}
        onChange={(value) => setState({ sort: value })}
      />
      <button
        type="button"
        onClick={() => setState({ sortDir: state.sortDir === 'asc' ? 'desc' : 'asc' })}
        className="px-2 py-1.5 text-sm rounded-sm bg-white border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:bg-zinc-900 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
        title={state.sortDir === 'asc' ? t('Ascending') : t('Descending')}
        aria-label={t('Sort direction: {dir}', { dir: state.sortDir })}
      >
        {state.sortDir === 'asc' ? '↑' : '↓'}
      </button>
    </>
  );

  return (
    <div className="space-y-2">
      <PageToolbar label={t('Library actions')} actions={actions} options={options} />

      {/* Filter: text and chips, with the count */}
      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={filterInputRef}
          value={state.text}
          onChange={(e) => setState({ text: e.target.value })}
          placeholder={t('Filter library by title or author…  (/ to focus)')}
          aria-label={t('Filter library')}
          className="flex-1 min-w-[min(220px,100%)] px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-900 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
        />
        <Chip on={state.chipMonitored} onClick={() => setState({ chipMonitored: !state.chipMonitored })}>
          {t('Monitored')}
        </Chip>
        <Chip on={state.chipHasFiles} onClick={() => setState({ chipHasFiles: !state.chipHasFiles, chipMissingFiles: false })}>
          {t('Has files')}
        </Chip>
        <Chip on={state.chipMissingFiles} onClick={() => setState({ chipMissingFiles: !state.chipMissingFiles, chipHasFiles: false })}>
          {t('Missing files')}
        </Chip>
        <span className="text-xs text-zinc-500 dark:text-zinc-400 ml-auto tabular-nums whitespace-nowrap">
          {hasNarrowedView ? t('{count} of {total}', { count: filterCount, total }) : tp(total ?? 0, '{n} book', '{n} books')}
        </span>
      </div>
    </div>
  );
}

function Select({ label, value, options, onChange, disabled }) {
  return (
    <label className="inline-flex items-center gap-1.5 text-xs text-zinc-500 dark:text-zinc-400">
      <span>{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        className="px-2 py-1 rounded-sm bg-white border border-zinc-300 text-zinc-900 text-sm disabled:opacity-50 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-900 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {t(o.label)}
          </option>
        ))}
      </select>
    </label>
  );
}

function Chip({ on, onClick, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`px-2.5 py-1 text-xs rounded-full border transition ${
        on
          ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-600 dark:border-teal-500'
          : 'bg-white text-zinc-700 border-zinc-300 hover:border-zinc-400 dark:bg-zinc-900 dark:text-zinc-300 dark:border-zinc-700 dark:hover:border-zinc-600'
      }`}
    >
      {children}
    </button>
  );
}

function ViewButton({ active, onClick, title, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-pressed={active}
      className={`inline-flex items-center px-2 py-1.5 text-xs transition ${
        active
          ? 'bg-teal-600 text-white dark:bg-teal-600'
          : 'bg-white text-zinc-600 hover:bg-zinc-50 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800'
      }`}
    >
      {children}
    </button>
  );
}
