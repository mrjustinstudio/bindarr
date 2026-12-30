import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import Setup from './Setup.jsx';
import SetupStrip from '../components/SetupStrip.jsx';

const LIST = {
  left: 2, dismissed: false, show_strip: true,
  steps: [
    { key: 'library', title: 'Library folder', summary: 'Where books go.', to: '/settings/folders', done: true, skipped: false },
    { key: 'indexer', title: 'Indexers (Prowlarr)', summary: 'Where Bindarr searches.', to: '/settings/indexers', done: false, skipped: false },
    { key: 'metadata', title: 'Metadata keys', summary: 'Optional.', to: '/settings/metadata', done: false, skipped: false },
  ],
};

function stub(next = {}) {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const path = String(url).replace(/^.*\/api/, '');
    calls.push({ method: init.method || 'GET', path, body: init.body && JSON.parse(init.body) });
    const body = next[path] || LIST;
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}
afterEach(() => vi.unstubAllGlobals());

describe('Setup checklist', () => {
  it('lists each step with Set up and Skip; done steps say so', async () => {
    const calls = stub({ '/setup/skip': { ...LIST, left: 1, steps: LIST.steps.map((s) => (s.key === 'metadata' ? { ...s, skipped: true } : s)) } });
    render(<MemoryRouter><Setup /></MemoryRouter>);
    expect(await screen.findByText('2 steps left.', { exact: false })).toBeInTheDocument();
    expect(screen.getByLabelText('Done')).toBeInTheDocument();
    const setUps = screen.getAllByRole('link', { name: 'Set up' });
    expect(setUps.map((a) => a.getAttribute('href'))).toEqual(['/settings/indexers', '/settings/metadata']);
    fireEvent.click(screen.getAllByRole('button', { name: 'Skip' })[1]);
    await waitFor(() => expect(calls.some((c) => c.path === '/setup/skip')).toBe(true));
    expect(calls.find((c) => c.path === '/setup/skip').body).toEqual({ key: 'metadata' });
    expect(await screen.findByRole('button', { name: 'Undo skip' })).toBeInTheDocument();
  });

  it('the strip says how many steps are left, and Dismiss hides it', async () => {
    const calls = stub({ '/setup/dismiss': { ...LIST, dismissed: true, show_strip: false } });
    render(<MemoryRouter initialEntries={['/dashboard']}><SetupStrip /></MemoryRouter>);
    expect(await screen.findByText('Setup not finished: 2 steps left.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Continue setup' })).toHaveAttribute('href', '/setup');
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    await waitFor(() => expect(screen.queryByText(/Setup not finished/)).toBeNull());
    expect(calls.some((c) => c.path === '/setup/dismiss' && c.method === 'POST')).toBe(true);
  });
});
