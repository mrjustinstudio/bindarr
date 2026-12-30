// Roles (DESIGN-RULES A8): what a User sees in the frame, the "not allowed"
// page, Settings > Users and My account.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';

import App from './App.jsx';
import AdminOnly from './components/AdminOnly.jsx';
import ConfirmDialog from './components/ConfirmDialog.jsx';
import UserMenu from './components/UserMenu.jsx';
import Account from './pages/Account.jsx';
import Users from './pages/Users.jsx';
import { _resetToasts } from './feedback.js';
import { setMe } from './me.js';

class QuietSocket {
  constructor() { this.readyState = 0; }
  close() {}
  addEventListener() {}
  removeEventListener() {}
}

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setMe({ method: 'none' });
  _resetToasts();
  localStorage.clear();
});

function stubFetch(routes, calls = []) {
  vi.stubGlobal('WebSocket', QuietSocket);
  vi.stubGlobal('fetch', vi.fn(async (url, opts = {}) => {
    const path = String(url).split('?')[0];
    const method = opts.method || 'GET';
    calls.push({ method, path, body: opts.body ? JSON.parse(opts.body) : undefined });
    const hit = routes[`${method} ${path}`] ?? routes[path];
    if (hit === undefined) return json({ detail: 'no mock' }, 404);
    return typeof hit === 'function' ? hit(opts) : json(hit);
  }));
  return calls;
}

const USER = { method: 'forms', logged_in: true, configured: true, username: 'Bo', role: 'user', user_id: 2 };
const ADMIN = { method: 'forms', logged_in: true, configured: true, username: 'Ada', role: 'admin', user_id: 1 };

function renderApp(status, path = '/wanted') {
  const calls = stubFetch({ '/api/auth/status': status, '/api/queue/attention': { failed: 1, stuck: 0, wanted: 3 } });
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<App />}>
          <Route path="*" element={<p>Page</p>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
  return calls;
}

describe('the frame for a User', () => {
  it('shows only the pages a User can open, and no download badge poll', async () => {
    const calls = renderApp(USER);
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    for (const name of ['Library', 'Wanted', 'Calendar', 'Authors', 'Series', 'History']) {
      expect(within(nav).getByRole('link', { name: new RegExp(`^${name}`) })).toBeInTheDocument();
    }
    for (const name of ['Manual import', 'Activity', 'System', 'Logs', 'Breakdowns', 'Updates']) {
      expect(within(nav).queryByRole('link', { name: new RegExp(`^${name}`) })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole('link', { name: 'Settings' })).not.toBeInTheDocument();
    expect(calls.some((c) => c.path === '/api/queue/attention')).toBe(false);
  });

  it('shows every page to an admin', async () => {
    renderApp(ADMIN, '/system/status');
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    for (const name of ['Manual import', 'Activity', 'System', 'Status', 'Tasks', 'Backup', 'Updates', 'Events', 'Logs']) {
      expect(within(nav).getByRole('link', { name: new RegExp(`^${name}`) })).toBeInTheDocument();
    }
    expect(screen.getAllByRole('link', { name: 'Settings' }).length).toBeGreaterThan(0);
  });
});

describe('the user menu', () => {
  it('a User gets My account and Sign out, not Restart or Shut down', () => {
    setMe(USER);
    stubFetch({});
    render(<MemoryRouter><UserMenu /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'User menu' }));
    const menu = screen.getByRole('menu');
    expect(within(menu).getByText('Bo')).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: /My account/ })).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: /Sign out/ })).toBeInTheDocument();
    expect(within(menu).queryByRole('menuitem', { name: /Restart/ })).not.toBeInTheDocument();
    expect(within(menu).queryByRole('menuitem', { name: /Shut down/ })).not.toBeInTheDocument();
  });

  it('an admin also gets Restart and Shut down; no Sign out when sign-in is off', async () => {
    setMe({ method: 'none' });
    stubFetch({ '/api/system/lifecycle': { in_container: false, can_shut_down: true, started: 'a' } });
    render(<MemoryRouter><UserMenu /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'User menu' }));
    const menu = screen.getByRole('menu');
    expect(within(menu).getByRole('menuitem', { name: /Restart/ })).toBeInTheDocument();
    expect(await within(menu).findByRole('menuitem', { name: /Shut down/ })).toBeInTheDocument();
    expect(within(menu).queryByRole('menuitem', { name: /Sign out/ })).not.toBeInTheDocument();
  });

  it('in Docker an admin gets Restart only', async () => {
    setMe({ method: 'none' });
    const calls = stubFetch({ '/api/system/lifecycle': { in_container: true, can_shut_down: false, started: 'a' } });
    render(<MemoryRouter><UserMenu /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'User menu' }));
    await waitFor(() => expect(calls.some((c) => c.path === '/api/system/lifecycle')).toBe(true));
    expect(screen.getByRole('menuitem', { name: /Restart/ })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Shut down/ })).not.toBeInTheDocument();
  });

  it('Sign out calls the server', async () => {
    setMe(USER);
    const calls = stubFetch({ 'POST /api/auth/logout': { logged_in: false } });
    const reload = vi.fn();
    vi.stubGlobal('location', { ...window.location, reload });
    render(<MemoryRouter><UserMenu /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'User menu' }));
    fireEvent.click(screen.getByRole('menuitem', { name: /Sign out/ }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/auth/logout')).toBe(true);
  });
});

describe('admin pages', () => {
  it('a User sees "Only admins can open Settings." with a way home', () => {
    setMe(USER);
    render(<MemoryRouter><AdminOnly page what="Settings"><p>Secret</p></AdminOnly></MemoryRouter>);
    expect(screen.getByText('Only admins can open Settings.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go home' })).toBeInTheDocument();
    expect(screen.queryByText('Secret')).not.toBeInTheDocument();
  });

  it('an admin sees the page', () => {
    setMe(ADMIN);
    render(<MemoryRouter><AdminOnly page what="Settings"><p>Secret</p></AdminOnly></MemoryRouter>);
    expect(screen.getByText('Secret')).toBeInTheDocument();
  });
});

const LIST = {
  users: [
    { id: 1, username: 'Ada', role: 'admin', created_at: '2026-12-01T10:00:00', last_login_at: '2026-12-29T09:00:00' },
    { id: 2, username: 'Bo', role: 'user', created_at: '2026-12-02T10:00:00', last_login_at: null },
  ],
  me: 1,
};

describe('Settings > Users', () => {
  it('lists people with their role and guards the last admin', async () => {
    setMe(ADMIN);
    stubFetch({ '/api/users': LIST });
    render(<MemoryRouter><Users /></MemoryRouter>);
    const ada = (await screen.findByText('Ada')).closest('li');
    expect(within(ada).getByText('(you)')).toBeInTheDocument();
    expect(within(ada).getByRole('button', { name: 'Delete' })).toBeDisabled();
    expect(within(ada).getByRole('button', { name: 'Make user' })).toBeDisabled();
    const bo = screen.getByText('Bo').closest('li');
    expect(within(bo).getByText(/Hasn’t signed in yet/)).toBeInTheDocument();
    expect(within(bo).getByRole('button', { name: 'Delete' })).toBeEnabled();
  });

  it('adds a user with the role picked', async () => {
    setMe(ADMIN);
    const calls = stubFetch({ '/api/users': LIST, 'POST /api/users': { id: 3, username: 'Cy', role: 'user' } });
    render(<MemoryRouter><Users /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Add user' }));
    const form = screen.getByRole('form', { name: 'Add user' });
    fireEvent.change(within(form).getByLabelText('Name'), { target: { value: 'Cy' } });
    fireEvent.change(within(form).getByLabelText(/^Password/), { target: { value: 'short' } });
    expect(within(form).getByRole('button', { name: 'Add user' })).toBeDisabled();
    fireEvent.change(within(form).getByLabelText(/^Password/), { target: { value: 'long-enough-1' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Add user' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/users')).toBe(true));
    const sent = calls.find((c) => c.method === 'POST' && c.path === '/api/users').body;
    expect(sent).toEqual({ username: 'Cy', password: 'long-enough-1', role: 'user' });
  });

  it('deleting asks first in the in-app dialog', async () => {
    setMe(ADMIN);
    const calls = stubFetch({ '/api/users': LIST, 'DELETE /api/users/2': { deleted: 2 } });
    render(<MemoryRouter><Users /><ConfirmDialog /></MemoryRouter>);
    const bo = (await screen.findByText('Bo')).closest('li');
    fireEvent.click(within(bo).getByRole('button', { name: 'Delete' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(within(dialog).getByText('Delete Bo?')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete user' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/users/2')).toBe(true));
  });

  it('says everyone is an admin when sign-in is off', () => {
    setMe({ method: 'none' });
    stubFetch({});
    render(<MemoryRouter><Users /></MemoryRouter>);
    expect(screen.getByText('Sign-in is off, so everyone is an admin.')).toBeInTheDocument();
  });
});

describe('My account', () => {
  it('changes your own password', async () => {
    setMe(USER);
    const calls = stubFetch({ 'POST /api/auth/password': { ok: true }, '/api/system/status': { version: '0.9.0' } });
    render(<MemoryRouter><Account /></MemoryRouter>);
    expect(screen.getByText(/Bo/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Current password'), { target: { value: 'old-pass-1' } });
    fireEvent.change(screen.getByLabelText(/^New password/), { target: { value: 'new-pass-22' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change password' }));
    await waitFor(() => expect(calls.some((c) => c.path === '/api/auth/password')).toBe(true));
    expect(calls.find((c) => c.path === '/api/auth/password').body).toEqual({ current: 'old-pass-1', new: 'new-pass-22' });
  });

  it('picks the theme for this device', () => {
    setMe(USER);
    stubFetch({});
    render(<MemoryRouter><Account /></MemoryRouter>);
    fireEvent.click(screen.getByRole('radio', { name: 'Dark' }));
    expect(screen.getByRole('radio', { name: 'Dark' })).toHaveAttribute('aria-checked', 'true');
  });
});
