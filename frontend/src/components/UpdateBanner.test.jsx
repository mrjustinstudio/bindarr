import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

const getJSON = vi.fn();
vi.mock('../api.js', () => ({ getJSON: (...a) => getJSON(...a) }));
import UpdateBanner from './UpdateBanner.jsx';

const wrap = () => render(<MemoryRouter><UpdateBanner /></MemoryRouter>);

beforeEach(() => {
  localStorage.clear();
  getJSON.mockReset();
});

describe('UpdateBanner', () => {
  it('shows a newer release with a What’s new link to System > Updates, and hides until the next one', async () => {
    getJSON.mockResolvedValue({ update_available: true, latest: '0.8.0', current: '0.7.0', url: 'https://example.invalid/r' });
    const { unmount } = wrap();
    expect(await screen.findByText(/Bindarr 0.8.0 is out/)).toBeTruthy();
    expect(screen.getByText('What’s new').getAttribute('href')).toBe('/system/updates');
    fireEvent.click(screen.getByText('Hide'));
    expect(screen.queryByText(/is out/)).toBeNull();
    unmount();
    wrap();
    await Promise.resolve();
    expect(screen.queryByText(/is out/)).toBeNull();
  });

  it('shows nothing when up to date', async () => {
    getJSON.mockResolvedValue({ update_available: false, latest: '0.7.0', current: '0.7.0' });
    wrap();
    await Promise.resolve();
    expect(screen.queryByRole('status')).toBeNull();
  });
});
