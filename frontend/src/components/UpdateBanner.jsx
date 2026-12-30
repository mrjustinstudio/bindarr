import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { t } from '../i18n.js';

// A slim line at the top of every page when a newer full release of Bindarr
// is out (the server checks GitHub once a day; System > Status turns it
// off). What's new opens System > Updates. Hiding it lasts until the next
// version.
const HIDDEN_KEY = 'bindarr.update-hidden';

export default function UpdateBanner() {
  const [info, setInfo] = useState(null);
  const [hidden, setHidden] = useState(() => {
    try {
      return localStorage.getItem(HIDDEN_KEY);
    } catch {
      return null;
    }
  });

  useEffect(() => {
    let alive = true;
    getJSON('/system/update')
      .then((body) => { if (alive) setInfo(body); })
      .catch(() => {});
    return () => { alive = false; };
  }, []);

  if (!info?.update_available || hidden === info.latest) return null;

  function hide() {
    try {
      localStorage.setItem(HIDDEN_KEY, info.latest);
    } catch {
      // private mode: hide for this visit only
    }
    setHidden(info.latest);
  }

  return (
    <div
      role="status"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 md:px-6 py-2 text-sm border-b border-teal-200 bg-teal-50 text-teal-900 dark:border-teal-900 dark:bg-teal-950/60 dark:text-teal-100"
    >
      <span>
        {t('Bindarr {latest} is out. You have {current}.', { latest: info.latest, current: info.current })}
      </span>
      {/* What's new opens System > Updates inside Bindarr (DESIGN-RULES A7.3). */}
      <Link to="/system/updates" className="underline font-medium">
        {t('What’s new')}
      </Link>
      <button
        type="button"
        onClick={hide}
        className="ml-auto font-medium text-teal-900 hover:underline dark:text-teal-100"
      >
        {t('Hide')}
      </button>
    </div>
  );
}
