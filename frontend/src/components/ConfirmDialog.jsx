import { useEffect, useRef } from 'react';
import { answerConfirm, useConfirmState } from '../feedback.js';
import { t } from '../i18n.js';

// The in-app confirm (DESIGN-RULES A4.2): a title that names the action,
// one sentence of what happens, Cancel and a red button named for the
// action. Esc, Cancel and a backdrop click say no; focus stays inside and
// goes back where it was. Pages ask with confirmAction() from feedback.js;
// the one <ConfirmHost/> in App draws it.
const FOCUSABLE = 'button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

export default function ConfirmHost() {
  const ask = useConfirmState();
  const panel = useRef(null);
  const cancelBtn = useRef(null);

  useEffect(() => {
    if (!ask) return undefined;
    const back = document.activeElement;
    // Cancel is the safe default for a destructive action.
    (ask.danger ? cancelBtn.current : panel.current?.querySelector('[data-confirm]'))?.focus();
    function onKey(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        answerConfirm(false);
        return;
      }
      if (e.key !== 'Tab' || !panel.current) return;
      const items = [...panel.current.querySelectorAll(FOCUSABLE)];
      const head = items[0];
      const tail = items[items.length - 1];
      if (e.shiftKey && document.activeElement === head) {
        e.preventDefault();
        tail.focus();
      } else if (!e.shiftKey && document.activeElement === tail) {
        e.preventDefault();
        head.focus();
      }
    }
    // Capture, so Esc closes this before a drawer underneath sees it.
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      if (back && typeof back.focus === 'function') back.focus();
    };
  }, [ask]);

  if (!ask) return null;
  return (
    <div
      className="fixed inset-0 mt-0! z-[70] flex items-center justify-center p-4 bg-black/50"
      onClick={() => answerConfirm(false)}
    >
      <div
        ref={panel}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="confirm-title"
        aria-describedby={ask.body ? 'confirm-body' : undefined}
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-lg border border-zinc-200 bg-white p-5 shadow-xl dark:border-zinc-800 dark:bg-zinc-900"
      >
        <h2 id="confirm-title" className="text-base font-semibold text-zinc-900 dark:text-zinc-100">{ask.title}</h2>
        {ask.body && <p id="confirm-body" className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">{ask.body}</p>}
        {ask.detail && (
          <pre className="mt-3 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded-md bg-zinc-100 p-3 font-mono text-xs text-zinc-800 dark:bg-zinc-950 dark:text-zinc-300">{ask.detail}</pre>
        )}
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <button
            ref={cancelBtn}
            type="button"
            onClick={() => answerConfirm(false)}
            className="min-h-9 px-4 rounded-md text-sm font-medium border border-zinc-300 text-zinc-800 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {t('Cancel')}
          </button>
          <button
            type="button"
            data-confirm
            onClick={() => answerConfirm(true)}
            className={`min-h-9 px-4 rounded-md text-sm font-medium text-white ${
              ask.danger ? 'bg-red-600 hover:bg-red-700 dark:bg-red-600 dark:hover:bg-red-500' : 'bg-teal-600 hover:bg-teal-700'
            }`}
          >
            {ask.action}
          </button>
        </div>
      </div>
    </div>
  );
}
