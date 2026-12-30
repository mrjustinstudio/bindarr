import { currentLanguage, t } from './i18n.js';

// URL base (Settings > Host): the server writes it into
// <meta name="bindarr-url-base">, e.g. "/bindarr"; empty at the root.
function readUrlBase() {
  if (typeof document === 'undefined') return '';
  const meta = document.querySelector('meta[name="bindarr-url-base"]');
  return (meta?.getAttribute('content') || '').replace(/\/+$/, '');
}

export const URL_BASE = readUrlBase();

// A path on this server ("/api/books/1/cover") as the browser must ask for
// it, with the URL base in front. Full URLs and empty values pass through.
export function withBase(url) {
  if (!url || typeof url !== 'string' || !url.startsWith('/') || url.startsWith('//')) return url;
  return URL_BASE + url;
}

// A picture for an <img>: a cover from a metadata site comes through Bindarr
// (/api/covers), so the page only loads pictures from Bindarr itself (its
// CSP says img-src 'self') and the sites never see who looks at what.
export function imageSrc(url) {
  if (typeof url === 'string' && /^https?:\/\//i.test(url)) {
    return `${URL_BASE}/api/covers?url=${encodeURIComponent(url)}`;
  }
  return withBase(url);
}

// A cover Bindarr couldn't fetch shows the plain placeholder instead of a
// broken picture. One listener for every page (errors don't bubble, so it
// listens on the way down).
export const COVER_PLACEHOLDER = `${URL_BASE}/cover-placeholder.svg`;
export function coverFallback(root = document) {
  const onError = (e) => {
    const img = e.target;
    if (img instanceof HTMLImageElement && img.src.includes('/api/covers?') && !img.dataset.fallback) {
      img.dataset.fallback = '1';
      img.src = COVER_PLACEHOLDER;
    }
  };
  root.addEventListener('error', onError, true);
  return () => root.removeEventListener('error', onError, true);
}

const BASE = `${URL_BASE}/api`;

// Read once at module load. The backend rewrites the meta tag on every
// served index.html, so the value is current per page-load. If auth
// is disabled (key empty) we send no header and Bindarr's middleware
// short-circuits the same way.
function readApiKey() {
  if (typeof document === 'undefined') return '';
  const meta = document.querySelector('meta[name="bindarr-api-key"]');
  return meta?.getAttribute('content') || '';
}

let API_KEY = readApiKey();

// Tests can re-prime this if they swap document state between cases.
export function _refreshApiKey() {
  API_KEY = readApiKey();
}

// X-Requested-With on every request: a signed-in change (POST, PUT, PATCH,
// DELETE) must carry it. Another website can't add it without asking first
// (CORS), and Bindarr never says yes, so it can't make changes in your name.
// Accept-Language is the language the page shows (the one picked in the user
// menu, not only the browser's), so errors, test results and the other words
// the server sends come in that language too.
function authHeaders() {
  const h = { 'X-Requested-With': 'bindarr', 'Accept-Language': currentLanguage() };
  if (API_KEY) h['X-Api-Key'] = API_KEY;
  return h;
}

// Errors from the API carry a plain sentence (message) for the page and
// the technical text (details) for "Show details". kind is "offline" when
// Bindarr itself can't be reached, "not_set_up" when the server says a
// connection still needs setting up, otherwise "http".
export class ApiError extends Error {
  constructor(message, { kind = 'http', status = 0, details = '' } = {}) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.details = details;
  }
}

// The server says kind: "not_set_up" itself (in any language); the English
// test stays for an older Bindarr that doesn't.
const NOT_SET_UP = /not configured|configure .* in settings|set (it )?up in settings|no download client|api key (is )?(missing|not set)/i;

function httpError(status, statusText, detail, serverKind = '') {
  const technical = `${status} ${statusText}`.trim();
  if (detail) {
    return new ApiError(detail, {
      kind: serverKind === 'not_set_up' || NOT_SET_UP.test(detail) ? 'not_set_up' : 'http',
      status,
      details: technical,
    });
  }
  let message = t('Bindarr couldn’t do that. Try again, or look in Logs for the reason.');
  if (status === 401 || status === 403) message = t('You’re signed out, or not allowed to do that. Sign in again.');
  else if (status === 404) message = t('That isn’t there any more. It may have been removed.');
  else if (status === 502 || status === 503 || status === 504) message = t('Bindarr is busy or restarting. Try again in a moment.');
  return new ApiError(message, { status, details: technical });
}

// --- Connection to Bindarr itself -------------------------------------
// Every call reports whether the server answered. The banner
// (components/ConnectionBanner.jsx) listens and retries.
let online = true;
const listeners = new Set();

export function isOnline() {
  return online;
}

export function onConnectionChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function setOnline(next) {
  if (online === next) return;
  online = next;
  for (const fn of [...listeners]) {
    try { fn(next); } catch { /* a listener's bug mustn't break the call */ }
  }
}

// Tests reset the shared state between cases.
export function _resetConnection() {
  online = true;
  listeners.clear();
}

async function request(url, init) {
  let r;
  try {
    r = await fetch(url, init);
  } catch (e) {
    if (e?.name === 'AbortError') throw e;
    setOnline(false);
    throw new ApiError(t('Can’t reach Bindarr. Check that it’s running, then try again.'), {
      kind: 'offline',
      details: String(e?.message || e),
    });
  }
  setOnline(true);
  return r;
}

// Ask the server if it's there (an always-open route); true when it answers.
export async function ping() {
  try {
    await request(`${BASE}/auth/status`, { headers: authHeaders() });
    return true;
  } catch {
    return false;
  }
}

async function check(r) {
  if (r.ok) return r.json();
  // Surface FastAPI {"detail": "..."} bodies instead of generic "400 Bad Request".
  let detail = '';
  let kind = '';
  try {
    const body = await r.json();
    if (body && typeof body.detail === 'string') detail = body.detail;
    if (body && typeof body.kind === 'string') kind = body.kind;
  } catch {}
  throw httpError(r.status, r.statusText, detail, kind);
}

export async function getJSON(path, { signal } = {}) {
  return check(await request(`${BASE}${path}`, { headers: authHeaders(), signal }));
}

// One page of a long list: the rows, plus how many there are in all
// (X-Total-Count) and how many the filter keeps (X-Filtered-Count).
export async function getPage(path, { signal } = {}) {
  const r = await request(`${BASE}${path}`, { headers: authHeaders(), signal });
  const data = await check(r);
  const count = (name) => {
    const v = r.headers?.get?.(name);
    return v == null || v === '' ? data.length : Number(v);
  };
  return { data, total: count('X-Total-Count'), filtered: count('X-Filtered-Count') };
}

// Fetch a file with the auth header and hand it to the browser as a
// download. A plain <a href> can't carry the X-Api-Key header.
export async function downloadFile(path, filename) {
  const r = await request(`${BASE}${path}`, { headers: authHeaders() });
  if (!r.ok) throw httpError(r.status, r.statusText, '');
  const url = URL.createObjectURL(await r.blob());
  try {
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

// multipart/form-data POST (file uploads). The browser sets the
// Content-Type with its boundary, so we must not.
export async function postForm(path, formData) {
  return check(
    await request(`${BASE}${path}`, { method: 'POST', headers: authHeaders(), body: formData }),
  );
}

export async function postJSON(path, body) {
  return check(
    await request(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body),
    }),
  );
}

export async function patchJSON(path, body) {
  return check(
    await request(`${BASE}${path}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body),
    }),
  );
}

export async function putJSON(path, body) {
  return check(
    await request(`${BASE}${path}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body),
    }),
  );
}

export async function del(path) {
  const r = await request(`${BASE}${path}`, {
    method: 'DELETE',
    headers: authHeaders(),
  });
  if (!r.ok) await check(r);
  // DELETE returning JSON is idiomatic for our routes that return state.
  // Tolerate both empty (204) and JSON bodies — caller picks what to do.
  const text = await r.text();
  return text ? JSON.parse(text) : null;
}
