// The states kit (DESIGN-RULES A3): placeholders, empty, not set up, error
// card, not allowed, toasts, confirm dialog and the connection banner.
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import { ApiError, _resetConnection, getJSON } from '../api.js';
import { _resetToasts, confirmAction, errorText, toast } from '../feedback.js';
import ConfirmHost from './ConfirmDialog.jsx';
import ConnectionBanner, { RETRY_MS } from './ConnectionBanner.jsx';
import Toasts from './Toasts.jsx';
import { Empty, ErrorCard, Loading, NotAllowed, NotSetUp } from './states.jsx';

const wrap = (ui) => render(<MemoryRouter>{ui}</MemoryRouter>);

afterEach(() => {
  vi.useRealTimers();
  _resetToasts();
  _resetConnection();
});

describe('loading', () => {
  test('shows placeholders at once and "Still working…" after 5 seconds', () => {
    vi.useFakeTimers();
    wrap(<Loading shape="cards" count={3} />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading…');
    expect(screen.queryByText('Still working…')).toBeNull();
    act(() => { vi.advanceTimersByTime(5000); });
    expect(screen.getByText('Still working…')).toBeInTheDocument();
  });
});

describe('empty and not set up', () => {
  test('empty names what goes here and has the button that fills it', () => {
    wrap(<Empty title="No authors yet." action={{ to: '/ebooks', label: 'Add a book' }}>Authors come from the books you add.</Empty>);
    expect(screen.getByText('No authors yet.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add a book' })).toHaveAttribute('href', '/ebooks');
  });

  test('not set up is grey with a Set up link to the right card', () => {
    wrap(<NotSetUp title="Comics need ComicVine." to="/settings/connections" label="Connect ComicVine" />);
    const note = screen.getByRole('note');
    expect(note.className).not.toMatch(/red/);
    expect(screen.getByRole('link', { name: 'Connect ComicVine' })).toHaveAttribute('href', '/settings/connections');
  });

  test('not allowed says so and links home', () => {
    wrap(<NotAllowed title="Only admins can open Settings." />);
    expect(screen.getByText('Only admins can open Settings.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go home' })).toBeInTheDocument();
  });
});

describe('error card', () => {
  test('never shows a raw "Failed to fetch" on its own', () => {
    wrap(<ErrorCard error={new Error('Failed to fetch')} onRetry={() => {}} />);
    const card = screen.getByRole('alert');
    expect(card).toHaveTextContent('Something went wrong');
    // The raw text is only under Show details.
    expect(screen.getByText('Show details')).toBeInTheDocument();
    expect(errorText('500 Internal Server Error')).not.toMatch(/500/);
  });

  test('Try again calls back', () => {
    const retry = vi.fn();
    wrap(<ErrorCard error={new ApiError('Prowlarr said no.')} onRetry={retry} />);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(retry).toHaveBeenCalledOnce();
  });

  test('a not-set-up error shows the grey card, not red', () => {
    wrap(<ErrorCard error={new ApiError('Prowlarr is not configured.', { kind: 'not_set_up' })} />);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('note')).toHaveTextContent('Prowlarr is not configured.');
  });
});

describe('toasts', () => {
  test('done toasts go after 5 seconds; errors stay until closed', () => {
    vi.useFakeTimers();
    render(<Toasts />);
    act(() => { toast('Saved'); toast.error('Couldn’t save'); });
    expect(screen.getByText('Saved')).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(5000); });
    expect(screen.queryByText('Saved')).toBeNull();
    expect(screen.getByText('Couldn’t save')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByText('Couldn’t save')).toBeNull();
  });

  test('Undo runs and closes the toast', () => {
    const undo = vi.fn();
    render(<Toasts />);
    act(() => { toast('Removed', { undo }); });
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(undo).toHaveBeenCalledOnce();
    expect(screen.queryByText('Removed')).toBeNull();
  });
});

describe('confirm dialog', () => {
  test('the red button answers yes', async () => {
    render(<ConfirmHost />);
    let answer;
    act(() => { confirmAction({ title: 'Delete this backup?', body: 'It is deleted for good.', action: 'Delete' }).then((v) => { answer = v; }); });
    expect(screen.getByRole('alertdialog', { name: 'Delete this backup?' })).toBeInTheDocument();
    // Cancel has focus first: the safe choice.
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(answer).toBe(true));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
  });

  test('Esc and Cancel answer no', async () => {
    render(<ConfirmHost />);
    let a1;
    let a2;
    act(() => { confirmAction({ title: 'Revoke the key?', action: 'Revoke' }).then((v) => { a1 = v; }); });
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(a1).toBe(false));
    act(() => { confirmAction({ title: 'Revoke the key?', action: 'Revoke' }).then((v) => { a2 = v; }); });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(a2).toBe(false));
  });
});

describe('connection lost', () => {
  let up;
  beforeEach(() => {
    up = false;
    global.fetch = vi.fn(async () => {
      if (!up) throw new TypeError('Failed to fetch');
      return { ok: true, status: 200, statusText: 'OK', json: async () => ({}), text: async () => '{}' };
    });
  });

  test('a call that can\'t reach Bindarr shows the banner with a plain error', async () => {
    render(<ConnectionBanner />);
    const err = await getJSON('/authors').catch((e) => e);
    expect(err.kind).toBe('offline');
    expect(err.message).toMatch(/Can’t reach Bindarr/);
    expect(err.details).toBe('Failed to fetch');
    expect(await screen.findByText('Can’t reach Bindarr. Retrying…')).toBeInTheDocument();
  });

  test('the banner goes once a retry gets an answer', async () => {
    vi.useFakeTimers();
    render(<ConnectionBanner />);
    await act(async () => { await getJSON('/x').catch(() => {}); });
    expect(screen.getByRole('alert')).toBeInTheDocument();
    up = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(RETRY_MS); });
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('error card when Bindarr comes back', () => {
  test('Try again runs by itself once the server answers', async () => {
    let up = false;
    global.fetch = vi.fn(async () => {
      if (!up) throw new TypeError('Failed to fetch');
      return { ok: true, status: 200, statusText: 'OK', json: async () => ({}), text: async () => '{}' };
    });
    const err = await getJSON('/authors').catch((e) => e);
    const retry = vi.fn();
    wrap(<ErrorCard error={err} onRetry={retry} />);
    expect(retry).not.toHaveBeenCalled();
    up = true;
    await act(async () => { await getJSON('/auth/status'); });
    expect(retry).toHaveBeenCalledOnce();
  });
});
