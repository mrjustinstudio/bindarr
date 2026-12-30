// The user menu (DESIGN-RULES B1.4): order, keyboard, theme, and the
// "Restarting…" overlay that reloads the page once a new Bindarr answers.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import UserMenu from './UserMenu.jsx';
import LifecycleOverlay from './LifecycleOverlay.jsx';
import ConfirmDialog from './ConfirmDialog.jsx';
import { setMe } from '../me.js';
import { _reset, io } from '../lifecycle.js';
import { MODE_KEY } from '../theme.js';

function json(body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

let started;
let calls;

beforeEach(() => {
  started = 'one';
  calls = [];
  localStorage.clear();
  setMe({ method: 'forms', logged_in: true, username: 'Ada', role: 'admin', user_id: 1 });
  vi.stubGlobal('fetch', vi.fn(async (url, opts = {}) => {
    const path = String(url).split('?')[0];
    const method = opts.method || 'GET';
    calls.push(`${method} ${path}`);
    if (path === '/api/system/lifecycle') {
      if (started === null) throw new TypeError('Failed to fetch');
      return json({ in_container: false, can_shut_down: true, started });
    }
    if (method === 'POST' && path === '/api/system/restart') return json({ status: 'restarting' });
    if (method === 'POST' && path === '/api/system/shutdown') return json({ status: 'shutting down' });
    return json({ detail: 'no mock' }, 404);
  }));
});

afterEach(() => {
  cleanup();
  _reset();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function open() {
  render(
    <MemoryRouter>
      <UserMenu />
      <ConfirmDialog />
      <LifecycleOverlay />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'User menu' }));
  return screen.getByRole('menu');
}

describe('the user menu', () => {
  it('lists the items in the agreed order', async () => {
    open();
    await screen.findByRole('menuitem', { name: /Shut down/ });
    const names = [...screen.getByRole('menu').querySelectorAll('[role^="menuitem"]')].map((b) => b.textContent.replace('?', '').trim());
    expect(names).toEqual(['My account', 'System', 'Light', 'Dark', 'Keyboard shortcuts', 'Restart', 'Shut down', 'Sign out']);
  });

  it('works by keyboard: focus starts on the first item, arrows move, Esc returns to the icon', async () => {
    const menu = open();
    await screen.findByRole('menuitem', { name: /Shut down/ });
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: /My account/ }));
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: /Sign out/ }));
    fireEvent.keyDown(menu, { key: 'Home' });
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(document.activeElement.textContent).toContain('System');
    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(screen.queryByRole('menu')).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'User menu' }));
  });

  it('switches the theme from the menu', () => {
    open();
    fireEvent.click(screen.getByRole('menuitemradio', { name: /Dark/ }));
    expect(localStorage.getItem(MODE_KEY)).toBe('dark');
    expect(screen.getByRole('menuitemradio', { name: /Dark/ })).toHaveAttribute('aria-checked', 'true');
  });

  it('Restart asks first, shows Restarting…, and reloads once a new Bindarr answers', async () => {
    const reload = vi.spyOn(io, 'reload').mockImplementation(() => {});
    open();
    fireEvent.click(screen.getByRole('menuitem', { name: /Restart/ }));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    // Checked once the question is up, not straight after the click: a
    // restart sent a moment later would slip past an immediate check.
    const confirm = await screen.findByRole('button', { name: 'Restart' });
    expect(calls).not.toContain('POST /api/system/restart');
    fireEvent.click(confirm);
    expect(await screen.findByText('Restarting…')).toBeInTheDocument();
    expect(calls).toContain('POST /api/system/restart');
    // The old Bindarr still answers, then none, then a new one.
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(reload).not.toHaveBeenCalled();
    started = null;
    await act(() => vi.advanceTimersByTimeAsync(2100));
    started = 'two';
    await act(() => vi.advanceTimersByTimeAsync(2100));
    await waitFor(() => expect(reload).toHaveBeenCalled());
  });

  it('Shut down says Bindarr has stopped and offers no restart loop', async () => {
    open();
    fireEvent.click(await screen.findByRole('menuitem', { name: /Shut down/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Shut down' }));
    expect(await screen.findByText('Bindarr has shut down')).toBeInTheDocument();
    expect(calls).toContain('POST /api/system/shutdown');
  });
});
