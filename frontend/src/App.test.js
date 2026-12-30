import { describe, expect, test } from 'vitest';
import { activityBadge } from './App.jsx';
import { navFor } from './nav.js';

// Sidebar badges are pure functions over the /api/queue/attention
// payload. Worth pinning the rendering decisions because they
// directly drive what the operator sees on every page.

describe('activityBadge', () => {
  test('null when both counts are zero (no badge surfaces)', () => {
    expect(activityBadge({ failed: 0, stuck: 0 })).toBeNull();
  });

  test('renders red alert tone with combined count + breakdown tooltip', () => {
    const badge = activityBadge({ failed: 3, stuck: 2 });
    expect(badge).not.toBeNull();
    expect(badge.tone).toBe('alert');
    expect(badge.label).toBe('5');
    expect(badge.tooltip).toContain('3 failed');
    expect(badge.tooltip).toContain('2 stuck');
  });

  test('caps display at 99+ when overflowing', () => {
    const badge = activityBadge({ failed: 200, stuck: 50 });
    expect(badge.label).toBe('99+');
  });

  test('singular tooltip when only failed', () => {
    const badge = activityBadge({ failed: 1, stuck: 0 });
    expect(badge.tooltip).toBe('Activity: 1 failed');
  });

  test('handles missing fields gracefully', () => {
    expect(activityBadge({})).toBeNull();
    expect(activityBadge({ failed: 1 })).not.toBeNull();
  });
});

// One sidebar in Servarr order (DESIGN-RULES B1.2), ending Settings then System.
const labels = (items) => items.map((i) => i.label);
describe('navFor', () => {
  test('an admin gets the Servarr order, Settings then System last', () => {
    expect(labels(navFor(true, '/wanted'))).toEqual([
      'Library', 'Authors', 'Series', 'Manual import', 'Calendar', 'Activity', 'Wanted', 'Settings', 'System',
    ]);
  });

  test('the open part of the app shows its children', () => {
    const items = navFor(true, '/system/logs');
    const system = items.find((i) => i.label === 'System');
    expect(system.open).toBe(true);
    expect(labels(system.children)).toEqual(['Status', 'Tasks', 'Backup', 'Updates', 'Events', 'Logs']);
    expect(items.find((i) => i.label === 'Library').open).toBe(false);
    const library = navFor(true, '/comics').find((i) => i.label === 'Library');
    expect(library.open).toBe(true);
    expect(labels(library.children)).toEqual(['Dashboard', 'eBooks', 'Audiobooks', 'Comics', 'Manga', 'Magazines', 'Breakdowns']);
    // A book page counts as the library; /systems is not System.
    expect(navFor(true, '/books/3').find((i) => i.label === 'Library').open).toBe(true);
    expect(navFor(true, '/systemsx').find((i) => i.label === 'System').open).toBe(false);
  });

  test('a User gets only what they can open, History moved up a level', () => {
    const items = navFor(false, '/history');
    expect(labels(items)).toEqual(['Library', 'Authors', 'Series', 'Calendar', 'History', 'Wanted']);
    expect(items.find((i) => i.label === 'History').open).toBe(true);
    const library = navFor(false, '/ebooks').find((i) => i.label === 'Library');
    expect(library.to).toBe('/ebooks');
    expect(labels(library.children)).toEqual(['eBooks', 'Audiobooks', 'Comics', 'Manga', 'Magazines']);
    expect(navFor(true, '/ebooks').find((i) => i.label === 'Library').to).toBe('/dashboard');
  });
});
