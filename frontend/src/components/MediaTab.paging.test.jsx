// The library loads one page at a time (50,000 books took 9 s whole):
// "Show more" asks for the next page, and the bulk buttons act on every
// book the filter keeps, not only the page on screen. Made-up data only.
// Every click is followed by waiting for what it changes.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
  getPage: vi.fn(),
  postJSON: vi.fn(),
  patchJSON: vi.fn(),
  del: vi.fn(),
}));

import { getJSON, getPage, postJSON } from '../api.js';
import { setMe } from '../me.js';
import { _resetToasts } from '../feedback.js';
import MediaTab from './MediaTab.jsx';

const ALL = Array.from({ length: 130 }, (_, i) => ({
  id: i + 1,
  title: `Made-up Title ${String(i + 1).padStart(3, '0')}`,
  author: 'Ada Quill',
  author_id: 1,
  monitored: true,
  status: 'wanted',
  want_ebook: true,
  has_ebook: false,
  created_at: '2026-01-01T00:00:00Z',
}));

function serve() {
  getPage.mockImplementation(async (path) => {
    const p = new URLSearchParams(path.split('?')[1]);
    const offset = Number(p.get('offset') || 0);
    const limit = Number(p.get('limit') || ALL.length);
    return { data: ALL.slice(offset, offset + limit), total: ALL.length, filtered: ALL.length };
  });
  getJSON.mockImplementation(async (path) => (path.startsWith('/ebooks/ids') ? ALL.map((b) => b.id) : []));
  postJSON.mockResolvedValue({ searched: 0 });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  _resetToasts();
  try {
    localStorage.clear();
  } catch {
    // no storage in this environment
  }
});

function show() {
  setMe({ method: 'none' });
  return render(
    <MemoryRouter>
      <MediaTab format="ebook" pathPrefix="/ebooks" addLabel="Add" />
    </MemoryRouter>,
  );
}

describe('MediaTab paging', () => {
  it('asks for one page, then the next on Show more', async () => {
    serve();
    show();
    expect(await screen.findByTitle('Made-up Title 001')).toBeTruthy();
    expect(screen.queryByTitle('Made-up Title 121')).toBeNull();
    expect(getPage.mock.calls[0][0]).toMatch(/limit=120/);

    fireEvent.click(await screen.findByRole('button', { name: 'Show more (120 of 130)' }));
    expect(await screen.findByTitle('Made-up Title 121')).toBeTruthy();
    expect(getPage.mock.calls.at(-1)[0]).toMatch(/offset=120/);
    await waitFor(() => expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull());
  });

  it('Search filtered sends every matching id, not only this page', async () => {
    serve();
    show();
    await screen.findByTitle('Made-up Title 001');
    // The filtered actions need a filter: type one and wait for its page.
    fireEvent.change(screen.getByRole('textbox', { name: 'Filter library' }), { target: { value: 'Made-up' } });
    await waitFor(() => expect(getPage.mock.calls.some(([p]) => p.includes('q=Made-up'))).toBe(true));
    const button = screen.getByRole('button', { name: 'Search filtered' });
    await waitFor(() => expect(button).not.toBeDisabled());
    fireEvent.click(button);
    await waitFor(() => expect(postJSON).toHaveBeenCalledWith('/wanted/bulk/search', expect.anything()));
    expect(getJSON.mock.calls.some(([p]) => p.startsWith('/ebooks/ids?') && p.includes('q=Made-up'))).toBe(true);
    const body = postJSON.mock.calls.find(([p]) => p === '/wanted/bulk/search')[1];
    expect(body.book_ids).toHaveLength(130);
  });
});
