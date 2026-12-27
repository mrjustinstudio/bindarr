import { describe, expect, test } from 'vitest';
import { activityBadge, wantedBadge } from './App.jsx';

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

describe('wantedBadge', () => {
  test('null when wanted is zero', () => {
    expect(wantedBadge({ wanted: 0 })).toBeNull();
    expect(wantedBadge({})).toBeNull();
  });

  test('renders neutral tone with the count', () => {
    const badge = wantedBadge({ wanted: 12 });
    expect(badge.tone).toBe('neutral');
    expect(badge.label).toBe('12');
    expect(badge.tooltip).toContain('12 monitored book');
  });

  test('caps display at 999+ when overflowing', () => {
    const badge = wantedBadge({ wanted: 5000 });
    expect(badge.label).toBe('999+');
  });

  test('singular tooltip when wanted=1', () => {
    const badge = wantedBadge({ wanted: 1 });
    expect(badge.tooltip).toBe('1 monitored book still wanted');
  });
});
