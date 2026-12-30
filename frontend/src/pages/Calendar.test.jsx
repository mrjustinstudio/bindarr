// Calendar: placeholders, error card with Try again, empty states and the
// copy toast. Made-up data only.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  getJSON: vi.fn(),
  postJSON: vi.fn(),
  patchJSON: vi.fn(),
  del: vi.fn(),
}));

import { getJSON } from '../api.js';
import { _resetToasts } from '../feedback.js';
import Toasts from '../components/Toasts.jsx';
import Calendar from './Calendar.jsx';

const failure = (message) => Object.assign(new Error(message), { kind: 'http', status: 500 });

function show() {
  return render(<MemoryRouter><Calendar /><Toasts /></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  _resetToasts();
});

const SOON = {
  id: 8, title: 'The Glass Ferry', author: 'Ada Quill', author_id: 1, status: 'wanted',
  want_ebook: true, has_ebook: false, published_date: '2099-03-01',
};

describe('Calendar', () => {
  it('shows placeholders while it loads', () => {
    getJSON.mockReturnValue(new Promise(() => {}));
    show();
    expect(screen.getByRole('status')).toHaveTextContent('Loading the calendar…');
    expect(screen.queryByText('No books with dates in this range.')).toBeNull();
  });

  it('a failed first load is an error card whose Try again loads again', async () => {
    localStorage.setItem('bindarr.calendar-view', 'list');
    getJSON.mockRejectedValueOnce(failure('Bindarr couldn’t do that.'));
    show();
    expect(await screen.findByText('Couldn’t load the calendar.')).toBeInTheDocument();
    getJSON.mockResolvedValue([SOON]);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('The Glass Ferry')).toBeInTheDocument();
    expect(screen.getByText('Upcoming')).toBeInTheDocument();
  });

  it('empty says no books have dates and links to add one', async () => {
    getJSON.mockResolvedValue([]);
    show();
    expect(await screen.findByText('No books with dates in this range.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add a book' })).toHaveAttribute('href', '/ebooks');
  });

  it('a filter with no match offers to clear it', async () => {
    localStorage.setItem('bindarr.calendar-view', 'list');
    getJSON.mockResolvedValue([SOON]);
    show();
    await screen.findByText('The Glass Ferry');
    fireEvent.change(screen.getByPlaceholderText('Filter by author…'), { target: { value: 'nobody' } });
    expect(screen.getByText('No books match these filters.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear the filters' }));
    expect(screen.getByText('The Glass Ferry')).toBeInTheDocument();
  });

  it('copying the subscribe address says so in a toast', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn().mockResolvedValue() } });
    getJSON.mockResolvedValue([]);
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Copy subscribe address' }));
    expect(await screen.findByText('Subscribe address copied. Paste it into your calendar app.')).toBeInTheDocument();
  });

  it('the month grid shows this month\'s books on their day, and steps months', async () => {
    const now = new Date();
    const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const here = { ...SOON, id: 9, title: 'Salt Roads', published_date: iso(new Date(now.getFullYear(), now.getMonth(), 15)) };
    const next = { ...SOON, id: 10, title: 'Next Tide', published_date: iso(new Date(now.getFullYear(), now.getMonth() + 1, 3)) };
    getJSON.mockResolvedValue([here, next]);
    show();
    const title = new Date(now.getFullYear(), now.getMonth(), 1).toLocaleDateString(undefined, { year: 'numeric', month: 'long' });
    expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument();
    expect(screen.getAllByText('Salt Roads').length).toBeGreaterThan(0);
    expect(screen.queryByText('Next Tide')).toBeNull();
    expect(screen.getByText('1 book this month')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Next month' }));
    expect(screen.getAllByText('Next Tide').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Today' }));
    expect(screen.getAllByText('Salt Roads').length).toBeGreaterThan(0);
  });

  it('the view choice is remembered', async () => {
    getJSON.mockResolvedValue([SOON]);
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'List' }));
    expect(await screen.findByText('Upcoming')).toBeInTheDocument();
    expect(localStorage.getItem('bindarr.calendar-view')).toBe('list');
  });
});
