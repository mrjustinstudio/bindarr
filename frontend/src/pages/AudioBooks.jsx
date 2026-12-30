import MediaTab from '../components/MediaTab.jsx';
import { usePageTitle } from '../usePageTitle.js';
import { t } from '../i18n.js';

export default function AudioBooks() {
  usePageTitle(t('Audiobooks'));
  return (
    <MediaTab
      format="audiobook"
      pathPrefix="/audiobooks"
      addLabel={t('+ Add Audiobook')}
      pairedFlagKey="also_ebook"
      pairedFlagLabel={t('Also want the ebook')}
    />
  );
}
