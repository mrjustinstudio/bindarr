// The Authors list and an author's page: placeholders, error card with
// Try again, empty states and toasts (DESIGN-RULES A3). Made-up data only.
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

import { getJSON, postJSON } from '../api.js';
import { _resetToasts } from '../feedback.js';
import Toasts from '../components/Toasts.jsx';
import Authors from './Authors.jsx';
import AuthorDetail from './AuthorDetail.jsx';

const failure = (message, extra = {}) => Object.assign(new Error(message), { kind: 'http', status: 500, ...extra });
const never = () => new Promise(() => {});

// getJSON answers from a table of paths; anything else is an empty list.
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
      </Routes>
      <Toasts />
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  _resetToasts();
});

const ALICE = { id: 1, name: 'Ada Quill', book_count: 3, size_bytes: 0, monitored: true, last_refreshed_at: null };

describe('Authors', () => {
  it('shows placeholders, not "No authors yet", while it loads', () => {
    answer({ '/authors': never });
    at('/authors', <Authors />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading authors…');
    expect(screen.queryByText('No authors yet.')).toBeNull();
  });

  it('a failed first load is an error card whose Try again loads again', async () => {
    getJSON.mockRejectedValueOnce(failure('Bindarr is busy or restarting. Try again in a moment.'));
    at('/authors', <Authors />);
    expect(await screen.findByText('Couldn’t load your authors.')).toBeInTheDocument();
    expect(screen.queryByText('No authors yet.')).toBeNull();
    answer({ '/authors': [ALICE] });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect((await screen.findAllByText('Ada Quill')).length).toBeGreaterThan(0);
  });

  it('empty says authors come from books and links to add one', async () => {
    answer({ '/authors': [] });
    at('/authors', <Authors />);
    expect(await screen.findByText('No authors yet.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add a book' })).toHaveAttribute('href', '/ebooks');
  });

  it('a filter with no match offers to clear it', async () => {
    answer({ '/authors': [ALICE] });
    at('/authors', <Authors />);
    await screen.findAllByText('Ada Quill');
    fireEvent.change(screen.getByPlaceholderText(/Filter authors/), { target: { value: 'zzz' } });
    expect(screen.getByText('No authors match this filter.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear the filter' }));
    expect(screen.getAllByText('Ada Quill').length).toBeGreaterThan(0);
  });

  it('a refresh result is a toast', async () => {
    answer({ '/authors': [ALICE] });
    postJSON.mockResolvedValue({ authors_swept: 1, added: 2 });
    at('/authors', <Authors />);
    await screen.findAllByText('Ada Quill');
    fireEvent.click(screen.getByRole('button', { name: 'Refresh all' }));
    expect(await screen.findByText('Refreshed 1 author: added 2.')).toBeInTheDocument();
  });
});

describe('Author page', () => {
  it('says the author is gone when it 404s, with a way back', async () => {
    getJSON.mockRejectedValue(failure('That isn’t there any more.', { status: 404 }));
    at('/authors/9', <AuthorDetail />, '/authors/:id');
    expect(await screen.findByText('This author isn’t here any more.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to authors' })).toHaveAttribute('href', '/authors');
  });

  it('a failed load is an error card with Try again', async () => {
    getJSON.mockRejectedValue(failure('Bindarr couldn’t do that.'));
    at('/authors/1', <AuthorDetail />, '/authors/:id');
    expect(await screen.findByText('Couldn’t load this author.')).toBeInTheDocument();
    answer({ '/authors/1/books': [], '/authors/1': ALICE });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('No books for this author yet.')).toBeInTheDocument();
  });

  it('a failed action is an error toast that stays', async () => {
    answer({ '/authors/1/books': [], '/authors/1': ALICE });
    postJSON.mockRejectedValue(failure('Google Books didn’t answer.'));
    at('/authors/1', <AuthorDetail />, '/authors/:id');
    await screen.findByText('No books for this author yet.');
    fireEvent.click(screen.getAllByRole('button', { name: 'Refresh' })[0]);
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Google Books didn’t answer.'));
  });
});
