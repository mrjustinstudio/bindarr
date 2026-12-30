// Activity's states (DESIGN-RULES A3): placeholders, the error card, empty
// sections, a failed poll that keeps the rows, and Remove asking first.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
  postJSON: vi.fn(),
  del: vi.fn(),
}));
const handlers = [];
vi.mock('../useEvents.js', () => ({
  useEvents: (_types, fn) => { handlers.push(fn); },
}));
vi.mock('../feedback.js', async (importOriginal) => {
  const real = await importOriginal();
  const toast = Object.assign(vi.fn(), { error: vi.fn(), info: vi.fn() });
  return { ...real, toast, toastError: vi.fn(), confirmAction: vi.fn() };
});

import { del, getJSON } from '../api.js';
import { confirmAction, toast, toastError } from '../feedback.js';
import Activity from './Activity.jsx';

const GRAB = {
  id: 5, book_id: 9, book_title: 'The Quiet Lighthouse', book_author: 'Ada Example',
  release_title: 'Quiet.Lighthouse.EPUB', status: 'failed', error: 'qBittorrent lost it',
  info_hash: 'abc', created_at: new Date().toISOString(),
};

function answer({ active = [], imported = [], failed = [], blocklist = [] } = {}) {
  getJSON.mockImplementation(async (url) => {
    if (url === '/queue/active') return active;
    if (url.startsWith('/queue?status=imported')) return imported;
    if (url.startsWith('/queue?status=failed')) return failed;
    if (url === '/blocklist') return blocklist;
    return {};
  });
}

const show = () => render(<MemoryRouter><Activity /></MemoryRouter>);
const reload = () => act(async () => { for (const h of [...handlers]) await h(); });

beforeEach(() => { handlers.length = 0; });
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('Activity states', () => {
  test('shows placeholders until the first answer', () => {
    getJSON.mockImplementation(() => new Promise(() => {}));
    show();
    expect(screen.getAllByRole('status').length).toBeGreaterThan(0);
    expect(screen.queryByText('Nothing downloading.')).toBeNull();
  });

  test('a failed first load shows the error card with Try again, not the empty state', async () => {
    getJSON.mockRejectedValue(Object.assign(new Error('Bindarr had a problem.'), { kind: 'http' }));
    show();
    expect(await screen.findByText('Couldn’t load activity.')).toBeInTheDocument();
    expect(screen.queryByText('Nothing downloading.')).toBeNull();
    answer();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Nothing downloading.')).toBeInTheDocument();
  });

  test('empty sections say so, with the button that fills them', async () => {
    answer();
    show();
    expect(await screen.findByText('Nothing downloading.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to Wanted' })).toHaveAttribute('href', '/wanted');
    expect(screen.getByText('No imports yet.')).toBeInTheDocument();
    expect(screen.getByText('No failures.')).toBeInTheDocument();
  });

  test('a failed poll keeps the rows and toasts once per outage; offline never toasts', async () => {
    answer({ failed: [GRAB] });
    show();
    expect(await screen.findByText('The Quiet Lighthouse')).toBeInTheDocument();

    // The lists fail: it says so once, however many polls fail after
    // (the blocklist has its own page now).
    getJSON.mockRejectedValue(Object.assign(new Error('Bindarr had a problem.'), { kind: 'http' }));
    await reload();
    await reload();
    await reload();
    expect(screen.getByText('The Quiet Lighthouse')).toBeInTheDocument();
    expect(toastError).toHaveBeenCalledTimes(1);

    toastError.mockClear();
    answer({ failed: [GRAB] });
    await reload();
    getJSON.mockRejectedValue(Object.assign(new Error('Can’t reach Bindarr.'), { kind: 'offline' }));
    await reload();
    expect(toastError).not.toHaveBeenCalled();
    expect(screen.getByText('The Quiet Lighthouse')).toBeInTheDocument();
  });

  test('Remove asks first and says when it is done', async () => {
    answer({ failed: [GRAB] });
    show();
    await screen.findByText('The Quiet Lighthouse');

    confirmAction.mockResolvedValueOnce(false);
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(confirmAction).toHaveBeenCalledOnce());
    expect(confirmAction.mock.calls[0][0]).toMatchObject({ title: 'Remove this download?', action: 'Remove' });
    expect(del).not.toHaveBeenCalled();

    confirmAction.mockResolvedValueOnce(true);
    del.mockResolvedValue(null);
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(del).toHaveBeenCalledWith('/queue/5'));
    await waitFor(() => expect(toast).toHaveBeenCalledWith('Removed'));
  });
});
