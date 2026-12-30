// Dashboard states: number tiles as placeholders, the health card shown at
// once with a "Checking…" row per check, plain-sentence health errors with
// Show details, grey "Not set up" rows, and the stats error card.
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, test, vi } from 'vitest';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
}));
vi.mock('../useEvents.js', () => ({ useEvents: () => {} }));

import { getJSON } from '../api.js';
import Dashboard from './Dashboard.jsx';

const STATS = {
  totals: { books: 3, monitored_books: 2, monitored_authors: 1, monitored_series: 0 },
  status: { downloaded: 1, downloading: 0, wanted: 2 },
  library_size_bytes: 1024,
  formats: { ebook: { have: 1, wanted: 2, size_bytes: 1024 } },
  grabs: { active: 0, imported_last_7d: 0, failed: 0 },
};

const HEALTH = {
  prowlarr: { configured: true, ok: false, error: 'Connection failed: [Errno 111] Connection refused' },
  download_client: { configured: false, ok: false, error: null, name: null, label: null },
  db_write: { ok: true },
  disk_space: { ok: true, low_space: false, free_bytes: 50 * 1024 ** 3 },
  indexers: { ok: true, paused: [] },
};

function answer({ stats = STATS, health = HEALTH, history = [] } = {}) {
  getJSON.mockImplementation((url) => {
    if (url === '/system/stats') return stats instanceof Error ? Promise.reject(stats) : Promise.resolve(stats);
    if (url === '/system/health') return health === 'pending' ? new Promise(() => {}) : Promise.resolve(health);
    if (url.startsWith('/history')) return Promise.resolve(history);
    return Promise.resolve({});
  });
}

const show = () => render(<MemoryRouter><Dashboard /></MemoryRouter>);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('Dashboard states', () => {
  test('shows tile placeholders and the health card with a Checking row per check at once', () => {
    getJSON.mockImplementation(() => new Promise(() => {}));
    show();
    expect(screen.getByText('Loading the library numbers…')).toBeInTheDocument();
    expect(screen.getByText('System health')).toBeInTheDocument();
    expect(screen.getAllByText('Checking…', { selector: 'span' }).length).toBe(4);
    expect(screen.getByText('Prowlarr (indexer)')).toBeInTheDocument();
    expect(screen.getByText('Library disk space')).toBeInTheDocument();
  });

  test('a failed stats load shows the error card with Try again', async () => {
    answer({ stats: Object.assign(new Error('Bindarr had a problem.'), { kind: 'http' }) });
    show();
    expect(await screen.findByText('Couldn’t load the library numbers.')).toBeInTheDocument();
    answer();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Total')).toBeInTheDocument();
  });

  test('health: a connection error is a plain sentence with details; not set up is grey', async () => {
    answer();
    show();
    expect(await screen.findByText(/Can’t reach Prowlarr\. Check its address/)).toBeInTheDocument();
    // The raw text only sits under Show details.
    expect(screen.getByText('Show details')).toBeInTheDocument();
    expect(screen.getByText(/Errno 111/).closest('details')).not.toBeNull();

    const notSetUp = screen.getByText('Not set up');
    expect(notSetUp.className).toMatch(/zinc/);
    expect(notSetUp.className).not.toMatch(/red/);
    const row = notSetUp.closest('div');
    expect(within(row).getByRole('link', { name: 'Set up →' })).toHaveAttribute('href', '/settings/download-clients');
  });

  test('recent activity says when nothing has been grabbed yet', async () => {
    answer();
    show();
    expect(await screen.findByText('Nothing grabbed yet.')).toBeInTheDocument();
  });
});
