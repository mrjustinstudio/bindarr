import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import Login from './Login.jsx';

vi.mock('../api.js', () => ({ postJSON: vi.fn(() => Promise.resolve({})) }));
import { postJSON } from '../api.js';

function fill(label, value) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

describe('Login', () => {
  beforeEach(() => postJSON.mockClear());

  it('signs in with the normal form', async () => {
    const done = vi.fn();
    render(<Login onLoggedIn={done} />);
    expect(screen.getByText('Sign in to continue')).toBeTruthy();
    fill('Username', 'admin');
    fill('Password', 'secret-pass');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(postJSON).toHaveBeenCalledWith('/auth/login', { username: 'admin', password: 'secret-pass' });
  });

  it('creates the first account in setup mode', async () => {
    const done = vi.fn();
    render(<Login setup onLoggedIn={done} />);
    expect(screen.getByText('Create your admin account to get started')).toBeTruthy();
    fill('Username', 'admin');
    fill('Password', 'secret-pass');
    fill('Confirm password', 'secret-pass');
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(postJSON).toHaveBeenCalledWith('/auth/setup', { username: 'admin', password: 'secret-pass' });
  });

  it('refuses mismatched passwords without calling the server', () => {
    render(<Login setup />);
    fill('Username', 'admin');
    fill('Password', 'secret-pass');
    fill('Confirm password', 'other-pass');
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(screen.getByRole('alert').textContent).toMatch(/match/);
    expect(postJSON).not.toHaveBeenCalled();
  });
});
