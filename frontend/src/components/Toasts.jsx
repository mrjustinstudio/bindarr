import { dismissToast, useToasts } from '../feedback.js';
import { AlertIcon, CheckIcon, InfoIcon, XIcon } from './states.jsx';
import { t } from '../i18n.js';

// Bottom-right toasts (DESIGN-RULES A3.8): "Saved", "Backup made". Done
// ones go after 5 seconds, with Undo where the action can be undone;
// errors stay until closed. One <Toasts/> in App draws them all.
export default function Toasts() {
  const list = useToasts();
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed bottom-4 right-4 left-4 sm:left-auto z-[60] flex flex-col items-end gap-2"
    >
      {list.map((item) => (
        <div
          key={item.id}
          role={item.kind === 'error' ? 'alert' : 'status'}
          className={`pointer-events-auto flex w-full sm:w-96 items-start gap-3 rounded-lg border px-4 py-3 text-sm shadow-lg ${
            item.kind === 'error'
              ? 'border-red-200 bg-red-50 text-red-900 dark:border-red-900/60 dark:bg-red-950 dark:text-red-100'
              : 'border-zinc-200 bg-white text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100'
          }`}
        >
          <span className={item.kind === 'error' ? 'text-red-600 dark:text-red-400' : item.kind === 'info' ? 'text-zinc-500 dark:text-zinc-400' : 'text-green-600 dark:text-green-400'}>
            {item.kind === 'error' ? <AlertIcon /> : item.kind === 'info' ? <InfoIcon /> : <CheckIcon />}
          </span>
          <div className="flex-1 min-w-0">
            <p className="break-words">{item.message}</p>
            {item.details && (
              <details className="mt-1 text-xs">
                <summary className="cursor-pointer select-none">{t('Show details')}</summary>
                <pre className="mt-1 whitespace-pre-wrap break-words font-mono">{item.details}</pre>
              </details>
            )}
          </div>
          {item.undo && (
            <button
              type="button"
              onClick={() => { dismissToast(item.id); item.undo(); }}
              className="font-medium text-teal-700 hover:underline dark:text-teal-300"
            >
              {t('Undo')}
            </button>
          )}
          <button
            type="button"
            onClick={() => dismissToast(item.id)}
            aria-label={t('Close')}
            className="-mr-1 flex h-6 w-6 items-center justify-center rounded-sm text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
          >
            <XIcon />
          </button>
        </div>
      ))}
    </div>
  );
}
