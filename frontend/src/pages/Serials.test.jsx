import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
  postJSON: vi.fn(),
  patchJSON: vi.fn(),
  del: vi.fn(),
}));
vi.mock('../useSearch.js', () => ({
  useSearch: ({ query }) => ({
    results: query
      ? [
          { provider: 'anilist', foreign_id: '30013', title: 'One Piece', authors: ['Eiichiro Oda'], volumes: 105, adult: false },
          { provider: 'anilist', foreign_id: '1', title: 'Grown Up Story', authors: ['A'], adult: true },
          { provider: 'anilist', foreign_id: '2', title: 'Unsaid Story', authors: ['B'], adult: null },
        ]
      : [],
    searching: false,
    error: null,
    clear: () => {},
  }),
}));

import { del, getJSON, patchJSON, postJSON } from '../api.js';
import { _resetToasts } from '../feedback.js';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import Toasts from '../components/Toasts.jsx';
import { MagazineTitle, MagazineTitles, Manga, MangaSeries } from './Serials.jsx';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  _resetToasts();
});

function at(path, element, route) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={route || path} element={element} />
        <Route path="*" element={<p>moved</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('Manga', () => {
  it('adds a search result with the volumes to want', async () => {
    getJSON.mockResolvedValue([]);
    postJSON.mockResolvedValue({ id: 7 });
    at('/manga', <Manga />);
    expect(await screen.findByText('No manga yet.')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Find a manga'), { target: { value: 'one piece' } });
    fireEvent.change(screen.getByLabelText('Volumes to want'), { target: { value: 'future' } });
    fireEvent.click(screen.getAllByText('Add')[0]);
    await waitFor(() => expect(postJSON).toHaveBeenCalled());
    const [path, body] = postJSON.mock.calls[0];
    expect(path).toBe('/manga/series');
    expect(body).toMatchObject({ foreign_id: '30013', monitor: 'future', include_chapters: false });
    expect(await screen.findByText('moved')).toBeTruthy();
  });

  it('labels adult results and still shows them', async () => {
    getJSON.mockResolvedValue([]);
    at('/manga', <Manga />);
    fireEvent.change(await screen.findByLabelText('Find a manga'), { target: { value: 'story' } });
    expect(screen.getAllByText('Add')).toHaveLength(3);
    // Only the one AniList marks adult; false and unknown have no label.
    expect(screen.getAllByText('Adult')).toHaveLength(1);
    expect(screen.getByText('Adult').closest('li').textContent).toContain('Grown Up Story');
  });
});

describe('Magazines', () => {
  it('adds a title with all new issues', async () => {
    getJSON.mockResolvedValue([]);
    postJSON.mockResolvedValue({ id: 3 });
    at('/magazines', <MagazineTitles />);
    fireEvent.change(screen.getByLabelText('Magazine name'), { target: { value: 'Wired' } });
    fireEvent.click(screen.getByText('Add magazine'));
    await waitFor(() => expect(postJSON).toHaveBeenCalledWith('/magazines/titles', {
      name: 'Wired', publisher: null, monitor_new: 'all',
    }));
  });

  it('wants one issue by its month and toggles one', async () => {
    const title = {
      id: 3, name: 'Wired', publisher: null, issues: 1, have: 0, wanted: 0, monitor_new: 'all',
      monitor_since: '2027-01-01',
      items: [{ id: 11, title: 'Wired - 2026-11', monitored: false, has_magazine: false, status: 'wanted' }],
    };
    getJSON.mockResolvedValue(title);
    postJSON.mockResolvedValue({});
    patchJSON.mockResolvedValue({});
    at('/magazines/titles/3', <MagazineTitle />, '/magazines/titles/:id');
    expect(await screen.findByText('Wired - 2026-11')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Want the issue of'), { target: { value: '2026-10' } });
    fireEvent.click(screen.getByText('Want it'));
    await waitFor(() => expect(postJSON).toHaveBeenCalledWith('/magazines/titles/3/issues', { date: '2026-10' }));
    fireEvent.click(screen.getByRole('switch', { name: 'Want Wired - 2026-11' }));
    await waitFor(() => expect(patchJSON).toHaveBeenCalledWith('/magazines/11', { monitored: true }));
  });
});

// The states kit on the manga and magazine pages (DESIGN-RULES A3, A4).
describe('Manga states', () => {
  const failure = (message, extra = {}) => Object.assign(new Error(message), { kind: 'http', status: 500, ...extra });

  it('shows placeholders, then an error card whose Try again loads again', async () => {
    getJSON.mockReturnValueOnce(new Promise(() => {}));
    const first = at('/manga', <Manga />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading manga…');
    expect(screen.queryByText('No manga yet.')).toBeNull();
    first.unmount();

    getJSON.mockRejectedValueOnce(failure('Bindarr couldn’t do that.'));
    at('/manga', <Manga />);
    expect(await screen.findByText('Couldn’t load your manga.')).toBeInTheDocument();
    getJSON.mockResolvedValue([]);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('No manga yet.')).toBeInTheDocument();
  });

  it('a manga that 404s says it is gone, with a link back', async () => {
    getJSON.mockRejectedValue(failure('That isn’t there any more.', { status: 404 }));
    at('/manga/series/9', <MangaSeries />, '/manga/series/:id');
    expect(await screen.findByText('This manga isn’t here any more.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'All manga' })).toHaveAttribute('href', '/manga');
  });
});

describe('Magazine title states', () => {
  const title = {
    id: 3, name: 'Wired', publisher: null, issues: 0, have: 0, wanted: 0, monitor_new: 'all', items: [],
  };

  it('an empty title says no issues were found yet', async () => {
    getJSON.mockResolvedValue(title);
    at('/magazines/titles/3', <MagazineTitle />, '/magazines/titles/:id');
    expect(await screen.findByText('No issues found yet.')).toBeInTheDocument();
  });

  it('asks before removing the title, then toasts', async () => {
    getJSON.mockResolvedValue(title);
    del.mockResolvedValue(null);
    render(
      <MemoryRouter initialEntries={['/magazines/titles/3']}>
        <Routes>
          <Route path="/magazines/titles/:id" element={<MagazineTitle />} />
          <Route path="*" element={<p>moved</p>} />
        </Routes>
        <Toasts />
        <ConfirmHost />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));
    expect(await screen.findByText('Remove this magazine?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove magazine' }));
    await waitFor(() => expect(del).toHaveBeenCalledWith('/magazines/titles/3'));
    expect(await screen.findByText('Removed Wired.')).toBeInTheDocument();
    expect(screen.getByText('moved')).toBeInTheDocument();
  });
});
