import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import FolderPicker from '../components/FolderPicker.jsx';
import LibraryFolders from './LibraryFolders.jsx';
import { SettingsContextForTests } from './Settings.jsx';

const MAIN = {
  id: 1, name: 'Library', online: true, path: '/library', from_env: true, read_only: false,
  free_bytes: 500e9, total_bytes: 1000e9, default_for: ['ebook', 'audiobook', 'comic', 'manga', 'magazine'],
};
const NAS = {
  id: 2, name: 'Other NAS', online: false, path: '/nas', from_env: false, read_only: true,
  free_bytes: null, total_bytes: null, default_for: [],
};
const DEFAULTS = { ebook: 1, audiobook: 1, comic: 1, manga: 1, magazine: 1 };

function stub(routes) {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const path = String(url).replace(/^.*\/api/, '');
    const method = init.method || 'GET';
    calls.push({ method, path, body: init.body ? JSON.parse(init.body) : undefined });
    const body = routes[`${method} ${path}`];
    const status = body === undefined ? 404 : 200;
    return new Response(JSON.stringify(body ?? { detail: 'no mock' }), {
      status, headers: { 'Content-Type': 'application/json' },
    });
  }));
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

function page() {
  return render(
    <MemoryRouter>
      <SettingsContextForTests.Provider value={{ view: {}, save: vi.fn(), showAdvanced: false, dirtyCount: 0, pendingProfiles: {} }}>
        <LibraryFolders />
      </SettingsContextForTests.Provider>
    </MemoryRouter>,
  );
}

describe('Settings > Library folders', () => {
  it('lists each folder with its space, state and what goes there', async () => {
    stub({ 'GET /library-folders': { folders: [MAIN, NAS], defaults: DEFAULTS } });
    page();
    expect(await screen.findByText(/BINDARR_LIBRARY_DIR changes it/)).toBeInTheDocument();
    expect(screen.getByText(/BINDARR_LIBRARY_DIR changes it/)).toBeInTheDocument();
    expect(screen.getByText(/500 GB free of 1(\.0)? TB|free of/)).toBeInTheDocument();
    expect(screen.getByText('Offline')).toBeInTheDocument();
    expect(screen.getByText(/aren’t treated as missing/)).toBeInTheDocument();
    expect(screen.getAllByText('Read-only').length).toBeGreaterThan(0);
    // Folder 1 can't be removed or made read-only.
    expect(screen.getAllByRole('button', { name: /Remove/ })).toHaveLength(1);
  });

  it('adds a folder', async () => {
    const calls = stub({
      'GET /library-folders': { folders: [MAIN], defaults: DEFAULTS },
      'POST /library-folders': { ...NAS, read_only: false, online: true },
    });
    page();
    fireEvent.click(await screen.findByRole('button', { name: /Add folder/ }));
    const form = screen.getByRole('form', { name: 'Add folder' });
    fireEvent.change(within(form).getByLabelText('Name'), { target: { value: 'Other NAS' } });
    fireEvent.change(within(form).getByLabelText('Path'), { target: { value: '/nas' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Add folder' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true));
    expect(calls.find((c) => c.method === 'POST').body).toEqual({ name: 'Other NAS', path: '/nas', read_only: false });
    // The list loads again with the new folder.
    await waitFor(() => expect(calls.filter((c) => c.method === 'GET')).toHaveLength(2));
  });
});

describe('FolderPicker', () => {
  it('is hidden while there is only one folder', async () => {
    const calls = stub({ 'GET /library-folders': { folders: [MAIN] } });
    const { container } = render(<FolderPicker value={null} onChange={() => {}} />);
    await waitFor(() => expect(calls.length).toBe(1));
    expect(container).toBeEmptyDOMElement();
  });

  it('offers Default and the writable folders, and sends the choice', async () => {
    stub({ 'GET /library-folders': { folders: [MAIN, { ...NAS, read_only: false }, { id: 3, name: 'Old', read_only: true }] } });
    const onChange = vi.fn();
    render(<FolderPicker value={null} onChange={onChange} />);
    const select = await screen.findByRole('combobox', { name: /Library folder/ });
    expect([...select.options].map((o) => o.text)).toEqual(['Default', 'Library', 'Other NAS']);
    fireEvent.change(select, { target: { value: '2' } });
    expect(onChange).toHaveBeenCalledWith(2);
    fireEvent.change(select, { target: { value: '' } });
    expect(onChange).toHaveBeenCalledWith(null);
  });
});
