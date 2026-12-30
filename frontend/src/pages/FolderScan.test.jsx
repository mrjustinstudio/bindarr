import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';

import FolderScan from './FolderScan.jsx';

const STATE = {
  folder: { id: 2, name: 'Made-up NAS', path: '/nas', read_only: true },
  job: { kind: 'scan', state: 'done', found: 3, new: 3, dirs: 2, settling: 1, links_skipped: 0, done: 0, total: 0, error: null },
  counts: { matched: 2, unsure: 0, unmatched: 1, second_copy: 0, confirmed: 0, ignored: 0, known: 0 },
};
const ITEM = (id, title) => ({
  id, rel_path: `Ada Quill/${title}.epub`, format: 'ebook', size_bytes: 2048, status: 'matched',
  guess_title: title, guess_author: 'Ada Quill', book: { id: id + 10, title, author: 'Ada Quill' }, candidate: null, note: null,
});

function stub(extra = {}) {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const path = String(url).replace(/^.*\/api/, '');
    const method = init.method || 'GET';
    calls.push({ method, path, body: init.body ? JSON.parse(init.body) : undefined });
    let body;
    if (method === 'GET' && path === '/library-folders/2/scan') body = STATE;
    else if (method === 'GET' && path.startsWith('/library-folders/2/scan/items')) {
      body = { total: 150, page: 1, size: 100, items: [ITEM(1, 'Salt'), ITEM(2, 'Tides')] };
    } else body = extra[`${method} ${path}`] ?? STATE;
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

function page() {
  return render(
    <MemoryRouter initialEntries={['/settings/folders/2/scan']}>
      <Routes>
        <Route path="/settings/folders/:folderId/scan" element={<FolderScan />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('Folder scan review', () => {
  it('shows the groups with counts and says nothing moves', async () => {
    stub();
    page();
    expect(await screen.findByText('Scan “Made-up NAS”')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Sure matches 2/ })).toBeInTheDocument();
    expect(screen.getByText(/nothing is moved, renamed or deleted/)).toBeInTheDocument();
    expect(screen.getByText(/1 still being copied/)).toBeInTheDocument();
    expect(await screen.findByText('Ada Quill/Salt.epub')).toBeInTheDocument();
  });

  it('confirms the chosen items as not monitored unless asked', async () => {
    const calls = stub();
    page();
    fireEvent.click(await screen.findByLabelText('Choose Ada Quill/Salt.epub'));
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/scan/confirm'))).toBe(true));
    expect(calls.find((c) => c.path.endsWith('/scan/confirm')).body).toEqual({ ids: [1], monitored: false });
  });

  it('can confirm a whole group, monitored', async () => {
    const calls = stub();
    page();
    fireEvent.click(await screen.findByLabelText('Choose every item on this page'));
    fireEvent.click(screen.getByRole('button', { name: 'Choose all 150 in this group' }));
    expect(screen.getByText('150 chosen')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: /Books this adds/ }), { target: { value: 'yes' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/scan/confirm'))).toBe(true));
    expect(calls.find((c) => c.path.endsWith('/scan/confirm')).body).toEqual({ status: 'matched', monitored: true });
  });

  it('offers no whole-group choice while searching', async () => {
    stub();
    page();
    fireEvent.change(await screen.findByPlaceholderText('Search this group'), { target: { value: 'Salt' } });
    fireEvent.click(await screen.findByLabelText('Choose every item on this page'));
    expect(screen.getByText('2 chosen')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Choose all/ })).toBeNull();
  });
});
