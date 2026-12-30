import MediaTab from '../components/MediaTab.jsx';
import { usePageTitle } from '../usePageTitle.js';
import { t } from '../i18n.js';

export default function Comics() {
  usePageTitle(t('Comics'));
  return (
    <MediaTab
      format="comic"
      pathPrefix="/comics"
      addLabel={t('+ Add Comic')}
      pairedFlagKey={null}
      pairedFlagLabel={null}
    />
  );
}
