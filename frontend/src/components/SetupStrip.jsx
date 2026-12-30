import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router';

import { getJSON, postJSON } from '../api.js';
import { t, tp } from '../i18n.js';

// "Setup not finished: 2 steps left" for admins, until every step of the
// first-run checklist is done or skipped, or they dismiss it (A6.2).
export default function SetupStrip() {
  const { pathname } = useLocation();
  const [list, setList] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = () => getJSON('/setup').then((l) => { if (alive) setList(l); }).catch(() => {});
    load();
    window.addEventListener('bindarr:setup-changed', load);
    return () => { alive = false; window.removeEventListener('bindarr:setup-changed', load); };
  }, [pathname]);

  if (!list?.show_strip || pathname === '/setup') return null;

  async function dismiss() {
    try {
      setList(await postJSON('/setup/dismiss', {}));
    } catch {
      setList(null);
    }
  }

  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 md:px-6 py-2 text-sm border-b border-zinc-200 bg-zinc-100 text-zinc-800 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200">
      <span>{tp(list.left, 'Setup not finished: {n} step left.', 'Setup not finished: {n} steps left.')}</span>
      <Link to="/setup" className="underline font-medium">{t('Continue setup')}</Link>
      <button type="button" onClick={dismiss} className="ml-auto font-medium hover:underline">{t('Dismiss')}</button>
    </div>
  );
}
