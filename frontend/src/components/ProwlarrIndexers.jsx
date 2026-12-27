import { useEffect, useState } from 'react';
import { getJSON } from '../api.js';

// Settings > Connections > Prowlarr: which Prowlarr indexers Bindarr searches.
// A Prowlarr search waits for its slowest indexer, so leaving out a slow one
// keeps searches quick. Nothing chosen (the default) means all of them.
// `selected` and `onSave` come from the settings view (prowlarr_indexer_ids).
// Each tick stages into the Settings page's save bar, like every other field.
export default function ProwlarrIndexers({ selected = [], onSave }) {
  const [state, setState] = useState({ loading: true, indexers: [], error: null });
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    setState((s) => ({ ...s, loading: true }));
    getJSON('/indexers/prowlarr/indexers')
      .then((body) => {
        if (alive) setState({ loading: false, indexers: body.indexers || [], error: body.error || null });
      })
      .catch((e) => {
        if (alive) setState({ loading: false, indexers: [], error: e.message || String(e) });
      });
    return () => { alive = false; };
  }, [reload]);

  const { loading, indexers, error } = state;
  const allIds = indexers.map((i) => i.id);
  const current = selected.length ? selected.filter((id) => allIds.includes(id)) : allIds;
  const missing = selected.filter((id) => indexers.length && !allIds.includes(id));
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
        <span className="text-sm text-zinc-700 dark:text-zinc-300">Indexers to search</span>
        <button
          type="button"
          onClick={() => setReload((n) => n + 1)}
          className="text-xs text-teal-700 hover:underline dark:text-teal-400"
        >
          Reload list
        </button>
      </div>
      <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
        A Prowlarr search waits for its slowest indexer, so untick any that make searches slow.
        {selected.length > 0
          ? ' Indexers you add to Prowlarr later stay off here until you tick them.'
          : ' All are searched now, including ones you add to Prowlarr later.'}
      </p>
      {loading && <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">Loading Prowlarr&rsquo;s indexers&hellip;</p>}
      {!loading && error && (
        <p className="mt-2 text-xs text-red-600 dark:text-red-400">Couldn&rsquo;t load the indexers: {error}</p>
      )}
      {!loading && !error && indexers.length === 0 && (
        <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">Prowlarr has no indexers yet.</p>
      )}
      {!loading && indexers.length > 0 && (
        <ul className="mt-2 space-y-1">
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
                  {[ix.privacy, ix.protocol, ix.enabled ? null : 'off in Prowlarr'].filter(Boolean).join(' · ')}
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {missing.length > 0 && (
        <p className="mt-2 text-xs text-amber-700 dark:text-amber-400">
          {missing.length} chosen indexer{missing.length === 1 ? ' is' : 's are'} no longer in Prowlarr and{' '}
          {missing.length === 1 ? 'is' : 'are'} skipped.
        </p>
      )}
      {refused && (
        <p className="mt-2 text-xs text-amber-700 dark:text-amber-400">Keep at least one indexer ticked.</p>
      )}
    </div>
  );
}
