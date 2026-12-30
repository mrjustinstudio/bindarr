import { useState } from 'react';

import { putJSON } from '../api.js';
import { toastError } from '../feedback.js';
import { getMe } from '../me.js';
import { LANGUAGES, browserLanguage, savedLanguage, setLanguage, t } from '../i18n.js';

// The Language choice (user menu, phone menu, My account). Signed in, it's
// kept on your account (PUT /api/auth/language) and follows you to every
// device; with sign-in off there's no account, so it's kept on this device.
// "Follow my browser" (empty) uses the browser's own language.

export async function chooseLanguage(code) {
  const me = getMe();
  if (me.method === 'forms' && me.userId) {
    await putJSON('/auth/language', { language: code || null });
  }
  await setLanguage(code || browserLanguage(), { remember: !!code });
  if (!code) {
    try {
      localStorage.removeItem('bindarr.language');
    } catch {
      // private browsing
    }
  }
}

export default function LanguagePicker({ id = 'language', className = '', onPicked, labelledBy }) {
  const [value, setValue] = useState(() => getMe().language ?? savedLanguage() ?? '');
  const [busy, setBusy] = useState(false);

  async function pick(e) {
    const code = e.target.value;
    setValue(code);
    setBusy(true);
    try {
      onPicked?.();
      await chooseLanguage(code);
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <select
      id={id}
      aria-labelledby={labelledBy}
      value={value}
      onChange={pick}
      disabled={busy}
      // Arrow keys choose here; the menu around it mustn't take them.
      onKeyDown={(e) => { if (e.key.startsWith('Arrow') || e.key === 'Home' || e.key === 'End') e.stopPropagation(); }}
      className={`min-h-[40px] w-full rounded-md border border-zinc-300 bg-white px-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 ${className}`}
    >
      <option value="">{t('Follow my browser')}</option>
      {LANGUAGES.map((l) => (
        // Each language's name in its own language, as people look for it.
        <option key={l.code} value={l.code} lang={l.code}>{l.name}</option>
      ))}
    </select>
  );
}
