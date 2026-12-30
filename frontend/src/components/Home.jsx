import { Navigate } from 'react-router';

import { useIsAdmin } from '../me.js';

// Home: the dashboard for admins, the ebook shelf for everyone else (the
// dashboard is mostly downloads and health checks, which only admins see).
export default function Home({ dashboard }) {
  return useIsAdmin() ? dashboard : <Navigate to="/ebooks" replace />;
}
