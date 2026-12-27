import { describe, expect, test } from 'vitest';
import {
  KIND_INFO,
  RETIRED_KINDS,
  STATUS_INFO,
  describeCounts,
  formatsLabel,
  shelfLabel,
} from './ReadingLists.jsx';

describe('describeCounts', () => {
  test('lists the non-zero statuses in a fixed order', () => {
    expect(describeCounts({ not_found: 2, added: 5, in_library: 0 })).toBe('5 added · 2 not found');
  });

  test('empty or missing counts', () => {
    expect(describeCounts({})).toBe('No books seen yet');
    expect(describeCounts(undefined)).toBe('No books seen yet');
  });
});

describe('formatsLabel', () => {
  test('names the wanted formats', () => {
    expect(formatsLabel({ want_ebook: true, want_audiobook: false })).toBe('ebook');
    expect(formatsLabel({ want_ebook: false, want_audiobook: true })).toBe('audiobook');
    expect(formatsLabel({ want_ebook: true, want_audiobook: true })).toBe('ebook + audiobook');
  });
});

describe('list types', () => {
  test('the types the API accepts, with the API default shelves', () => {
    expect(Object.keys(KIND_INFO)).toEqual([
      'goodreads',
      'openlibrary',
      'hardcover',
      'hardcover_trending',
      'openlibrary_trending',
      'hardcover_list',
      'openlibrary_list',
      'rss',
      'json',
      'bindarr',
      'csv',
    ]);
    expect(KIND_INFO.bindarr.defaultShelf).toBe('wanted');
    expect(KIND_INFO.bindarr.shelves).toEqual(['wanted', 'ebooks', 'audiobooks']);
    expect(KIND_INFO.hardcover_trending.defaultShelf).toBe('week');
    expect(KIND_INFO.openlibrary_trending.defaultShelf).toBe('weekly');
    expect(KIND_INFO.goodreads.defaultShelf).toBe('to-read');
    expect(KIND_INFO.openlibrary.defaultShelf).toBe('want-to-read');
    expect(KIND_INFO.hardcover.defaultShelf).toBe('want-to-read');
  });

  test('trending lists pick a period, each with words', () => {
    for (const kind of ['hardcover_trending', 'openlibrary_trending']) {
      expect(KIND_INFO[kind].shelfName).toBe('Period');
      for (const p of KIND_INFO[kind].shelves) expect(shelfLabel(kind, p)).not.toBe(p);
    }
    expect(shelfLabel('openlibrary_trending', 'daily')).toBe('Today');
    expect(shelfLabel('hardcover', 'want-to-read')).toBe('want-to-read');
  });

  test('closed sources keep a name for old lists but cannot be added', () => {
    expect(RETIRED_KINDS.nyt).toBe('New York Times best sellers');
    for (const kind of Object.keys(RETIRED_KINDS)) expect(KIND_INFO[kind]).toBeUndefined();
  });

  test('every item status has a label', () => {
    for (const s of ['added', 'in_library', 'pending', 'not_found', 'excluded']) {
      expect(STATUS_INFO[s].label).toBeTruthy();
    }
  });
});
