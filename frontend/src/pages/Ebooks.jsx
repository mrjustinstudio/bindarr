import MediaTab from '../components/MediaTab.jsx';
import { usePageTitle } from '../usePageTitle.js';

export default function Ebooks() {
  usePageTitle('eBooks');
  return (
    <MediaTab
      format="ebook"
      pathPrefix="/ebooks"
      addLabel="+ Add eBook"
      pairedFlagKey="also_audiobook"
      pairedFlagLabel="Also want the audiobook"
    />
  );
}
