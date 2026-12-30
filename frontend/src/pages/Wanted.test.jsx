// Wanted (Missing and Cutoff unmet): placeholders, error card with Try
// again, empty states, toasts and the delete confirm. Made-up data only.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';

vi.mock('../api.js', () => {
  const getJSON = vi.fn();
  return {
    withBase: (u) => u,
    getJSON,
    // One page of a list: the same answers, with their counts.
    getPage: vi.fn(async (path, opts) => {
      const data = await getJSON(path, opts);
      return { data, total: data.length, filtered: data.length };
    }),
    postJSON: vi.fn(),
    patchJSON: vi.fn(),
    del: vi.fn(),
  };
});

import { getJSON, getPage, postJSON } from '../api.js';
import { _resetToasts } from '../feedback.js';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import Toasts from '../components/Toasts.jsx';
import Wanted from './Wanted.jsx';

const failure = (message) => Object.assign(new Error(message), { kind: 'http', status: 500 });
const never = () => new Promise(() => {});

function answer(table) {
  getJSON.mockImplementation((path) => {
    const key = Object.keys(table).find((k) => path.startsWith(k));
    const v = key ? table[key] : [];
    return typeof v === 'function' ? v(path) : Promise.resolve(v);
  });
}

function at(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/wanted" element={<Wanted />} />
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

const BOOK = {
  id: 5, title: 'The Salt Orchard', author: 'Ada Quill', author_id: 1, status: 'wanted', monitored: true,
  want_ebook: true, has_ebook: false, created_at: new Date().toISOString(),
};

describe('Wanted: missing', () => {
  it('shows placeholders while it loads', () => {
    answer({ '/wanted': never });
    at('/wanted');
    expect(screen.getByRole('status')).toHaveTextContent('Loading wanted books…');
    expect(screen.queryByText('Nothing is wanted right now.')).toBeNull();
  });

  it('a failed first load is an error card whose Try again loads again', async () => {
    getJSON.mockRejectedValue(failure('Bindarr couldn’t do that.'));
    at('/wanted');
    expect(await screen.findByText('Couldn’t load your wanted books.')).toBeInTheDocument();
    answer({ '/wanted': [] });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Nothing is wanted right now.')).toBeInTheDocument();
  });

  it('empty says nothing is wanted and links to add a book', async () => {
    answer({ '/wanted': [] });
    at('/wanted');
    expect(await screen.findByText('Nothing is wanted right now.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add a book' })).toHaveAttribute('href', '/ebooks');
  });

  it('asks before deleting the selected books, then toasts', async () => {
    answer({ '/wanted': [BOOK] });
    postJSON.mockResolvedValue({ deleted: 1 });
    at('/wanted');
    await screen.findByText('The Salt Orchard');
    fireEvent.click(screen.getByTitle('Select'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('Delete this book?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Delete book' }));
    await waitFor(() => expect(postJSON).toHaveBeenCalledWith('/wanted/bulk/delete', { book_ids: [5] }));
    expect(await screen.findByText('Deleted 1 book.')).toBeInTheDocument();
  });
});

describe('Wanted: cutoff unmet', () => {
  it('empty links to the quality settings', async () => {
    answer({ '/wanted/cutoff': [] });
    at('/wanted?view=cutoff');
    expect(await screen.findByText('Nothing below the cutoff.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open quality settings' })).toHaveAttribute('href', '/settings/quality');
  });

  it('a failed load is an error card', async () => {
    getJSON.mockRejectedValue(failure('Bindarr couldn’t do that.'));
    at('/wanted?view=cutoff');
    expect(await screen.findByText('Couldn’t load the books below the cutoff.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });
});

describe('Wanted: paging', () => {
  it('asks the server for one page, filters there, and shows more on request', async () => {
    const all = Array.from({ length: 130 }, (_, i) => ({ ...BOOK, id: i + 1, title: `Made-up Wanted ${i + 1}` }));
    getPage.mockImplementation(async (path) => {
      const p = new URLSearchParams(path.split('?')[1]);
      const offset = Number(p.get('offset') || 0);
      return { data: all.slice(offset, offset + Number(p.get('limit'))), total: 130, filtered: 130 };
    });
    getJSON.mockImplementation(async (path) =>
      path.startsWith('/wanted/counts') ? { ebook: 130, audiobook: 0, comic: 0, magazine: 0, manga: 0 } : []);
    at('/wanted');
    expect(await screen.findByTitle('Made-up Wanted 1')).toBeTruthy();
    expect(screen.queryByTitle('Made-up Wanted 121')).toBeNull();
    fireEvent.click(await screen.findByRole('button', { name: 'Show more (120 of 130)' }));
    expect(await screen.findByTitle('Made-up Wanted 121')).toBeTruthy();

    fireEvent.change(screen.getByPlaceholderText(/filter/i), { target: { value: 'Quill' } });
    await waitFor(() => expect(getPage.mock.calls.some(([p]) => p.includes('q=Quill'))).toBe(true));
  });
});
