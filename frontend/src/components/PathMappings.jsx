import { useState } from 'react';
import { confirmAction } from '../feedback.js';
import { t } from '../i18n.js';

// Settings > Download clients > Remote path mappings. When the download client
// sees its files under another folder than Bindarr does (it runs in another
// container, on a seedbox, or on another machine), each row swaps the
// client's folder for Bindarr's. Changes stage into the page's save bar.
export default function PathMappings({ value = [], onSave }) {
  const [draft, setDraft] = useState({ remote: '', local: '' });
  const input =
    'w-full px-2 py-1.5 rounded-sm bg-white border border-zinc-300 text-sm font-mono text-zinc-900 focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400';

  function add() {
    const remote = draft.remote.trim();
    const local = draft.local.trim();
    if (!remote || !local) return;
    onSave([...value.filter((m) => m.remote !== remote), { remote, local }]);
    setDraft({ remote: '', local: '' });
  }

  async function remove(m) {
    const ok = await confirmAction({
      title: t('Remove this path mapping?'),
      body: t('Once you save, Bindarr stops swapping this folder, and downloads under it may not be found.'),
      detail: `${m.remote} → ${m.local}`,
      action: t('Remove mapping'),
    });
    if (ok) onSave(value.filter((x) => x.remote !== m.remote));
  }

  return (
    <div className="space-y-3">
      <p className="text-xs text-zinc-500 dark:text-zinc-400">
        {t('Only needed when your download client sees its downloads under a different folder than Bindarr does. For example, the client saves to {remote} and Bindarr finds the same folder at {local}. Leave empty when both see the same paths.', {
          remote: <span className="font-mono">/downloads</span>,
          local: <span className="font-mono">/data/downloads</span>,
        })}
      </p>
      {value.length > 0 && (
        <ul className="divide-y divide-zinc-200 rounded-md border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
          {value.map((m) => (
            <li key={m.remote} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-sm">
              <span className="font-mono text-zinc-800 dark:text-zinc-200 break-all">{m.remote}</span>
              <span className="text-zinc-500 dark:text-zinc-400" aria-label={t('becomes')}>&rarr;</span>
              <span className="font-mono text-zinc-800 dark:text-zinc-200 break-all">{m.local}</span>
              <button
                type="button"
                onClick={() => remove(m)}
                className="ml-auto text-red-700 hover:underline dark:text-red-400"
              >
                {t('Remove')}
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] items-end">
        <label className="block text-xs text-zinc-700 dark:text-zinc-300">
          {t('Download client’s folder')}
          <input
            value={draft.remote}
            onChange={(e) => setDraft({ ...draft, remote: e.target.value })}
            placeholder="/downloads"
            className={`mt-1 ${input}`}
          />
        </label>
        <label className="block text-xs text-zinc-700 dark:text-zinc-300">
          {t('Same folder for Bindarr')}
          <input
            value={draft.local}
            onChange={(e) => setDraft({ ...draft, local: e.target.value })}
            onKeyDown={(e) => { if (e.key === 'Enter') add(); }}
            placeholder="/data/downloads"
            className={`mt-1 ${input}`}
          />
        </label>
        <button
          type="button"
          onClick={add}
          disabled={!draft.remote.trim() || !draft.local.trim()}
          className="px-3 py-1.5 rounded-md text-sm font-medium border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950"
        >
          {t('Add')}
        </button>
      </div>
    </div>
  );
}
