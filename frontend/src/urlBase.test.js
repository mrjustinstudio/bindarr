import { describe, it, expect, vi, afterEach } from 'vitest';

afterEach(() => {
  document.head.innerHTML = '';
  vi.resetModules();
});

async function load(base) {
  document.head.innerHTML = `<meta name="bindarr-url-base" content="${base}" />`;
  return import('./api.js');
}

describe('URL base', () => {
  it('prefixes server paths with the URL base', async () => {
    const { URL_BASE, withBase } = await load('/bindarr');
    expect(URL_BASE).toBe('/bindarr');
    expect(withBase('/api/books/1/cover')).toBe('/bindarr/api/books/1/cover');
    expect(withBase('https://covers.example/x.jpg')).toBe('https://covers.example/x.jpg');
    expect(withBase('//cdn.example/x.jpg')).toBe('//cdn.example/x.jpg');
    expect(withBase(null)).toBe(null);
  });

  it('sends API calls under the URL base', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const { getJSON } = await load('/bindarr');
    await getJSON('/system/status');
    expect(fetchMock.mock.calls[0][0]).toBe('/bindarr/api/system/status');
    vi.unstubAllGlobals();
  });

  it('changes nothing at the root', async () => {
    const { URL_BASE, withBase } = await load('');
    expect(URL_BASE).toBe('');
    expect(withBase('/api/x')).toBe('/api/x');
  });
});
