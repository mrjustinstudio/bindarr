import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import BookDrawer from './components/BookDrawer.jsx';
import MediaTab from './components/MediaTab.jsx';

// What a search shows while it runs: a spinner with "Searching…", grey rows
// and a line after 8 seconds.

const reply = (body, status = 200) => ({
  ok: status < 400, status, statusText: 'Bad Gateway', json: async () => body, text: async () => JSON.stringify(body),
});

// Holds every answer back until the test gives it. Like the real fetch, an
// aborted request fails at once.
function holdFetch(quick = {}) {
  const held = {};
  vi.stubGlobal('fetch', vi.fn((url, init = {}) => {
    if (url in quick) return Promise.resolve(reply(quick[url]));
    return new Promise((done, fail) => {
      held[url] = (body, status) => act(async () => done(reply(body, status)));
      init.signal?.addEventListener('abort', () => fail(new DOMException('Aborted', 'AbortError')));
    });
  }));
  return held;
}

const wait = (ms) => act(async () => { vi.advanceTimersByTime(ms); });
const book = (title) => ({ provider: 'hardcover', foreign_id: title, title, authors: ['Dan Simmons'], cover_url: null });

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const SLOW = 'Still looking. Some searches take a little longer.';

describe('searching for a book to add', () => {
  const show = async (held) => {
    render(<MemoryRouter><MediaTab format="ebook" pathPrefix="/ebooks" addLabel="Add" /></MemoryRouter>);
    await wait(0);
    return { box: screen.getByPlaceholderText(/Search Google Books/), held };
  };

  it('shows at once that it is working, and says so when it takes long', async () => {
    const { box, held } = await show(holdFetch({ '/api/ebooks': [] }));
    fireEvent.change(box, { target: { value: 'hyperion' } });
    expect(screen.getByText('Searching…').querySelector('svg')).toHaveClass('motion-safe:animate-spin');
    const rows = screen.getByTestId('searching');
    expect(rows).toHaveClass('motion-safe:animate-pulse');
    expect(rows.children).toHaveLength(4);
    await wait(7900);
    expect(screen.queryByText(SLOW)).toBeNull();
    await wait(200);
    expect(screen.getByText(SLOW)).toBeInTheDocument();
    await held['/api/search?q=hyperion&format=ebook']({ results: [book('Hyperion')] });
    expect(screen.getByText('Hyperion')).toBeInTheDocument();
    expect(screen.queryByTestId('searching')).toBeNull();
    expect(screen.queryByText('Searching…')).toBeNull();
    expect(screen.queryByText(SLOW)).toBeNull();
  });

  it("never shows an older search's answer, and shows an error in place of the rows", async () => {
    const { box, held } = await show(holdFetch({ '/api/ebooks': [] }));
    fireEvent.change(box, { target: { value: 'endy' } });
    await wait(400);
    fireEvent.change(box, { target: { value: 'endymion' } });
    // The older answer arrives before the newer search has even left.
    await held['/api/search?q=endy&format=ebook']({ results: [book('Old answer')] });
    expect(screen.queryByText('Old answer')).toBeNull();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await wait(400);
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await held['/api/search?q=endymion&format=ebook']({}, 502);
    expect(screen.queryByTestId('searching')).toBeNull();
    expect(screen.getByText(/busy or restarting/)).toBeInTheDocument();
    expect(screen.queryByText(/Nothing found/)).toBeNull();
  });
});

describe('one search after another', () => {
  const one = '/api/search?q=The+Clockwork+Orchard&format=ebook';
  const two = '/api/search?q=Harbor+of+Glass&format=ebook';

  it('clears the old answer at once and names the search, also for a remembered answer', async () => {
    const held = holdFetch({ '/api/ebooks': [] });
    render(<MemoryRouter><MediaTab format="ebook" pathPrefix="/ebooks" addLabel="Add" /></MemoryRouter>);
    await wait(0);
    const box = screen.getByPlaceholderText(/Search Google Books/);
    fireEvent.change(box, { target: { value: 'The Clockwork Orchard' } });
    expect(screen.getByText('Searching for “The Clockwork Orchard”…')).toBeInTheDocument();
    await wait(400);
    await held[one]({ results: [] });
    expect(screen.getByText('Nothing found for “The Clockwork Orchard”')).toBeInTheDocument();

    fireEvent.change(box, { target: { value: 'Harbor of Glass' } });
    expect(screen.queryByText(/Nothing found/)).toBeNull();
    expect(screen.getByText('Searching for “Harbor of Glass”…')).toBeInTheDocument();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await wait(400);
    await held[two]({ results: [book('Harbor of Glass')] });
    expect(screen.getByText('Harbor of Glass')).toBeInTheDocument();

    // The first one again is remembered, and still shows that it searched.
    fireEvent.change(box, { target: { value: 'The Clockwork Orchard' } });
    expect(screen.queryByText('Harbor of Glass')).toBeNull();
    await wait(350);
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await wait(100);
    expect(screen.queryByTestId('searching')).toBeNull();
    expect(screen.getByText('Nothing found for “The Clockwork Orchard”')).toBeInTheDocument();
  });
});

describe('asking the indexers for a book', () => {
  it('shows it is working, and drops the answer for a format no longer picked', async () => {
    const held = holdFetch();
    const both = { id: 7, title: 'Hyperion', author: 'Dan Simmons', want_ebook: true, want_audiobook: true };
    render(<MemoryRouter><BookDrawer book={both} format="ebook" pathPrefix="/ebooks" onClose={() => {}} /></MemoryRouter>);
    expect(screen.getByText('Searching indexers…').querySelector('svg')).not.toBeNull();
    expect(screen.getByTestId('searching').children).toHaveLength(5);
    await wait(8100);
    expect(screen.getByText(SLOW)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Audiobook' }));
    expect(screen.queryByText(SLOW)).toBeNull();
    await held['/api/ebooks/7/releases']([]);
    expect(screen.queryByText('No releases found.')).toBeNull();
    expect(screen.getByTestId('searching')).toBeInTheDocument();
    await held['/api/audiobooks/7/releases']([]);
    expect(screen.getByText('No releases found.')).toBeInTheDocument();
    expect(screen.queryByTestId('searching')).toBeNull();
  });
});
