import { useState } from 'react';
import { postJSON } from '../api.js';
import { t } from '../i18n.js';

// Single-operator login form. Renders when /api/auth/status reports
// `method=forms` and `logged_in=false`. With `setup` (a new install, no
// account yet) it is the first-run "create your admin account" form
// instead, which posts to /api/auth/setup. Submits to /api/auth/login;
// on success the server sets the session cookie and we hand control
// back to the parent (App.jsx) via onLoggedIn → re-fetches auth status
// and renders the app.
//
// Failure modes:
//   - Wrong credentials → 401, surface inline
//   - Backend not configured → 400 ("No credentials configured") —
//     shouldn't happen in normal flow because the Settings UI doesn't
//     enable forms without credentials, but we handle it defensively.

export default function Login({ onLoggedIn, setup = false }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    if (busy) return;
    if (setup && password !== confirm) {
      setError(t("The passwords don't match."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await postJSON(setup ? '/auth/setup' : '/auth/login', { username, password });
      onLoggedIn?.();
    } catch (e) {
      setError(e.message || t('Login failed'));
      setBusy(false);
    }
  }

  return (
    <main className="min-h-screen flex items-center justify-center bg-zinc-50 dark:bg-zinc-950 px-4">
      <form
        onSubmit={submit}
        className="w-full max-w-sm rounded-lg border border-zinc-200 bg-white shadow-lg dark:border-zinc-800 dark:bg-zinc-900 p-6 space-y-4"
      >
        <header className="text-center">
          <h1 className="text-lg font-semibold text-teal-700 dark:text-teal-300">Bindarr</h1>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            {setup ? t('Create your admin account to get started') : t('Sign in to continue')}
          </p>
        </header>

        <label className="block">
          <span className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">{t('Username')}</span>
          <input
            type="text"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
            autoFocus
            required
            className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
        </label>

        <label className="block">
          <span className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">{t('Password')}</span>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={setup ? 'new-password' : 'current-password'}
            minLength={setup ? 8 : undefined}
            required
            className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
          />
        </label>

        {setup && (
          <label className="block">
            <span className="block text-sm text-zinc-700 dark:text-zinc-300 mb-1">{t('Confirm password')}</span>
            <input
              type="password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              autoComplete="new-password"
              minLength={8}
              required
              className="w-full px-3 py-2 rounded-md bg-white border border-zinc-300 text-zinc-900 focus:outline-hidden focus:border-teal-600 focus:ring-1 focus:ring-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:text-zinc-100 dark:focus:border-teal-400 dark:focus:ring-teal-400"
            />
          </label>
        )}
        {setup && <p className="text-xs text-zinc-500 dark:text-zinc-400 -mt-2">{t('At least {count} characters.', { count: 8 })}</p>}

        {error && (
          <p className="text-sm text-red-600 dark:text-red-400" role="alert">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={busy || !username || !password || (setup && !confirm)}
          className="w-full py-2 rounded-md bg-teal-600 text-white font-medium hover:bg-teal-700 disabled:opacity-50 disabled:cursor-not-allowed dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {setup ? (busy ? t('Creating…') : t('Create account')) : busy ? t('Signing in…') : t('Sign in')}
        </button>

        {setup ? (
          <p className="text-xs text-center text-zinc-500 dark:text-zinc-400">
            {t('You can turn sign-in off later in Settings, Security.')}
          </p>
        ) : (
        <p className="text-xs text-center text-zinc-500 dark:text-zinc-400">
          {t('Forgot the password? Run {command} from the host.', { command: <code className="font-mono">bindarr reset-auth</code> })}
        </p>
        )}
      </form>
    </main>
  );
}
