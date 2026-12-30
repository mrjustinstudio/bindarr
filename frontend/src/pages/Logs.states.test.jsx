// Logs' states: placeholders, error card, empty and filtered-empty, and
// Clear asking first.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';

vi.mock('../api.js', () => ({
  getJSON: vi.fn(),
  del: vi.fn(),
  downloadFile: vi.fn(),
}));
vi.mock('../feedback.js', async (importOriginal) => {
  const real = await importOriginal();
  const toast = Object.assign(vi.fn(), { error: vi.fn(), info: vi.fn() });
  return { ...real, toast, toastError: vi.fn(), confirmAction: vi.fn() };
});

import { del, getJSON } from '../api.js';
import { confirmAction, toast } from '../feedback.js';
import Logs from './Logs.jsx';

const EMPTY = { entries: [], has_more: false, counts: {}, kept: 0, capacity: 2000 };
const LINE = { id: 1, time: '2026-12-29T10:00:00Z', level: 'INFO', logger: 'bindarr.main', message: 'Bindarr started' };

function answer(body) {
  getJSON.mockImplementation(async (url) => {
    if (url === '/system/logs/files') return { folder: '/data/logs', files: [] };
    return body;
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('Logs states', () => {
  test('placeholders until the first answer', () => {
    getJSON.mockImplementation(() => new Promise(() => {}));
    render(<Logs />);
    expect(screen.getAllByRole('status').length).toBeGreaterThan(0);
    expect(screen.queryByText(/No log lines/)).toBeNull();
  });

  test('a failed first load shows the error card with Try again', async () => {
    getJSON.mockRejectedValue(new Error('Bindarr had a problem.'));
    render(<Logs />);
    expect(await screen.findByText('Couldn’t load the logs.')).toBeInTheDocument();
    answer({ ...EMPTY, entries: [LINE], kept: 1 });
    fireEvent.click(screen.getAllByRole('button', { name: 'Try again' })[0]);
    expect(await screen.findByText('Bindarr started')).toBeInTheDocument();
  });

  test('a filter that matches nothing offers to clear it', async () => {
    answer(EMPTY);
    render(<Logs />);
    // The page opens at "Info and up", which is a filter.
    expect(await screen.findByText('No log lines match this filter.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear the filter' }));
    expect(await screen.findByText('No log lines yet.')).toBeInTheDocument();
  });

  test('Clear asks first', async () => {
    answer({ ...EMPTY, entries: [LINE], kept: 1 });
    render(<Logs />);
    await screen.findByText('Bindarr started');

    confirmAction.mockResolvedValueOnce(false);
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(confirmAction).toHaveBeenCalledOnce());
    expect(confirmAction.mock.calls[0][0]).toMatchObject({ title: 'Clear the log list?', action: 'Clear list' });
    expect(del).not.toHaveBeenCalled();

    confirmAction.mockResolvedValueOnce(true);
    del.mockResolvedValue(null);
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(del).toHaveBeenCalledWith('/system/logs'));
    await waitFor(() => expect(toast).toHaveBeenCalledWith('Log list cleared'));
  });
});
