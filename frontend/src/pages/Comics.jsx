import MediaTab from '../components/MediaTab.jsx';
import { usePageTitle } from '../usePageTitle.js';

export default function Comics() {
  usePageTitle('Comics');
  return (
    <MediaTab
      format="comic"
      pathPrefix="/comics"
      addLabel="+ Add Comic"
      pairedFlagKey={null}
      pairedFlagLabel={null}
    />
  );
}
