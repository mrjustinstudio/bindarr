import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import MoveOver from './MoveOver.jsx';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import { SettingsContextForTests } from './Settings.jsx';

const PLAN = {
  authors_new: 1, authors_matched: 1, books_new: 2, books_matched: 1, books_gain_format: 1,
  files_recorded: 1, files_known: 0, folders_new: ['/nas'], folders_known: [], profile: null,
  held: 3, sample: [{ title: 'Salt', author: 'Ada Quill', monitored: true, files: 1 }],
  left_out: [{ what: 'Tags', name: 'Ada Quill', why: 'Bindarr has no tags yet: fantasy' }], left_out_count: 1,
};
const READY = {
  phase: 'ready', progress: 0, total: 0, error: null, version: '0.4.18', source: 'api', held: 0,
  found: { authors: 2, books: 4, files: 2, folders: 1, profiles: 1 }, kind_guess: 'ebook',
  profiles: [{ id: 1, name: 'eBook', order: ['EPUB', 'MOBI'], cutoff: 'EPUB' }],
  plan: PLAN, options: { kind: 'ebook', path_from: '', path_to: '', profile_id: null, hold_searches: true, folders: true },
};

function stub(state) {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const path = String(url).replace(/^.*\/api/, '');
    const method = init.method || 'GET';
    calls.push({ method, path, body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body });
    let body = state;
    if (path === '/moving-over/readarr/release-hold') body = { released: 3 };
    return new Response(JSON.stringify(body), { status: method === 'POST' && path.endsWith('/connect') ? 202 : 200, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

function page() {
  return render(
    <MemoryRouter>
      <SettingsContextForTests.Provider value={{ view: {}, save: vi.fn(), showAdvanced: false, dirtyCount: 0, pendingProfiles: {} }}>
        <MoveOver />
        <ConfirmHost />
      </SettingsContextForTests.Provider>
    </MemoryRouter>,
  );
}

describe('Settings > Moving over', () => {
  it('connects to Readarr with the address and key, and clears the key', async () => {
    const calls = stub({ ...READY, phase: 'idle', plan: null, found: null });
    page();
    fireEvent.change(await screen.findByLabelText('Address'), { target: { value: 'http://readarr:8787' } });
    fireEvent.change(screen.getByLabelText(/API key/), { target: { value: 'made-up' } });
    fireEvent.click(screen.getByRole('button', { name: /Read Readarr/ }));
    await waitFor(() => expect(calls.some((c) => c.path === '/moving-over/readarr/connect')).toBe(true));
    expect(calls.find((c) => c.path.endsWith('/connect')).body).toEqual({ url: 'http://readarr:8787', api_key: 'made-up' });
    // The page reads the state again after starting.
    await waitFor(() => expect(calls.filter((c) => c.method === 'GET').length).toBe(2));
  });

  it('shows the preview, and confirming sends the choices', async () => {
    const calls = stub(READY);
    page();
    expect(await screen.findByText(/Preview \(nothing saved yet\)/)).toBeInTheDocument();
    expect(screen.getByText(/2 to add, 1 already in Bindarr/)).toBeInTheDocument();
    expect(screen.getByText(/Bindarr has no tags yet/)).toBeInTheDocument();
    // A changed choice needs a fresh preview before confirming.
    fireEvent.click(screen.getByLabelText('Audiobooks'));
    expect(screen.getByRole('button', { name: 'Bring them over' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Update the preview' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Bring them over' })).not.toBeDisabled());
    expect(calls.find((c) => c.path.endsWith('/preview')).body.kind).toBe('audiobook');
    fireEvent.click(screen.getByRole('button', { name: 'Bring them over' }));
    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Bring them over' }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/confirm'))).toBe(true));
    expect(calls.find((c) => c.path.endsWith('/confirm')).body).toMatchObject({ kind: 'audiobook', hold_searches: true });
  });

  it('books waiting for the go-ahead can be released', async () => {
    const calls = stub({ ...READY, phase: 'done', held: 3 });
    page();
    fireEvent.click(await screen.findByRole('button', { name: 'Start searching for them' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Start searching' }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/release-hold'))).toBe(true));
  });
});
