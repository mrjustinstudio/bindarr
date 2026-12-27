import { describe, expect, test } from 'vitest';
import { LEVEL_OPTIONS, levelClass, logsQuery, shortLogger } from './Logs.jsx';

describe('shortLogger', () => {
  test('bindarr modules show their last part', () => {
    expect(shortLogger('bindarr.services.grab_sweep')).toBe('grab_sweep');
    expect(shortLogger('bindarr.main')).toBe('main');
  });

  test('other loggers keep their full name', () => {
    expect(shortLogger('uvicorn.error')).toBe('uvicorn.error');
    expect(shortLogger('root')).toBe('root');
  });

  test('blank is blank', () => {
    expect(shortLogger('')).toBe('');
    expect(shortLogger(undefined)).toBe('');
  });
});

describe('logsQuery', () => {
  test('only sends what is set', () => {
    expect(logsQuery({ level: '', q: '' })).toBe('/system/logs?limit=200');
  });

  test('level, trimmed search and paging', () => {
    const url = logsQuery({ level: 'WARNING', q: '  Hail Mary ', beforeId: 42, limit: 50 });
    const params = new URLSearchParams(url.split('?')[1]);
    expect(params.get('level')).toBe('WARNING');
    expect(params.get('q')).toBe('Hail Mary');
    expect(params.get('before_id')).toBe('42');
    expect(params.get('limit')).toBe('50');
  });
});

describe('levels', () => {
  test('every level has a style and unknown falls back', () => {
    for (const lvl of ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']) {
      expect(levelClass(lvl)).toMatch(/text-/);
    }
    expect(levelClass('LOUD')).toBe(levelClass('DEBUG'));
  });

  test('filter options are the API level names', () => {
    expect(LEVEL_OPTIONS.map((o) => o.value)).toEqual(['', 'INFO', 'WARNING', 'ERROR']);
  });
});
