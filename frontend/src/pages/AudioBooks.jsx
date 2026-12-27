import MediaTab from '../components/MediaTab.jsx';
import { usePageTitle } from '../usePageTitle.js';

export default function AudioBooks() {
  usePageTitle('Audiobooks');
  return (
    <MediaTab
      format="audiobook"
      pathPrefix="/audiobooks"
      addLabel="+ Add Audiobook"
      pairedFlagKey="also_ebook"
      pairedFlagLabel="Also want the ebook"
    />
  );
}
