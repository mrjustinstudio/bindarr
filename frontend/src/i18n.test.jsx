import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { LANGUAGES, N, currentLanguage, fileFor, setLanguage, t, tp } from './i18n.js';
import { keysIn } from '../scripts/i18n-keys.mjs';

describe('t and tp in English', () => {
  it('give the English back, filled in', () => {
    expect(t('Save')).toBe('Save');
    expect(t('Remove {name}?', { name: 'Ada' })).toBe('Remove Ada?');
    expect(t('Keep {missing}')).toBe('Keep {missing}');
    expect(N('Wanted')).toBe('Wanted');
  });

  it('count with English rules', () => {
    expect(tp(1, '{n} book', '{n} books')).toBe('1 book');
    expect(tp(0, '{n} book', '{n} books')).toBe('0 books');
    expect(tp(41225, '{n} book', '{n} books')).toBe('41,225 books');
  });

  it('can put an element in a sentence', () => {
    const out = t('Read the {page}.', { page: <a href="/help">help page</a> });
    expect(out.props.children).toHaveLength(3);
  });

  it('finds the file for a language and its country', () => {
    expect(fileFor('es-MX')).toBe('es');
    expect(fileFor('pt-PT')).toBe('pt-BR');
    expect(fileFor('de-AT')).toBe('de');
    expect(fileFor('en-US')).toBeNull();
    expect(fileFor('xx')).toBeNull();
    expect(fileFor(null)).toBeNull();
  });
});

describe('another language', () => {
  afterEach(() => setLanguage('en'));

  it('shows its words and remembers the language on this device', async () => {
    await setLanguage('de-DE');
    expect(currentLanguage()).toBe('de');
    expect(document.documentElement.lang).toBe('de');
    expect(t('Settings')).toBe('Einstellungen');
    expect(localStorage.getItem('bindarr.language')).toBe('de-DE');
  });
});

// Every word the code asks for is in every language file (the check fails on
// missing words), nothing stale, and each translation keeps the English's {values}.
describe('translation files', () => {
  const dir = join(__dirname, 'locales');
  const files = readdirSync(dir).filter((f) => f.endsWith('.json'));

  function sources(folder) {
    return readdirSync(folder).flatMap((name) => {
      const path = join(folder, name);
      if (statSync(path).isDirectory()) return name === 'locales' ? [] : sources(path);
      return /\.(jsx?|mjs)$/.test(name) && !/\.test\./.test(name) && name !== 'i18n.js' ? [readFileSync(path, 'utf8')] : [];
    });
  }
  const used = new Set(sources(__dirname).flatMap(keysIn));

  it('has a file for every language in the picker', () => {
    expect(used.size).toBeGreaterThan(0);
    expect(files.map((f) => f.slice(0, -5)).sort()).toEqual(LANGUAGES.filter((l) => l.code !== 'en').map((l) => l.code).sort());
  });

  it.each(files)('%s has every word and only words the code uses', (file) => {
    const words = JSON.parse(readFileSync(join(dir, file), 'utf8'));
    const missing = [...used].filter((k) => !words[k] || (typeof words[k] === 'object' && !words[k].other));
    expect(missing, `${file} is missing words (node scripts/i18n-check.mjs --write ${file.slice(0, -5)})`).toEqual([]);
    for (const [key, value] of Object.entries(words)) {
      expect(used.has(key), `${file}: "${key}" isn't in the code any more`).toBe(true);
      const plural = key.includes('|');
      const english = plural ? key.split('|')[1] : key;
      const values = new Set([...english.matchAll(/\{(\w+)\}/g)].map((m) => m[1]));
      for (const text of plural ? Object.values(value) : [value]) {
        expect(typeof text, `${file}: "${key}"`).toBe('string');
        const theirs = new Set([...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]));
        expect(theirs, `${file}: "${key}" should keep the English's {values}`).toEqual(values);
      }
    }
  });
});
