import { useEffect, useState } from 'react';
import { isOnline, onConnectionChange, ping } from '../api.js';
import { t } from '../i18n.js';

// "Can't reach Bindarr. Retrying…" across the top when Bindarr's own server
// stops answering (DESIGN-RULES A3.5). Pages keep what they last showed;
// this asks the server every few seconds and goes away when it answers.
export const RETRY_MS = 5000;

export default function ConnectionBanner() {
  const [online, setOnline] = useState(isOnline);

  useEffect(() => onConnectionChange(setOnline), []);

  useEffect(() => {
    if (online) return undefined;
    let stop = false;
    const timer = setInterval(async () => {
      if (!stop) await ping();
    }, RETRY_MS);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [online]);

  if (online) return null;
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 md:px-6 py-2 text-sm border-b border-red-200 bg-red-50 text-red-900 dark:border-red-900/60 dark:bg-red-950/60 dark:text-red-100"
    >
      <span className="font-medium">{t('Can’t reach Bindarr. Retrying…')}</span>
      <span className="text-red-800 dark:text-red-300">{t('This page shows what it last had.')}</span>
      <button
        type="button"
        onClick={() => ping()}
        className="ml-auto underline font-medium"
      >
        {t('Try now')}
      </button>
    </div>
  );
}
