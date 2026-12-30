import { Loader2, Power } from 'lucide-react';
import { io, useLifecycle } from '../lifecycle.js';
import { t } from '../i18n.js';

// Covers the page while Bindarr restarts (and reloads it when it's back),
// or after it has shut down. See lifecycle.js.
export default function LifecycleOverlay() {
  const { phase } = useLifecycle();
  if (!phase) return null;
  const stopped = phase === 'stopped';
  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="lifecycle-title"
      className="fixed inset-0 mt-0! z-50 flex items-center justify-center bg-zinc-950/60 p-4"
    >
      <div className="w-full max-w-sm rounded-lg border border-zinc-200 bg-white p-5 text-center shadow-xl dark:border-zinc-800 dark:bg-zinc-900">
        {stopped
          ? <Power size={28} className="mx-auto text-zinc-500" aria-hidden="true" />
          : <Loader2 size={28} className="mx-auto animate-spin text-teal-600 dark:text-teal-400" aria-hidden="true" />}
        <h2 id="lifecycle-title" className="mt-3 text-lg font-semibold text-zinc-900 dark:text-zinc-100">
          {stopped ? t('Bindarr has shut down') : t('Restarting…')}
        </h2>
        <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400" aria-live="polite">
          {stopped && t('Start it again the way you usually start it, then reload this page.')}
          {phase === 'restarting' && t('This page reloads by itself when Bindarr is back.')}
          {phase === 'slow' && t('Bindarr hasn’t come back yet. Check that it’s running (its container or service), and this page still reloads by itself when it answers.')}
        </p>
        {(stopped || phase === 'slow') && (
          <button
            type="button"
            onClick={() => io.reload()}
            className="mt-4 min-h-[40px] rounded-md border border-zinc-300 px-4 text-sm text-zinc-700 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            {t('Reload now')}
          </button>
        )}
      </div>
    </div>
  );
}
