import { useIsAdmin } from '../me.js';
import { NotAllowed } from './states.jsx';
import { t } from '../i18n.js';

// Shows its children only to admins (DESIGN-RULES A8.2: people never see an
// admin button they can't use). `page` swaps the hidden content for the
// "Only admins can open this page" card (A3.7) instead of nothing.
export default function AdminOnly({ children, page = false, what }) {
  const admin = useIsAdmin();
  if (admin) return children;
  if (!page) return null;
  return <NotAllowed title={what ? t('Only admins can open {page}.', { page: t(what) }) : undefined} />;
}
