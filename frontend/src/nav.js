import {
  Activity, Archive, Ban, BookImage, BookOpen, BookText, Bookmark, Calendar, CalendarClock, ChartColumn, Clock,
  Download, FolderInput, Headphones, HeartPulse, History, Layers, LayoutDashboard, ListOrdered,
  Monitor, Newspaper, PanelsTopLeft, ScrollText, Settings, User,
} from 'lucide-react';
import { N } from './i18n.js';

// One sidebar in Servarr order (DESIGN-RULES B1.2): the library, then Add
// or Import, Calendar, Activity, Wanted, then Settings, then System last.
// The open item shows its children under it. `admin: true` hides an item
// from a User (A8.2). A child is admin-only when its parent is, unless it
// says `admin: false`; a User gets those children moved up a level
// (History under Activity).
export const NAV = [
  {
    to: '/ebooks',
    adminTo: '/dashboard',
    icon: BookOpen,
    label: N('Library'),
    match: ['/dashboard', '/breakdowns', '/ebooks', '/audiobooks', '/comics', '/manga', '/magazines', '/books'],
    children: [
      { to: '/dashboard', label: N('Dashboard'), icon: LayoutDashboard, admin: true },
      { to: '/ebooks', label: N('eBooks'), icon: BookText },
      { to: '/audiobooks', label: N('Audiobooks'), icon: Headphones },
      { to: '/comics', label: N('Comics'), icon: PanelsTopLeft },
      { to: '/manga', label: N('Manga'), icon: BookImage },
      { to: '/magazines', label: N('Magazines'), icon: Newspaper },
      { to: '/breakdowns', label: N('Breakdowns'), icon: ChartColumn, admin: true },
    ],
  },
  { to: '/authors', icon: User, label: N('Authors') },
  { to: '/series', icon: Layers, label: N('Series') },
  { to: '/import', icon: FolderInput, label: N('Manual import'), admin: true },
  { to: '/calendar', icon: Calendar, label: N('Calendar') },
  {
    to: '/activity',
    icon: Activity,
    label: N('Activity'),
    attentionKey: 'activity',
    admin: true,
    match: ['/activity', '/history'],
    children: [
      { to: '/activity', label: N('Queue'), icon: ListOrdered },
      { to: '/history', label: N('History'), icon: Clock, admin: false },
      { to: '/activity/blocklist', label: N('Blocklist'), icon: Ban },
    ],
  },
  { to: '/wanted', icon: Bookmark, label: N('Wanted') },
  { to: '/settings', icon: Settings, label: N('Settings'), admin: true },
  {
    to: '/system/status',
    icon: Monitor,
    label: N('System'),
    admin: true,
    match: ['/system'],
    children: [
      { to: '/system/status', label: N('Status'), icon: HeartPulse },
      { to: '/system/tasks', label: N('Tasks'), icon: CalendarClock },
      { to: '/system/backup', label: N('Backup'), icon: Archive },
      { to: '/system/updates', label: N('Updates'), icon: Download },
      { to: '/system/events', label: N('Events'), icon: History },
      { to: '/system/logs', label: N('Logs'), icon: ScrollText },
    ],
  },
];

const under = (pathname, prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`);

// The sidebar as one person sees it: items they may open, each marked open
// when the page is in its part of the app.
export function navFor(admin, pathname) {
  const out = [];
  for (const item of NAV) {
    const children = (item.children || []).filter((c) => admin || !(c.admin ?? item.admin));
    const open = (item.match || [item.to]).some((m) => under(pathname, m));
    if (item.admin && !admin) {
      // An admin-only parent: a User gets its other children on their own.
      for (const c of children) out.push({ ...c, open: under(pathname, c.to) });
      continue;
    }
    out.push({ ...item, to: admin && item.adminTo ? item.adminTo : item.to, children, open });
  }
  return out;
}

