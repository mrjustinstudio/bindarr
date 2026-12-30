import { useState } from 'react';

import { postJSON } from '../api.js';
import VersionLabel from '../components/VersionLabel.jsx';
import { toast, toastError } from '../feedback.js';
import { useMe } from '../me.js';
import { MODES, useTheme } from '../theme.js';
import { usePageTitle } from '../usePageTitle.js';
import { N, t } from '../i18n.js';
import LanguagePicker from '../components/LanguagePicker.jsx';

// My account (DESIGN-RULES A8): your own password, the theme on this
// device, and which Bindarr this is. Open to everyone who is signed in.

const MIN_PASSWORD = 8;
const MODE_LABEL = { system: N('Same as this device'), light: N('Light'), dark: N('Dark') };
const input =
  'w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100';
const card = 'rounded-lg border border-zinc-200 bg-white p-4 space-y-3 dark:border-zinc-800 dark:bg-zinc-900';
const heading = 'text-base font-semibold text-zinc-900 dark:text-zinc-100';

export default function Account() {
  usePageTitle(t('My account'));
  const me = useMe();
  return (
    <div className="mx-auto max-w-xl space-y-4 p-4 md:p-6">
      <h1 className="text-xl font-semibold text-zinc-900 dark:text-zinc-100">{t('My account')}</h1>
      {me.method === 'forms' && me.username && (
        <section className={card} aria-labelledby="acct-who">
          <h2 id="acct-who" className={heading}>{t('Signed in as')}</h2>
          <p className="text-sm text-zinc-700 dark:text-zinc-300">
            {me.username} <span className="text-zinc-500 dark:text-zinc-400">· {me.role === 'admin' ? t('Admin') : t('User')}</span>
          </p>
          <ChangePassword />
        </section>
      )}
      <ThemePicker />
      <section className={card} aria-labelledby="acct-language">
        <h2 id="acct-language" className={heading}>{t('Language')}</h2>
        <LanguagePicker id="account-language" labelledBy="acct-language" className="max-w-xs" />
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {me.method === 'forms' && me.username
            ? t('Kept on your account, so every device you sign in on uses it.')
            : t('Saved on this device only.')}
        </p>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('The translations were made with a machine and checked only in part. If a word reads wrong, the English is in TRANSLATING.md with how to suggest a better one.')}
        </p>
      </section>
      <section className={card} aria-labelledby="acct-about">
        <h2 id="acct-about" className={heading}>{t('About')}</h2>
        <VersionLabel />
      </section>
    </div>
  );
}

function ChangePassword() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [busy, setBusy] = useState(false);
  const short = next.length > 0 && next.length < MIN_PASSWORD;

  async function submit(e) {
    e.preventDefault();
    if (busy || !current || next.length < MIN_PASSWORD) return;
    setBusy(true);
    try {
      await postJSON('/auth/password', { current, new: next });
      setCurrent('');
      setNext('');
      toast(t('Password changed. Your other browsers are signed out.'));
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3" aria-label={t('Change your password')}>
      <label className="block text-sm">
        <span className="mb-1 block text-zinc-700 dark:text-zinc-300">{t('Current password')}</span>
        <input className={input} type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" maxLength={1024} />
      </label>
      <label className="block text-sm">
        <span className="mb-1 block text-zinc-700 dark:text-zinc-300">{t('New password')}</span>
        <input className={input} type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" maxLength={256} />
        <span className={`mt-1 block text-xs ${short ? 'text-red-600 dark:text-red-400' : 'text-zinc-500 dark:text-zinc-400'}`}>
          {t('At least {count} characters.', { count: MIN_PASSWORD })}
        </span>
      </label>
      <button
        type="submit"
        disabled={busy || !current || next.length < MIN_PASSWORD}
        className="min-h-[40px] rounded-md bg-teal-700 px-3 text-sm font-medium text-white hover:bg-teal-600 disabled:opacity-50"
      >
        {busy ? t('Changing…') : t('Change password')}
      </button>
    </form>
  );
}

function ThemePicker() {
  const { mode, setMode } = useTheme();
  return (
    <section className={card} aria-labelledby="acct-theme">
      <h2 id="acct-theme" className={heading}>{t('Theme')}</h2>
      <div role="radiogroup" aria-labelledby="acct-theme" className="flex flex-wrap gap-2">
        {MODES.map((m) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={mode === m}
            onClick={() => setMode(m)}
            className={`min-h-[40px] rounded-md border px-3 text-sm ${mode === m
              ? 'border-teal-600 bg-teal-50 text-teal-800 dark:border-teal-500 dark:bg-teal-900/30 dark:text-teal-200'
              : 'border-zinc-300 text-zinc-700 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800'}`}
          >
            {t(MODE_LABEL[m])}
          </button>
        ))}
      </div>
      <p className="text-xs text-zinc-500 dark:text-zinc-400">{t('Saved on this device only.')}</p>
    </section>
  );
}
