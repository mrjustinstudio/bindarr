import { useEffect, useRef, useState } from 'react';
import { onceShown } from './searching.js';

/**
 * Debounced book search with abort + a small in-memory LRU cache.
 *
 * - Each new keystroke aborts the prior fetch right away, so a slow request
 *   can never overwrite a newer one with stale results.
 * - Identical (query, format) pairs return cached results within 60s. The
 *   anonymous Google Books rate limit is unforgiving — caching trivially
 *   re-typed queries removes a real foot-shoot without any backend work.
 * - Every change starts over: `searching` is true and the old error is gone
 *   at once, and it stays that way for at least 0.4 s, also for a cached
 *   answer, so a new search is never mistaken for the old one.
 * - Empty / too-short queries collapse to {results: [], searchedQuery: ''}
 *   so callers can show their pre-search empty state without juggling
 *   their own derived flags.
 *
 * Returns:
 *   results          BookCandidate[] — the most recent successful payload
 *   searching        true while a request is in flight (or pending debounce)
 *   searchedQuery    the trimmed query whose result currently sits in `results`;
 *                    empty when the input was too short to fire a search
 *   error            last fetch error, or null
 *   clear()          resets results + searchedQuery (for "click outside")
 */

const CACHE_MAX = 64;
const CACHE_TTL_MS = 60_000;

// Module-level LRU keeps cache hits across remount (e.g., user navigates
// from eBooks tab to AudioBooks tab and back). Keys: `${format}|${query}`.
const _cache = new Map();

function cacheGet(key) {
  const entry = _cache.get(key);
  if (!entry) return null;
  if (Date.now() - entry.t > CACHE_TTL_MS) {
    _cache.delete(key);
    return null;
  }
  // LRU touch.
  _cache.delete(key);
  _cache.set(key, entry);
  return entry.results;
}

function cacheSet(key, results) {
  _cache.set(key, { t: Date.now(), results });
  while (_cache.size > CACHE_MAX) {
    const first = _cache.keys().next().value;
    _cache.delete(first);
  }
}

export function useSearch({ query, format, minLength = 2, debounceMs = 300 }) {
  const [results, setResults] = useState([]);
  const [searching, setSearching] = useState(false);
  const [searchedQuery, setSearchedQuery] = useState('');
  const [error, setError] = useState(null);
  const abortRef = useRef(null);

  useEffect(() => {
    const trimmed = (query || '').trim();
    if (trimmed.length < minLength) {
      setResults([]);
      setSearchedQuery('');
      setSearching(false);
      setError(null);
      return;
    }

    // A newer search, or leaving the page, drops this one's answer.
    let live = true;
    const began = Date.now();
    const show = (list, problem) =>
      onceShown(began, () => {
        if (!live) return;
        setResults(list);
        setSearchedQuery(trimmed);
        setError(problem);
        setSearching(false);
      });
    setSearching(true);
    setError(null);

    const cacheKey = `${format || ''}|${trimmed}`;
    const cached = cacheGet(cacheKey);
    if (cached) {
      show(cached, null);
      return () => {
        live = false;
      };
    }

    const handle = setTimeout(async () => {
      const ctrl = new AbortController();
      abortRef.current = ctrl;

      const params = new URLSearchParams({ q: trimmed });
      if (format) params.set('format', format);
      try {
        const r = await fetch(`/api/search?${params.toString()}`, { signal: ctrl.signal });
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
        const data = await r.json();
        const list = data.results || [];
        cacheSet(cacheKey, list);
        show(list, null);
      } catch (e) {
        if (e.name === 'AbortError') return;
        show([], e.message);
      } finally {
        if (abortRef.current === ctrl) abortRef.current = null;
      }
    }, debounceMs);

    // Also on unmount, so navigating away mid-query doesn't leak the request.
    return () => {
      live = false;
      clearTimeout(handle);
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [query, format, minLength, debounceMs]);

  function clear() {
    setResults([]);
    setSearchedQuery('');
  }

  return { results, searching, searchedQuery, error, clear };
}
