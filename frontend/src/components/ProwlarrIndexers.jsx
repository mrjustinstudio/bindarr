import { useEffect, useRef, useState } from 'react';
import { getJSON, postJSON } from '../api.js';
import { formatUntil } from '../format.js';
import { toast, toastError } from '../feedback.js';
import { Empty, ErrorCard, Loading } from './states.jsx';
import { Pause } from 'lucide-react';
import { t, tp } from '../i18n.js';

// Settings > Indexers > Prowlarr: which Prowlarr indexers Bindarr searches.
// A Prowlarr search waits for its slowest indexer, so leaving out a slow one
// keeps searches quick. Nothing chosen (the default) means all of them.
// `selected` and `onSave` come from the settings view (prowlarr_indexer_ids).
// Each tick stages into the Settings page's save bar, like every other field.
export default function ProwlarrIndexers({ selected = [], onSave }) {
  // null until Prowlarr first answers: placeholders, not "no indexers".
  const [indexers, setIndexers] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const loaded = useRef(false);
  const [reload, setReload] = useState(0);
  // Indexers paused after refusing grabs (429 or 5xx), by name.
  const [paused, setPaused] = useState({});

  function takeStatus(body) {
    const map = {};
    for (const r of body.indexers || []) if (r.paused) map[r.name] = r;
    setPaused(map);
  }

  useEffect(() => {
    let alive = true;
    getJSON('/indexers/status')
      .then((body) => { if (alive) takeStatus(body); })
      .catch(() => {});
    return () => { alive = false; };
  }, [reload]);

  async function resume(name) {
    try {
      takeStatus(await postJSON(`/indexers/status/${encodeURIComponent(name)}/resume`, {}));
      toast(t('{name} resumed', { name }));
    } catch (e) {
      toastError(e);
    }
  }

  // The endpoint always answers 200 and puts Prowlarr's own trouble in
  // `error`. A failed first load shows the error card; a failed reload
  // keeps the list on screen and says so in a toast.
  useEffect(() => {
    let alive = true;
    function fail(e) {
      if (!alive) return;
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
    getJSON('/indexers/prowlarr/indexers')
      .then((body) => {
        if (!alive) return;
        if (body.error) return fail(body.error);
        loaded.current = true;
        setLoadError(null);
        setIndexers(body.indexers || []);
      })
      .catch(fail);
    return () => { alive = false; };
  }, [reload]);

  function reloadList() {
    setReload((n) => n + 1);
  }

  function retry() {
    setLoadError(null);
    reloadList();
  }

  const list = indexers || [];
  const allIds = list.map((i) => i.id);
  const current = selected.length ? selected.filter((id) => allIds.includes(id)) : allIds;
  const missing = selected.filter((id) => list.length && !allIds.includes(id));
  const [refused, setRefused] = useState(false);

  function stage(next) {
    // Every indexer ticked is stored as "all", so ones added later are searched too.
    const everything = allIds.every((id) => next.includes(id));
    onSave(everything ? [] : allIds.filter((id) => next.includes(id)));
  }

  function toggle(id) {
    if (current.includes(id) && current.length === 1) {
      setRefused(true); // searching no indexer at all would find nothing
      return;
    }
    setRefused(false);
    stage(current.includes(id) ? current.filter((x) => x !== id) : [...current, id]);
  }

  return (
    <div className="pt-3 border-t border-zinc-200 dark:border-zinc-800">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm text-zinc-700 dark:text-zinc-300">{t('Indexers to search')}</span>
        <button
          type="button"
          onClick={reloadList}
          className="text-xs text-teal-700 hover:underline dark:text-teal-400"
        >
          {t('Refresh list')}
        </button>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
        {t('A Prowlarr search waits for its slowest indexer, so untick any that make searches slow.')}
        {' '}
        {selected.length > 0
          ? t('Indexers you add to Prowlarr later stay off here until you tick them.')
          : t('All are searched now, including ones you add to Prowlarr later.')}
      </p>
      <div className="mt-2">
        {loadError ? (
          <ErrorCard compact error={loadError} onRetry={retry} title={t('Couldn’t load Prowlarr’s indexers.')} />
        ) : indexers === null ? (
          <Loading shape="rows" count={3} label={t('Loading Prowlarr’s indexers')} />
        ) : indexers.length === 0 ? (
          <Empty compact title={t('Prowlarr has no indexers yet.')} action={{ label: t('Refresh list'), onClick: reloadList }}>
            {t('Add indexers in Prowlarr, then refresh this list.')}
          </Empty>
        ) : (
          <ul className="space-y-1">
            {indexers.map((ix) => (
              <li key={ix.id}>
                <label className="flex items-center gap-2 text-sm text-zinc-800 dark:text-zinc-200">
                  <input
                    type="checkbox"
                    checked={current.includes(ix.id)}
                    onChange={() => toggle(ix.id)}
                    className="accent-teal-600"
                  />
                  <span>{ix.name}</span>
                  <span className="text-xs text-zinc-500 dark:text-zinc-400">
                    {[ix.privacy, ix.protocol, ix.enabled ? null : t('off in Prowlarr')].filter(Boolean).join(' · ')}
                  </span>
                </label>
                {paused[ix.name] && (
                  <div className="ml-6 mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                    <span
                      className="px-1.5 py-0.5 rounded-sm bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"
                      title={paused[ix.name].last_error || ''}
                    >
                      <Pause size={12} className="inline-block shrink-0 align-[-2px]" aria-hidden="true" />{' '}
                      {tp(paused[ix.name].failures,
                        'Paused until {until} after {n} refusal in a row',
                        'Paused until {until} after {n} refusals in a row',
                        { until: formatUntil(paused[ix.name].paused_until) })}
                    </span>
                    <button
                      type="button"
                      onClick={() => resume(ix.name)}
                      className="text-teal-700 hover:underline dark:text-teal-400"
                    >
                      {t('Resume now')}
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      {missing.length > 0 && (
        <p className="mt-2 text-xs text-amber-700 dark:text-amber-400">
          {tp(missing.length,
            '{n} chosen indexer is no longer in Prowlarr and is skipped.',
            '{n} chosen indexers are no longer in Prowlarr and are skipped.')}
        </p>
      )}
      <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
        {t('An indexer that refuses a download (too many requests, or a server error) is paused for 5 minutes, then longer after each refusal in a row, up to a day. A good grab ends the pause.')}
      </p>
      {refused && (
        <p className="mt-2 text-xs text-amber-700 dark:text-amber-400">{t('Keep at least one indexer ticked.')}</p>
      )}
    </div>
  );
}
