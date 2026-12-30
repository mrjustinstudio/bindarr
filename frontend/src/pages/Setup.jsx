import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { Check, CircleDashed, SkipForward } from 'lucide-react';

import { getJSON, postJSON } from '../api.js';
import { toastError } from '../feedback.js';
import { usePageTitle } from '../usePageTitle.js';
import { ErrorCard, Loading } from '../components/states.jsx';
import { t, tp } from '../i18n.js';

// First-run setup checklist (DESIGN-RULES A6.2): one step per connection,
// each with Skip. A step turns Done by itself once Bindarr sees it set up.
export default function Setup() {
  usePageTitle(t('Set up Bindarr'));
  const [list, setList] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function load() {
    try {
      setList(await getJSON('/setup'));
      setError(null);
    } catch (e) {
      setError(e);
    }
  }
  useEffect(() => { load(); }, []);

  async function act(path, body) {
    setBusy(true);
    try {
      setList(await postJSON(path, body));
      window.dispatchEvent(new Event('bindarr:setup-changed'));
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <ErrorCard error={error} onRetry={load} title={t('Couldn’t load the setup checklist.')} />;
  if (!list) return <Loading shape="rows" count={6} label={t('Loading the setup checklist')} />;

  return (
    <div className="max-w-3xl space-y-4">
      <div>
        <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{t('Set up Bindarr')}</h1>
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          {list.left === 0
            ? t('Everything is set up or skipped. You can come back here any time from Settings.')
            : tp(list.left,
              '{n} step left. Each one opens the page to set it up; a step turns Done by itself.',
              '{n} steps left. Each one opens the page to set it up; a step turns Done by itself.')}
        </p>
      </div>
      <ol className="space-y-2">
        {list.steps.map((s, i) => (
          <li key={s.key} className="flex flex-wrap items-start gap-3 rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
            <StepMark step={s} n={i + 1} />
            <div className="flex-1 min-w-48">
              <p className="font-medium text-zinc-900 dark:text-zinc-100">{s.title}</p>
              <p className="text-sm text-zinc-500 dark:text-zinc-400">{s.summary}</p>
            </div>
            <div className="flex items-center gap-2">
              {s.done ? (
                <span className="text-sm text-teal-700 dark:text-teal-300">{t('Done')}</span>
              ) : (
                <>
                  <Link
                    to={s.to}
                    className="inline-flex items-center h-9 px-3 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 dark:bg-teal-500 dark:text-zinc-950 dark:hover:bg-teal-400"
                  >
                    {t('Set up')}
                  </Link>
                  {s.skipped ? (
                    <button type="button" disabled={busy} onClick={() => act('/setup/unskip', { key: s.key })}
                      className="h-9 px-3 rounded-md text-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800">
                      {t('Undo skip')}
                    </button>
                  ) : (
                    <button type="button" disabled={busy} onClick={() => act('/setup/skip', { key: s.key })}
                      className="h-9 px-3 rounded-md text-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800">
                      {t('Skip')}
                    </button>
                  )}
                </>
              )}
            </div>
          </li>
        ))}
      </ol>
      <Link to="/dashboard" className="inline-block text-sm text-teal-700 underline underline-offset-2 dark:text-teal-400">
        {t('Go to the dashboard')}
      </Link>
    </div>
  );
}

function StepMark({ step, n }) {
  if (step.done) return <span className="mt-0.5 inline-flex h-7 w-7 items-center justify-center rounded-full bg-teal-600 text-white" aria-label={t('Done')}><Check size={16} aria-hidden="true" /></span>;
  if (step.skipped) return <span className="mt-0.5 inline-flex h-7 w-7 items-center justify-center rounded-full bg-zinc-200 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300" aria-label={t('Skipped')}><SkipForward size={14} aria-hidden="true" /></span>;
  return (
    <span className="mt-0.5 inline-flex h-7 w-7 items-center justify-center rounded-full border border-zinc-300 text-xs text-zinc-600 dark:border-zinc-700 dark:text-zinc-300" aria-label={t('Step {n}, to do', { n })}>
      <CircleDashed size={14} aria-hidden="true" className="sr-only" />{n}
    </span>
  );
}
