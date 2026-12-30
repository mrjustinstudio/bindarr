import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

const getJSON = vi.fn();
const postJSON = vi.fn();
const del = vi.fn();
vi.mock('../api.js', () => ({
  getJSON: (...a) => getJSON(...a),
  postJSON: (...a) => postJSON(...a),
  patchJSON: vi.fn(),
  postForm: vi.fn(),
  del: (...a) => del(...a),
}));
import ReadingLists from './ReadingLists.jsx';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import Toasts from '../components/Toasts.jsx';
import { _resetToasts } from '../feedback.js';

const LIST = {
  id: 4,
  name: 'Made-up shelf',
  kind: 'goodreads',
  source: '12345',
  shelf: 'to-read',
  enabled: true,
  retired: false,
  want_ebook: true,
  want_audiobook: false,
  last_synced_at: null,
  last_error: null,
  counts: { added: 2 },
};

function wrap() {
  return render(
    <MemoryRouter>
      <ReadingLists />
      <ConfirmHost />
      <Toasts />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  getJSON.mockReset();
  postJSON.mockReset();
  del.mockReset();
  _resetToasts();
});

describe('ReadingLists states', () => {
  it('shows placeholders, not "Loading…", until the lists answer', () => {
    getJSON.mockReturnValue(new Promise(() => {}));
    wrap();
    expect(screen.getByRole('status')).toBeTruthy();
    expect(screen.queryByText(/Loading\.\.\./)).toBeNull();
    expect(screen.queryByText('No reading lists yet.')).toBeNull();
  });

  it('a failed first load shows the error card, and Try again loads', async () => {
    getJSON.mockRejectedValueOnce(Object.assign(new Error('Bindarr couldn’t read the lists.'), { kind: 'http' }));
    getJSON.mockResolvedValue([LIST]);
    wrap();
    expect(await screen.findByText('Couldn’t load your reading lists.')).toBeTruthy();
    expect(screen.queryByText('No reading lists yet.')).toBeNull();
    fireEvent.click(screen.getByText('Try again'));
    expect(await screen.findByText('Made-up shelf')).toBeTruthy();
  });

  it('no lists: an empty card whose button goes to the add form', async () => {
    getJSON.mockResolvedValue([]);
    wrap();
    expect(await screen.findByText('No reading lists yet.')).toBeTruthy();
    fireEvent.click(screen.getByText('Add a list'));
    expect(document.activeElement.tagName).toBe('SELECT');
  });

  it('asks before removing a list, then says so in a toast', async () => {
    getJSON.mockResolvedValue([LIST]);
    del.mockResolvedValue({ deleted: true });
    wrap();
    fireEvent.click(await screen.findByText('Remove'));
    expect(await screen.findByText('Remove this reading list?')).toBeTruthy();
    expect(del).not.toHaveBeenCalled();
    getJSON.mockResolvedValue([]);
    fireEvent.click(screen.getByText('Remove list'));
    await waitFor(() => expect(del).toHaveBeenCalledWith('/import-lists/4'));
    expect(await screen.findByText('Removed Made-up shelf')).toBeTruthy();
  });

  it('Check now reports what it found in a toast', async () => {
    getJSON.mockResolvedValue([LIST]);
    postJSON.mockResolvedValue({ on_list: 3, new: 1, added: 1, in_library: 0, not_found: 0, error: null });
    wrap();
    fireEvent.click(await screen.findByText('Check now'));
    expect(await screen.findByText('3 on the list, 1 new: added 1, 0 already in library, 0 not found')).toBeTruthy();
  });
});
