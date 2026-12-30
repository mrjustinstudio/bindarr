import { useEffect, useRef, useState } from 'react';
import { getJSON, postJSON } from '../api.js';
import { formatDate, timeAgo } from '../format.js';
import { toast, toastError } from '../feedback.js';
import Markdown from '../components/Markdown.jsx';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { t } from '../i18n.js';

// System > Updates (DESIGN-RULES A7.3, A7.4): every version with its change
// notes from GitHub, "You're on this one", and how to install. Bindarr
// never updates itself: you pull the new image.
export default function SystemUpdates() {
  // The System shell sets the page title.
  const [data, setData] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [checking, setChecking] = useState(false);
  const loaded = useRef(false);

  async function load() {
    try {
      setData(await getJSON('/system/updates'));
      loaded.current = true;
      setLoadError(null);
    } catch (e) {
      if (loaded.current) toastError(e);
      else setLoadError(e);
    }
  }

  useEffect(() => {
    getJSON('/system/updates').then(
      (body) => { setData(body); loaded.current = true; },
      setLoadError,
    );
  }, []);

  async function checkNow() {
    setChecking(true);
    try {
      const st = await postJSON('/system/update/check', {});
      await load();
      if (st?.error) toast.error(st.error);
      else toast(st?.update_available ? t('Bindarr {version} is out.', { version: st.latest }) : t('You’re on the newest version.'));
    } catch (e) {
      toastError(e);
    } finally {
      setChecking(false);
    }
  }

  return (
    <div className="max-w-3xl space-y-6">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex-1 min-w-0">
          <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-100">{t('Updates')}</h1>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">{t('What changed in each version of Bindarr.')}</p>
        </div>
        <button
          type="button"
          onClick={checkNow}
          disabled={checking}
          className="min-h-9 px-4 rounded-md text-sm font-medium border border-zinc-300 text-zinc-800 hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
        >
          {checking ? t('Checking…') : t('Check now')}
        </button>
      </div>

      {loadError ? (
        <ErrorCard error={loadError} onRetry={() => { setLoadError(null); load(); }} title={t('Couldn’t load the updates.')} />
      ) : data === null ? (
        <Loading shape="rows" count={3} label={t('Loading updates')} />
      ) : (
        <>
          <Summary data={data} />
          <Install install={data.install} newer={data.update_available} />
          <History data={data} />
        </>
      )}
    </div>
  );
}

// Under a day: "3h ago"; older: the date (DESIGN-RULES A2.4).
function asked(iso) {
  const at = new Date(iso).getTime();
  return Date.now() - at < 86_400_000 ? timeAgo(iso) : t('on {date}', { date: formatDate(iso) });
}

function Summary({ data }) {
  return (
    <section
      aria-label={t('This version')}
      className={`rounded-lg border p-4 ${
        data.update_available
          ? 'border-teal-300 bg-teal-50 dark:border-teal-800 dark:bg-teal-950/50'
          : 'border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900'
      }`}
    >
      <p className="font-medium text-zinc-900 dark:text-zinc-100">
        {data.update_available
          ? t('Bindarr {latest} is out. You have {current}.', { latest: data.latest, current: data.current })
          : data.latest
            ? t('You have Bindarr {current}, the newest version.', { current: data.current })
            : t('You have Bindarr {current}.', { current: data.current })}
      </p>
      <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
        {!data.enabled
          ? t('The daily check is off (Settings, Status). Check now still asks GitHub.')
          : data.checked_at
            ? t('Bindarr asks GitHub once a day and sends nothing about your install. Last asked {when}.', { when: asked(data.checked_at) })
            : t('Bindarr asks GitHub once a day and sends nothing about your install. It hasn’t asked yet.')}
      </p>
      {data.error && <p className="mt-1 text-sm text-amber-800 dark:text-amber-300">{data.error} {t('It tries again tomorrow.')}</p>}
    </section>
  );
}

function Install({ install, newer }) {
  if (!install) return null;
  return (
    <section aria-labelledby="install-h" className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <h2 id="install-h" className="font-semibold text-zinc-900 dark:text-zinc-100">{t('How to update')}</h2>
      <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
        {newer
          ? t('Bindarr doesn’t update itself. In the folder with your compose file, run:')
          : t('When a new version is out: In the folder with your compose file, run:')}
      </p>
      <pre className="mt-2 overflow-x-auto rounded-md bg-zinc-100 p-3 font-mono text-xs text-zinc-800 dark:bg-zinc-950 dark:text-zinc-200">{install.compose}</pre>
      <p className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">
        {t('Not using Compose? Pull {image} and recreate the container (on Unraid, Synology or Portainer, use its update button). Your books and settings stay: they live in the data folder, and Bindarr backs up its database before it upgrades it.', { image: <code className="font-mono text-xs">{install.image}:latest</code> })}
      </p>
      {install.guide_url && (
        <a href={install.guide_url} target="_blank" rel="noreferrer" className="mt-2 inline-block text-sm font-medium text-teal-700 underline dark:text-teal-300">
          {t('Read the update guide')}
        </a>
      )}
    </section>
  );
}

function History({ data }) {
  const list = data.releases || [];
  if (list.length === 0) {
    return (
      <Empty
        title={t('No change notes yet.')}
        action={data.releases_page ? { label: t('Open releases on GitHub'), onClick: () => window.open(data.releases_page, '_blank', 'noreferrer') } : undefined}
      >
        {data.checked_at && !data.latest
          ? t('GitHub had no full releases of Bindarr when it was last asked.')
          : t('They show here after the next check. Press Check now to ask GitHub.')}
      </Empty>
    );
  }
  return (
    <section aria-labelledby="history-h" className="space-y-3">
      <h2 id="history-h" className="font-semibold text-zinc-900 dark:text-zinc-100">{t('Versions')}</h2>
      <ol className="space-y-3">
        {list.map((r) => (
          <li key={r.version} className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">{r.version}</h3>
              {r.is_current && (
                <span className="rounded-md bg-green-100 px-2 py-0.5 text-xs font-medium text-green-800 dark:bg-green-900/40 dark:text-green-300">
                  {t('You’re on this one')}
                </span>
              )}
              {r.is_newer && (
                <span className="rounded-md bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-800 dark:bg-teal-900/50 dark:text-teal-200">
                  {t('New')}
                </span>
              )}
              {r.published_at && <span className="text-sm text-zinc-500 dark:text-zinc-400">{formatDate(r.published_at)}</span>}
              {r.url && (
                <a href={r.url} target="_blank" rel="noreferrer" className="ml-auto text-sm text-teal-700 underline dark:text-teal-300">
                  {t('On GitHub')}
                </a>
              )}
            </div>
            {r.name && r.name !== r.version && r.name !== `v${r.version}` && (
              <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">{r.name}</p>
            )}
            <div className="mt-3">
              {r.notes ? <Markdown text={r.notes} /> : <p className="text-sm text-zinc-500 dark:text-zinc-400">{t('No notes for this version.')}</p>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
