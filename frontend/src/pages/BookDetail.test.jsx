// A book's page and the book drawer: placeholders, "gone" for a 404, the
// release search's error and not-set-up cards, toasts for grabs, and the
// confirm before a file is deleted. Made-up data only.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
  postJSON: vi.fn(),
  patchJSON: vi.fn(),
  postForm: vi.fn(),
  del: vi.fn(),
}));

import { del, getJSON, postJSON } from '../api.js';
import { _resetToasts } from '../feedback.js';
import BookDrawer from '../components/BookDrawer.jsx';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import Toasts from '../components/Toasts.jsx';
import BookDetail from './BookDetail.jsx';

const failure = (message, extra = {}) => Object.assign(new Error(message), { kind: 'http', status: 500, ...extra });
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
        <Route path="/books/:id" element={<BookDetail />} />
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
  id: 3, title: 'The Salt Orchard', author: 'Ada Quill', author_id: 1, status: 'downloaded', monitored: true,
  want_ebook: true, has_ebook: true, author_monitored: false, field_locks: [],
};
const EDITION = {
  id: 11, format: 'ebook', quality: 'epub', file_path: '/library/Ada Quill/The Salt Orchard.epub',
  file_present: true, size_bytes: 1000,
};
const RELEASE = {
  guid: 'r1', title: 'The Salt Orchard - Ada Quill (epub)', indexer: 'Example Indexer', protocol: 'torrent',
  size_bytes: 2048, seeders: 4, magnet_url: 'magnet:?xt=urn:btih:abc',
};

describe('Book page', () => {
  it('shows placeholders in the page’s shape while it loads', () => {
    answer({ '/books/3': never });
    at('/books/3');
    expect(screen.getByRole('status')).toHaveTextContent('Loading this book…');
    expect(screen.queryByText(/Loading…$/)).toBeNull();
  });

  it('says the book is gone when it 404s, with a link back to the library', async () => {
    getJSON.mockRejectedValue(failure('That isn’t there any more.', { status: 404 }));
    at('/books/3');
    expect(await screen.findByText('This book isn’t here any more.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to the library' })).toHaveAttribute('href', '/ebooks');
  });

  it('a failed load is an error card with Try again', async () => {
    getJSON.mockRejectedValue(failure('Bindarr is busy or restarting. Try again in a moment.'));
    at('/books/3');
    expect(await screen.findByText('Couldn’t load this book.')).toBeInTheDocument();
    answer({ '/books/3/editions': [], '/books/3': BOOK, '/ebooks/3/releases': [] });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('The Salt Orchard')).toBeInTheDocument();
  });

  it('indexers that aren’t set up are a grey card with Set up, not red', async () => {
    const notSetUp = failure('Prowlarr is not configured. Set it up in Settings.', { kind: 'not_set_up', status: 400 });
    answer({ '/books/3/editions': [], '/books/3': BOOK, '/ebooks/3/releases': () => Promise.reject(notSetUp) });
    at('/books/3');
    const note = await screen.findByRole('note');
    expect(note).toHaveTextContent('Prowlarr is not configured');
    expect(note.className).not.toMatch(/red/);
    expect(screen.getByRole('link', { name: 'Set up' })).toHaveAttribute('href', '/settings/indexers');
  });

  it('no releases is an empty card that can search again', async () => {
    answer({ '/books/3/editions': [], '/books/3': BOOK, '/ebooks/3/releases': [] });
    at('/books/3');
    expect(await screen.findByText('No releases found.')).toBeInTheDocument();
    answer({ '/books/3/editions': [], '/books/3': BOOK, '/ebooks/3/releases': [RELEASE] });
    fireEvent.click(screen.getByRole('button', { name: 'Search again' }));
    expect(await screen.findByText(RELEASE.title)).toBeInTheDocument();
  });

  it('asks before deleting a file, and says so after', async () => {
    answer({ '/books/3/editions': [EDITION], '/books/3': BOOK, '/ebooks/3/releases': [] });
    del.mockResolvedValue({ deleted: true, file_deleted: true });
    at('/books/3');
    fireEvent.click(await screen.findByRole('button', { name: 'Delete file' }));
    expect(await screen.findByText('Delete this ebook file?')).toBeInTheDocument();
    expect(screen.getAllByText(EDITION.file_path).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    // Cancel answers the confirm a moment later: wait for it to close and the
    // click to finish, or "not called" would pass even if Cancel deleted.
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    await new Promise((r) => setTimeout(r, 0));
    expect(del).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Delete file' }));
    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete file' }));
    await waitFor(() => expect(del).toHaveBeenCalledWith('/books/3/editions/11?delete_file=true'));
    expect(await screen.findByText('File deleted.')).toBeInTheDocument();
  });

  it('asks before deleting the book', async () => {
    answer({ '/books/3/editions': [], '/books/3': BOOK, '/ebooks/3/releases': [] });
    at('/books/3');
    fireEvent.click(await screen.findByRole('button', { name: 'Delete book' }));
    expect(await screen.findByText('Delete this book?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    // Cancel answers the confirm a moment later: wait for it to close and the
    // click to finish, or "not called" would pass even if Cancel deleted.
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    await new Promise((r) => setTimeout(r, 0));
    expect(del).not.toHaveBeenCalled();
  });
});

describe('Book drawer', () => {
  it('a grab that fails is an error toast, and the row offers Try again', async () => {
    getJSON.mockResolvedValue([RELEASE]);
    postJSON.mockRejectedValue(failure('qBittorrent refused the torrent.'));
    render(
      <MemoryRouter>
        <BookDrawer book={BOOK} format="ebook" pathPrefix="/ebooks" onClose={() => {}} />
        <Toasts />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Grab' }));
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('qBittorrent refused the torrent.'));
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();

    postJSON.mockResolvedValue({ ok: true });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Sent to the download client.')).toBeInTheDocument();
  });

  it('a failed release search is an error card with Try again', async () => {
    getJSON.mockRejectedValueOnce(failure('Prowlarr didn’t answer in time.'));
    render(
      <MemoryRouter>
        <BookDrawer book={BOOK} format="ebook" pathPrefix="/ebooks" onClose={() => {}} />
      </MemoryRouter>,
    );
    expect(await screen.findByText('Couldn’t search the indexers.')).toBeInTheDocument();
    getJSON.mockResolvedValue([]);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('No releases found.')).toBeInTheDocument();
  });
});
