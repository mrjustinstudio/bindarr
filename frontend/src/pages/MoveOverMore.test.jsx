import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import MoveOver from './MoveOver.jsx';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import { SettingsContextForTests } from './Settings.jsx';

const PLAN = {
  authors_new: 1, authors_matched: 0, series_new: 1, series_matched: 0, comicvine_series: 150,
  comicvine_hours: 12, books_new: 3, books_matched: 0, books_gain_format: 0, files_recorded: 2, files_known: 0,
  folders_new: [], folders_known: [], held: 3, follow_authors: 4, sample: [],
  left_out: [{ what: 'File', name: '/etc/../etc/passwd', why: 'It isn’t inside the folder you chose.' }], left_out_count: 1,
};
const READY = {
  phase: 'ready', progress: 0, total: 0, error: null, version: null, source: 'file', held: 0,
  checked: 'Calibre 9.21', found: { authors: 1, series: 1, books: 3, files: 2, folders: 1 }, plan: PLAN,
  options: { path_from: '', path_to: '/calibre', hold_searches: true, folders: true, follow_authors: false, read_only_folders: true },
};

function stub(state) {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const path = String(url).replace(/^.*\/api/, '');
    const method = init.method || 'GET';
    calls.push({ method, path, body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body });
    return new Response(JSON.stringify(state), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

function page(at = '/settings/moving-over') {
  return render(
    <MemoryRouter initialEntries={[at]}>
      <SettingsContextForTests.Provider value={{ view: {}, save: vi.fn(), showAdvanced: false, dirtyCount: 0, pendingProfiles: {} }}>
        <MoveOver />
        <ConfirmHost />
      </SettingsContextForTests.Provider>
    </MemoryRouter>,
  );
}

describe('Settings > Moving over, the other apps', () => {
  it('picks the app to move over from', async () => {
    const calls = stub({ ...READY, phase: 'idle', plan: null, found: null, checked: 'Mylar3 v0.8.3' });
    page();
    fireEvent.click(await screen.findByLabelText('Mylar3'));
    expect(await screen.findByText('Checked against Mylar3 v0.8.3.')).toBeInTheDocument();
    await waitFor(() => expect(calls.some((c) => c.path === '/moving-over/mylar')).toBe(true));
    fireEvent.change(screen.getByLabelText('Address'), { target: { value: 'http://mylar:8090' } });
    fireEvent.change(screen.getByLabelText(/API key/), { target: { value: 'made-up' } });
    fireEvent.click(screen.getByRole('button', { name: /Read Mylar3/ }));
    await waitFor(() => expect(calls.some((c) => c.path === '/moving-over/mylar/connect')).toBe(true));
  });

  it('reads a Calibre library from its folder', async () => {
    const calls = stub({ ...READY, phase: 'idle', plan: null, found: null });
    page('/settings/moving-over?from=calibre');
    fireEvent.change(await screen.findByLabelText(/Library folder/), { target: { value: '/calibre' } });
    fireEvent.click(screen.getByRole('button', { name: /Read the library/ }));
    await waitFor(() => expect(calls.some((c) => c.path === '/moving-over/calibre/folder')).toBe(true));
    expect(calls.find((c) => c.path.endsWith('/folder')).body).toEqual({ path: '/calibre' });
  });

  it('Calibre: follow is off, says how many authors, and ComicVine pacing is shown', async () => {
    const calls = stub(READY);
    page('/settings/moving-over?from=calibre');
    const follow = await screen.findByLabelText(/Follow these authors \(4 authors\)/);
    expect(follow).not.toBeChecked();
    expect(screen.getByText(/takes about 12 hours/)).toBeInTheDocument();
    expect(screen.getByText(/never opened|isn’t inside/)).toBeInTheDocument();
    fireEvent.click(follow);
    fireEvent.click(screen.getByRole('button', { name: 'Update the preview' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Bring them over' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: 'Bring them over' }));
    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Bring them over' }));
    await waitFor(() => expect(calls.some((c) => c.path === '/moving-over/calibre/confirm')).toBe(true));
    expect(calls.find((c) => c.path.endsWith('/confirm')).body).toMatchObject({ follow_authors: true, hold_searches: true });
  });
});
