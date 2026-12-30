import { Working } from './Searching.jsx';
import { t } from '../i18n.js';

// The toolbar row under the top bar (DESIGN-RULES B2.1), as in Radarr and
// Sonarr: actions on the left, each an icon over a short label, and view
// options on the right (Options, View, Sort, Filter, in that order). On a
// phone the row wraps; labels stay under their icons.
export default function PageToolbar({ actions, options, label = t('Page actions') }) {
  return (
    <div
      role="toolbar"
      aria-label={label}
      className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 rounded-lg border border-zinc-200 bg-white px-2 py-1.5 dark:border-zinc-800 dark:bg-zinc-900"
    >
      <div className="flex flex-wrap items-end gap-0.5">{actions}</div>
      {options && <div className="flex flex-wrap items-center gap-2 py-1">{options}</div>}
    </div>
  );
}

// One action: an icon over a short label, at least 44 px tall to touch.
export function ToolbarAction({ icon: Icon, label, onClick, busy = false, disabled = false, title, primary = false }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled || busy}
      title={title}
      className={`flex min-h-11 min-w-16 flex-col items-center justify-center gap-0.5 rounded-md px-2 py-1 text-xs transition disabled:opacity-50 disabled:cursor-not-allowed ${primary
        ? 'text-teal-700 hover:bg-teal-50 dark:text-teal-300 dark:hover:bg-teal-950/60'
        : 'text-zinc-700 hover:bg-zinc-100 dark:text-zinc-200 dark:hover:bg-zinc-800'}`}
    >
      {Icon && <Icon size={18} aria-hidden="true" className={busy ? 'animate-spin motion-reduce:animate-none' : ''} />}
      <span className="whitespace-nowrap">{busy ? <Working>{label}</Working> : label}</span>
    </button>
  );
}
