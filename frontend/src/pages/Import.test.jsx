// Manual import states: scan placeholders, a failed scan with Try again,
// and "No files found" naming the folder that was scanned.
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';

vi.mock('../api.js', () => ({
  withBase: (u) => u,
  postJSON: vi.fn(),
}));
vi.mock('../useSearch.js', () => ({
  useSearch: () => ({ results: [], searching: false, searchedQuery: '', error: null }),
}));

import { postJSON } from '../api.js';
import Import from './Import.jsx';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

function scan(path) {
  fireEvent.change(screen.getByPlaceholderText('/absolute/path/to/folder/or/file'), { target: { value: path } });
  fireEvent.click(screen.getByRole('button', { name: 'Scan' }));
}

describe('Import states', () => {
  test('shows placeholders while scanning', () => {
    postJSON.mockImplementation(() => new Promise(() => {}));
    render(<Import />);
    scan('/downloads/books');
    expect(screen.getByText('Scanning…', { selector: 'span' })).toBeInTheDocument();
  });

  test('"No files found" says which folder was scanned', async () => {
    postJSON.mockResolvedValue({ path: '/downloads/books', candidates: [], truncated: false });
    render(<Import />);
    scan('/downloads/books');
    expect(await screen.findByText('No files found.')).toBeInTheDocument();
    expect(screen.getByText('/downloads/books')).toBeInTheDocument();
  });

  test('a failed scan shows the error card with Try again', async () => {
    postJSON.mockRejectedValueOnce(new Error('That folder doesn’t exist.'));
    render(<Import />);
    scan('/nope');
    expect(await screen.findByText('Couldn’t scan that folder.')).toBeInTheDocument();
    expect(screen.getByText('That folder doesn’t exist.')).toBeInTheDocument();
    postJSON.mockResolvedValue({ path: '/nope', candidates: [], truncated: false });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('No files found.')).toBeInTheDocument();
  });
});
