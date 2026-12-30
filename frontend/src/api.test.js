// API client header behavior: pure-fetch shape, X-Api-Key forwarding.
// We replace global.fetch per test to inspect the headers the wrappers
// produce, then assert on the captured init objects. No HTTP server.

import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import { _refreshApiKey, del, getJSON, getPage, patchJSON, postJSON, putJSON } from './api.js';
import { setLanguage } from './i18n.js';

let captured;

function installFetchMock(response = {}) {
  captured = [];
  global.fetch = vi.fn(async (url, init) => {
    captured.push({ url, init });
    return {
      ok: true,
      status: 200,
      statusText: 'OK',
      async json() {
        return response;
      },
      async text() {
        return JSON.stringify(response);
      },
    };
  });
}

function setMetaKey(key) {
  let meta = document.querySelector('meta[name="bindarr-api-key"]');
  if (!meta) {
    meta = document.createElement('meta');
    meta.setAttribute('name', 'bindarr-api-key');
    document.head.appendChild(meta);
  }
  meta.setAttribute('content', key);
  _refreshApiKey();
}

beforeEach(() => {
  installFetchMock();
});

afterEach(() => {
  document.querySelector('meta[name="bindarr-api-key"]')?.remove();
  _refreshApiKey();
});

describe('api wrappers', () => {
  test('omit X-Api-Key when no meta tag present', async () => {
    setMetaKey('');
    await getJSON('/anything');
    const headers = captured[0].init?.headers ?? {};
    expect(headers['X-Api-Key']).toBeUndefined();
  });

  test('forward X-Api-Key on every method when meta is set', async () => {
    setMetaKey('test-key-abc');
    await getJSON('/x');
    await postJSON('/x', { ok: 1 });
    await putJSON('/x', { ok: 1 });
    await patchJSON('/x', { ok: 1 });
    await del('/x');
    for (const call of captured) {
      expect(call.init.headers['X-Api-Key']).toBe('test-key-abc');
    }
  });

  test('preserve Content-Type on JSON-body methods', async () => {
    setMetaKey('k');
    await postJSON('/x', { a: 1 });
    expect(captured[0].init.headers['Content-Type']).toBe('application/json');
    expect(captured[0].init.body).toBe(JSON.stringify({ a: 1 }));
  });

  test('tell the server the language the page shows, not only the browser\'s', async () => {
    await getJSON('/x');
    expect(captured[0].init.headers['Accept-Language']).toBe('en');
    await setLanguage('de', { remember: false });
    try {
      await postJSON('/x', {});
      await del('/x');
      expect(captured[1].init.headers['Accept-Language']).toBe('de');
      expect(captured[2].init.headers['Accept-Language']).toBe('de');
    } finally {
      await setLanguage('en', { remember: false });
    }
  });

  test('use /api prefix on every call', async () => {
    setMetaKey('');
    await getJSON('/authors');
    expect(captured[0].url).toBe('/api/authors');
  });
});

describe('api errors', () => {
  test('a status with no detail gets a plain sentence; the code goes in details', async () => {
    global.fetch = vi.fn(async () => ({ ok: false, status: 500, statusText: 'Internal Server Error', json: async () => ({}) }));
    const err = await getJSON('/x').catch((e) => e);
    expect(err.message).not.toMatch(/500/);
    expect(err.details).toBe('500 Internal Server Error');
  });

  test('the server\'s own detail is the message; "not configured" is kind not_set_up', async () => {
    global.fetch = vi.fn(async () => ({ ok: false, status: 400, statusText: 'Bad Request', json: async () => ({ detail: 'Prowlarr is not configured. Set it up in Settings.' }) }));
    const err = await postJSON('/x', {}).catch((e) => e);
    expect(err.message).toBe('Prowlarr is not configured. Set it up in Settings.');
    expect(err.kind).toBe('not_set_up');
  });

  test('a translated "not set up" is known by the kind the server sends', async () => {
    global.fetch = vi.fn(async () => ({ ok: false, status: 400, statusText: 'Bad Request', json: async () => ({ detail: 'Prowlarr ist nicht eingerichtet.', kind: 'not_set_up' }) }));
    const err = await getJSON('/x').catch((e) => e);
    expect(err.message).toBe('Prowlarr ist nicht eingerichtet.');
    expect(err.kind).toBe('not_set_up');
  });

  test('DELETE surfaces the detail too', async () => {
    global.fetch = vi.fn(async () => ({ ok: false, status: 409, statusText: 'Conflict', json: async () => ({ detail: 'Still downloading.' }) }));
    const err = await del('/x').catch((e) => e);
    expect(err.message).toBe('Still downloading.');
  });
});

describe('getPage', () => {
  test('reads the counts from the headers', async () => {
    global.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: new Headers({ 'X-Total-Count': '50000', 'X-Filtered-Count': '1234' }),
      async json() {
        return [{ id: 1 }, { id: 2 }];
      },
    }));
    const page = await getPage('/ebooks?limit=2');
    expect(page).toEqual({ data: [{ id: 1 }, { id: 2 }], total: 50000, filtered: 1234 });
  });

  test('an older server without the headers counts the rows', async () => {
    global.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: new Headers(),
      async json() {
        return [{ id: 1 }];
      },
    }));
    expect(await getPage('/ebooks')).toEqual({ data: [{ id: 1 }], total: 1, filtered: 1 });
  });
});
