import { describe, expect, test } from 'vitest';
import { formatBytes, LANGUAGE_NAMES, timeAgo } from './format.js';

// Pure-function tests as the simplest seed: no DOM, no fetch mocks.
// Asserts the rounding rules and unit thresholds the dashboard / book
// detail / authors size column all rely on.

describe('formatBytes', () => {
  test('zero / falsy renders as "0 B"', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(null)).toBe('0 B');
    expect(formatBytes(undefined)).toBe('0 B');
  });

  test('bytes under 1 KB stay in B with no decimals', () => {
    expect(formatBytes(1)).toBe('1 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1023)).toBe('1023 B');
  });

  test('crosses unit boundary at 1024', () => {
    expect(formatBytes(1024)).toBe('1.0 KB');
    expect(formatBytes(1024 * 1024)).toBe('1.0 MB');
    expect(formatBytes(1024 ** 3)).toBe('1.0 GB');
    expect(formatBytes(1024 ** 4)).toBe('1.0 TB');
  });

  test('values >= 10 in their unit drop the decimal', () => {
    // 10.5 MB → "10 MB" (formatBytes uses toFixed(0) once the value
    // reaches 10 in the chosen unit, to keep the column tight).
    expect(formatBytes(10 * 1024 * 1024)).toBe('10 MB');
    expect(formatBytes(99 * 1024 * 1024 * 1024)).toBe('99 GB');
  });

  test('caps at TB — astronomically large values still render', () => {
    // No PB unit; values beyond TB stay in TB without breaking.
    expect(formatBytes(1024 ** 5)).toBe('1024 TB');
  });
});

describe('LANGUAGE_NAMES', () => {
  test('common ISO codes map to display names', () => {
    expect(LANGUAGE_NAMES.en).toBe('English');
    expect(LANGUAGE_NAMES.ja).toBe('Japanese');
    expect(LANGUAGE_NAMES.la).toBe('Latin');
  });

  test('unknown codes are absent — caller falls back to raw code', () => {
    // Consumers (BookDrawer, BookDetail) check `LANGUAGE_NAMES[code]`
    // and render the raw code when undefined; this contract is what
    // keeps rare-language data honest rather than mislabeling.
    expect(LANGUAGE_NAMES.zz).toBeUndefined();
    expect(LANGUAGE_NAMES['']).toBeUndefined();
  });
});

describe('timeAgo', () => {
  const ago = (ms) => new Date(Date.now() - ms);

  test('takes a Date or an ISO time', () => {
    expect(timeAgo(ago(5 * 60_000))).toBe('5m ago');
    expect(timeAgo(ago(3 * 3_600_000).toISOString())).toBe('3h ago');
  });

  test('steps from seconds to months', () => {
    expect(timeAgo(ago(10_000))).toBe('just now');
    expect(timeAgo(ago(2 * 86_400_000))).toBe('2d ago');
    expect(timeAgo(ago(65 * 86_400_000))).toBe('2mo ago');
  });

  test('empty for nothing or a bad time', () => {
    expect(timeAgo(null)).toBe('');
    expect(timeAgo('')).toBe('');
    expect(timeAgo('not a time')).toBe('');
  });
});
