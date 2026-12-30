// API client header behavior: pure-fetch shape, X-Api-Key forwarding.
// We replace global.fetch per test to inspect the headers the wrappers
// produce, then assert on the captured init objects. No HTTP server.

import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import { _refreshApiKey, del, getJSON, patchJSON, postJSON, putJSON } from './api.js';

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

  test('mark every request as Bindarr\'s own page (X-Requested-With)', async () => {
    setMetaKey('');
    await getJSON('/x');
    await postJSON('/x', { ok: 1 });
    await del('/x');
    for (const call of captured) {
      expect(call.init.headers['X-Requested-With']).toBe('bindarr');
    }
  });

  test('preserve Content-Type on JSON-body methods', async () => {
    setMetaKey('k');
    await postJSON('/x', { a: 1 });
    expect(captured[0].init.headers['Content-Type']).toBe('application/json');
    expect(captured[0].init.body).toBe(JSON.stringify({ a: 1 }));
  });

  test('use /api prefix on every call', async () => {
    setMetaKey('');
    await getJSON('/authors');
    expect(captured[0].url).toBe('/api/authors');
  });
});
