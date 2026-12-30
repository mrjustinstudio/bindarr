import MediaTab from '../components/MediaTab.jsx';
import { MagazineTitles } from './Serials.jsx';
import { usePageTitle } from '../usePageTitle.js';
import { t } from '../i18n.js';

export default function Magazines() {
  usePageTitle(t('Magazines'));
  return (
    <div className="space-y-6">
      <MagazineTitles />
      <div>
        <h2 className="mb-2 text-sm font-medium text-zinc-700 dark:text-zinc-300">{t('All issues')}</h2>
        <MediaTab
      format="magazine"
      pathPrefix="/magazines"
      addLabel={t('+ Add Magazine')}
      pairedFlagKey={null}
      pairedFlagLabel={null}
        />
      </div>
    </div>
  );
}
