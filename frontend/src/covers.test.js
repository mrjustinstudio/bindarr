// Covers from the metadata sites go through Bindarr (/api/covers), and one
// that fails shows the placeholder.
import { describe, expect, test } from 'vitest';

import { COVER_PLACEHOLDER, coverFallback, imageSrc } from './api.js';

describe('imageSrc', () => {
  test('a cover on another site comes through Bindarr', () => {
    expect(imageSrc('https://covers.example.org/b/1-M.jpg?x=1&y=2')).toBe(
      '/api/covers?url=https%3A%2F%2Fcovers.example.org%2Fb%2F1-M.jpg%3Fx%3D1%26y%3D2',
    );
    expect(imageSrc('HTTP://a.example.org/1.png')).toMatch(/^\/api\/covers\?url=/);
  });

  test("Bindarr's own pictures and nothing stay as they are", () => {
    expect(imageSrc('/api/books/3/cover')).toBe('/api/books/3/cover');
    expect(imageSrc(null)).toBe(null);
    expect(imageSrc('data:image/png;base64,AAAA')).toBe('data:image/png;base64,AAAA');
  });
});

describe('coverFallback', () => {
  test('a cover that fails shows the placeholder, once', () => {
    const stop = coverFallback(document);
    const img = document.createElement('img');
    img.src = imageSrc('https://covers.example.org/1.jpg');
    document.body.appendChild(img);
    img.dispatchEvent(new Event('error'));
    expect(img.getAttribute('src')).toBe(COVER_PLACEHOLDER);
    img.dispatchEvent(new Event('error'));
    expect(img.getAttribute('src')).toBe(COVER_PLACEHOLDER);
    stop();
  });

  test('other pictures are left alone', () => {
    const stop = coverFallback(document);
    const img = document.createElement('img');
    img.src = '/api/books/3/cover';
    document.body.appendChild(img);
    img.dispatchEvent(new Event('error'));
    expect(img.getAttribute('src')).toBe('/api/books/3/cover');
    stop();
  });
});
