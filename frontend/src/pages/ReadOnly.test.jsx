// Users (role "user") browse the library read-only: every page hides the
// controls they can't use, and admin-only reads (a book's releases) aren't
// asked for. Each page is rendered once as a User and once as an admin.
// Made-up data only.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';

vi.mock('../api.js', () => {
  const getJSON = vi.fn();
  return {
    withBase: (u) => u,
    getJSON,
    // One page of a list: the same answers, with their counts.
    getPage: vi.fn(async (path, opts) => {
      const data = await getJSON(path, opts);
      return { data, total: data.length, filtered: data.length };
    }),
    postJSON: vi.fn(),
    patchJSON: vi.fn(),
    postForm: vi.fn(),
    del: vi.fn(),
  };
});

import { getJSON } from '../api.js';
import { setMe } from '../me.js';
import { _resetToasts } from '../feedback.js';
import MediaTab from '../components/MediaTab.jsx';
import BookDrawer from '../components/BookDrawer.jsx';
import BookDetail from './BookDetail.jsx';
import Authors from './Authors.jsx';
import AuthorDetail from './AuthorDetail.jsx';
import Series from './Series.jsx';
import SeriesDetail from './SeriesDetail.jsx';
import { MagazineTitle, MagazineTitles, Manga, MangaSeries } from './Serials.jsx';
import Wanted from './Wanted.jsx';
import Calendar from './Calendar.jsx';
import History from './History.jsx';

const asUser = () => setMe({ method: 'forms', role: 'user', username: 'Bo', user_id: 2 });
const asAdmin = () => setMe({ method: 'none' });

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  _resetToasts();
  setMe({ method: 'none' });
});

// First matching prefix wins, so list longer paths first.
function answer(table) {
  getJSON.mockImplementation((path) => {
    const key = Object.keys(table).find((k) => path.startsWith(k));
    return Promise.resolve(key ? table[key] : []);
  });
}

function at(path, route, element) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={route} element={element} />
      </Routes>
    </MemoryRouter>,
  );
}

const asked = (prefix) => getJSON.mock.calls.some(([p]) => p.startsWith(prefix));

const BOOK = {
  id: 3, title: 'The Salt Orchard', author: 'Ada Quill', author_id: 1, status: 'wanted', monitored: true,
  want_ebook: true, has_ebook: false, author_monitored: false, field_locks: [], series_id: 5,
  series_name: 'Orchard Days', series_position: 1, created_at: '2020-01-01T00:00:00Z',
};
const AUTHOR = { id: 1, name: 'Ada Quill', monitored: true, book_count: 1, size_bytes: 0, last_refreshed_at: null };
const SERIES = { id: 5, name: 'Orchard Days', author: 'Ada Quill', author_id: 1, monitored: true, book_count: 1, size_bytes: 0 };
const EDITION = {
  id: 11, format: 'ebook', quality: 'epub', file_path: '/library/Ada Quill/The Salt Orchard.epub',
  file_present: true, size_bytes: 1000, has_file: true, file_name: 'The Salt Orchard.epub',
};
// What the server sends a User: no path, only the file's name.
const USER_EDITION = { ...EDITION, file_path: null };

describe('Library tab (MediaTab)', () => {
  function show() {
    answer({ '/ebooks': [BOOK] });
    at('/ebooks', '/ebooks', <MediaTab format="ebook" pathPrefix="/ebooks" addLabel="Add" />);
  }

  it('a User sees the books but no add box, bulk actions, monitor pin or remove', async () => {
    asUser();
    show();
    expect(await screen.findByText('The Salt Orchard')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/Search Google Books/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Update library' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'RSS sync' })).toBeNull();
    expect(screen.queryByTitle(/Unmonitor this book|Monitor this book/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull();
    // Reading controls stay.
    expect(screen.getByPlaceholderText(/Filter library/)).toBeInTheDocument();
  });

  it('an admin sees them', async () => {
    asAdmin();
    show();
    expect(await screen.findByText('The Salt Orchard')).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/Search Google Books/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update library' })).toBeInTheDocument();
    expect(screen.getByTitle('Unmonitor this book')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument();
  });

  it('a User’s empty library has no "Search to add one" button', async () => {
    asUser();
    answer({ '/ebooks': [] });
    at('/ebooks', '/ebooks', <MediaTab format="ebook" pathPrefix="/ebooks" addLabel="Add" />);
    expect(await screen.findByText('No eBooks yet.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Search to add one' })).toBeNull();
  });
});

describe('Book drawer', () => {
  function show() {
    answer({ '/ebooks/3/releases': [] });
    render(
      <MemoryRouter>
        <BookDrawer book={BOOK} format="ebook" pathPrefix="/ebooks" onClose={() => {}} />
      </MemoryRouter>,
    );
  }

  it('a User gets no toggles, series editor, rescan or release search', async () => {
    asUser();
    show();
    expect(screen.getByRole('link', { name: 'The Salt Orchard' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Orchard Days' })).toBeInTheDocument();
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: 'Refresh' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Rescan metadata' })).toBeNull();
    expect(screen.queryByText(/releases \(Prowlarr\)/)).toBeNull();
    expect(asked('/ebooks/3/releases')).toBe(false);
  });

  it('an admin gets them and the releases are searched', async () => {
    asAdmin();
    show();
    expect(screen.getAllByRole('switch').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Rescan metadata' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit' })).toBeInTheDocument();
    await waitFor(() => expect(asked('/ebooks/3/releases')).toBe(true));
  });
});

describe('Book page', () => {
  function show(edition = EDITION) {
    answer({
      '/books/3/editions': [edition],
      '/books/3': { ...BOOK, has_ebook: true, description: 'A quiet book.' },
      '/history': [],
    });
    at('/books/3', '/books/:id', <BookDetail />);
  }

  it('a User reads the book and its files with no editors, deletes or releases', async () => {
    asUser();
    show(USER_EDITION);
    expect(await screen.findByRole('heading', { name: 'The Salt Orchard' })).toBeInTheDocument();
    expect(await screen.findByText('A quiet book.')).toBeInTheDocument();
    expect(await screen.findByText('The Salt Orchard.epub')).toBeInTheDocument();
    expect(screen.queryByText(/\/library\//)).toBeNull();
    for (const name of ['Rename', 'Delete book', 'Rescan metadata', 'Remove', 'Delete file', 'Replace', 'Edit description', 'Set cover URL']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.queryByText('Upload cover…')).toBeNull();
    expect(screen.queryByText('+ Link a file manually')).toBeNull();
    expect(screen.queryByText(/Field locks/)).toBeNull();
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    expect(screen.queryByText(/releases \(Prowlarr\)/)).toBeNull();
    expect(asked('/ebooks/3/releases')).toBe(false);
  });

  it('an admin gets the editors, deletes and releases', async () => {
    asAdmin();
    show();
    expect(await screen.findByRole('button', { name: 'Delete book' })).toBeInTheDocument();
    expect(screen.getByTitle('Rename book')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Delete file' })).toBeInTheDocument();
    expect(screen.getByText('+ Link a file manually')).toBeInTheDocument();
    expect(screen.getAllByRole('switch').length).toBeGreaterThan(0);
    await waitFor(() => expect(asked('/ebooks/3/releases')).toBe(true));
  });
});

describe('Authors', () => {
  function show() {
    answer({ '/authors': [AUTHOR] });
    at('/authors', '/authors', <Authors />);
  }

  it('a User sees the list with no refresh, select, monitor switch or rename', async () => {
    asUser();
    show();
    expect((await screen.findAllByRole('link', { name: 'Ada Quill' })).length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Refresh all' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Refresh stale' })).toBeNull();
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: 'Rename' })).toBeNull();
    expect(screen.getByText('Yes')).toBeInTheDocument();
  });

  it('an admin sees them', async () => {
    asAdmin();
    show();
    expect((await screen.findAllByRole('link', { name: 'Ada Quill' })).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Refresh all' })).toBeInTheDocument();
    expect(screen.getAllByRole('checkbox').length).toBeGreaterThan(0);
    expect(screen.getAllByRole('switch').length).toBeGreaterThan(0);
    expect(screen.getAllByRole('button', { name: 'Rename' }).length).toBeGreaterThan(0);
  });

  it('a User’s empty list has no "Add a book" link', async () => {
    asUser();
    answer({ '/authors': [] });
    at('/authors', '/authors', <Authors />);
    expect(await screen.findByText('No authors yet.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Add a book' })).toBeNull();
  });
});

describe('Author page', () => {
  function show() {
    answer({ '/authors/1/books': [BOOK], '/authors/1': AUTHOR, '/history': [] });
    at('/authors/1', '/authors/:id', <AuthorDetail />);
  }

  it('a User gets the name and books with no monitor, refresh, search or pins', async () => {
    asUser();
    show();
    expect(await screen.findByRole('heading', { name: 'Ada Quill' })).toBeInTheDocument();
    expect(screen.queryByTitle('Rename')).toBeNull();
    expect(screen.queryByRole('combobox', { name: /Monitor/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Refresh' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Search 1 wanted/ })).toBeNull();
    expect(screen.queryByTitle(/Monitor this book|Unmonitor this book/)).toBeNull();
    expect(screen.queryByTitle('Select')).toBeNull();
    expect(screen.getByText('The Salt Orchard')).toBeInTheDocument();
  });

  it('an admin gets them', async () => {
    asAdmin();
    show();
    expect(await screen.findByRole('heading', { name: 'Ada Quill' })).toBeInTheDocument();
    expect(screen.getByTitle('Rename')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Search 1 wanted/ })).toBeInTheDocument();
    expect(screen.getByTitle('Unmonitor this book')).toBeInTheDocument();
    expect(screen.getByTitle('Select')).toBeInTheDocument();
  });
});

describe('Series', () => {
  function show() {
    answer({ '/series': [SERIES], '/authors': [AUTHOR] });
    at('/series', '/series', <Series />);
  }

  it('a User sees the list with no subscribe form, refresh, select, switch or rename', async () => {
    asUser();
    show();
    expect((await screen.findAllByRole('link', { name: 'Orchard Days' })).length).toBeGreaterThan(0);
    expect(screen.queryByText('Subscribe to a series')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add and monitor' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Refresh stale' })).toBeNull();
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: 'Rename' })).toBeNull();
  });

  it('an admin sees them', async () => {
    asAdmin();
    show();
    expect((await screen.findAllByRole('link', { name: 'Orchard Days' })).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Add and monitor' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh stale' })).toBeInTheDocument();
    expect(screen.getAllByRole('checkbox').length).toBeGreaterThan(0);
    expect(screen.getAllByRole('switch').length).toBeGreaterThan(0);
  });
});

describe('Series page', () => {
  function show(books = [BOOK]) {
    answer({ '/series/5/books': books, '/series/5': SERIES, '/history': [] });
    at('/series/5', '/series/:id', <SeriesDetail />);
  }

  it('a User gets no monitor, refresh, search, remove, rename or pins', async () => {
    asUser();
    show();
    expect(await screen.findByRole('heading', { name: 'Orchard Days' })).toBeInTheDocument();
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    for (const name of ['Refresh', 'Remove', /Search 1 wanted/]) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.queryByTitle('Rename')).toBeNull();
    expect(screen.queryByTitle(/Monitor this book|Unmonitor this book/)).toBeNull();
  });

  it('an admin gets them', async () => {
    asAdmin();
    show();
    expect(await screen.findByRole('heading', { name: 'Orchard Days' })).toBeInTheDocument();
    expect(screen.getAllByRole('switch').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument();
    expect(screen.getByTitle('Rename')).toBeInTheDocument();
  });

  it('a User’s empty series has no Refresh button', async () => {
    asUser();
    show([]);
    expect(await screen.findByText('No books in this series yet.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Refresh' })).toBeNull();
  });
});

describe('Manga and magazines', () => {
  const MANGA = {
    id: 7, name: 'Tide Runners', author: 'Ada Quill', author_id: 1, have: 0, volumes: 1, wanted: 1,
    alt_names: [], monitor_new: 'all', include_chapters: false,
    items: [{ id: 20, title: 'Tide Runners, Vol. 1', monitored: true, has_manga: false }],
  };
  const MAG = {
    id: 4, name: 'Orchard Monthly', issues: 1, have: 0, wanted: 1, monitor_new: 'all',
    items: [{ id: 30, title: 'Orchard Monthly 2026-01', monitored: true, has_magazine: false }],
  };

  it('Manga list: a User has no find-to-add panel or "Find a manga" button', async () => {
    asUser();
    answer({ '/manga/series': [] });
    at('/manga', '/manga', <Manga />);
    expect(await screen.findByText('No manga yet.')).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Find a manga' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Find a manga' })).toBeNull();
  });

  it('Manga list: an admin has both', async () => {
    asAdmin();
    answer({ '/manga/series': [] });
    at('/manga', '/manga', <Manga />);
    expect(await screen.findByText('No manga yet.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Find a manga' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Find a manga' })).toBeInTheDocument();
  });

  it('Manga page: a User sees the volumes with no switches or actions', async () => {
    asUser();
    answer({ '/manga/series/7': MANGA });
    at('/manga/series/7', '/manga/series/:id', <MangaSeries />);
    expect(await screen.findByText('Tide Runners, Vol. 1')).toBeInTheDocument();
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    for (const name of ['Refresh volumes', 'Remove', 'List', /Search 1 wanted/]) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
  });

  it('Manga page: an admin has them', async () => {
    asAdmin();
    answer({ '/manga/series/7': MANGA });
    at('/manga/series/7', '/manga/series/:id', <MangaSeries />);
    expect(await screen.findByText('Tide Runners, Vol. 1')).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Want Tide Runners, Vol. 1' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh volumes' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument();
  });

  it('Magazine list: a User has no add form', async () => {
    asUser();
    answer({ '/magazines/titles': [] });
    at('/magazines', '/magazines', <MagazineTitles />);
    expect(await screen.findByText('No magazines yet.')).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Magazine name' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add a magazine' })).toBeNull();
  });

  it('Magazine list: an admin has it', async () => {
    asAdmin();
    answer({ '/magazines/titles': [] });
    at('/magazines', '/magazines', <MagazineTitles />);
    expect(await screen.findByText('No magazines yet.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Magazine name' })).toBeInTheDocument();
  });

  it('Magazine page: a User sees the issues with no switches or actions', async () => {
    asUser();
    answer({ '/magazines/titles/4': MAG });
    at('/magazines/titles/4', '/magazines/titles/:id', <MagazineTitle />);
    expect(await screen.findByText('Orchard Monthly 2026-01')).toBeInTheDocument();
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    for (const name of ['Look for issues', 'Remove', 'Want it', /Search 1 wanted/]) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
  });

  it('Magazine page: an admin has them', async () => {
    asAdmin();
    answer({ '/magazines/titles/4': MAG });
    at('/magazines/titles/4', '/magazines/titles/:id', <MagazineTitle />);
    expect(await screen.findByText('Orchard Monthly 2026-01')).toBeInTheDocument();
    expect(screen.getAllByRole('switch').length).toBe(2);
    expect(screen.getByRole('button', { name: 'Look for issues' })).toBeInTheDocument();
  });
});

describe('Wanted', () => {
  const CUTOFF = [{ book: { id: 3, title: 'The Salt Orchard', author: 'Ada Quill' }, format: 'ebook', quality: 'pdf', cutoff: 'epub' }];

  it('Missing: a User sees the books with no select, search or unmonitor', async () => {
    asUser();
    answer({ '/wanted': [BOOK] });
    at('/wanted', '/wanted', <Wanted />);
    expect(await screen.findByText('Waiting longest')).toBeInTheDocument();
    expect(screen.queryByTitle('Select')).toBeNull();
    expect(screen.queryByTitle(/Search Prowlarr now/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Search' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Unmonitor' })).toBeNull();
    // No help text pointing at actions a User can't take.
    expect(screen.queryByText(/search by hand/)).toBeNull();
  });

  it('Missing: an admin has them', async () => {
    asAdmin();
    answer({ '/wanted': [BOOK] });
    at('/wanted', '/wanted', <Wanted />);
    expect(await screen.findByText('Waiting longest')).toBeInTheDocument();
    expect(screen.getByTitle('Select')).toBeInTheDocument();
    expect(screen.getByTitle(/Search Prowlarr now/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Unmonitor' })).toBeInTheDocument();
    expect(screen.getByText(/search by hand/)).toBeInTheDocument();
  });

  it('Cutoff unmet: a User still loads the list but has no "Search all"', async () => {
    asUser();
    answer({ '/wanted/cutoff': CUTOFF, '/wanted': [] });
    at('/wanted?view=cutoff', '/wanted', <Wanted />);
    expect(await screen.findByText('The Salt Orchard')).toBeInTheDocument();
    expect(asked('/wanted/cutoff')).toBe(true);
    expect(screen.queryByRole('button', { name: /Search all/ })).toBeNull();
  });

  it('Cutoff unmet: an admin has "Search all"', async () => {
    asAdmin();
    answer({ '/wanted/cutoff': CUTOFF, '/wanted': [] });
    at('/wanted?view=cutoff', '/wanted', <Wanted />);
    expect(await screen.findByRole('button', { name: 'Search all 1' })).toBeInTheDocument();
  });

  it('a User’s empty list has no "Add a book" link', async () => {
    asUser();
    answer({ '/wanted': [] });
    at('/wanted', '/wanted', <Wanted />);
    expect(await screen.findByText('Nothing is wanted right now.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Add a book' })).toBeNull();
  });
});

describe('Calendar', () => {
  it('a User’s empty calendar has no "Add a book" link; an admin’s has', async () => {
    asUser();
    answer({ '/calendar': [] });
    at('/calendar', '/calendar', <Calendar />);
    expect(await screen.findByText('No books with dates in this range.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Add a book' })).toBeNull();
    cleanup();

    asAdmin();
    at('/calendar', '/calendar', <Calendar />);
    expect(await screen.findByRole('link', { name: 'Add a book' })).toBeInTheDocument();
  });
});

describe('History', () => {
  const ROW = {
    id: 9, status: 'failed', event_at: '2026-12-01T10:00:00Z', book_id: 3, book_title: 'The Salt Orchard',
    book_author: 'Ada Quill', format: 'ebook', release_title: 'The Salt Orchard (epub)', indexer: 'Example',
  };
  function show() {
    answer({ '/history/stats': { total: 1 }, '/history': [ROW] });
    at('/history', '/history', <History />);
  }

  it('a User sees the events with no select (so no Retry / Delete)', async () => {
    asUser();
    show();
    expect(await screen.findByText('The Salt Orchard')).toBeInTheDocument();
    expect(screen.queryByTitle('Select')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  });

  it('an admin can select', async () => {
    asAdmin();
    show();
    expect(await screen.findByText('The Salt Orchard')).toBeInTheDocument();
    expect(screen.getByTitle('Select')).toBeInTheDocument();
  });
});
