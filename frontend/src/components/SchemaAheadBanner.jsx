import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { t } from '../i18n.js';

// For admins, when a newer Bindarr used this database (someone went back a
// version): automatic searches and discovery are paused until Bindarr is
// updated or the backup from before that upgrade is restored. It can't be
// hidden; System > Status says the same.
export default function SchemaAheadBanner() {
  const [ahead, setAhead] = useState(false);

  useEffect(() => {
    let alive = true;
    getJSON('/system/status')
      .then((body) => { if (alive) setAhead(Boolean(body?.schema_ahead)); })
      .catch(() => {});
    return () => { alive = false; };
  }, []);

  if (!ahead) return null;
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 md:px-6 py-2 text-sm border-b border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-100"
    >
      <span>
        {t('A newer Bindarr used this database, so automatic searches and discovery are paused. Update Bindarr, or restore the backup made before that upgrade. Searches you start still run.')}
      </span>
      <Link to="/system/backup" className="underline font-medium">
        {t('Backups')}
      </Link>
    </div>
  );
}
