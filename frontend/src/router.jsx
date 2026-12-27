import { lazy } from 'react';
import { Navigate, createBrowserRouter } from 'react-router';

import App from './App.jsx';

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
const Settings = lazy(() => import('./pages/Settings.jsx'));
const HostTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.HostTab })));
const ConnectionsTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.ConnectionsTab })));
const NotificationsTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.NotificationsTab })));
const QualityTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.QualityTab })));
const SchedulesTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.SchedulesTab })));
const SecurityTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.SecurityTab })));
const MaintenanceTab = lazy(() => import('./pages/Settings.jsx').then((m) => ({ default: m.MaintenanceTab })));
const ReadingLists = lazy(() => import('./pages/ReadingLists.jsx'));
const Activity = lazy(() => import('./pages/Activity.jsx'));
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

// Data router — required by `useBlocker` for the SPA navigation
// guard on Settings (declarative <BrowserRouter> + <Routes> doesn't
// support data-router hooks).
export const router = createBrowserRouter([
  {
    path: '/',
    element: <App />,
    children: [
      { index: true, element: <Navigate to="/dashboard" replace /> },
      { path: 'dashboard', element: <Dashboard /> },
      { path: 'breakdowns', element: <Breakdowns /> },
      { path: 'ebooks', element: <Ebooks /> },
      { path: 'audiobooks', element: <AudioBooks /> },
      { path: 'comics', element: <Comics /> },
      { path: 'magazines', element: <Magazines /> },
      {
        path: 'settings',
        element: <Settings />,
        children: [
          { index: true, element: <Navigate to="host" replace /> },
          { path: 'host', element: <HostTab /> },
          { path: 'connections', element: <ConnectionsTab /> },
          { path: 'notifications', element: <NotificationsTab /> },
          { path: 'quality', element: <QualityTab /> },
          { path: 'lists', element: <ReadingLists /> },
          { path: 'schedules', element: <SchedulesTab /> },
          { path: 'security', element: <SecurityTab /> },
          { path: 'maintenance', element: <MaintenanceTab /> },
        ],
      },
      { path: 'activity', element: <Activity /> },
      { path: 'authors', element: <Authors /> },
      { path: 'authors/:id', element: <AuthorDetail /> },
      { path: 'series', element: <Series /> },
      { path: 'series/:id', element: <SeriesDetail /> },
      { path: 'books/:id', element: <BookDetail /> },
      { path: 'import', element: <Import /> },
      { path: 'wanted', element: <Wanted /> },
      { path: 'calendar', element: <Calendar /> },
      { path: 'history', element: <History /> },
      { path: 'logs', element: <Logs /> },
    ],
  },
]);
