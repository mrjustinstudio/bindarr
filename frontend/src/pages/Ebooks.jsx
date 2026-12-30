import MediaTab from '../components/MediaTab.jsx';
import { usePageTitle } from '../usePageTitle.js';
import { t } from '../i18n.js';

export default function Ebooks() {
  usePageTitle(t('eBooks'));
  return (
    <MediaTab
      format="ebook"
      pathPrefix="/ebooks"
      addLabel={t('+ Add eBook')}
      pairedFlagKey="also_audiobook"
      pairedFlagLabel={t('Also want the audiobook')}
    />
  );
}
