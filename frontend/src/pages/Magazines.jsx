import MediaTab from '../components/MediaTab.jsx';
import { usePageTitle } from '../usePageTitle.js';

export default function Magazines() {
  usePageTitle('Magazines');
  return (
    <MediaTab
      format="magazine"
      pathPrefix="/magazines"
      addLabel="+ Add Magazine"
      pairedFlagKey={null}
      pairedFlagLabel={null}
    />
  );
}
