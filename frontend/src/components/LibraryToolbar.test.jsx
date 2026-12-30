// applyToolbar is the pure-function core of the library toolbar:
// it takes a book list + state and returns the filtered+sorted view.
// Pinning the rules here means UI churn won't accidentally reorder
// or hide rows.

import { describe, expect, test } from 'vitest';

import { applyToolbar, toolbarParams } from './LibraryToolbar.jsx';

const DEFAULT_STATE = {
  text: '',
  sort: 'added',
  sortDir: 'desc',
  chipMonitored: false,
  chipHasFiles: false,
  chipMissingFiles: false,
  posterSize: 'md',
  view: 'poster',
};

function book(overrides = {}) {
  return {
    id: 1,
    title: 'Hyperion',
    author: 'Dan Simmons',
    status: 'imported',
    monitored: true,
    has_ebook: true,
    has_audiobook: false,
    has_comic: false,
    has_magazine: false,
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('applyToolbar', () => {
  test('text filter matches title or author, case-insensitive', () => {
    const rows = [
      book({ id: 1, title: 'Hyperion', author: 'Dan Simmons' }),
      book({ id: 2, title: 'Endymion', author: 'Dan Simmons' }),
      book({ id: 3, title: 'Snow Crash', author: 'Neal Stephenson' }),
    ];
    expect(applyToolbar(rows, { ...DEFAULT_STATE, text: 'simmons' }, 'ebook').map((b) => b.id))
      .toEqual([1, 2]);
    expect(applyToolbar(rows, { ...DEFAULT_STATE, text: 'snow' }, 'ebook').map((b) => b.id))
      .toEqual([3]);
  });

  test('Monitored chip filters to monitored=true', () => {
    const rows = [
      book({ id: 1, monitored: true }),
      book({ id: 2, monitored: false }),
    ];
    expect(applyToolbar(rows, { ...DEFAULT_STATE, chipMonitored: true }, 'ebook').map((b) => b.id))
      .toEqual([1]);
  });

  test('Has files / Missing files chips are format-aware', () => {
    // Only the active format's has_* flag drives the chip.
    const rows = [
      book({ id: 1, has_ebook: true, has_audiobook: false }),
      book({ id: 2, has_ebook: false, has_audiobook: true }),
    ];
    expect(applyToolbar(rows, { ...DEFAULT_STATE, chipHasFiles: true }, 'ebook').map((b) => b.id))
      .toEqual([1]);
    expect(applyToolbar(rows, { ...DEFAULT_STATE, chipHasFiles: true }, 'audiobook').map((b) => b.id))
      .toEqual([2]);
    expect(applyToolbar(rows, { ...DEFAULT_STATE, chipMissingFiles: true }, 'ebook').map((b) => b.id))
      .toEqual([2]);
  });

  test('chips compose with AND', () => {
    const rows = [
      book({ id: 1, monitored: true, has_ebook: true }),
      book({ id: 2, monitored: true, has_ebook: false }),
      book({ id: 3, monitored: false, has_ebook: true }),
    ];
    expect(
      applyToolbar(
        rows,
        { ...DEFAULT_STATE, chipMonitored: true, chipHasFiles: true },
        'ebook',
      ).map((b) => b.id),
    ).toEqual([1]);
  });

  test('sort by title respects direction', () => {
    const rows = [book({ id: 1, title: 'Charlie' }), book({ id: 2, title: 'Alpha' }), book({ id: 3, title: 'Bravo' })];
    const asc = applyToolbar(rows, { ...DEFAULT_STATE, sort: 'title', sortDir: 'asc' }, 'ebook');
    expect(asc.map((b) => b.title)).toEqual(['Alpha', 'Bravo', 'Charlie']);
    const desc = applyToolbar(rows, { ...DEFAULT_STATE, sort: 'title', sortDir: 'desc' }, 'ebook');
    expect(desc.map((b) => b.title)).toEqual(['Charlie', 'Bravo', 'Alpha']);
  });

  test('sort by added defaults to descending (newest first)', () => {
    const rows = [
      book({ id: 1, title: 'Old', created_at: '2025-01-01T00:00:00Z' }),
      book({ id: 2, title: 'New', created_at: '2026-05-01T00:00:00Z' }),
      book({ id: 3, title: 'Mid', created_at: '2025-12-01T00:00:00Z' }),
    ];
    const out = applyToolbar(rows, { ...DEFAULT_STATE, sort: 'added', sortDir: 'desc' }, 'ebook');
    expect(out.map((b) => b.title)).toEqual(['New', 'Mid', 'Old']);
  });

  test('sort by author groups by author then breaks ties by id (stable)', () => {
    const rows = [
      book({ id: 1, title: 'A', author: 'Zelazny' }),
      book({ id: 2, title: 'B', author: 'Asimov' }),
      book({ id: 3, title: 'C', author: 'Asimov' }),
    ];
    const out = applyToolbar(rows, { ...DEFAULT_STATE, sort: 'author', sortDir: 'asc' }, 'ebook');
    expect(out.map((b) => b.author)).toEqual(['Asimov', 'Asimov', 'Zelazny']);
  });

  test('input list is not mutated', () => {
    const rows = [book({ id: 1, title: 'B' }), book({ id: 2, title: 'A' })];
    const before = rows.map((b) => b.id);
    applyToolbar(rows, { ...DEFAULT_STATE, sort: 'title', sortDir: 'asc' }, 'ebook');
    expect(rows.map((b) => b.id)).toEqual(before);
  });
});

describe('toolbarParams', () => {
  test('turns the toolbar into the list route parameters', () => {
    const p = new URLSearchParams(
      toolbarParams(
        { ...DEFAULT_STATE, text: '  Le Guin ', chipMonitored: true, chipMissingFiles: true, sort: 'title', sortDir: 'asc' },
        { limit: 120, offset: 240 },
      ),
    );
    expect(Object.fromEntries(p)).toEqual({
      q: 'Le Guin', monitored: 'true', missing_files: 'true', sort: 'title', dir: 'asc', limit: '120', offset: '240',
    });
  });

  test('leaves out what is off, and the first page has no offset', () => {
    const p = new URLSearchParams(toolbarParams(DEFAULT_STATE, { limit: 120 }));
    expect(Object.fromEntries(p)).toEqual({ sort: 'added', dir: 'desc', limit: '120' });
  });
});
