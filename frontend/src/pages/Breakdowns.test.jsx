// Breakdowns states: placeholders, error card with Try again, and the
// empty library.
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, test, vi } from 'vitest';

vi.mock('../api.js', () => ({ getJSON: vi.fn() }));

import { getJSON } from '../api.js';
import Breakdowns from './Breakdowns.jsx';

const show = () => render(<MemoryRouter><Breakdowns /></MemoryRouter>);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('Breakdowns states', () => {
  test('placeholders until the first answer', () => {
    getJSON.mockImplementation(() => new Promise(() => {}));
    show();
    expect(screen.getAllByRole('status').length).toBeGreaterThan(0);
    expect(screen.queryByText('Loading…', { selector: 'p' })).toBeNull();
  });

  test('a failed load shows the error card with Try again', async () => {
    getJSON.mockRejectedValueOnce(new Error('Failed to fetch'));
    show();
    expect(await screen.findByText('Couldn’t load the breakdowns.')).toBeInTheDocument();
    getJSON.mockResolvedValue({ totals: { books: 0 }, formats: {}, library_size_bytes: 0 });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Nothing to break down yet.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add a book' })).toHaveAttribute('href', '/ebooks');
  });
});
