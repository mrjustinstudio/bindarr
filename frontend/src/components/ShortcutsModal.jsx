import { useEffect, useState } from 'react';
import { isTypingTarget } from '../keyboard.js';
import { N, t } from '../i18n.js';

// Keyboard-shortcut help screen. Opens on `?` (when focus isn't in a
// text input). The shortcuts themselves are mostly implemented at the
// component that owns the surface — drawers handle their own ESC, the
// LibraryToolbar owns the filter input — so this modal is primarily a
// directory of what exists.

const SHORTCUTS = [
  { keys: ['?'], desc: N('Open this help') },
  { keys: ['Esc'], desc: N('Close drawer / modal / dropdown') },
  { keys: ['/'], desc: N('Focus the page filter (where present)') },
  { keys: ['Ctrl/⌘', 'K'], desc: N('Focus the page search (where present)') },
];

export default function ShortcutsModal() {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    function onKey(e) {
      if (e.key === '?' && !isTypingTarget(e.target)) {
        e.preventDefault();
        setOpen(true);
      } else if (e.key === 'Escape' && open) {
        setOpen(false);
      }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  if (!open) return null;
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={t('Keyboard shortcuts')}
      onClick={() => setOpen(false)}
      className="fixed inset-0 mt-0! z-50 flex items-center justify-center p-3 bg-black/50 backdrop-blur-xs"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-lg max-h-full overflow-y-auto border border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900"
      >
        <div className="px-5 py-3 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">{t('Keyboard shortcuts')}</h2>
          <button
            type="button"
            onClick={() => setOpen(false)}
            className="text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
            aria-label={t('Close')}
          >
            ×
          </button>
        </div>
        <ul className="px-5 py-3 space-y-2">
          {SHORTCUTS.map((s, i) => (
            <li key={i} className="flex items-center justify-between gap-3 text-sm">
              <span className="text-zinc-700 dark:text-zinc-300">{t(s.desc)}</span>
              <span className="inline-flex gap-1">
                {s.keys.map((k) => (
                  <kbd
                    key={k}
                    className="px-1.5 py-0.5 rounded-sm border border-zinc-300 bg-zinc-50 text-xs font-mono text-zinc-700 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
                  >
                    {k}
                  </kbd>
                ))}
              </span>
            </li>
          ))}
        </ul>
        <p className="px-5 pb-3 text-xs text-zinc-500 dark:text-zinc-400">
          {t("More shortcuts will land alongside future surface work — file an issue if there's one you want.")}
        </p>
      </div>
    </div>
  );
}
