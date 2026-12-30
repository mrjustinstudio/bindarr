// System > Updates: version history with notes, "You're on this one",
// how to install, Check now. fetch is mocked; nothing real is asked.
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, test, vi } from 'vitest';

import { _resetToasts } from '../feedback.js';
import Toasts from '../components/Toasts.jsx';
import Markdown from '../components/Markdown.jsx';
import SystemUpdates from './SystemUpdates.jsx';

const UPDATES = {
  enabled: true,
  current: '0.7.0',
  latest: '0.8.0',
  update_available: true,
  checked_at: new Date().toISOString(),
  error: null,
  releases_page: 'https://github.com/example/bindarr/releases',
  install: { image: 'ghcr.io/example/bindarr', compose: 'docker compose pull\ndocker compose up -d', guide_url: 'https://example.invalid/guide' },
  releases: [
    { version: '0.8.0', name: null, published_at: '2027-01-10T00:00:00Z', url: 'https://example.invalid/0.8.0', notes: '## New\n- Manga titles\n- **Magazines** by issue', is_current: false, is_newer: true },
    { version: '0.7.0', name: null, published_at: '2026-12-01T00:00:00Z', url: 'https://example.invalid/0.7.0', notes: '- Light mode', is_current: true, is_newer: false },
  ],
};

function mockFetch(routes) {
  global.fetch = vi.fn(async (url, init = {}) => {
    const key = `${init.method || 'GET'} ${String(url).replace(/^.*\/api/, '')}`;
    const body = routes[key];
    if (body instanceof Error) throw body;
    return { ok: true, status: 200, statusText: 'OK', json: async () => body, text: async () => JSON.stringify(body) };
  });
}

const show = () => render(<MemoryRouter><SystemUpdates /><Toasts /></MemoryRouter>);

afterEach(() => _resetToasts());

describe('System > Updates', () => {
  test('lists every version with its notes and marks the one you are on', async () => {
    mockFetch({ 'GET /system/updates': UPDATES });
    show();
    expect(await screen.findByText('Bindarr 0.8.0 is out. You have 0.7.0.')).toBeInTheDocument();
    expect(screen.getByText('You’re on this one')).toBeInTheDocument();
    expect(screen.getByText('Manga titles')).toBeInTheDocument();
    expect(screen.getByText('Magazines').tagName).toBe('STRONG');
    expect(screen.getByText(/docker compose pull/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Read the update guide' })).toHaveAttribute('href', 'https://example.invalid/guide');
  });

  test('shows placeholders while loading, then an error card with Try again', async () => {
    mockFetch({ 'GET /system/updates': new TypeError('Failed to fetch') });
    show();
    expect(screen.getByRole('status')).toHaveTextContent('Loading updates');
    expect(await screen.findByText('Couldn’t load the updates.')).toBeInTheDocument();
    mockFetch({ 'GET /system/updates': UPDATES });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('You’re on this one')).toBeInTheDocument();
  });

  test('Check now asks GitHub and says what it found', async () => {
    mockFetch({
      'GET /system/updates': { ...UPDATES, update_available: false, latest: '0.7.0', releases: [UPDATES.releases[1]] },
      'POST /system/update/check': { update_available: false, latest: '0.7.0', error: null },
    });
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Check now' }));
    expect(await screen.findByText('You’re on the newest version.')).toBeInTheDocument();
  });

  test('no releases yet is an empty state, not a blank page', async () => {
    mockFetch({ 'GET /system/updates': { ...UPDATES, update_available: false, latest: null, releases: [] } });
    show();
    expect(await screen.findByText('No change notes yet.')).toBeInTheDocument();
  });
});

describe('release notes', () => {
  test('never treats the notes as HTML, and only links to web addresses', () => {
    render(<Markdown text={'<img src=x onerror=alert(1)> [bad](javascript:alert(1)) [ok](https://example.invalid)'} />);
    expect(document.querySelector('img')).toBeNull();
    expect(screen.getByText('bad').tagName).toBe('SPAN');
    expect(screen.getByRole('link', { name: 'ok' })).toHaveAttribute('href', 'https://example.invalid');
  });
});
