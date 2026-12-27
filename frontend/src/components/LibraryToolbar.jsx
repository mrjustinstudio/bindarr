import { useCallback, useEffect, useRef, useState } from 'react';
import { useKeyboardShortcut } from '../keyboard.js';
import { Working } from './Searching.jsx';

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
  { value: 'added', label: 'Added' },
  { value: 'title', label: 'Title' },
  { value: 'author', label: 'Author' },
  { value: 'status', label: 'Status' },
];

const SIZE_OPTIONS = [
  { value: 'sm', label: 'Small' },
  { value: 'md', label: 'Medium' },
  { value: 'lg', label: 'Large' },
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
    return { ...DEFAULT_STATE, ...parsed };
  } catch {
    return { ...DEFAULT_STATE };
  }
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

  return (
    <div className="space-y-2">
      {/* Row 1: text filter + sort + size + view + counts */}
      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={filterInputRef}
          value={state.text}
          onChange={(e) => setState({ text: e.target.value })}
          placeholder="Filter library by title or author…  (/ to focus)"
          className="flex-1 min-w-[min(220px,100%)] px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-900 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
        />

        <Select
          label="Sort"
          value={state.sort}
          options={SORT_OPTIONS}
          onChange={(value) => setState({ sort: value })}
        />
        <button
          type="button"
          onClick={() => setState({ sortDir: state.sortDir === 'asc' ? 'desc' : 'asc' })}
          className="px-2 py-1.5 text-sm rounded-sm bg-white border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:bg-zinc-900 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
          title={state.sortDir === 'asc' ? 'Ascending' : 'Descending'}
          aria-label={`Sort direction: ${state.sortDir}`}
        >
          {state.sortDir === 'asc' ? '↑' : '↓'}
        </button>

        <Select
          label="Size"
          value={state.posterSize}
          options={SIZE_OPTIONS}
          onChange={(value) => setState({ posterSize: value })}
          disabled={state.view !== 'poster'}
        />

        <div className="inline-flex rounded-sm border border-zinc-300 dark:border-zinc-700 overflow-hidden">
          <ViewButton
            active={state.view === 'poster'}
            onClick={() => setState({ view: 'poster' })}
            title="Poster grid"
          >
            <GridIcon />
          </ViewButton>
          <ViewButton
            active={state.view === 'list'}
            onClick={() => setState({ view: 'list' })}
            title="List"
          >
            <ListIcon />
          </ViewButton>
          <ViewButton
            active={state.view === 'table'}
            onClick={() => setState({ view: 'table' })}
            title="Table"
          >
            <TableIcon />
          </ViewButton>
        </div>

        <span className="text-xs text-zinc-500 dark:text-zinc-400 ml-auto tabular-nums whitespace-nowrap">
          {hasNarrowedView ? `${filterCount} of ${total}` : `${total} ${total === 1 ? 'book' : 'books'}`}
        </span>
      </div>

      {/* Row 2: filter chips + actions */}
      <div className="flex flex-wrap items-center gap-2">
        <Chip
          on={state.chipMonitored}
          onClick={() => setState({ chipMonitored: !state.chipMonitored })}
        >
          Monitored
        </Chip>
        <Chip
          on={state.chipHasFiles}
          onClick={() =>
            setState({ chipHasFiles: !state.chipHasFiles, chipMissingFiles: false })
          }
        >
          Has files
        </Chip>
        <Chip
          on={state.chipMissingFiles}
          onClick={() =>
            setState({ chipMissingFiles: !state.chipMissingFiles, chipHasFiles: false })
          }
        >
          Missing files
        </Chip>

        <span className="ml-auto inline-flex items-center gap-1.5 flex-wrap">
          <ActionButton onClick={onUpdateLibrary} busy={busy.updateLibrary}>
            Update Library
          </ActionButton>
          <ActionButton
            onClick={onUpdateFiltered}
            busy={busy.updateFiltered}
            disabled={!hasNarrowedView || filterCount === 0}
            title={
              hasNarrowedView
                ? `Refresh metadata for the ${filterCount} filtered ${filterCount === 1 ? 'book' : 'books'}`
                : 'Apply a filter first'
            }
          >
            Update Filtered
          </ActionButton>
          <ActionButton onClick={onRssSync} busy={busy.rssSync}>
            RSS Sync
          </ActionButton>
          <ActionButton
            onClick={onSearchFiltered}
            busy={busy.searchFiltered}
            disabled={!hasNarrowedView || filterCount === 0}
            variant="primary"
            title={
              hasNarrowedView
                ? `Search Prowlarr for the ${filterCount} filtered ${filterCount === 1 ? 'book' : 'books'}`
                : 'Apply a filter first'
            }
          >
            Search Filtered
          </ActionButton>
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
            {o.label}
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
          ? 'bg-teal-600 text-white border-teal-600 dark:bg-teal-500 dark:border-teal-500'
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
      className={`px-2 py-1.5 transition ${
        active
          ? 'bg-teal-600 text-white dark:bg-teal-500'
          : 'bg-white text-zinc-600 hover:bg-zinc-50 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800'
      }`}
    >
      {children}
    </button>
  );
}

function ActionButton({ onClick, busy, disabled, variant = 'secondary', title, children }) {
  const base =
    'px-2.5 py-1 text-xs rounded-sm transition disabled:opacity-50 disabled:cursor-not-allowed';
  const cls =
    variant === 'primary'
      ? `${base} bg-teal-600 text-white hover:bg-teal-700 dark:bg-teal-500 dark:hover:bg-teal-400`
      : `${base} bg-white border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:bg-zinc-900 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800`;
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled || busy}
      title={title}
      className={cls}
    >
      {busy ? <Working>{children}</Working> : children}
    </button>
  );
}

function GridIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="3" width="7" height="7" />
      <rect x="14" y="3" width="7" height="7" />
      <rect x="3" y="14" width="7" height="7" />
      <rect x="14" y="14" width="7" height="7" />
    </svg>
  );
}

function ListIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="8" y1="6" x2="21" y2="6" />
      <line x1="8" y1="12" x2="21" y2="12" />
      <line x1="8" y1="18" x2="21" y2="18" />
      <line x1="3" y1="6" x2="3.01" y2="6" />
      <line x1="3" y1="12" x2="3.01" y2="12" />
      <line x1="3" y1="18" x2="3.01" y2="18" />
    </svg>
  );
}

function TableIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="1" />
      <line x1="3" y1="9" x2="21" y2="9" />
      <line x1="3" y1="15" x2="21" y2="15" />
      <line x1="12" y1="3" x2="12" y2="21" />
    </svg>
  );
}
