// History states: placeholders, error card, empty, filtered-empty, and
// bulk Delete asking first.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, test, vi } from 'vitest';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
  postJSON: vi.fn(),
}));
vi.mock('../components/BookDrawer.jsx', () => ({ default: () => null }));
vi.mock('../feedback.js', async (importOriginal) => {
  const real = await importOriginal();
  const toast = Object.assign(vi.fn(), { error: vi.fn(), info: vi.fn() });
  return { ...real, toast, toastError: vi.fn(), confirmAction: vi.fn() };
});

import { getJSON, postJSON } from '../api.js';
import { confirmAction, toast } from '../feedback.js';
import History from './History.jsx';

const ROW = {
  id: 4, book_id: 2, book_title: 'A Made-Up Atlas', book_author: 'Sam Sample', status: 'imported',
  format: 'ebook', release_title: 'Atlas.EPUB', indexer: 'TestIndexer', event_at: new Date().toISOString(),
};

function answer(rows) {
  getJSON.mockImplementation(async (url) => {
    if (url.startsWith('/history/stats')) return { total: rows.length, counts: {} };
    return rows;
  });
}

const show = (path = '/history') => render(<MemoryRouter initialEntries={[path]}><History /></MemoryRouter>);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('History states', () => {
  test('placeholders until the first answer', () => {
    getJSON.mockImplementation(() => new Promise(() => {}));
    show();
    expect(screen.getByText('Loading history…')).toBeInTheDocument();
    expect(screen.queryByText('No history yet.')).toBeNull();
  });

  test('a failed first load shows the error card with Try again', async () => {
    getJSON.mockRejectedValue(new Error('Bindarr had a problem.'));
    show();
    expect(await screen.findByText('Couldn’t load history.')).toBeInTheDocument();
    expect(screen.queryByText('No history yet.')).toBeNull();
    answer([ROW]);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('A Made-Up Atlas')).toBeInTheDocument();
  });

  test('empty history has a way to fill it; an empty filter offers to clear it', async () => {
    answer([]);
    show();
    expect(await screen.findByText('No history yet.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to Wanted' })).toHaveAttribute('href', '/wanted');

    fireEvent.click(screen.getByRole('button', { name: /^Failed/ }));
    expect(await screen.findByText('No history matches this filter.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear the filter' }));
    expect(await screen.findByText('No history yet.')).toBeInTheDocument();
  });

  test('bulk Delete asks first', async () => {
    answer([ROW]);
    show();
    await screen.findByText('A Made-Up Atlas');
    fireEvent.click(screen.getByTitle('Select'));
    confirmAction.mockResolvedValueOnce(true);
    postJSON.mockResolvedValue({ deleted: 1 });
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(postJSON).toHaveBeenCalledWith('/queue/bulk/delete', { grab_ids: [4] }));
    expect(confirmAction.mock.calls[0][0]).toMatchObject({ title: 'Delete 1 history event?', action: 'Delete' });
    expect(toast).toHaveBeenCalledWith('Deleted 1 event.');
  });
});
