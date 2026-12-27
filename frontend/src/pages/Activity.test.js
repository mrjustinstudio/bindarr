import { describe, expect, test } from 'vitest';
import { classifyError, formatEta, formatSpeed } from './Activity.jsx';

// Pure-function coverage on the Activity helpers. classifyError feeds
// the failure-summary chip row; getting it wrong shows up as
// mis-bucketed errors. formatSpeed/formatEta drive the active-grab
// telemetry display — both should fail-soft on missing/zero values
// rather than render '0 B/s' / 'NaN left'.

describe('classifyError', () => {
  test('empty / falsy strings → other', () => {
    expect(classifyError('')).toBe('other');
    expect(classifyError(null)).toBe('other');
    expect(classifyError(undefined)).toBe('other');
  });

  test('401/403 hits auth bucket', () => {
    expect(classifyError('Indexer returned 401 unauthorized')).toBe('auth');
    expect(classifyError('Authentication failed — check API key')).toBe('auth');
    expect(classifyError('forbidden 403')).toBe('auth');
  });

  test('timeout patterns hit timeout bucket', () => {
    expect(classifyError('Request timed out after 30s')).toBe('timeout');
    expect(classifyError('connection timeout')).toBe('timeout');
  });

  test('network errors → network bucket', () => {
    expect(classifyError('connection refused')).toBe('network');
    expect(classifyError('SSL handshake failed')).toBe('network');
    expect(classifyError('DNS lookup failed')).toBe('network');
  });

  test('not-found / 404 / gone → not_found', () => {
    expect(classifyError('release returned 404')).toBe('not_found');
    expect(classifyError('Not found at indexer')).toBe('not_found');
  });

  test('qbittorrent-related errors → download_client', () => {
    expect(classifyError('qBittorrent rejected the release')).toBe('download_client');
    expect(classifyError('Download client unreachable')).toBe('download_client');
  });

  test('import / file pipeline errors → pipeline', () => {
    expect(classifyError('hardlink failed: cross-device')).toBe('pipeline');
    expect(classifyError('permission denied while copying')).toBe('pipeline');
    expect(classifyError('disk full')).toBe('pipeline');
  });

  test('case-insensitive matching', () => {
    expect(classifyError('TIMED OUT')).toBe('timeout');
    expect(classifyError('Connection Refused')).toBe('network');
  });

  test('unknown patterns fall to other', () => {
    expect(classifyError('something weird happened')).toBe('other');
  });
});

describe('formatSpeed', () => {
  test('zero / falsy → null (caller hides)', () => {
    expect(formatSpeed(0)).toBeNull();
    expect(formatSpeed(null)).toBeNull();
    expect(formatSpeed(undefined)).toBeNull();
    expect(formatSpeed(-100)).toBeNull(); // negative means "unknown"
  });

  test('B/s under 1KB', () => {
    expect(formatSpeed(512)).toBe('512 B/s');
  });

  test('crosses unit boundaries cleanly', () => {
    expect(formatSpeed(1024)).toBe('1.00 KB/s');
    expect(formatSpeed(1024 * 1024)).toBe('1.00 MB/s');
    expect(formatSpeed(1024 * 1024 * 1024)).toBe('1.00 GB/s');
  });

  test('values over 100 in unit drop decimal', () => {
    expect(formatSpeed(150 * 1024)).toBe('150 KB/s');
  });
});

describe('formatEta', () => {
  test('null / negative → null (caller hides)', () => {
    expect(formatEta(null)).toBeNull();
    expect(formatEta(undefined)).toBeNull();
    expect(formatEta(-1)).toBeNull();
  });

  test('seconds-only label under a minute', () => {
    expect(formatEta(0)).toBe('0s left');
    expect(formatEta(45)).toBe('45s left');
  });

  test('minutes label under an hour', () => {
    expect(formatEta(60)).toBe('1m left');
    expect(formatEta(45 * 60)).toBe('45m left');
  });

  test('hours + minutes label under a day', () => {
    expect(formatEta(60 * 60)).toBe('1h left');
    expect(formatEta(2 * 60 * 60 + 30 * 60)).toBe('2h 30m left');
  });

  test('days label past 24h', () => {
    expect(formatEta(2 * 24 * 60 * 60)).toBe('2d left');
  });
});
