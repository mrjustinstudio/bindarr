// The Series list and a series' page: placeholders, error card with Try
// again, empty states, toasts and the remove confirm. Made-up data only.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
  postJSON: vi.fn(),
  patchJSON: vi.fn(),
  del: vi.fn(),
}));

import { del, getJSON } from '../api.js';
import { _resetToasts } from '../feedback.js';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import Toasts from '../components/Toasts.jsx';
import Series from './Series.jsx';
import SeriesDetail from './SeriesDetail.jsx';

const failure = (message, extra = {}) => Object.assign(new Error(message), { kind: 'http', status: 500, ...extra });
const never = () => new Promise(() => {});

function answer(table) {
  getJSON.mockImplementation((path) => {
    const key = Object.keys(table).find((k) => path.startsWith(k));
    const v = key ? table[key] : [];
    return typeof v === 'function' ? v(path) : Promise.resolve(v);
  });
}

function at(path, element, route) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={route || path} element={element} />
        <Route path="/series" element={<p>series list</p>} />
      </Routes>
      <Toasts />
      <ConfirmHost />
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  _resetToasts();
});

const AUTHOR = { id: 1, name: 'Ada Quill' };
const SAGA = { id: 4, name: 'The Lantern Saga', author: 'Ada Quill', author_id: 1, book_count: 0, monitored: true, last_refreshed_at: null };

describe('Series', () => {
  it('shows placeholders while it loads', () => {
    answer({ '/series': never, '/authors': never });
    at('/series-page', <Series />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading series…');
    expect(screen.queryByText('No series yet.')).toBeNull();
  });

  it('a failed first load is an error card whose Try again loads again', async () => {
    getJSON.mockRejectedValue(failure('Bindarr couldn’t do that.'));
    at('/series-page', <Series />);
    expect(await screen.findByText('Couldn’t load your series.')).toBeInTheDocument();
    answer({ '/series': [SAGA], '/authors': [AUTHOR] });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect((await screen.findAllByText('The Lantern Saga')).length).toBeGreaterThan(0);
  });

  it('empty with no authors yet links to add a book', async () => {
    answer({ '/series': [], '/authors': [] });
    at('/series-page', <Series />);
    expect(await screen.findByText('No series yet.')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Add a book' })[0]).toHaveAttribute('href', '/ebooks');
  });
});

describe('Series page', () => {
  it('says the series is gone when it 404s', async () => {
    getJSON.mockRejectedValue(failure('That isn’t there any more.', { status: 404 }));
    at('/series/4', <SeriesDetail />, '/series/:id');
    expect(await screen.findByText('This series isn’t here any more.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to series' })).toHaveAttribute('href', '/series');
  });

  it('asks before removing, then says so in a toast', async () => {
    answer({ '/series/4/books': [], '/series/4': SAGA, '/history': [] });
    del.mockResolvedValue(null);
    at('/series/4', <SeriesDetail />, '/series/:id');
    expect(await screen.findByText('No books in this series yet.')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    expect(await screen.findByText('Remove this series?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    // Cancel answers the confirm a moment later: wait for it to close and the
    // click to finish, or "not called" would pass even if Cancel deleted.
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    await new Promise((r) => setTimeout(r, 0));
    expect(del).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove series' }));
    await waitFor(() => expect(del).toHaveBeenCalledWith('/series/4'));
    expect(await screen.findByText('Removed The Lantern Saga.')).toBeInTheDocument();
    expect(screen.getByText('series list')).toBeInTheDocument();
  });
});
