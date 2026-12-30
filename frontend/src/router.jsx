import { lazy } from 'react';
import { Navigate, createBrowserRouter } from 'react-router';

import App from './App.jsx';
import AdminOnly from './components/AdminOnly.jsx';
import Home from './components/Home.jsx';
import { URL_BASE } from './api.js';
import { N } from './i18n.js';

// Each page route ships its own chunk via React.lazy. Vite dedupes
// repeat dynamic imports of the same module, so the seven Settings
// tab named exports below all collapse into a single Settings chunk
// that loads when any /settings/* route activates.
const Dashboard = lazy(() => import('./pages/Dashboard.jsx'));
const Breakdowns = lazy(() => import('./pages/Breakdowns.jsx'));
const Ebooks = lazy(() => import('./pages/Ebooks.jsx'));
const AudioBooks = lazy(() => import('./pages/AudioBooks.jsx'));
const Comics = lazy(() => import('./pages/Comics.jsx'));
const Magazines = lazy(() => import('./pages/Magazines.jsx'));
const Manga = lazy(() => import('./pages/Serials.jsx').then((m) => ({ default: m.Manga })));
const MangaSeries = lazy(() => import('./pages/Serials.jsx').then((m) => ({ default: m.MangaSeries })));
const MagazineTitle = lazy(() => import('./pages/Serials.jsx').then((m) => ({ default: m.MagazineTitle })));
const Settings = lazy(() => import('./pages/Settings.jsx'));
const HostTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.HostTab })));
const ConnectionsTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.ConnectionsTab })));
const IndexersTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.IndexersTab })));
const DownloadClientsTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.DownloadClientsTab })));
const MetadataTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.MetadataTab })));
const SettingsIndex = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.SettingsIndex })));
const NotificationsTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.NotificationsTab })));
const QualityTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.QualityTab })));
const SchedulesTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.SchedulesTab })));
const System = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.System })));
const Events = lazy(() => import('./pages/Events.jsx'));
const LibraryFolders = lazy(() => import('./pages/LibraryFolders.jsx'));
const MoveOver = lazy(() => import('./pages/MoveOver.jsx'));
const FolderScan = lazy(() => import('./pages/FolderScan.jsx'));
const SecurityTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.SecurityTab })));
const MaintenanceTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.MaintenanceTab })));
const BackupsTab = lazy(() => import('./pages/SettingsSystem.jsx').then((m) => ({ default: m.BackupsTab })));
const StatusTab = lazy(() => import('./pages/SettingsSystem.jsx').then((m) => ({ default: m.StatusTab })));
const ReadingLists = lazy(() => import('./pages/ReadingLists.jsx'));
const Activity = lazy(() => import('./pages/Activity.jsx'));
const Setup = lazy(() => import('./pages/Setup.jsx'));
const Blocklist = lazy(() => import('./pages/Activity.jsx').then((m) => ({ default: m.Blocklist })));
const Authors = lazy(() => import('./pages/Authors.jsx'));
const AuthorDetail = lazy(() => import('./pages/AuthorDetail.jsx'));
const Series = lazy(() => import('./pages/Series.jsx'));
const SeriesDetail = lazy(() => import('./pages/SeriesDetail.jsx'));
const BookDetail = lazy(() => import('./pages/BookDetail.jsx'));
const Import = lazy(() => import('./pages/Import.jsx'));
const Wanted = lazy(() => import('./pages/Wanted.jsx'));
const Calendar = lazy(() => import('./pages/Calendar.jsx'));
const History = lazy(() => import('./pages/History.jsx'));
const Logs = lazy(() => import('./pages/Logs.jsx'));
const SystemUpdates = lazy(() => import('./pages/SystemUpdates.jsx'));
const UsersTab = lazy(() => import('./pages/Users.jsx'));
const Account = lazy(() => import('./pages/Account.jsx'));

// Admin pages: a User sees "Only admins can open this page" (DESIGN-RULES
// A3.7), not a redirect. The server refuses their calls as well.
const admin = (el, what) => <AdminOnly page what={what}>{el}</AdminOnly>;



// Data router — required by `useBlocker` for the SPA navigation
// guard on Settings (declarative <BrowserRouter> + <Routes> doesn't
// support data-router hooks).
export const routes = [
  {
    path: '/',
    element: <App />,
    children: [
      { index: true, element: <Navigate to="/dashboard" replace /> },
      { path: 'dashboard', element: <Home dashboard={<Dashboard />} /> },
      { path: 'breakdowns', element: admin(<Breakdowns />, N('Breakdowns')) },
      { path: 'ebooks', element: <Ebooks /> },
      { path: 'audiobooks', element: <AudioBooks /> },
      { path: 'comics', element: <Comics /> },
      { path: 'magazines', element: <Magazines /> },
      { path: 'magazines/titles/:id', element: <MagazineTitle /> },
      { path: 'manga', element: <Manga /> },
      { path: 'manga/series/:id', element: <MangaSeries /> },
      {
        path: 'settings',
        element: admin(<Settings />, N('Settings')),
        children: [
          { index: true, element: <SettingsIndex /> },
          { path: 'host', element: <HostTab /> },
          { path: 'folders', element: <LibraryFolders /> },
          { path: 'folders/:folderId/scan', element: <FolderScan /> },
          { path: 'moving-over', element: <MoveOver /> },
          { path: 'connections', element: <ConnectionsTab /> },
          { path: 'indexers', element: <IndexersTab /> },
          { path: 'download-clients', element: <DownloadClientsTab /> },
          { path: 'metadata', element: <MetadataTab /> },
          { path: 'notifications', element: <NotificationsTab /> },
          { path: 'quality', element: <QualityTab /> },
          { path: 'lists', element: <ReadingLists /> },
          { path: 'security', element: <SecurityTab /> },
          { path: 'users', element: <UsersTab /> },
          { path: 'maintenance', element: <MaintenanceTab /> },
          // These moved to System; old links and bookmarks still land.
          { path: 'schedules', element: <Navigate to="/system/tasks" replace /> },
          { path: 'backups', element: <Navigate to="/system/backup" replace /> },
          { path: 'status', element: <Navigate to="/system/status" replace /> },
        ],
      },
      { path: 'activity', element: admin(<Activity />, N('Activity')) },
      { path: 'setup', element: admin(<Setup />, N('Setup')) },
      { path: 'activity/blocklist', element: admin(<Blocklist />, N('Blocklist')) },
      { path: 'authors', element: <Authors /> },
      { path: 'authors/:id', element: <AuthorDetail /> },
      { path: 'series', element: <Series /> },
      { path: 'series/:id', element: <SeriesDetail /> },
      { path: 'books/:id', element: <BookDetail /> },
      { path: 'import', element: admin(<Import />, N('Manual import')) },
      { path: 'wanted', element: <Wanted /> },
      { path: 'calendar', element: <Calendar /> },
      { path: 'history', element: <History /> },
      {
        // DESIGN-RULES B4: the same six System pages in every app.
        path: 'system',
        element: admin(<System />, N('System')),
        children: [
          { index: true, element: <Navigate to="status" replace /> },
          { path: 'status', element: <StatusTab /> },
          { path: 'tasks', element: <SchedulesTab /> },
          { path: 'backup', element: <BackupsTab /> },
          { path: 'updates', element: <SystemUpdates /> },
          { path: 'events', element: <Events /> },
          { path: 'logs', element: <Logs /> },
        ],
      },
      { path: 'logs', element: <Navigate to="/system/logs" replace /> },
      { path: 'account', element: <Account /> },
    ],
  },
];

export const router = createBrowserRouter(routes, { basename: URL_BASE || '/' });
