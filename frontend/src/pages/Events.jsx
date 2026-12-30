import { useEffect, useState } from 'react';

import { getJSON } from '../api.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { formatDate, timeAgo } from '../format.js';
import { t } from '../i18n.js';

// System > Events (DESIGN-RULES B4.5): what happened, admin actions
// included: people added, roles changed, passwords reset, sign-in reset.
// Downloads and imports have their own page, History.
export default function Events() {
  const [events, setEvents] = useState(null);
  const [error, setError] = useState(null);
  const [tries, setTries] = useState(0);

  useEffect(() => {
    let live = true;
    getJSON('/system/events?limit=500')
      .then((r) => { if (live) setEvents(r.events); })
      .catch((e) => { if (live) setError(e); });
    return () => { live = false; };
  }, [tries]);

  function retry() {
    setError(null);
    setEvents(null);
    setTries((n) => n + 1);
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Events')}</h1>
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          {t('Changes people made in Bindarr, newest first. Downloads and imports are on History.')}
        </p>
      </div>
      {error ? (
        <ErrorCard error={error} onRetry={retry} title={t('Couldn’t load the events.')} />
      ) : !events ? (
        <Loading shape="rows" count={4} label={t('Loading events')} />
      ) : events.length === 0 ? (
        <Empty title={t('Nothing has happened yet.')}>
          {t('Adding people, changing roles and resetting passwords show up here.')}
        </Empty>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
          <table className="w-full text-sm">
            <thead className="bg-zinc-50 text-left text-xs uppercase tracking-wide text-zinc-500 dark:bg-zinc-900 dark:text-zinc-400">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">{t('When')}</th>
                <th scope="col" className="px-3 py-2 font-medium">{t('Who')}</th>
                <th scope="col" className="px-3 py-2 font-medium">{t('What')}</th>
                <th scope="col" className="px-3 py-2 font-medium">{t('Details')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-950">
              {events.map((e) => (
                <tr key={e.id}>
                  <td className="whitespace-nowrap px-3 py-2 text-zinc-600 dark:text-zinc-400" title={formatDate(e.at)}>
                    {timeAgo(e.at)}
                  </td>
                  <td className="px-3 py-2 font-medium text-zinc-900 dark:text-zinc-100">{e.actor}</td>
                  <td className="px-3 py-2 text-zinc-700 dark:text-zinc-300">
                    {e.action}
                    {e.target && <> <span className="font-medium">{e.target}</span></>}
                  </td>
                  <td className="px-3 py-2 text-zinc-600 dark:text-zinc-400">{e.detail || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
