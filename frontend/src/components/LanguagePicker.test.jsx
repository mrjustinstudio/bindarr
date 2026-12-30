import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import LanguagePicker from './LanguagePicker.jsx';
import { setMe } from '../me.js';
import { currentLanguage, setLanguage } from '../i18n.js';

function stub() {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    calls.push({ method: init.method || 'GET', path: String(url).replace(/^.*\/api/, ''), body: init.body });
    return new Response('{"language":"de"}', { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}

afterEach(async () => {
  vi.unstubAllGlobals();
  localStorage.clear();
  await setLanguage('en', { remember: false });
});

describe('Language choice', () => {
  it('signed in, keeps the choice on the account', async () => {
    const calls = stub();
    setMe({ method: 'forms', role: 'user', username: 'pat', user_id: 2 });
    render(<label>Language<LanguagePicker /></label>);
    fireEvent.change(screen.getByLabelText('Language'), { target: { value: 'de' } });
    await waitFor(() => expect(currentLanguage()).toBe('de'));
    const put = calls.find((c) => c.path === '/auth/language');
    expect(put.method).toBe('PUT');
    expect(JSON.parse(put.body)).toEqual({ language: 'de' });
  });

  it('with sign-in off, keeps it on this device only', async () => {
    const calls = stub();
    setMe({ method: 'none', role: 'admin' });
    render(<label>Language<LanguagePicker /></label>);
    fireEvent.change(screen.getByLabelText('Language'), { target: { value: 'fr' } });
    await waitFor(() => expect(currentLanguage()).toBe('fr'));
    expect(calls.some((c) => c.path === '/auth/language')).toBe(false);
    expect(localStorage.getItem('bindarr.language')).toBe('fr');
    fireEvent.change(screen.getByLabelText('Language'), { target: { value: '' } });
    await waitFor(() => expect(localStorage.getItem('bindarr.language')).toBeNull());
  });
});
